"""Programmatic lane, acceptance-test, and policy integrity guard.

Enforces commit-level boundaries outside the LLM execution environment:
  - `spec` commits may only modify `paths.specs`
  - `tests` commits may only modify `paths.tests`
  - `dev` commits (and roleless commits on `factory/*` branches) may NEVER touch
    `paths.tests`, `paths.specs`, `paths.protected`, or organizational policy /
    factory control-plane files.
  - Unauthorized acceptance test or policy modifications are rejected with
    structured violations.
"""
from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
import subprocess

from factory.config import FactoryConfig, ProjectConfig


@dataclass(frozen=True)
class CommitRecord:
    sha: str
    role: str
    subject: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class GuardViolation:
    sha: str
    role: str
    subject: str
    file: str
    reason: str


@dataclass(frozen=True)
class GuardResult:
    passed: bool
    violations: tuple[GuardViolation, ...]


def _matches(path: str, pattern: str) -> bool:
    norm = path.lstrip("./")
    pat = pattern.lstrip("./")
    if pat.endswith("/"):
        return norm.startswith(pat) or norm == pat.rstrip("/")
    if fnmatch(norm, pat):
        return True
    if pat.startswith("**/") and fnmatch(norm, pat[3:]):
        return True
    return norm == pat


def evaluate_commits(
    commits: list[CommitRecord],
    *,
    project: ProjectConfig,
    config: FactoryConfig,
    branch_name: str = "factory/task",
    founder_approved_control_plane: bool = False,
) -> GuardResult:
    """Evaluate a list of commits against lane, acceptance-test, and policy boundaries."""
    specs_prefix = project.paths.specs
    tests_prefix = project.paths.tests
    protected_patterns = list(project.paths.protected) + list(config.policies.get("protected_paths") or [])
    if project.is_self_managed_factory:
        protected_patterns.extend(config.self_management.control_plane_paths)

    is_squad_branch = branch_name.startswith("factory/")
    violations: list[GuardViolation] = []

    for c in commits:
        role = (c.role or "").strip()
        if role in ("spec", "tests", "dev", "founder"):
            lane = role
        else:
            if not is_squad_branch:
                continue
            lane = "dev"

        for f in c.files:
            in_specs = _matches(f, specs_prefix)
            in_tests = _matches(f, tests_prefix)
            in_protected = any(_matches(f, p) for p in protected_patterns)

            if lane == "founder":
                # Founder commits on non-worker lanes are allowed when explicitly authorized
                if in_protected and not founder_approved_control_plane and project.is_self_managed_factory:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, "control_plane_requires_founder_approval")
                    )
                continue

            if lane == "spec":
                if not in_specs or in_protected:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, f"spec_outside_lane:{specs_prefix}")
                    )
            elif lane == "tests":
                if not in_tests or in_protected:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, f"tests_outside_lane:{tests_prefix}")
                    )
            elif lane == "dev":
                if in_tests:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, "unauthorized_acceptance_test_modification")
                    )
                elif in_specs:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, "unauthorized_spec_modification")
                    )
                elif in_protected:
                    violations.append(
                        GuardViolation(c.sha, lane, c.subject, f, "unauthorized_policy_or_protected_modification")
                    )

    return GuardResult(passed=len(violations) == 0, violations=tuple(violations))


def read_git_commits(repo_dir: str | Path, base_ref: str, head_ref: str = "HEAD") -> list[CommitRecord]:
    """Read commits between base_ref and head_ref from a git repository."""
    rev_out = subprocess.check_output(
        ["git", "-C", str(repo_dir), "rev-list", "--reverse", f"{base_ref}..{head_ref}"],
        text=True,
    ).strip()
    if not rev_out:
        return []
    commits: list[CommitRecord] = []
    for sha in rev_out.splitlines():
        role = subprocess.check_output(
            ["git", "-C", str(repo_dir), "log", "-1", "--format=%(trailers:key=Factory-Role,valueonly)", sha],
            text=True,
        ).strip().splitlines()
        role_val = role[0].strip() if role else ""
        subject = subprocess.check_output(
            ["git", "-C", str(repo_dir), "log", "-1", "--format=%s", sha],
            text=True,
        ).strip()
        files_out = subprocess.check_output(
            ["git", "-C", str(repo_dir), "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            text=True,
        ).strip()
        files = tuple(f for f in files_out.splitlines() if f)
        commits.append(CommitRecord(sha=sha, role=role_val, subject=subject, files=files))
    return commits
