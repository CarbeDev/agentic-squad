"""Provider-agnostic role-level agent configuration and Orca execution adapter.

Reuses Orca (`orca-ide`) as the underlying execution runtime while allowing
role-level provider/model/effort/timeout/attempt/cost/fallback configuration
and project overrides.

Guarantees:
  - `OrcaCliBackend` executes inside the workspace's sanitized environment
    (stripping ambient secrets) and wraps execution with `nix develop` when
    the target repository provides a `flake.nix`.
  - After Orca finishes, `OrcaCliBackend` inspects the real git workspace
    (`git rev-list`, `git diff --numstat`, commit trailers) and returns the
    actual `changed_files`, `diff_lines`, `commits`, and `head_sha`.
  - Quota exhaustion triggers pause + cooldown + authorized fallback selection,
    or explicit escalation when no provider is available.
  - Provider failures NEVER silently bypass quality gates or approval policies.
  - Unknown token/cost usage stays explicitly `unknown` (never fabricated).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Protocol

from factory.config import FactoryConfig, ProjectConfig
from factory.environment import (
    build_sanitized_env,
    git_head_sha,
    inspect_workspace_git_changes,
    redact_secrets,
    wrap_command_for_environment,
)
from factory.guard import CommitRecord
from factory.state import StateStore


REVIEW_ROLES = frozenset({"review", "spec-review", "security-review", "visual-review"})
VALID_REVIEW_VERDICTS = frozenset({"approved", "changes_requested", "inconclusive"})
VERDICT_LINE_RE = re.compile(r"(?im)^\s*FACTORY_VERDICT\s*:\s*([a-z_]+)\s*$")
JSON_VERDICT_RE = re.compile(r'\{[^{}]*"verdict"\s*:\s*"([a-z_]+)"[^{}]*\}')


def parse_structured_review_verdict(output: str) -> str:
    """Strictly parse a structured review verdict (`approved`, `changes_requested`, `inconclusive`).

    Fail-closed: empty, malformed, missing, ambiguous, or contradictory outputs
    ALWAYS return `inconclusive`. Only an unambiguous structured `approved`
    verdict permits progression.
    """
    text = (output or "").strip()
    if not text:
        return "inconclusive"

    found: set[str] = set()

    # 1. Try parsing whole output as JSON first
    if text.startswith("{") and text.endswith("}"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and isinstance(parsed.get("verdict"), str):
                v = parsed["verdict"].strip().lower()
                if v in VALID_REVIEW_VERDICTS:
                    found.add(v)
        except json.JSONDecodeError:
            pass

    # 2. Scan for explicit anchored `FACTORY_VERDICT: <verdict>` lines
    for m in VERDICT_LINE_RE.finditer(text):
        v = m.group(1).strip().lower()
        if v in VALID_REVIEW_VERDICTS:
            found.add(v)

    # 3. Scan for embedded JSON verdict blocks (`{"verdict": "..."}`)
    for m in JSON_VERDICT_RE.finditer(text):
        v = m.group(1).strip().lower()
        if v in VALID_REVIEW_VERDICTS:
            found.add(v)

    if len(found) != 1:
        # Zero matches OR contradictory verdicts -> fail-closed!
        return "inconclusive"
    return next(iter(found))


class QuotaExhaustedError(RuntimeError):
    """Raised when a provider reports rate-limit or quota exhaustion."""


class ProviderExecutionError(RuntimeError):
    """Raised when a provider execution fails for non-quota reasons."""


@dataclass(frozen=True)
class ProviderSpec:
    provider: str
    model: str
    reasoning_effort: str = "medium"


@dataclass(frozen=True)
class RoleAgentConfig:
    role: str
    primary: ProviderSpec
    timeout_seconds: int
    max_attempts: int
    max_cost_usd: float | None
    fallbacks: tuple[ProviderSpec, ...]
    tool_permissions: tuple[str, ...]


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    project: ProjectConfig
    issue_number: int
    workflow: str
    stage: str
    role: str
    prompt: str
    workspace_path: str
    spec: ProviderSpec
    timeout_seconds: int
    tool_permissions: tuple[str, ...]


@dataclass(frozen=True)
class ExecutionResult:
    success: bool
    provider: str
    model: str
    output: str = ""
    changed_files: tuple[str, ...] = field(default_factory=tuple)
    diff_lines: int = 0
    commit_subject: str = ""
    commit_role: str = ""
    commits: tuple[CommitRecord, ...] = field(default_factory=tuple)
    head_sha: str = ""
    review_verdict: str = "inconclusive"  # approved | changes_requested | inconclusive
    proposed_risk: str | None = None
    failure_reason: str = ""
    quota_exhausted: bool = False
    escalate: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_source: str = "unknown"  # actual | estimated | unknown
    cost_usd: float | None = None
    cost_status: str = "unknown"   # actual | estimated | unknown
    fallback_used: bool = False
    used_nix: bool = False


class ProviderBackend(Protocol):
    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class OrcaCliBackend:
    """Executes workers via Orca's native CLI (`orca-ide`) with Nix & env isolation and git inspection.

    Limitations (explicitly documented):
      - Actual token/cost reporting depends on the underlying CLI / Orca version;
        when not emitted in machine-readable output, usage and cost are recorded
        explicitly as `unknown`.
      - DeepSeek/OpenAI-compatible providers require an installed compatible
        Orca agent or CLI bridge on Foundry.
    """

    def __init__(
        self,
        orca_binary: str = "orca-ide",
        provider_meta: dict[str, Any] | None = None,
        *,
        nix_enabled: bool = True,
    ) -> None:
        self._orca = orca_binary
        self._meta = provider_meta or {}
        self._nix_enabled = nix_enabled

    def build_command(self, request: ExecutionRequest) -> list[str]:
        meta = self._meta.get(request.spec.provider) or {}
        orca_agent = str(meta.get("orca_agent") or request.spec.provider)
        cmd = [
            self._orca,
            "worker",
            "run",
            "--agent",
            orca_agent,
            "--model",
            request.spec.model,
            "--repo",
            request.workspace_path,
            "--prompt",
            request.prompt,
        ]
        supported = meta.get("supported_features") or {}
        if supported.get("reasoning_effort") and request.spec.reasoning_effort:
            cmd.extend(["--reasoning-effort", request.spec.reasoning_effort])
        return cmd

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        ws = Path(request.workspace_path)
        base_sha = git_head_sha(ws)
        raw_cmd = self.build_command(request)
        nix_ok = self._nix_enabled and (shutil.which("nix") is not None)
        argv, used_nix = wrap_command_for_environment(
            raw_cmd,
            workspace=ws,
            project=request.project,
            nix_available=nix_ok,
        )
        sanitized_env = build_sanitized_env(
            request.project,
            extra_env={
                "FACTORY_ROLE": request.role,
                "FACTORY_WORKFLOW": request.workflow,
                "FACTORY_STAGE": request.stage,
                "FACTORY_EXECUTION_ID": request.execution_id,
            },
        )
        try:
            proc = subprocess.run(
                argv,
                cwd=str(ws) if ws.is_dir() else None,
                env=sanitized_env,
                capture_output=True,
                text=True,
                timeout=request.timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return ExecutionResult(
                success=False,
                provider=request.spec.provider,
                model=request.spec.model,
                failure_reason=f"timeout_after_{request.timeout_seconds}s",
                used_nix=used_nix,
            )
        except FileNotFoundError:
            return ExecutionResult(
                success=False,
                provider=request.spec.provider,
                model=request.spec.model,
                failure_reason=f"orca_binary_not_found:{self._orca}",
                used_nix=used_nix,
            )

        combined = redact_secrets(f"{proc.stdout}\n{proc.stderr}".strip())
        lower = combined.lower()
        if proc.returncode != 0 and any(
            marker in lower for marker in ("rate limit", "quota exceeded", "429", "insufficient_quota", "usage limit")
        ):
            return ExecutionResult(
                success=False,
                provider=request.spec.provider,
                model=request.spec.model,
                output=combined,
                failure_reason="provider_quota_exhausted",
                quota_exhausted=True,
                used_nix=used_nix,
            )

        if proc.returncode != 0:
            return ExecutionResult(
                success=False,
                provider=request.spec.provider,
                model=request.spec.model,
                output=combined,
                failure_reason=f"orca_exit_{proc.returncode}",
                used_nix=used_nix,
            )

        # Inspect real git artifacts produced by the agent in the isolated workspace
        git_changes = inspect_workspace_git_changes(ws, base_sha=base_sha, default_role=request.role)
        last_commit = git_changes.commits[-1] if git_changes.commits else None

        # Strictly require structured review verdict (fail-closed -> inconclusive!)
        review_verdict = (
            parse_structured_review_verdict(combined)
            if request.role in REVIEW_ROLES
            else "approved"
        )

        return ExecutionResult(
            success=True,
            provider=request.spec.provider,
            model=request.spec.model,
            output=combined,
            changed_files=git_changes.changed_files,
            diff_lines=git_changes.diff_lines,
            commit_subject=last_commit.subject if last_commit else "",
            commit_role=last_commit.role if last_commit else request.role,
            commits=git_changes.commits,
            head_sha=git_changes.head_sha,
            review_verdict=review_verdict,
            usage_source="unknown",
            cost_status="unknown",
            used_nix=used_nix,
        )


class MockProviderBackend:
    """Deterministic fake provider backend for automated tests and offline E2E demo."""

    def __init__(self, handler: Callable[[ExecutionRequest], ExecutionResult] | None = None) -> None:
        self._handler = handler
        self.calls: list[ExecutionRequest] = []

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.calls.append(request)
        if self._handler is not None:
            return self._handler(request)

        role = request.role
        if role == "spec":
            files = (f"{request.project.paths.specs}{request.issue_number}-spec.md",)
            return ExecutionResult(
                success=True,
                provider=request.spec.provider,
                model=request.spec.model,
                output=f"Spec written for #{request.issue_number}",
                changed_files=files,
                diff_lines=40,
                commit_subject=f"docs: add spec for #{request.issue_number}",
                commit_role="spec",
                input_tokens=1200,
                output_tokens=600,
                usage_source="actual",
                cost_usd=0.04,
                cost_status="actual",
            )
        if role == "tests":
            files = (f"{request.project.paths.tests}test_issue_{request.issue_number}.py",)
            return ExecutionResult(
                success=True,
                provider=request.spec.provider,
                model=request.spec.model,
                output=f"Failing acceptance/regression tests added for #{request.issue_number}",
                changed_files=files,
                diff_lines=35,
                commit_subject=f"test: add tests for #{request.issue_number}",
                commit_role="tests",
                input_tokens=1500,
                output_tokens=700,
                usage_source="actual",
                cost_usd=0.05,
                cost_status="actual",
            )
        if role == "dev":
            files = (f"src/feature_{request.issue_number}.py",)
            return ExecutionResult(
                success=True,
                provider=request.spec.provider,
                model=request.spec.model,
                output=f"Implemented solution for #{request.issue_number}",
                changed_files=files,
                diff_lines=45,
                commit_subject=f"fix: implement #{request.issue_number}",
                commit_role="dev",
                input_tokens=2200,
                output_tokens=1100,
                usage_source="actual",
                cost_usd=0.08,
                cost_status="actual",
            )
        return ExecutionResult(
            success=True,
            provider=request.spec.provider,
            model=request.spec.model,
            output=f"Stage {request.stage} completed by {role}\nFACTORY_VERDICT: approved",
            review_verdict="approved",
            input_tokens=900,
            output_tokens=300,
            usage_source="estimated",
            cost_usd=0.02,
            cost_status="estimated",
        )


class ProviderRouter:
    """Resolves role-level providers with project overrides and quota-aware fallback."""

    def __init__(
        self,
        *,
        config: FactoryConfig,
        state: StateStore,
        backend: ProviderBackend | None = None,
    ) -> None:
        self._config = config
        self._state = state
        self._providers_meta = config.agents.get("providers") or {}
        self._defaults = config.agents.get("defaults") or {}
        self._roles = config.agents.get("roles") or {}
        self._backend: ProviderBackend = backend or OrcaCliBackend(
            orca_binary=config.runtime.orca_binary,
            provider_meta=self._providers_meta,
            nix_enabled=config.runtime.nix_enabled,
        )

    def resolve_role_config(self, role: str, project: ProjectConfig) -> RoleAgentConfig:
        base = dict(self._defaults)
        base.update(self._roles.get(role) or {})
        override = project.agent_overrides.get(role) or {}
        base.update(override)

        primary = ProviderSpec(
            provider=str(base.get("provider") or "claude"),
            model=str(base.get("model") or "claude-sonnet-4-5"),
            reasoning_effort=str(base.get("reasoning_effort") or "medium"),
        )
        raw_fallbacks = base.get("fallback_providers") or []
        fallbacks = tuple(
            ProviderSpec(
                provider=str(fb["provider"]),
                model=str(fb["model"]),
                reasoning_effort=str(fb.get("reasoning_effort") or primary.reasoning_effort),
            )
            for fb in raw_fallbacks
        )
        max_cost = base.get("max_cost_usd")
        return RoleAgentConfig(
            role=role,
            primary=primary,
            timeout_seconds=int(base.get("timeout_seconds", 900)),
            max_attempts=int(base.get("max_attempts", 3)),
            max_cost_usd=float(max_cost) if max_cost is not None else None,
            fallbacks=fallbacks,
            tool_permissions=tuple(str(p) for p in (base.get("tool_permissions") or [])),
        )

    def execute_with_quota_recovery(
        self,
        *,
        execution_id: str,
        project: ProjectConfig,
        issue_number: int,
        workflow: str,
        stage: str,
        role: str,
        prompt: str,
        workspace_path: str,
        now: float | None = None,
    ) -> ExecutionResult:
        """Execute role using primary provider, falling back on quota exhaustion or escalating cleanly."""
        ts = time.time() if now is None else now
        rcfg = self.resolve_role_config(role, project)
        candidates: list[tuple[ProviderSpec, bool]] = [(rcfg.primary, False)] + [
            (fb, True) for fb in rcfg.fallbacks
        ]

        exhausted_providers: list[str] = []
        last_result: ExecutionResult | None = None

        for spec, is_fallback in candidates:
            if self._state.is_provider_exhausted(spec.provider, now=ts):
                exhausted_providers.append(spec.provider)
                continue

            req = ExecutionRequest(
                execution_id=execution_id,
                project=project,
                issue_number=issue_number,
                workflow=workflow,
                stage=stage,
                role=role,
                prompt=prompt,
                workspace_path=workspace_path,
                spec=spec,
                timeout_seconds=rcfg.timeout_seconds,
                tool_permissions=rcfg.tool_permissions,
            )
            res = self._backend.execute(req)
            if res.quota_exhausted:
                cooldown = int((self._providers_meta.get(spec.provider) or {}).get("quota_cooldown_seconds", 300))
                self._state.mark_provider_quota_exhausted(
                    spec.provider, cooldown_seconds=cooldown, error=res.failure_reason, now=ts
                )
                exhausted_providers.append(spec.provider)
                last_result = res
                continue

            if is_fallback and res.success:
                return ExecutionResult(
                    success=res.success,
                    provider=res.provider,
                    model=res.model,
                    output=res.output,
                    changed_files=res.changed_files,
                    diff_lines=res.diff_lines,
                    commit_subject=res.commit_subject,
                    commit_role=res.commit_role,
                    commits=res.commits,
                    head_sha=res.head_sha,
                    review_verdict=res.review_verdict,
                    proposed_risk=res.proposed_risk,
                    failure_reason=res.failure_reason,
                    quota_exhausted=False,
                    escalate=res.escalate,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    usage_source=res.usage_source,
                    cost_usd=res.cost_usd,
                    cost_status=res.cost_status,
                    fallback_used=True,
                    used_nix=res.used_nix,
                )
            return res

        return ExecutionResult(
            success=False,
            provider=rcfg.primary.provider,
            model=rcfg.primary.model,
            output=last_result.output if last_result else "",
            failure_reason=f"all_providers_quota_exhausted:{','.join(exhausted_providers)}",
            quota_exhausted=True,
            escalate=True,
            usage_source="unknown",
            cost_status="unknown",
        )
