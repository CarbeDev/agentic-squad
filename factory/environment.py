"""Reproducible Nix-compatible workspace & environment manager.

Workers execute inside ephemeral isolated workspaces using either:
  - Target project's `flake.nix` via `nix develop` (reproducible runtime/toolchain)
  - Project's configured non-Nix `bootstrap_command`
without depending on an interactive shell's PATH or leaking production secrets.
Temporary workspaces are always cleaned up after execution.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Iterator

from factory.config import ProjectConfig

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
    # Preserve Nix store / profile paths if present on Foundry or dev machine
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
    command: str,
    *,
    workspace: Path,
    project: ProjectConfig,
    nix_available: bool | None = None,
) -> tuple[list[str], bool]:
    """Wrap a shell command with `nix develop` when `flake.nix` is present and Nix is enabled."""
    has_flake = (workspace / "flake.nix").is_file()
    if nix_available is None:
        nix_available = shutil.which("nix") is not None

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
                command,
            ],
            True,
        )
    return (["bash", "-c", command], False)


class WorkspaceManager:
    """Manages isolated ephemeral execution workspaces with guaranteed cleanup."""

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
    ) -> Iterator[Path]:
        """Create an isolated temporary copy/workspace for an execution and clean it up on exit."""
        ws = (self.workspace_root / f"{project.id}-{execution_id}").resolve()
        if ws.exists():
            shutil.rmtree(ws)
        ws.mkdir(parents=True, exist_ok=True)
        try:
            src = Path(source_repo_dir) if source_repo_dir else (Path(project.local_clone_path) if project.local_clone_path else None)
            if src and src.exists():
                shutil.copytree(src, ws, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".factory-state", ".git"))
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
