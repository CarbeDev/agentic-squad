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
