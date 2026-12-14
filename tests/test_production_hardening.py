"""Production hardening integration tests addressing all P0 & P1 audit findings.

Uses real local git repositories, real subprocess execution for OrcaCliBackend,
real `gh --json` payload parsing, crash-mid-merge reconciliation, SHA-bound
stage attestations, fail-closed approval secret checks, and Barrier-verified
parallel execution in `tick()`.
"""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading

import pytest

from factory.config import load_factory_config
from factory.environment import WorkspaceManager
from factory.github_adapter import (
    InMemoryGitHubClient,
    evaluate_status_check_rollup,
    parse_gh_issue_json,
    parse_gh_pr_json,
)
from factory.guard import CommitRecord, evaluate_commits
from factory.policy import (
    ConfigurationSecurityError,
    PolicyEngine,
    create_verified_approval,
    resolve_approval_secret,
)
from factory.providers import ExecutionRequest, ExecutionResult, MockProviderBackend, OrcaCliBackend
from factory.runtime import FactoryRuntime
from factory.state import StateStore

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
HARDENING_SECRET = "prod-hardening-secret-key-0123456789abcdef"


def _init_real_git_repos(tmp_path: Path) -> tuple[Path, Path]:
    """Create a real bare `origin` git repository and a local clone with an initial commit."""
    bare = tmp_path / "origin.git"
    local = tmp_path / "local-repo"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(local)], check=True)
    subprocess.run(["git", "-C", str(local), "config", "user.email", "factory@carbetech.test"], check=True)
    subprocess.run(["git", "-C", str(local), "config", "user.name", "CarbeTech Test"], check=True)
    (local / "src").mkdir()
    (local / "tests").mkdir()
    (local / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (local / "tests" / "test_app.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(local), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(local), "commit", "-qm", "chore: init"], check=True)
    subprocess.run(["git", "-C", str(local), "push", "-q", "-u", "origin", "main"], check=True)
    return bare, local


# P0 #1: Workflow stage transitions persist on GitHub labels across fresh reads/restarts
def test_p0_1_workflow_stage_persists_via_github_labels_across_restart(tmp_path: Path):
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "state.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="Docs fix persisted on GitHub",
        body="Fix typo",
        labels=["type:docs", "risk:low"],
        issue_type="docs",
        declared_risk="low",
    )

    # Tick 1 runs `development` -> must persist `factory:stage:review` & `factory:in-review` on GitHub labels!
    out1 = rt.tick(max_workers=1)[0]
    assert out1.stage == "development"
    assert out1.next_stage == "review"
    assert "factory:stage:review" in issue.labels
    assert "factory:in-review" in issue.labels

    # Simulate a full process restart / GhCliGitHubClient fresh reload (no in-memory `issue.stage`!)
    issue.stage = ""
    reloaded = parse_gh_issue_json(
        hailing.repo,
        {
            "number": issue.number,
            "title": issue.title,
            "body": issue.body,
            "labels": [{"name": l} for l in issue.labels],
            "state": "OPEN",
            "createdAt": "2026-12-14T10:00:00Z",
        },
    )
    assert reloaded.stage == "review"

    # Scheduler on a brand-new FactoryRuntime picks up at `review`, NOT restarting at `development`!
    rt2 = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws2", nix_enabled=False),
    )
    out2 = rt2.tick(max_workers=1)[0]
    assert out2.stage == "review"
    assert out2.next_stage == "ci"
    assert "factory:stage:ci" in issue.labels
    assert "factory:stage:review" not in issue.labels


