"""Configurable deployment and preview environment hooks for CarbeTech Factory.

Supports:
  - Build, preview create/teardown, test data generation, deployment, health check, rollback hooks.
  - Project-defined `preview.json` configuration (CarbeTech convention).
  - Strict separation of deployment credentials from development workers.
  - Policy-gated production deployment (opt-in or Founder-approved; never self-deploy factory).
  - Configurable failure behavior (`escalate`, `rollback`, `rollback_and_escalate`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Callable

from factory.config import ProjectConfig
from factory.environment import CommandOutcome, WorkspaceManager
from factory.policy import ApprovalAttestation, PolicyEngine


@dataclass(frozen=True)
class PreviewConfig:
    create_command: str = ""
    teardown_command: str = ""
    test_data_command: str = ""
    health_check_command: str = ""
    url_template: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DeploymentOutcome:
    success: bool
    environment: str  # preview | production
    action_taken: str  # deployed | rolled_back | escalated | blocked_by_policy | skipped
    escalated: bool = False
    rollback_succeeded: bool | None = None
    reason: str = ""
    steps: tuple[CommandOutcome, ...] = field(default_factory=tuple)


def load_preview_config(workspace: Path, project: ProjectConfig) -> PreviewConfig:
    """Load CarbeTech `preview.json` when present, falling back to project deployment commands."""
    cmds = project.deployment.commands
    raw: dict[str, Any] = {}
    pfile_name = project.deployment.preview_config_file
    if pfile_name:
        pfile = workspace / pfile_name
        if pfile.is_file():
            loaded = json.loads(pfile.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded

    hooks = raw.get("hooks") if isinstance(raw.get("hooks"), dict) else raw
    return PreviewConfig(
        create_command=str(hooks.get("preview_create") or hooks.get("create") or cmds.get("preview_create") or ""),
        teardown_command=str(hooks.get("preview_teardown") or hooks.get("teardown") or cmds.get("preview_teardown") or ""),
        test_data_command=str(hooks.get("test_data") or cmds.get("test_data") or ""),
        health_check_command=str(hooks.get("health_check") or cmds.get("health_check") or ""),
        url_template=str(raw.get("url_template") or ""),
        raw=raw,
    )


class DeploymentManager:
    """Executes preview and production deployment hooks with policy and rollback safety."""

    def __init__(
        self,
        *,
        policy: PolicyEngine,
        workspaces: WorkspaceManager,
        command_runner: Callable[[Path, ProjectConfig, str, str, dict[str, str] | None], CommandOutcome] | None = None,
    ) -> None:
        self._policy = policy
        self._workspaces = workspaces
        self._runner = command_runner

    def _exec(
        self,
        workspace: Path,
        project: ProjectConfig,
        step: str,
        command: str,
        deploy_credentials_env: dict[str, str] | None = None,
    ) -> CommandOutcome:
        if self._runner is not None:
            return self._runner(workspace, project, step, command, deploy_credentials_env)
        return self._workspaces.run_command(
            workspace=workspace,
            project=project,
            step=step,
            command=command,
            extra_env=deploy_credentials_env,
        )

    def create_preview(
        self,
        *,
        workspace: Path,
        project: ProjectConfig,
        deploy_credentials_env: dict[str, str] | None = None,
    ) -> DeploymentOutcome:
        pcfg = load_preview_config(workspace, project)
        steps: list[CommandOutcome] = []
        for step_name, cmd in (
            ("preview_create", pcfg.create_command),
            ("test_data", pcfg.test_data_command),
            ("health_check", pcfg.health_check_command),
        ):
            if not cmd.strip():
                continue
            res = self._exec(workspace, project, step_name, cmd, deploy_credentials_env)
            steps.append(res)
            if not res.ok:
                # Best-effort teardown on failed preview spin-up
                if pcfg.teardown_command.strip():
                    steps.append(self._exec(workspace, project, "preview_teardown", pcfg.teardown_command, deploy_credentials_env))
                return DeploymentOutcome(
                    success=False,
                    environment="preview",
                    action_taken="escalated",
                    escalated=True,
                    reason=f"Preview step {step_name} failed (exit {res.returncode})",
                    steps=tuple(steps),
                )
        return DeploymentOutcome(
            success=True,
            environment="preview",
            action_taken="deployed" if steps else "skipped",
            reason="Preview ready" if steps else "No preview hooks configured",
            steps=tuple(steps),
        )

    def teardown_preview(
        self,
        *,
        workspace: Path,
        project: ProjectConfig,
        deploy_credentials_env: dict[str, str] | None = None,
    ) -> DeploymentOutcome:
        pcfg = load_preview_config(workspace, project)
        if not pcfg.teardown_command.strip():
            return DeploymentOutcome(success=True, environment="preview", action_taken="skipped", reason="No teardown hook")
        res = self._exec(workspace, project, "preview_teardown", pcfg.teardown_command, deploy_credentials_env)
        return DeploymentOutcome(
            success=res.ok,
            environment="preview",
            action_taken="deployed" if res.ok else "escalated",
            escalated=not res.ok,
            reason="Preview torn down" if res.ok else f"Teardown failed (exit {res.returncode})",
            steps=(res,),
        )

    def deploy_production(
        self,
        *,
        workspace: Path,
        project: ProjectConfig,
        issue_number: int,
        head_sha: str,
        approval: ApprovalAttestation | None = None,
        deploy_credentials_env: dict[str, str] | None = None,
        now: float | None = None,
    ) -> DeploymentOutcome:
        """Execute production deployment only when authorized by project policy or founder approval."""
        decision = self._policy.evaluate_production_deploy(
            project=project,
            issue_number=issue_number,
            head_sha=head_sha,
            approval=approval,
            now=now,
        )
        if not decision.allowed:
            return DeploymentOutcome(
                success=False,
                environment="production",
                action_taken="blocked_by_policy",
                escalated=True,
                reason="; ".join(decision.reasons),
            )

        cmds = project.deployment.commands
        deploy_cmd = (cmds.get("deploy") or "").strip()
        if not deploy_cmd:
            return DeploymentOutcome(
                success=True,
                environment="production",
                action_taken="skipped",
                reason="No production deployment command configured",
            )

        steps: list[CommandOutcome] = []
        build_cmd = (cmds.get("build") or "").strip()
        if build_cmd:
            b_res = self._exec(workspace, project, "build", build_cmd, deploy_credentials_env)
            steps.append(b_res)
            if not b_res.ok:
                return DeploymentOutcome(
                    success=False,
                    environment="production",
                    action_taken="escalated",
                    escalated=True,
                    reason=f"Production build failed (exit {b_res.returncode})",
                    steps=tuple(steps),
                )

        d_res = self._exec(workspace, project, "deploy", deploy_cmd, deploy_credentials_env)
        steps.append(d_res)
        failed_step = "deploy" if not d_res.ok else ""

        if not failed_step:
            hc_cmd = (cmds.get("health_check") or "").strip()
            if hc_cmd:
                hc_res = self._exec(workspace, project, "health_check", hc_cmd, deploy_credentials_env)
                steps.append(hc_res)
                if not hc_res.ok:
                    failed_step = "health_check"

        if not failed_step:
            return DeploymentOutcome(
                success=True,
                environment="production",
                action_taken="deployed",
                reason="Production deployment and health checks succeeded",
                steps=tuple(steps),
            )

        # Handle deployment failure according to project's configured policy
        policy_action = project.deployment.on_failure
        rollback_cmd = (cmds.get("rollback") or "").strip()
        rollback_ok: bool | None = None

        if policy_action in ("rollback", "rollback_and_escalate") and rollback_cmd:
            rb_res = self._exec(workspace, project, "rollback", rollback_cmd, deploy_credentials_env)
            steps.append(rb_res)
            rollback_ok = rb_res.ok
            escalated = policy_action == "rollback_and_escalate" or not rb_res.ok
            action = "rolled_back" if rb_res.ok and not escalated else "escalated"
            return DeploymentOutcome(
                success=False,
                environment="production",
                action_taken=action,
                escalated=escalated,
                rollback_succeeded=rollback_ok,
                reason=f"Production {failed_step} failed; rollback {'succeeded' if rb_res.ok else 'failed'}",
                steps=tuple(steps),
            )

        return DeploymentOutcome(
            success=False,
            environment="production",
            action_taken="escalated",
            escalated=True,
            rollback_succeeded=None,
            reason=f"Production {failed_step} failed; escalated per policy ({policy_action})",
            steps=tuple(steps),
        )
