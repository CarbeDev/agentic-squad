"""Durable SQLite execution-plane state store for CarbeTech Factory.

GitHub remains the authoritative source of truth for issues, pull requests,
labels, and product backlogs. This lightweight SQLite store exists strictly for
execution-plane guarantees:
  - Atomic task claiming (preventing simultaneous claims across workers)
  - Leases with TTL, heartbeats, expiration, and crash recovery
  - Global and per-project concurrency enforcement
  - Idempotency keys (preventing duplicate side effects after recovery)
  - Bounded retries with exponential backoff and blocked/failed states
  - Provider quota cooldown tracking
  - Verified approval attestations bound to artifact SHAs
  - Structured execution telemetry & event deduplication ledger
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import time
import uuid
from typing import Any


@dataclass(frozen=True)
class Lease:
    execution_id: str
    project_id: str
    issue_number: int
    worker_id: str
    role: str
    workflow: str
    stage: str
    acquired_at: float
    heartbeat_at: float
    expires_at: float
    status: str


@dataclass(frozen=True)
class RetryState:
    project_id: str
    issue_number: int
    stage: str
    attempts: int
    next_retry_at: float
    last_error: str
    state: str  # pending | blocked | failed | escalated


@dataclass(frozen=True)
class ExecutionRecord:
    execution_id: str
    project_id: str
    issue_number: int
    workflow: str
    stage: str
    role: str
    provider: str
    model: str
    started_at: float
    completed_at: float | None
    outcome: str
    retry_count: int
    failure_reason: str
    human_interventions: int
    input_tokens: int | None
    output_tokens: int | None
    usage_source: str  # actual | estimated | unknown
    cost_usd: float | None
    cost_status: str   # actual | estimated | unknown
    lead_time_seconds: float | None


class StateStore:
    """Thread/process-safe SQLite execution-state store using BEGIN IMMEDIATE locks."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS leases (
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    execution_id TEXT NOT NULL UNIQUE,
                    worker_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    workflow TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    acquired_at REAL NOT NULL,
                    heartbeat_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY (project_id, issue_number)
                );

                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    idem_key TEXT PRIMARY KEY,
                    execution_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'committed',
                    created_at REAL NOT NULL,
                    result_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS stage_attestations (
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    stage_type TEXT NOT NULL,
                    artifact_sha TEXT NOT NULL,
                    execution_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    recorded_at REAL NOT NULL,
                    signature TEXT NOT NULL,
                    PRIMARY KEY (project_id, issue_number, stage_type, artifact_sha)
                );

                CREATE TABLE IF NOT EXISTS retries (
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    stage TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'pending',
                    PRIMARY KEY (project_id, issue_number, stage)
                );

                CREATE TABLE IF NOT EXISTS control_flags (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS paused_projects (
                    project_id TEXT PRIMARY KEY,
                    paused INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    actor TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_quotas (
                    provider TEXT PRIMARY KEY,
                    exhausted_until REAL NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    pause_count INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    pr_number INTEGER NOT NULL,
                    artifact_sha TEXT NOT NULL,
                    approver_id TEXT NOT NULL,
                    approver_role TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    source TEXT NOT NULL,
                    granted_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    signature TEXT NOT NULL,
                    revoked_reason TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS executions (
                    execution_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    issue_number INTEGER NOT NULL,
                    workflow TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    role TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    completed_at REAL,
                    outcome TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    failure_reason TEXT NOT NULL DEFAULT '',
                    human_interventions INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    usage_source TEXT NOT NULL DEFAULT 'unknown',
                    cost_usd REAL,
                    cost_status TEXT NOT NULL DEFAULT 'unknown',
                    lead_time_seconds REAL
                );

                CREATE TABLE IF NOT EXISTS ingested_events (
                    fingerprint TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    issue_number INTEGER,
                    created_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS project_dispatch_history (
                    project_id TEXT PRIMARY KEY,
                    last_dispatched_at REAL NOT NULL,
                    total_dispatches INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(idempotency_keys)").fetchall()}
            if "status" not in cols:
                conn.execute("ALTER TABLE idempotency_keys ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'")

    # --- Emergency stop & project pause controls -----------------------------

    def set_emergency_stop(self, active: bool, reason: str = "", actor: str = "founder") -> None:
        now = time.time()
        payload = json.dumps({"active": bool(active), "reason": reason, "actor": actor})
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR REPLACE INTO control_flags (key, value_json, updated_at) VALUES ('emergency_stop', ?, ?)",
                (payload, now),
            )
            conn.execute("COMMIT")

    def get_emergency_stop(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM control_flags WHERE key = 'emergency_stop'").fetchone()
            if not row:
                return {"active": False, "reason": "", "actor": ""}
            return json.loads(row["value_json"])

    def is_emergency_stopped(self) -> bool:
        return bool(self.get_emergency_stop().get("active", False))

    def set_project_paused(self, project_id: str, paused: bool, reason: str = "", actor: str = "operator") -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO paused_projects (project_id, paused, reason, actor, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, 1 if paused else 0, reason, actor, now),
            )
            conn.execute("COMMIT")

    def is_project_paused(self, project_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT paused FROM paused_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            return bool(row and row["paused"])

    # --- Atomic task claiming, leases, heartbeats & recovery -----------------

    def claim_task(
        self,
        *,
        project_id: str,
        issue_number: int,
        worker_id: str,
        role: str,
        workflow: str,
        stage: str,
        ttl_seconds: int,
        global_max_concurrency: int,
        project_max_concurrency: int,
        now: float | None = None,
    ) -> Lease | None:
        """Atomically claim a task with concurrency, pause, and emergency-stop checks."""
        ts = time.time() if now is None else now
        exec_id = f"exec-{uuid.uuid4().hex[:12]}"

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")

            # Emergency stop check inside transaction
            es_row = conn.execute("SELECT value_json FROM control_flags WHERE key = 'emergency_stop'").fetchone()
            if es_row and json.loads(es_row["value_json"]).get("active"):
                conn.execute("ROLLBACK")
                return None

            # Project pause check inside transaction
            p_row = conn.execute("SELECT paused FROM paused_projects WHERE project_id = ?", (project_id,)).fetchone()
            if p_row and p_row["paused"]:
                conn.execute("ROLLBACK")
                return None

            # Check existing active lease for this exact task
            existing = conn.execute(
                "SELECT * FROM leases WHERE project_id = ? AND issue_number = ?",
                (project_id, issue_number),
            ).fetchone()
            if existing and existing["status"] == "active" and existing["expires_at"] > ts:
                conn.execute("ROLLBACK")
                return None

            # Check global active concurrency
            global_active = conn.execute(
                "SELECT COUNT(*) AS c FROM leases WHERE status = 'active' AND expires_at > ?",
                (ts,),
            ).fetchone()["c"]
            if global_active >= global_max_concurrency:
                conn.execute("ROLLBACK")
                return None

            # Check project active concurrency
            proj_active = conn.execute(
                "SELECT COUNT(*) AS c FROM leases WHERE project_id = ? AND status = 'active' AND expires_at > ?",
                (project_id, ts),
            ).fetchone()["c"]
            if proj_active >= project_max_concurrency:
                conn.execute("ROLLBACK")
                return None

            expires_at = ts + ttl_seconds
            conn.execute(
                """
                INSERT OR REPLACE INTO leases (
                    project_id, issue_number, execution_id, worker_id, role, workflow, stage,
                    acquired_at, heartbeat_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (project_id, issue_number, exec_id, worker_id, role, workflow, stage, ts, ts, expires_at),
            )
            conn.execute(
                """
                INSERT INTO project_dispatch_history (project_id, last_dispatched_at, total_dispatches)
                VALUES (?, ?, 1)
                ON CONFLICT(project_id) DO UPDATE SET
                    last_dispatched_at = excluded.last_dispatched_at,
                    total_dispatches = project_dispatch_history.total_dispatches + 1
                """,
                (project_id, ts),
            )
            conn.execute("COMMIT")
            return Lease(
                execution_id=exec_id,
                project_id=project_id,
                issue_number=issue_number,
                worker_id=worker_id,
                role=role,
                workflow=workflow,
                stage=stage,
                acquired_at=ts,
                heartbeat_at=ts,
                expires_at=expires_at,
                status="active",
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def heartbeat(self, execution_id: str, ttl_seconds: int, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE leases SET heartbeat_at = ?, expires_at = ?
                WHERE execution_id = ? AND status = 'active'
                """,
                (ts, ts + ttl_seconds, execution_id),
            )
            conn.execute("COMMIT")
            return cur.rowcount == 1

    def get_lease(self, execution_id: str) -> Lease | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM leases WHERE execution_id = ?", (execution_id,)
            ).fetchone()
            return self._row_to_lease(row) if row else None

    def release_lease(self, execution_id: str, status: str = "completed") -> bool:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE leases SET status = ? WHERE execution_id = ?",
                (status, execution_id),
            )
            conn.execute("COMMIT")
            return cur.rowcount == 1

    def active_leases(self, now: float | None = None) -> list[Lease]:
        ts = time.time() if now is None else now
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM leases WHERE status = 'active' AND expires_at > ? ORDER BY acquired_at ASC",
                (ts,),
            ).fetchall()
            return [self._row_to_lease(r) for r in rows]

    def active_count_for_project(self, project_id: str, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        with self._connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM leases WHERE project_id = ? AND status = 'active' AND expires_at > ?",
                    (project_id, ts),
                ).fetchone()["c"]
            )

    def recover_abandoned_leases(
        self,
        *,
        max_retries: int = 3,
        base_backoff_seconds: int = 30,
        max_backoff_seconds: int = 600,
        now: float | None = None,
    ) -> list[tuple[Lease, RetryState]]:
        """Detect expired active leases, mark them abandoned, and schedule bounded retry or escalation."""
        ts = time.time() if now is None else now
        recovered: list[tuple[Lease, RetryState]] = []
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM leases WHERE status = 'active' AND expires_at <= ?",
                (ts,),
            ).fetchall()
            for r in rows:
                lease = self._row_to_lease(r)
                conn.execute(
                    "UPDATE leases SET status = 'abandoned' WHERE execution_id = ?",
                    (lease.execution_id,),
                )
                retry_state = self._record_retry_tx(
                    conn,
                    project_id=lease.project_id,
                    issue_number=lease.issue_number,
                    stage=lease.stage,
                    error="lease_expired_worker_interrupted",
                    max_retries=max_retries,
                    base_backoff_seconds=base_backoff_seconds,
                    max_backoff_seconds=max_backoff_seconds,
                    now=ts,
                )
                recovered.append((lease, retry_state))
            conn.execute("COMMIT")
            return recovered
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _record_retry_tx(
        self,
        conn: sqlite3.Connection,
        *,
        project_id: str,
        issue_number: int,
        stage: str,
        error: str,
        max_retries: int,
        base_backoff_seconds: int,
        max_backoff_seconds: int,
        now: float,
    ) -> RetryState:
        row = conn.execute(
            "SELECT * FROM retries WHERE project_id = ? AND issue_number = ? AND stage = ?",
            (project_id, issue_number, stage),
        ).fetchone()
        attempts = (int(row["attempts"]) if row else 0) + 1
        if attempts >= max_retries:
            state = "escalated"
            next_retry = now
        else:
            state = "pending"
            backoff = min(max_backoff_seconds, base_backoff_seconds * (2 ** (attempts - 1)))
            next_retry = now + backoff

        conn.execute(
            """
            INSERT OR REPLACE INTO retries (project_id, issue_number, stage, attempts, next_retry_at, last_error, state)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, issue_number, stage, attempts, next_retry, error, state),
        )
        return RetryState(
            project_id=project_id,
            issue_number=issue_number,
            stage=stage,
            attempts=attempts,
            next_retry_at=next_retry,
            last_error=error,
            state=state,
        )

    def record_retry(
        self,
        *,
        project_id: str,
        issue_number: int,
        stage: str,
        error: str,
        max_retries: int = 3,
        base_backoff_seconds: int = 30,
        max_backoff_seconds: int = 600,
        now: float | None = None,
    ) -> RetryState:
        ts = time.time() if now is None else now
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            res = self._record_retry_tx(
                conn,
                project_id=project_id,
                issue_number=issue_number,
                stage=stage,
                error=error,
                max_retries=max_retries,
                base_backoff_seconds=base_backoff_seconds,
                max_backoff_seconds=max_backoff_seconds,
                now=ts,
            )
            conn.execute("COMMIT")
            return res
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def get_retry_state(self, project_id: str, issue_number: int, stage: str) -> RetryState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM retries WHERE project_id = ? AND issue_number = ? AND stage = ?",
                (project_id, issue_number, stage),
            ).fetchone()
            if not row:
                return None
            return RetryState(
                project_id=row["project_id"],
                issue_number=row["issue_number"],
                stage=row["stage"],
                attempts=int(row["attempts"]),
                next_retry_at=float(row["next_retry_at"]),
                last_error=row["last_error"],
                state=row["state"],
            )

    def mark_task_state(self, project_id: str, issue_number: int, stage: str, state: str, error: str = "") -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT attempts FROM retries WHERE project_id = ? AND issue_number = ? AND stage = ?",
                (project_id, issue_number, stage),
            ).fetchone()
            attempts = int(row["attempts"]) if row else 0
            conn.execute(
                """
                INSERT OR REPLACE INTO retries (project_id, issue_number, stage, attempts, next_retry_at, last_error, state)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (project_id, issue_number, stage, attempts, error, state),
            )
            conn.execute("COMMIT")

    # --- Idempotency ledger (two-phase with GitHub reconciliation) -----------

    def begin_side_effect(
        self,
        *,
        idem_key: str,
        execution_id: str,
        project_id: str,
        issue_number: int,
        action: str,
        now: float | None = None,
    ) -> str:
        """Mark a side effect as `in_flight` before executing the external mutation.

        Returns the prior status if the key already exists (`'committed'` or `'in_flight'`),
        or `'new'` if newly inserted as `'in_flight'`.
        """
        ts = time.time() if now is None else now
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status FROM idempotency_keys WHERE idem_key = ?", (idem_key,)
            ).fetchone()
            if row:
                status = str(row["status"])
                conn.execute("COMMIT")
                return status
            conn.execute(
                """
                INSERT INTO idempotency_keys (idem_key, execution_id, project_id, issue_number, action, status, created_at, result_json)
                VALUES (?, ?, ?, ?, ?, 'in_flight', ?, '{}')
                """,
                (idem_key, execution_id, project_id, issue_number, action, ts),
            )
            conn.execute("COMMIT")
            return "new"
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def commit_side_effect(self, *, idem_key: str, result: dict[str, Any]) -> None:
        """Mark a side effect as `committed` ONLY after external mutation succeeded (or reconciled)."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE idempotency_keys SET status = 'committed', result_json = ? WHERE idem_key = ?",
                (json.dumps(result), idem_key),
            )
            conn.execute("COMMIT")

    def get_side_effect_status(self, idem_key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT status FROM idempotency_keys WHERE idem_key = ?", (idem_key,)).fetchone()
            return str(row["status"]) if row else None

    def check_or_record_side_effect(
        self,
        *,
        idem_key: str,
        execution_id: str,
        project_id: str,
        issue_number: int,
        action: str,
        result: dict[str, Any],
        now: float | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically record a side effect. Returns (already_committed, stored_result)."""
        ts = time.time() if now is None else now
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, result_json FROM idempotency_keys WHERE idem_key = ?", (idem_key,)
            ).fetchone()
            if row and row["status"] == "committed":
                conn.execute("COMMIT")
                return True, json.loads(row["result_json"])
            conn.execute(
                """
                INSERT OR REPLACE INTO idempotency_keys
                (idem_key, execution_id, project_id, issue_number, action, status, created_at, result_json)
                VALUES (?, ?, ?, ?, ?, 'committed', ?, ?)
                """,
                (idem_key, execution_id, project_id, issue_number, action, ts, json.dumps(result)),
            )
            conn.execute("COMMIT")
            return False, result
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def has_side_effect(self, idem_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM idempotency_keys WHERE idem_key = ? AND status = 'committed'", (idem_key,)
            ).fetchone()
            return row is not None

    # --- Verifiable SHA-bound stage attestations -----------------------------

    @staticmethod
    def _stage_attestation_sig(
        *,
        secret_key: str,
        project_id: str,
        issue_number: int,
        stage_type: str,
        artifact_sha: str,
        role: str,
        outcome: str,
    ) -> str:
        payload = f"stage|{project_id}|{issue_number}|{stage_type}|{artifact_sha}|{role}|{outcome}".encode("utf-8")
        return hmac.new(secret_key.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    def record_stage_attestation(
        self,
        *,
        project_id: str,
        issue_number: int,
        stage_type: str,
        artifact_sha: str,
        execution_id: str,
        role: str,
        outcome: str,
        secret_key: str,
        now: float | None = None,
    ) -> None:
        """Persist a signed stage verification bound to an exact PR commit SHA."""
        if not artifact_sha:
            return
        ts = time.time() if now is None else now
        sig = self._stage_attestation_sig(
            secret_key=secret_key,
            project_id=project_id,
            issue_number=issue_number,
            stage_type=stage_type,
            artifact_sha=artifact_sha,
            role=role,
            outcome=outcome,
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO stage_attestations (
                    project_id, issue_number, stage_type, artifact_sha,
                    execution_id, role, outcome, recorded_at, signature
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, issue_number, stage_type, artifact_sha, execution_id, role, outcome, ts, sig),
            )
            conn.execute("COMMIT")

    def has_valid_stage_attestation(
        self,
        *,
        project_id: str,
        issue_number: int,
        stage_type: str,
        artifact_sha: str,
        secret_key: str,
    ) -> bool:
        """Verify that `stage_type` passed on THIS exact `artifact_sha` with valid HMAC signature."""
        if not artifact_sha:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT role, outcome, signature FROM stage_attestations
                WHERE project_id = ? AND issue_number = ? AND stage_type = ? AND artifact_sha = ?
                """,
                (project_id, issue_number, stage_type, artifact_sha),
            ).fetchone()
            if not row or row["outcome"] != "passed":
                return False
            expected = self._stage_attestation_sig(
                secret_key=secret_key,
                project_id=project_id,
                issue_number=issue_number,
                stage_type=stage_type,
                artifact_sha=artifact_sha,
                role=row["role"],
                outcome=row["outcome"],
            )
            return hmac.compare_digest(str(row["signature"]), expected)

    # --- Provider quota cooldowns --------------------------------------------

    def mark_provider_quota_exhausted(
        self, provider: str, cooldown_seconds: int, error: str = "", now: float | None = None
    ) -> float:
        ts = time.time() if now is None else now
        until = ts + cooldown_seconds
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO provider_quotas (provider, exhausted_until, last_error, pause_count, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    exhausted_until = excluded.exhausted_until,
                    last_error = excluded.last_error,
                    pause_count = provider_quotas.pause_count + 1,
                    updated_at = excluded.updated_at
                """,
                (provider, until, error, ts),
            )
            conn.execute("COMMIT")
        return until

    def is_provider_exhausted(self, provider: str, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        with self._connect() as conn:
            row = conn.execute(
                "SELECT exhausted_until FROM provider_quotas WHERE provider = ?", (provider,)
            ).fetchone()
            return bool(row and float(row["exhausted_until"]) > ts)

    def clear_provider_quota(self, provider: str) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM provider_quotas WHERE provider = ?", (provider,))
            conn.execute("COMMIT")

    # --- Verified approval attestations --------------------------------------

    def store_approval(self, approval: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO approvals (
                    approval_id, project_id, issue_number, pr_number, artifact_sha,
                    approver_id, approver_role, scope, source, granted_at, expires_at,
                    signature, revoked_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval["approval_id"],
                    approval["project_id"],
                    int(approval["issue_number"]),
                    int(approval["pr_number"]),
                    approval["artifact_sha"],
                    approval["approver_id"],
                    approval["approver_role"],
                    approval["scope"],
                    approval["source"],
                    float(approval["granted_at"]),
                    float(approval["expires_at"]),
                    approval["signature"],
                    approval.get("revoked_reason", ""),
                ),
            )
            conn.execute("COMMIT")

    def list_approvals(self, project_id: str, issue_number: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM approvals
                WHERE project_id = ? AND issue_number = ?
                ORDER BY granted_at DESC
                """,
                (project_id, issue_number),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Execution telemetry records & fairness history ----------------------

    def record_execution(self, rec: ExecutionRecord) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO executions (
                    execution_id, project_id, issue_number, workflow, stage, role,
                    provider, model, started_at, completed_at, outcome, retry_count,
                    failure_reason, human_interventions, input_tokens, output_tokens,
                    usage_source, cost_usd, cost_status, lead_time_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.execution_id,
                    rec.project_id,
                    rec.issue_number,
                    rec.workflow,
                    rec.stage,
                    rec.role,
                    rec.provider,
                    rec.model,
                    rec.started_at,
                    rec.completed_at,
                    rec.outcome,
                    rec.retry_count,
                    rec.failure_reason,
                    rec.human_interventions,
                    rec.input_tokens,
                    rec.output_tokens,
                    rec.usage_source,
                    rec.cost_usd,
                    rec.cost_status,
                    rec.lead_time_seconds,
                ),
            )
            conn.execute("COMMIT")

    def list_executions(self, project_id: str | None = None) -> list[ExecutionRecord]:
        with self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM executions WHERE project_id = ? ORDER BY started_at ASC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM executions ORDER BY started_at ASC").fetchall()
            return [self._row_to_exec(r) for r in rows]

    def daily_cost_usd(self, project_id: str | None = None, now: float | None = None) -> float:
        ts = time.time() if now is None else now
        day_start = ts - 86400.0
        with self._connect() as conn:
            if project_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(cost_usd), 0.0) AS total
                    FROM executions
                    WHERE project_id = ? AND started_at >= ? AND cost_usd IS NOT NULL
                    """,
                    (project_id, day_start),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(cost_usd), 0.0) AS total
                    FROM executions
                    WHERE started_at >= ? AND cost_usd IS NOT NULL
                    """,
                    (day_start,),
                ).fetchone()
            return float(row["total"] or 0.0)

    def task_cost_usd(self, project_id: str, issue_number: int) -> float:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(cost_usd), 0.0) AS total
                FROM executions
                WHERE project_id = ? AND issue_number = ? AND cost_usd IS NOT NULL
                """,
                (project_id, issue_number),
            ).fetchone()
            return float(row["total"] or 0.0)

    def get_project_dispatch_counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT project_id, total_dispatches FROM project_dispatch_history").fetchall()
            return {r["project_id"]: int(r["total_dispatches"]) for r in rows}

    # --- Event ingestion deduplication ---------------------------------------

    def record_ingested_event(
        self,
        *,
        fingerprint: str,
        source: str,
        project_id: str,
        severity: str,
        issue_number: int | None,
        payload: dict[str, Any],
        now: float | None = None,
    ) -> bool:
        """Returns True if event is newly recorded, False if duplicate."""
        ts = time.time() if now is None else now
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO ingested_events
                (fingerprint, source, project_id, severity, issue_number, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (fingerprint, source, project_id, severity, issue_number, ts, json.dumps(payload)),
            )
            conn.execute("COMMIT")
            return cur.rowcount == 1
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def is_event_ingested(self, fingerprint: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM ingested_events WHERE fingerprint = ?", (fingerprint,)).fetchone()
            return row is not None

    @staticmethod
    def _row_to_lease(r: sqlite3.Row) -> Lease:
        return Lease(
            execution_id=r["execution_id"],
            project_id=r["project_id"],
            issue_number=int(r["issue_number"]),
            worker_id=r["worker_id"],
            role=r["role"],
            workflow=r["workflow"],
            stage=r["stage"],
            acquired_at=float(r["acquired_at"]),
            heartbeat_at=float(r["heartbeat_at"]),
            expires_at=float(r["expires_at"]),
            status=r["status"],
        )

    @staticmethod
    def _row_to_exec(r: sqlite3.Row) -> ExecutionRecord:
        return ExecutionRecord(
            execution_id=r["execution_id"],
            project_id=r["project_id"],
            issue_number=int(r["issue_number"]),
            workflow=r["workflow"],
            stage=r["stage"],
            role=r["role"],
            provider=r["provider"],
            model=r["model"],
            started_at=float(r["started_at"]),
            completed_at=float(r["completed_at"]) if r["completed_at"] is not None else None,
            outcome=r["outcome"],
            retry_count=int(r["retry_count"]),
            failure_reason=r["failure_reason"],
            human_interventions=int(r["human_interventions"]),
            input_tokens=int(r["input_tokens"]) if r["input_tokens"] is not None else None,
            output_tokens=int(r["output_tokens"]) if r["output_tokens"] is not None else None,
            usage_source=r["usage_source"],
            cost_usd=float(r["cost_usd"]) if r["cost_usd"] is not None else None,
            cost_status=r["cost_status"],
            lead_time_seconds=float(r["lead_time_seconds"]) if r["lead_time_seconds"] is not None else None,
        )