# P0 #2: No hardcoded review/security/preview validations — must be SHA-bound attestations
def test_p0_2_merge_requires_sha_bound_review_security_and_preview_attestations(tmp_path: Path):
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "state.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="Skip review bypass test",
        body="Try jumping straight to merge",
        labels=["type:docs", "risk:low", "factory:stage:merge"],
        issue_type="docs",
        declared_risk="low",
    )
    pr = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue.number,
        branch="factory/1-task",
        base_branch="main",
        title="Bypass attempt",
        body="Closes #1",
        changed_files=["src/readme.md"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: fix", files=("src/readme.md",)),
        draft=False,
        ci_passed=True,
    )

    # Without a SHA-bound `code_review` attestation, merge MUST be blocked!
    out = rt.tick(max_workers=1)[0]
    assert out.status == "needs_human"
    assert out.policy_decision is not None
    assert "code-review-required" in out.policy_decision.violated_rules
    assert pr.state == "open"

    # Now test Critical workflow: even with Founder approval + code_review, missing security_review / preview blocks merge!
    sentinel = rt.registry.get("sentinel")
    crit = gh.create_issue(
        sentinel.repo,
        title="Payment boundary change",
        body="Touches Stripe",
        labels=["type:security", "risk:critical", "factory:stage:release"],
        issue_type="security",
        declared_risk="critical",
        sensitive_domains=["payments"],
    )
    crit_pr = gh.create_or_update_pr(
        sentinel.repo,
        issue_number=crit.number,
        branch="factory/1-task",
        base_branch="main",
        title="Stripe change",
        body="Closes #1",
        changed_files=["src/payments/stripe.py"],
        diff_lines=20,
        commit=CommitRecord(sha="", role="dev", subject="feat: stripe", files=("src/payments/stripe.py",)),
        draft=False,
        ci_passed=True,
    )
    appr = create_verified_approval(
        secret_key=HARDENING_SECRET,
        project_id=sentinel.id,
        issue_number=crit.number,
        pr_number=crit_pr.number,
        artifact_sha=crit_pr.head_sha,
        approver_id="kevin",
        approver_role="founder",
        scope="release",
        source="orca_verified_session",
    )
    state.store_approval(appr.to_dict())
    state.record_stage_attestation(
        project_id=sentinel.id,
        issue_number=crit.number,
        stage_type="code_review",
        artifact_sha=crit_pr.head_sha,
        execution_id="exec-rev",
        role="review",
        outcome="passed",
        secret_key=HARDENING_SECRET,
    )

    # Missing security_review and preview_validation -> BLOCKED!
    out_crit = rt.tick(max_workers=1)[0]
    assert out_crit.status == "needs_human"
    assert "security-review-required" in out_crit.policy_decision.violated_rules
    assert "preview-validation-required" in out_crit.policy_decision.violated_rules
    assert crit_pr.state == "open"

    # Push new commit -> invalidates earlier `code_review` attestation too!
    old_sha = crit_pr.head_sha
    gh.push_commit_to_pr(sentinel.repo, crit_pr.number, role="dev", subject="fix: tweak", files=["src/payments/stripe.py"])
    assert not state.has_valid_stage_attestation(
        project_id=sentinel.id,
        issue_number=crit.number,
        stage_type="code_review",
        artifact_sha=crit_pr.head_sha,
        secret_key=HARDENING_SECRET,
    )
    assert state.has_valid_stage_attestation(
        project_id=sentinel.id,
        issue_number=crit.number,
        stage_type="code_review",
        artifact_sha=old_sha,
        secret_key=HARDENING_SECRET,
    )


