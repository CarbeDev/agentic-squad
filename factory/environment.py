"""Reproducible Nix-compatible workspace & environment manager.

Workers execute inside ephemeral isolated workspaces using either:
  - Target project's `flake.nix` via `nix develop` (reproducible runtime/toolchain)
  - Project's configured non-Nix `bootstrap_command`
without depending on an interactive shell's PATH or leaking production secrets.

When the source project is a git repository, the workspace is created via an
isolated `git clone` preserving full git history, commit trailers, and branch
isolation so workers can produce real commits inspected by `factory/guard.py`
and pushed to `origin` after validation. Temporary workspaces are always cleaned
up after execution.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from typing import Iterator

from factory.config import ProjectConfig
from factory.guard import CommitRecord, read_git_commits

SECRET_PATTERNS = (
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{20,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"(sk-[A-Za-z0-9_-]{16,})"),
    re.compile(r"(tskey-[A-Za-z0-9_-]{12,})"),
    re.compile(r"(xox[baprs]-[A-Za-z0-9-]{12,})"),
    re.compile(r"(?i)((?:token|secret|password|api[_-]?key|webhook[_-]?url)\s*[:=]\s*)([^\s'\"`]+)"),
)

SAFE_DEFAULT_PATH = "/nix/var/nix/profiles/default/bin:/usr/local/bin:/usr/bin:/bin"


def redact_secrets(text: str) -> str:
    """Redact credentials, tokens, and secret assignments from logs and outputs."""
    out = text
    for pat in SECRET_PATTERNS:
        if pat.groups == 2:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


@dataclass(frozen=True)
class CommandOutcome:
    step: str
    command: str
    returncode: int
    stdout: str
    stderr: str
    used_nix: bool

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True)
class WorkspaceGitChanges:
    base_sha: str
    head_sha: str
    changed_files: tuple[str, ...]
    diff_lines: int
    commits: tuple[CommitRecord, ...]
    dirty_files: tuple[str, ...] = ()


def build_sanitized_env(
    project: ProjectConfig,
    *,
    extra_env: dict[str, str] | None = None,
    include_current_path: bool = False,
) -> dict[str, str]:
    """Construct a minimal, deterministic environment without leaking ambient secrets."""
    env: dict[str, str] = {
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
        "PATH": os.environ.get("PATH", SAFE_DEFAULT_PATH) if include_current_path else SAFE_DEFAULT_PATH,
    }
    current_path = os.environ.get("PATH", "")
    nix_segments = [p for p in current_path.split(":") if "/nix/" in p or ".nix-profile" in p]
    if nix_segments and not include_current_path:
        env["PATH"] = ":".join(nix_segments) + ":" + SAFE_DEFAULT_PATH

    for key in project.environment.env_passthrough:
        if key in os.environ and not any(
            bad in key.upper() for bad in ("TOKEN", "SECRET", "PASSWORD", "KEY", "CREDENTIAL", "WEBHOOK")
        ):
            env[key] = os.environ[key]

    if extra_env:
        env.update(extra_env)
    return env


def wrap_command_for_environment(
    command: str | list[str],
    *,
    workspace: Path,
    project: ProjectConfig,
    nix_available: bool | None = None,
) -> tuple[list[str], bool]:
    """Wrap a shell command or argv with `nix develop` when `flake.nix` is present and Nix is enabled."""
    has_flake = (workspace / "flake.nix").is_file()
    if nix_available is None:
        nix_available = shutil.which("nix") is not None

    cmd_str = command if isinstance(command, str) else shlex.join(command)

    if project.environment.use_nix and has_flake and nix_available:
        return (
            [
                "nix",
                "--extra-experimental-features",
                "nix-command flakes",
                "develop",
                "--ignore-environment",
                "--keep",
                "HOME",
                "--keep",
                "CI",
                "--command",
                "bash",
                "-c",
                cmd_str,
            ],
            True,
        )
    if isinstance(command, list):
        return (list(command), False)
    return (["bash", "-c", command], False)


def git_head_sha(workspace: Path) -> str:
    if not (workspace / ".git").exists():
        return ""
    proc = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def inspect_workspace_git_changes(
    workspace: Path,
    *,
    base_sha: str,
    default_role: str = "",
) -> WorkspaceGitChanges:
    """Inspect real git commits, changed files, diff lines, and dirty files in `workspace`."""
    if not (workspace / ".git").exists():
        return WorkspaceGitChanges(base_sha="", head_sha="", changed_files=(), diff_lines=0, commits=())

    head_sha = git_head_sha(workspace)
    commits = tuple(read_git_commits(workspace, base_sha, "HEAD")) if (base_sha and head_sha and base_sha != head_sha) else ()

    changed_set: list[str] = []
    for c in commits:
        for f in c.files:
            if f not in changed_set:
                changed_set.append(f)

    # Check uncommitted / untracked worktree changes so nothing is silently dropped
    status_out = subprocess.check_output(
        ["git", "-C", str(workspace), "status", "--porcelain"],
        text=True,
    )
    dirty: list[str] = []
    for line in status_out.splitlines():
        if len(line) >= 4:
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1].strip()
            if path:
                dirty.append(path)
                if path not in changed_set:
                    changed_set.append(path)

    diff_lines = 0
    if base_sha and head_sha and base_sha != head_sha:
        numstat = subprocess.check_output(
            ["git", "-C", str(workspace), "diff", "--numstat", f"{base_sha}..{head_sha}"],
            text=True,
        )
        for line in numstat.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                diff_lines += int(parts[0]) + int(parts[1])

    # If agent edited files without committing, synthesize a CommitRecord so guard STILL evaluates them!
    all_commits = list(commits)
    if dirty:
        all_commits.append(
            CommitRecord(
                sha=head_sha or "uncommitted",
                role=default_role,
                subject="(uncommitted worktree changes)",
                files=tuple(dirty),
            )
        )

    return WorkspaceGitChanges(
        base_sha=base_sha,
        head_sha=head_sha,
        changed_files=tuple(changed_set),
        diff_lines=diff_lines,
        commits=tuple(all_commits),
        dirty_files=tuple(dirty),
    )


def push_workspace_branch(
    workspace: Path,
    branch_name: str,
    *,
    remote: str = "origin",
    env: dict[str, str] | None = None,
) -> bool:
    """Push a guard-verified branch from an isolated git workspace to `remote`."""
    if not (workspace / ".git").exists():
        return False
    proc = subprocess.run(
        ["git", "-C", str(workspace), "push", "-u", remote, f"HEAD:refs/heads/{branch_name}"],
        env=env,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


class WorkspaceManager:
    """Manages isolated ephemeral execution workspaces with git preservation and guaranteed cleanup."""

    def __init__(self, workspace_root: str | Path, *, nix_enabled: bool = True) -> None:
        self.workspace_root = Path(workspace_root)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._nix_enabled = nix_enabled

    @contextmanager
    def ephemeral_workspace(
        self,
        *,
        execution_id: str,
        project: ProjectConfig,
        source_repo_dir: str | Path | None = None,
        branch_name: str | None = None,
    ) -> Iterator[Path]:
        """Create an isolated ephemeral workspace (real git clone when source is a git repo) and clean up on exit."""
        ws = (self.workspace_root / f"{project.id}-{execution_id}").resolve()
        if ws.exists():
            shutil.rmtree(ws)
        ws.parent.mkdir(parents=True, exist_ok=True)
        try:
            src = Path(source_repo_dir) if source_repo_dir else (Path(project.local_clone_path) if project.local_clone_path else None)
            if src and src.exists():
                if (src / ".git").exists() or (src / "HEAD").is_file():
                    subprocess.run(
                        ["git", "clone", "--no-hardlinks", "--quiet", str(src), str(ws)],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    # Propagate the reference clone's real upstream `origin` URL (e.g. GitHub)
                    # so `git push origin` pushes to the true remote rather than the local reference clone.
                    upstream_proc = subprocess.run(
                        ["git", "-C", str(src), "remote", "get-url", "origin"],
                        capture_output=True,
                        text=True,
                    )
                    upstream_url = upstream_proc.stdout.strip() if upstream_proc.returncode == 0 else ""
                    if upstream_url:
                        subprocess.run(
                            ["git", "-C", str(ws), "remote", "set-url", "origin", upstream_url],
                            check=True,
                            capture_output=True,
                            text=True,
                        )
                    if branch_name:
                        # Checkout existing remote branch if present, else create new branch from default branch
                        has_remote = subprocess.run(
                            ["git", "-C", str(ws), "rev-parse", "--verify", f"origin/{branch_name}"],
                            capture_output=True,
                            text=True,
                        ).returncode == 0
                        if has_remote:
                            subprocess.run(
                                ["git", "-C", str(ws), "checkout", "-q", "-B", branch_name, f"origin/{branch_name}"],
                                check=True,
                                capture_output=True,
                                text=True,
                            )
                        else:
                            subprocess.run(
                                ["git", "-C", str(ws), "checkout", "-q", "-B", branch_name],
                                check=True,
                                capture_output=True,
                                text=True,
                            )
                else:
                    ws.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(src, ws, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".factory-state"))
            else:
                ws.mkdir(parents=True, exist_ok=True)
            yield ws
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def run_command(
        self,
        *,
        workspace: Path,
        project: ProjectConfig,
        step: str,
        command: str,
        timeout_seconds: int = 300,
        extra_env: dict[str, str] | None = None,
    ) -> CommandOutcome:
        nix_ok = self._nix_enabled and (shutil.which("nix") is not None)
        argv, used_nix = wrap_command_for_environment(
            command, workspace=workspace, project=project, nix_available=nix_ok
        )
        env = build_sanitized_env(project, extra_env=extra_env)
        try:
            proc = subprocess.run(
                argv,
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            return CommandOutcome(
                step=step,
                command=command,
                returncode=proc.returncode,
                stdout=redact_secrets(proc.stdout),
                stderr=redact_secrets(proc.stderr),
                used_nix=used_nix,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandOutcome(
                step=step,
                command=command,
                returncode=124,
                stdout=redact_secrets(str(exc.stdout or "")),
                stderr=redact_secrets(f"Timed out after {timeout_seconds}s"),
                used_nix=used_nix,
            )

    def bootstrap_and_validate(
        self,
        *,
        workspace: Path,
        project: ProjectConfig,
        timeout_seconds: int = 300,
    ) -> tuple[bool, list[CommandOutcome]]:
        """Run optional non-Nix bootstrap and all project validation commands in order."""
        outcomes: list[CommandOutcome] = []
        has_flake = (workspace / "flake.nix").is_file()
        if (not project.environment.use_nix or not has_flake) and project.environment.bootstrap_command.strip():
            res = self.run_command(
                workspace=workspace,
                project=project,
                step="bootstrap",
                command=project.environment.bootstrap_command,
                timeout_seconds=timeout_seconds,
            )
            outcomes.append(res)
            if not res.ok:
                return False, outcomes

        for step_name, cmd in project.validation_commands.ordered_steps():
            res = self.run_command(
                workspace=workspace,
                project=project,
                step=step_name,
                command=cmd,
                timeout_seconds=timeout_seconds,
            )
            outcomes.append(res)
            if not res.ok:
                return False, outcomes
        return True, outcomes