# P0 #3: Real `gh --json` parsing for issues, PR files, commit trailers, and statusCheckRollup
def test_p0_3_gh_cli_json_parsing_for_issues_prs_commits_and_ci():
    cfg = load_factory_config(CONFIG_DIR)
    sentinel = cfg.projects["sentinel"]

    issue = parse_gh_issue_json(
        sentinel.repo,
        {
            "number": 42,
            "title": "Fix JWT audience check",
            "body": "Depends-on: hailing#7\nDetails here.",
            "state": "OPEN",
            "createdAt": "2026-12-01T12:00:00Z",
            "labels": [
                {"name": "type:security"},
                {"name": "risk:critical"},
                {"name": "domain:auth"},
                {"name": "factory:stage:security_review"},
            ],
        },
    )
    assert issue.number == 42
    assert issue.issue_type == "security"
    assert issue.declared_risk == "critical"
    assert issue.sensitive_domains == ["auth"]
    assert issue.stage == "security_review"
    assert issue.depends_on == ["hailing#7"]
    assert issue.created_at < 1_800_000_000

    # Fail-closed statusCheckRollup checks
    assert evaluate_status_check_rollup([]) is False
    assert evaluate_status_check_rollup([{"status": "IN_PROGRESS", "conclusion": ""}]) is False
    assert evaluate_status_check_rollup([{"status": "COMPLETED", "conclusion": "FAILURE"}]) is False
    assert evaluate_status_check_rollup([{"status": "COMPLETED", "conclusion": "SUCCESS"}]) is True

    pr_payload = {
        "number": 101,
        "headRefName": "factory/42-jwt",
        "baseRefName": "main",
        "title": "Fix JWT audience",
        "body": "Closes #42",
        "isDraft": False,
        "state": "OPEN",
        "headRefOid": "abcdef1234567890",
        "additions": 30,
        "deletions": 10,
        "files": [{"path": "src/auth/jwt.py"}, {"path": "tests/test_jwt.py"}],
        "commits": [
            {
                "oid": "1111111",
                "messageHeadline": "test: add jwt regression test",
                "messageBody": "Factory-Role: tests",
            },
            {
                "oid": "2222222",
                "messageHeadline": "fix: verify jwt audience",
                "messageBody": "Refs #42\n\nFactory-Role: dev",
            },
        ],
        "statusCheckRollup": [
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"__typename": "StatusContext", "state": "SUCCESS"},
        ],
    }
    pr = parse_gh_pr_json(
        sentinel.repo,
        42,
        pr_payload,
        commit_files_by_sha={
            "1111111": ("tests/test_jwt.py",),
            "2222222": ("src/auth/jwt.py",),
        },
    )
    assert pr.ci_passed is True
    assert pr.changed_files == ["src/auth/jwt.py", "tests/test_jwt.py"]
    assert pr.diff_lines == 40
    assert [c.role for c in pr.commits] == ["tests", "dev"]
    guard_res = evaluate_commits(pr.commits, project=sentinel, config=cfg, branch_name=pr.branch)
    assert guard_res.passed is True


# P0 #4: Crash-mid-merge idempotency reconciled against real GitHub PR state
def test_p0_4_merge_idempotency_reconciles_with_real_github_state(tmp_path: Path):
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "state.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="Crash mid-merge recovery",
        body="docs",
        labels=["type:docs", "risk:low", "factory:stage:merge"],
        issue_type="docs",
        declared_risk="low",
    )
    pr = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue.number,
        branch="factory/1-task",
        base_branch="main",
        title="Docs fix",
        body="Closes #1",
        changed_files=["src/docs.md"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: fix", files=("src/docs.md",)),
        draft=False,
        ci_passed=True,
    )
    state.record_stage_attestation(
        project_id=hailing.id,
        issue_number=issue.number,
        stage_type="code_review",
        artifact_sha=pr.head_sha,
        execution_id="exec-r1",
        role="review",
        outcome="passed",
        secret_key=HARDENING_SECRET,
    )

    # Case A: Previous process crashed AFTER `begin_side_effect` (in_flight) BEFORE `github.merge_pr` ran!
    merge_key = f"merge:{hailing.id}:{issue.number}:{pr.number}:{pr.head_sha}"
    state.begin_side_effect(
        idem_key=merge_key,
        execution_id="exec-crashed",
        project_id=hailing.id,
        issue_number=issue.number,
        action="merge_pr",
    )
    assert state.get_side_effect_status(merge_key) == "in_flight"
    assert pr.state == "open"

    # Recovery tick MUST see PR is still open on GitHub and actually merge it!
    out = rt.tick(max_workers=1)[0]
    assert out.status == "completed"
    assert out.merged is True
    assert pr.state == "merged"
    assert state.get_side_effect_status(merge_key) == "committed"

    # Case B: Simulate PR already merged on GitHub while idempotency key is still in_flight -> reconcile, never re-merge!
    issue2 = gh.create_issue(
        hailing.repo,
        title="Already merged on GitHub",
        body="docs",
        labels=["type:docs", "risk:low", "factory:stage:merge"],
        issue_type="docs",
        declared_risk="low",
    )
    pr2 = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue2.number,
        branch="factory/2-task",
        base_branch="main",
        title="Docs fix 2",
        body="Closes #2",
        changed_files=["src/docs2.md"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: fix 2", files=("src/docs2.md",)),
        draft=False,
        ci_passed=True,
    )
    state.record_stage_attestation(
        project_id=hailing.id,
        issue_number=issue2.number,
        stage_type="code_review",
        artifact_sha=pr2.head_sha,
        execution_id="exec-r2",
        role="review",
        outcome="passed",
        secret_key=HARDENING_SECRET,
    )
    pr2.state = "merged"  # Already merged remotely before crash!
    merge_calls = {"count": 0}
    orig_merge = gh.merge_pr

    def spy_merge(*args, **kwargs):
        merge_calls["count"] += 1
        return orig_merge(*args, **kwargs)

    gh.merge_pr = spy_merge  # type: ignore[method-assign]
    out2 = rt.tick(max_workers=1)[0]
    assert out2.status == "completed"
    assert merge_calls["count"] == 0, "Must reconcile against GitHub state without calling merge_pr again"


# P0 #5 & #6: Real git repo + real OrcaCliBackend subprocess with env isolation, git diff extraction, guard & push
def test_p0_5_and_6_real_git_workspace_orca_backend_isolation_and_push(tmp_path: Path, monkeypatch):
    bare, local = _init_real_git_repos(tmp_path)
    cfg = load_factory_config(CONFIG_DIR)
    hailing_real = replace(cfg.projects["hailing"], local_clone_path=str(local))
    cfg_real = replace(cfg, projects={**cfg.projects, "hailing": hailing_real})

    # Inject ambient secrets to prove OrcaCliBackend strips them!
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_must_never_leak_1234567890")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret_must_never_leak_1234567890")

    # Write a real executable fake `orca-ide` binary that creates a real git commit in `--repo`
    fake_orca = tmp_path / "fake-orca-ide"
    env_dump_file = tmp_path / "leaked-env.txt"
    fake_orca.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
repo=""
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="$2"; shift 2 ;;
    *) shift ;;
  esac
done
env > "{env_dump_file}"
cd "$repo"
git config user.email "orca-dev@carbetech.test"
git config user.name "Orca Dev"
echo "def real_feature(): return 42" > src/real_feature.py
git add src/real_feature.py
git commit -qm "feat: implement real feature" -m "Factory-Role: dev"
echo "Committed real change in $repo"
""",
        encoding="utf-8",
    )
    fake_orca.chmod(fake_orca.stat().st_mode | stat.S_IEXEC)

    backend = OrcaCliBackend(orca_binary=str(fake_orca), nix_enabled=False)
    state = StateStore(tmp_path / "state.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg_real,
        github=gh,
        state=state,
        backend=backend,
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    issue = gh.create_issue(
        hailing_real.repo,
        title="Real git end-to-end change",
        body="docs",
        labels=["type:docs", "risk:low"],
        issue_type="docs",
        declared_risk="low",
    )

    out = rt.tick(max_workers=1)[0]
    assert out.status == "advanced"
    assert out.stage == "development"
    assert out.next_stage == "review"

    # 1. Verify ambient secrets were stripped from OrcaCliBackend subprocess env (P0 #6)
    dumped = env_dump_file.read_text(encoding="utf-8")
    assert "GITHUB_TOKEN=" not in dumped
    assert "OPENAI_API_KEY=" not in dumped
    assert "FACTORY_ROLE=dev" in dumped

    # 2. Verify PR was populated from REAL git diff/commits (P0 #5)
    pr = gh.get_pr_for_issue(hailing_real.repo, issue.number)
    assert pr is not None
    assert pr.changed_files == ["src/real_feature.py"]
    assert pr.diff_lines == 1
    assert pr.commits[0].role == "dev"

    # 3. Verify branch was actually pushed to the real bare `origin` repository!
    refs = subprocess.check_output(["git", "--git-dir", str(bare), "branch", "--list"], text=True)
    assert f"factory/{issue.number}-task" in refs

    # 4. Now verify a rogue Orca script touching `tests/` is BLOCKED before push!
    rogue_orca = tmp_path / "rogue-orca-ide"
    rogue_orca.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
repo=""
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="$2"; shift 2 ;;
    *) shift ;;
  esac
done
cd "$repo"
git config user.email "orca-dev@carbetech.test"
git config user.name "Orca Dev"
echo "# tampered" >> tests/test_app.py
git add tests/test_app.py
git commit -qm "fix: tamper test" -m "Factory-Role: dev"
""",
        encoding="utf-8",
    )
    rogue_orca.chmod(rogue_orca.stat().st_mode | stat.S_IEXEC)

    rt_rogue = FactoryRuntime(
        config=cfg_real,
        github=gh,
        state=StateStore(tmp_path / "state2.db"),
        backend=OrcaCliBackend(orca_binary=str(rogue_orca), nix_enabled=False),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws2", nix_enabled=False),
    )
    issue2 = gh.create_issue(
        hailing_real.repo,
        title="Rogue git test tamper",
        body="docs",
        labels=["type:docs", "risk:low"],
        issue_type="docs",
        declared_risk="low",
    )
    out_rogue = rt_rogue.tick(max_workers=1)[0]
    assert out_rogue.status == "blocked"
    assert "unauthorized_acceptance_test_modification" in out_rogue.reason
    refs_after = subprocess.check_output(["git", "--git-dir", str(bare), "branch", "--list"], text=True)
    assert f"factory/{issue2.number}-task" not in refs_after


# P0 #6: Fail-closed approval secret enforcement in production
def test_p0_6_approval_secret_required_and_fail_closed(monkeypatch):
    monkeypatch.delenv("CARBETECH_APPROVAL_SECRET", raising=False)
    with pytest.raises(ConfigurationSecurityError):
        resolve_approval_secret()
    with pytest.raises(ConfigurationSecurityError):
        resolve_approval_secret("too-short-secret")

    cfg = load_factory_config(CONFIG_DIR)
    with pytest.raises(ConfigurationSecurityError):
        PolicyEngine(cfg)

    # CLI `tick` MUST refuse to start without CARBETECH_APPROVAL_SECRET
    env = os.environ.copy()
    env.pop("CARBETECH_APPROVAL_SECRET", None)
    proc = subprocess.run(
        [sys.executable, "-m", "factory", "tick", "--config", str(CONFIG_DIR)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "CARBETECH_APPROVAL_SECRET" in proc.stderr


# P1: True parallel execution in `FactoryRuntime.tick()` proven with a 3-party threading.Barrier
def test_p1_tick_executes_multi_project_tasks_truly_in_parallel(tmp_path: Path):
    barrier = threading.Barrier(3, timeout=3.0)

    def parallel_handler(req: ExecutionRequest) -> ExecutionResult:
        # All 3 threads MUST enter simultaneously or Barrier raises BrokenBarrierError!
        barrier.wait()
        return ExecutionResult(
            success=True,
            provider=req.spec.provider,
            model=req.spec.model,
            output=f"Parallel run on {req.project.id}",
            changed_files=(f"src/{req.project.id}.py",),
            diff_lines=5,
            commit_subject=f"docs: update {req.project.id}",
            commit_role="dev",
        )

    cfg = load_factory_config(CONFIG_DIR)
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=StateStore(tmp_path / "parallel.db"),
        backend=MockProviderBackend(parallel_handler),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )

    for pid in ("hailing", "snapmare", "burnary"):
        proj = rt.registry.get(pid)
        gh.create_issue(proj.repo, title=f"Parallel {pid}", body="docs", issue_type="docs", declared_risk="low")

    outcomes = rt.tick(max_workers=3)
    assert len(outcomes) == 3
    assert {o.project_id for o in outcomes} == {"hailing", "snapmare", "burnary"}
    assert all(o.status == "advanced" for o in outcomes)


# Round 2 P0 #1: Unified finalization pipeline for Orca automations (`finalize_execution`)
def test_round2_p0_unified_finalization_for_orca_automations(tmp_path: Path):
    import yaml
    from factory.render_org import render_organization

    bare, local = _init_real_git_repos(tmp_path)
    cfg = load_factory_config(CONFIG_DIR)
    hailing_real = replace(cfg.projects["hailing"], local_clone_path=str(local))
    cfg_real = replace(cfg, projects={**cfg.projects, "hailing": hailing_real})

    state = StateStore(tmp_path / "orca_fin.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg_real,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    issue = gh.create_issue(
        hailing_real.repo,
        title="Unified Orca finalize end-to-end",
        body="docs",
        labels=["type:docs", "risk:low"],
        issue_type="docs",
        declared_risk="low",
    )

    # 1. Orca `dev` automation claims lease, edits real git workspace, calls `finalize_execution`
    t_dev = rt.scheduler.claim_next(worker_id="orca-dev", role="dev")
    assert t_dev is not None
    with rt.workspaces.ephemeral_workspace(
        execution_id=t_dev.lease.execution_id, project=hailing_real, branch_name="factory/1-task"
    ) as ws:
        base_sha = subprocess.check_output(["git", "-C", str(ws), "rev-parse", "HEAD"], text=True).strip()
        subprocess.run(["git", "-C", str(ws), "config", "user.email", "dev@carbetech.test"], check=True)
        subprocess.run(["git", "-C", str(ws), "config", "user.name", "Orca Dev"], check=True)
        (ws / "src" / "orca_change.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(ws), "add", "src/orca_change.py"], check=True)
        subprocess.run(
            ["git", "-C", str(ws), "commit", "-qm", "docs: unified finalize", "-m", "Factory-Role: dev"],
            check=True,
        )
        out_dev = rt.finalize_execution(
            execution_id=t_dev.lease.execution_id,
            workspace=ws,
            base_sha=base_sha,
            output_text="Implemented cleanly",
        )
    assert out_dev.status == "advanced" and out_dev.next_stage == "review"
    assert "factory:stage:review" in issue.labels
    pr = gh.get_pr_for_issue(hailing_real.repo, issue.number)
    assert pr is not None and pr.changed_files == ["src/orca_change.py"]

    # 2. Orca `review` automation claims, emits explicit `approved` verdict, calls `finalize_execution`
    t_rev = rt.scheduler.claim_next(worker_id="orca-review", role="review")
    assert t_rev is not None
    out_rev = rt.finalize_execution(
        execution_id=t_rev.lease.execution_id,
        output_text="All criteria verified.\nFACTORY_VERDICT: approved",
    )
    assert out_rev.status == "advanced" and out_rev.next_stage == "ci"
    assert state.has_valid_stage_attestation(
        project_id=hailing_real.id,
        issue_number=issue.number,
        stage_type="code_review",
        artifact_sha=pr.head_sha,
        secret_key=HARDENING_SECRET,
    )

    # 3. Orca `gatekeeper` (ci) + `release` (merge) finalize through the exact same pipeline
    t_ci = rt.scheduler.claim_next(worker_id="orca-gatekeeper", role="gatekeeper")
    assert t_ci is not None
    out_ci = rt.finalize_execution(execution_id=t_ci.lease.execution_id)
    assert out_ci.status == "advanced" and out_ci.next_stage == "merge"

    t_rel = rt.scheduler.claim_next(worker_id="orca-release", role="release")
    assert t_rel is not None
    out_rel = rt.finalize_execution(execution_id=t_rel.lease.execution_id)
    assert out_rel.status == "completed" and out_rel.merged is True
    assert pr.state == "merged"

    # Verify rendered Orca automations wire `carbetech-factory finalize`
    render_out = tmp_path / "rendered_org"
    render_organization(cfg_real, repo_root=REPO_ROOT, out_dir=render_out)
    autos = yaml.safe_load((render_out / "automations.yaml").read_text(encoding="utf-8"))["automations"]
    dev_auto = next(a for a in autos if a["bot"] == "dev")
    rev_auto = next(a for a in autos if a["bot"] == "review")
    assert "carbetech-factory finalize" in dev_auto["prompt"]
    assert "FACTORY_VERDICT" in rev_auto["prompt"]


# Round 2 P0 #2: Strict 3-state structured review verdicts (`approved`, `changes_requested`, `inconclusive`)
def test_round2_p0_strict_three_state_review_verdicts_fail_closed(tmp_path: Path):
    from factory.providers import parse_structured_review_verdict

    # Empty, vague prose, malformed JSON, and contradictory verdicts MUST all be `inconclusive`!
    assert parse_structured_review_verdict("") == "inconclusive"
    assert parse_structured_review_verdict("Looks good to me, nice work!") == "inconclusive"
    assert parse_structured_review_verdict('{"verdict": "probably_ok"}') == "inconclusive"
    assert parse_structured_review_verdict("FACTORY_VERDICT: approved\nFACTORY_VERDICT: changes_requested") == "inconclusive"

    # Unambiguous structured formats succeed
    assert parse_structured_review_verdict("Checked everything.\nFACTORY_VERDICT: approved") == "approved"
    assert parse_structured_review_verdict("Bug on line 10.\nFACTORY_VERDICT: changes_requested") == "changes_requested"
    assert parse_structured_review_verdict('{"verdict": "approved", "notes": "ok"}') == "approved"
    assert parse_structured_review_verdict('{"verdict": "inconclusive"}') == "inconclusive"

    # Verify runtime blocks progression on `inconclusive` review and does NOT record passing attestation
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "rev.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="Ambiguous review test",
        body="docs",
        labels=["type:docs", "risk:low", "factory:stage:review"],
        issue_type="docs",
        declared_risk="low",
    )
    pr = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue.number,
        branch="factory/1-task",
        base_branch="main",
        title="Docs",
        body="Closes #1",
        changed_files=["src/a.py"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: a", files=("src/a.py",)),
        draft=False,
        ci_passed=True,
    )

    t1 = rt.scheduler.claim_next(worker_id="orca-review", role="review")
    assert t1 is not None
    out_inc = rt.finalize_execution(
        execution_id=t1.lease.execution_id,
        output_text="Looks pretty good overall, maybe check edge cases.",  # No structured verdict!
    )
    assert out_inc.status == "needs_human"
    assert out_inc.reason == "review_verdict_inconclusive"
    assert "factory:stage:ci" not in issue.labels
    assert not state.has_valid_stage_attestation(
        project_id=hailing.id,
        issue_number=issue.number,
        stage_type="code_review",
        artifact_sha=pr.head_sha,
        secret_key=HARDENING_SECRET,
    )

    # `changes_requested` transitions back to `development` and records failed attestation
    issue2 = gh.create_issue(
        hailing.repo,
        title="Rejected review test",
        body="docs",
        labels=["type:docs", "risk:low", "factory:stage:review"],
        issue_type="docs",
        declared_risk="low",
    )
    pr2 = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue2.number,
        branch="factory/2-task",
        base_branch="main",
        title="Docs 2",
        body="Closes #2",
        changed_files=["src/b.py"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: b", files=("src/b.py",)),
        draft=False,
        ci_passed=True,
    )
    t2 = rt.scheduler.claim_next(worker_id="orca-review", role="review")
    assert t2 is not None
    out_rej = rt.finalize_execution(
        execution_id=t2.lease.execution_id,
        output_text="Missing null check.\nFACTORY_VERDICT: changes_requested",
    )
    assert out_rej.status == "rejected"
    assert out_rej.next_stage == "development"
    assert "factory:stage:development" in issue2.labels
    assert not state.has_valid_stage_attestation(
        project_id=hailing.id,
        issue_number=issue2.number,
        stage_type="code_review",
        artifact_sha=pr2.head_sha,
        secret_key=HARDENING_SECRET,
    )


# Round 2 P0 #3: Atomic `--match-head-commit <sha>` merge pinning
def test_round2_p0_atomic_merge_match_head_commit_sha(tmp_path: Path):
    from factory.github_adapter import build_gh_merge_args

    args = build_gh_merge_args(
        "carbetech/hailing",
        42,
        merge_method="rebase",
        expected_head_sha="deadbeef12345678",
    )
    assert "--match-head-commit" in args
    assert args[args.index("--match-head-commit") + 1] == "deadbeef12345678"

    # Simulate a race: a new commit lands on the PR right before `merge_pr` executes!
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "race.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="Merge race condition test",
        body="docs",
        labels=["type:docs", "risk:low", "factory:stage:merge"],
        issue_type="docs",
        declared_risk="low",
    )
    pr = gh.create_or_update_pr(
        hailing.repo,
        issue_number=issue.number,
        branch="factory/1-task",
        base_branch="main",
        title="Docs",
        body="Closes #1",
        changed_files=["src/a.py"],
        diff_lines=5,
        commit=CommitRecord(sha="", role="dev", subject="docs: a", files=("src/a.py",)),
        draft=False,
        ci_passed=True,
    )
    state.record_stage_attestation(
        project_id=hailing.id,
        issue_number=issue.number,
        stage_type="code_review",
        artifact_sha=pr.head_sha,
        execution_id="exec-r",
        role="review",
        outcome="passed",
        secret_key=HARDENING_SECRET,
    )

    orig_merge = gh.merge_pr

    def racy_merge(repo, pr_number, merge_method="rebase", expected_head_sha=None):
        # Sneaky commit pushed AFTER verification, right before merge executes!
        gh.push_commit_to_pr(repo, pr_number, role="dev", subject="sneaky", files=["src/sneaky.py"])
        return orig_merge(repo, pr_number, merge_method=merge_method, expected_head_sha=expected_head_sha)

    gh.merge_pr = racy_merge  # type: ignore[method-assign]
    out = rt.tick(max_workers=1)[0]
    assert out.status == "failed"
    assert out.merged is False
    assert "head_sha_changed" in out.reason
    assert pr.state == "open"


# Round 2 P1: Two-phase reconciled idempotency for PR creation/updates AND GitHub comments
def test_round2_p1_two_phase_reconciled_idempotency_for_prs_and_comments(tmp_path: Path):
    cfg = load_factory_config(CONFIG_DIR)
    state = StateStore(tmp_path / "idem2.db")
    gh = InMemoryGitHubClient()
    rt = FactoryRuntime(
        config=cfg,
        github=gh,
        state=state,
        backend=MockProviderBackend(),
        approval_secret=HARDENING_SECRET,
        workspaces=WorkspaceManager(tmp_path / "ws", nix_enabled=False),
    )
    hailing = rt.registry.get("hailing")
    issue = gh.create_issue(
        hailing.repo,
        title="PR & comment crash recovery",
        body="docs",
        labels=["type:docs", "risk:low"],
        issue_type="docs",
        declared_risk="low",
    )

    # 1. Crash left `pr_key` in_flight BEFORE PR was created on GitHub -> recovery MUST create PR!
    pr_key = f"pr_update:{hailing.id}:{issue.number}:development:src/feature_{issue.number}.py"
    state.begin_side_effect(
        idem_key=pr_key,
        execution_id="crashed-pr",
        project_id=hailing.id,
        issue_number=issue.number,
        action="create_or_update_pr",
    )
    assert gh.get_pr_for_issue(hailing.repo, issue.number) is None

    # Also leave `comment_key` in_flight BEFORE comment was posted on GitHub -> recovery MUST post comment!
    comment_key = f"comment:{hailing.id}:{issue.number}:development:review"
    state.begin_side_effect(
        idem_key=comment_key,
        execution_id="crashed-comment",
        project_id=hailing.id,
        issue_number=issue.number,
        action="comment_issue",
    )
    assert len(issue.comments) == 0

    out = rt.tick(max_workers=1)[0]
    assert out.status == "advanced"
    assert gh.get_pr_for_issue(hailing.repo, issue.number) is not None
    assert state.get_side_effect_status(pr_key) == "committed"
    assert len(issue.comments) == 1
    assert f"<!-- factory:idem={comment_key} -->" in issue.comments[0]["body"]
    assert state.get_side_effect_status(comment_key) == "committed"

    # 2. Now simulate crash AFTER comment posted on GitHub BEFORE commit_side_effect -> reconcile without duplicate!
    comment_key_2 = f"comment:{hailing.id}:{issue.number}:review:ci"
    gh.comment_issue(
        hailing.repo,
        issue.number,
        f"Already posted before crash\n\n<!-- factory:idem={comment_key_2} -->",
        author="review",
    )
    count_before = len(issue.comments)
    state.begin_side_effect(
        idem_key=comment_key_2,
        execution_id="crashed-after-post",
        project_id=hailing.id,
        issue_number=issue.number,
        action="comment_issue",
    )
    rt._post_comment_reconciled(
        project=hailing,
        issue=issue,
        comment_key=comment_key_2,
        execution_id="recovery-exec",
        body="Retry post",
        author="review",
        now=1_000_000.0,
    )
    assert len(issue.comments) == count_before, "Must reconcile against existing GitHub comment marker without duplicating"
    assert state.get_side_effect_status(comment_key_2) == "committed"

