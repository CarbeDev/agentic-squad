"""Configuration-as-code loader and validator for CarbeTech Factory.

Reconstructs the complete organization state (organization metadata, leadership,
projects, workflows, policies, and role-level provider/agent definitions) purely
from version-controlled YAML files under a config directory.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any

import yaml

REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
VALID_RISK_LEVELS = ("low", "medium", "high", "critical")
RISK_ORDER = {level: idx for idx, level in enumerate(VALID_RISK_LEVELS)}


class ConfigError(ValueError):
    """Raised when declarative factory configuration is invalid or incomplete."""


def _expand_env(value: Any) -> Any:
    """Expand ${VAR:-default} expressions safely without leaking secrets into errors."""
    if isinstance(value, str):
        def repl(match: re.Match[str]) -> str:
            var = match.group(1)
            default = match.group(2) if match.group(2) is not None else ""
            return os.environ.get(var, default)

        return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}", repl, value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Required configuration file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a YAML mapping at root")
    return _expand_env(raw)


@dataclass(frozen=True)
class ProjectEnvironmentConfig:
    use_nix: bool = True
    bootstrap_command: str = ""
    env_passthrough: tuple[str, ...] = ("CI",)


@dataclass(frozen=True)
class ProjectPathsConfig:
    specs: str = "specs/"
    tests: str = "tests/"
    protected: tuple[str, ...] = (".github/", ".factory/")


@dataclass(frozen=True)
class ProjectValidationCommands:
    install: str = ""
    check: str = ""
    test: str = ""
    build: str = ""

    def ordered_steps(self) -> list[tuple[str, str]]:
        steps: list[tuple[str, str]] = []
        for name, cmd in (
            ("install", self.install),
            ("check", self.check),
            ("test", self.test),
            ("build", self.build),
        ):
            if cmd and cmd.strip():
                steps.append((name, cmd.strip()))
        return steps


@dataclass(frozen=True)
class ProjectBudgetConfig:
    daily_usd: float = 40.0
    task_max_usd: float = 10.0


@dataclass(frozen=True)
class ProjectDeploymentConfig:
    auto_production_deploy: bool = False
    preview_config_file: str = "preview.json"
    commands: dict[str, str] = field(default_factory=dict)
    on_failure: str = "escalate"  # escalate | rollback | rollback_and_escalate


@dataclass(frozen=True)
class ProjectConfig:
    id: str
    name: str
    repo: str
    enabled: bool = True
    paused: bool = False
    priority: int = 50
    max_concurrency: int = 2
    default_branch: str = "main"
    language: str = "English"
    support_label: str = "support"
    enabled_workflows: tuple[str, ...] = ("fast-track", "bug-fix", "feature", "critical", "incident")
    environment: ProjectEnvironmentConfig = field(default_factory=ProjectEnvironmentConfig)
    paths: ProjectPathsConfig = field(default_factory=ProjectPathsConfig)
    validation_commands: ProjectValidationCommands = field(default_factory=ProjectValidationCommands)
    agent_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    policy_overrides: dict[str, Any] = field(default_factory=dict)
    budgets: ProjectBudgetConfig = field(default_factory=ProjectBudgetConfig)
    deployment: ProjectDeploymentConfig = field(default_factory=ProjectDeploymentConfig)
    is_self_managed_factory: bool = False
    local_clone_path: str = ""


@dataclass(frozen=True)
class SchedulingConfig:
    global_max_concurrency: int = 6
    default_project_max_concurrency: int = 2
    lease_ttl_seconds: int = 900
    heartbeat_interval_seconds: int = 60
    max_retries: int = 3
    retry_base_backoff_seconds: int = 30
    retry_max_backoff_seconds: int = 600
    fairness_aging_minutes: int = 30
    emergency_stop: bool = False


@dataclass(frozen=True)
class RuntimeConfig:
    engine: str = "orca"
    orca_binary: str = "orca-ide"
    server_role: str = "foundry"
    infra_repo_name: str = "bedrock"
    state_db_path: str = ".factory-state/factory.db"
    workspace_root: str = ".factory-state/workspaces"
    metrics_export_dir: str = ".factory-state/metrics"
    nix_enabled: bool = True


@dataclass(frozen=True)
class SelfManagementConfig:
    project_id: str = "carbetech-factory"
    control_plane_paths: tuple[str, ...] = (
        "factory/",
        "config/organization.yaml",
        "config/policies.yaml",
        "config/workflows.yaml",
        "config/agents.yaml",
        ".github/workflows/",
        "templates/.github/workflows/",
        "install/",
        "flake.nix",
    )
    require_independent_review: bool = True
    require_founder_approval: bool = True
    allow_self_deploy: bool = False


@dataclass(frozen=True)
class FactoryConfig:
    config_dir: Path
    organization: dict[str, Any]
    runtime: RuntimeConfig
    scheduling: SchedulingConfig
    leadership: dict[str, dict[str, Any]]
    notifications: dict[str, Any]
    observability: dict[str, Any]
    self_management: SelfManagementConfig
    workflows: dict[str, Any]
    policies: dict[str, Any]
    agents: dict[str, Any]
    projects: dict[str, ProjectConfig]

    def resolve_path(self, raw_path: str) -> Path:
        p = Path(raw_path)
        if p.is_absolute():
            return p
        return (self.config_dir.parent / p).resolve()


def _parse_project(data: dict[str, Any], source: Path, known_workflows: set[str], default_concurrency: int) -> ProjectConfig:
    pid = str(data.get("id") or "").strip()
    if not pid or not ID_RE.fullmatch(pid):
        raise ConfigError(f"{source}: invalid project id {pid!r} (lowercase letters, digits, dashes)")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ConfigError(f"{source}: missing project name")
    repo = str(data.get("repo") or "").strip()
    if not REPO_RE.fullmatch(repo):
        raise ConfigError(f"{source}: repo must be 'owner/name', got {repo!r}")

    priority = data.get("priority", 50)
    if isinstance(priority, bool) or not isinstance(priority, int) or not (1 <= priority <= 100):
        raise ConfigError(f"{source}: priority must be an integer 1..100, got {priority!r}")

    max_conc = data.get("max_concurrency", default_concurrency)
    if isinstance(max_conc, bool) or not isinstance(max_conc, int) or max_conc < 1:
        raise ConfigError(f"{source}: max_concurrency must be >= 1, got {max_conc!r}")

    enabled_wf_raw = data.get("enabled_workflows") or list(known_workflows)
    if not isinstance(enabled_wf_raw, list) or not enabled_wf_raw:
        raise ConfigError(f"{source}: enabled_workflows must be a non-empty list")
    unknown_wf = [w for w in enabled_wf_raw if w not in known_workflows]
    if unknown_wf:
        raise ConfigError(f"{source}: unknown enabled_workflows: {', '.join(unknown_wf)}")

    env_raw = data.get("environment") or {}
    env_cfg = ProjectEnvironmentConfig(
        use_nix=bool(env_raw.get("use_nix", True)),
        bootstrap_command=str(env_raw.get("bootstrap_command") or ""),
        env_passthrough=tuple(str(x) for x in (env_raw.get("env_passthrough") or ["CI"])),
    )

    paths_raw = data.get("paths") or {}
    paths_cfg = ProjectPathsConfig(
        specs=str(paths_raw.get("specs") or "specs/"),
        tests=str(paths_raw.get("tests") or "tests/"),
        protected=tuple(str(x) for x in (paths_raw.get("protected") or [".github/", ".factory/"])),
    )

    cmd_raw = data.get("validation_commands") or {}
    val_cmds = ProjectValidationCommands(
        install=str(cmd_raw.get("install") or ""),
        check=str(cmd_raw.get("check") or ""),
        test=str(cmd_raw.get("test") or ""),
        build=str(cmd_raw.get("build") or ""),
    )
    if not val_cmds.test.strip():
        raise ConfigError(f"{source}: validation_commands.test is required")

    budgets_raw = data.get("budgets") or {}
    daily_usd = float(budgets_raw.get("daily_usd", 40.0))
    task_max_usd = float(budgets_raw.get("task_max_usd", 10.0))
    if daily_usd <= 0 or task_max_usd <= 0:
        raise ConfigError(f"{source}: budget limits must be positive")

    dep_raw = data.get("deployment") or {}
    on_failure = str(dep_raw.get("on_failure") or "escalate")
    if on_failure not in ("escalate", "rollback", "rollback_and_escalate"):
        raise ConfigError(f"{source}: invalid deployment.on_failure {on_failure!r}")
    dep_cfg = ProjectDeploymentConfig(
        auto_production_deploy=bool(dep_raw.get("auto_production_deploy", False)),
        preview_config_file=str(dep_raw.get("preview_config_file") or ""),
        commands={str(k): str(v or "") for k, v in (dep_raw.get("commands") or {}).items()},
        on_failure=on_failure,
    )

    is_self = bool(data.get("is_self_managed_factory", False))
    if is_self and dep_cfg.auto_production_deploy:
        raise ConfigError(
            f"{source}: self-managed factory project cannot enable auto_production_deploy"
        )

    return ProjectConfig(
        id=pid,
        name=name,
        repo=repo,
        enabled=bool(data.get("enabled", True)),
        paused=bool(data.get("paused", False)),
        priority=priority,
        max_concurrency=max_conc,
        default_branch=str(data.get("default_branch") or "main"),
        language=str(data.get("language") or "English"),
        support_label=str(data.get("support_label") or "support"),
        enabled_workflows=tuple(str(w) for w in enabled_wf_raw),
        environment=env_cfg,
        paths=paths_cfg,
        validation_commands=val_cmds,
        agent_overrides=dict(data.get("agent_overrides") or {}),
        policy_overrides=dict(data.get("policy_overrides") or {}),
        budgets=ProjectBudgetConfig(daily_usd=daily_usd, task_max_usd=task_max_usd),
        deployment=dep_cfg,
        is_self_managed_factory=is_self,
        local_clone_path=str(data.get("local_clone_path") or ""),
    )


def load_factory_config(config_dir: str | Path = "config") -> FactoryConfig:
    """Load and validate the entire CarbeTech Factory declarative configuration."""
    cdir = Path(config_dir).resolve()
    if not cdir.is_dir():
        raise ConfigError(f"Configuration directory does not exist: {cdir}")

    org_data = _load_yaml(cdir / "organization.yaml")
    workflows_data = _load_yaml(cdir / "workflows.yaml")
    policies_data = _load_yaml(cdir / "policies.yaml")
    agents_data = _load_yaml(cdir / "agents.yaml")

    org = org_data.get("organization") or {}
    if not org.get("id") or not org.get("name"):
        raise ConfigError("organization.yaml: organization.id and organization.name are required")

    rt_raw = org_data.get("runtime") or {}
    if rt_raw.get("engine", "orca") != "orca":
        raise ConfigError(f"organization.yaml: unsupported runtime engine {rt_raw.get('engine')!r}; expected 'orca'")
    runtime = RuntimeConfig(
        engine="orca",
        orca_binary=str(rt_raw.get("orca_binary") or "orca-ide"),
        server_role=str(rt_raw.get("server_role") or "foundry"),
        infra_repo_name=str(rt_raw.get("infra_repo_name") or "bedrock"),
        state_db_path=str(rt_raw.get("state_db_path") or ".factory-state/factory.db"),
        workspace_root=str(rt_raw.get("workspace_root") or ".factory-state/workspaces"),
        metrics_export_dir=str(rt_raw.get("metrics_export_dir") or ".factory-state/metrics"),
        nix_enabled=bool(rt_raw.get("nix_enabled", True)),
    )

    sched_raw = org_data.get("scheduling") or {}
    global_max = int(sched_raw.get("global_max_concurrency", 6))
    default_proj_max = int(sched_raw.get("default_project_max_concurrency", 2))
    if global_max < 1 or default_proj_max < 1:
        raise ConfigError("organization.yaml: concurrency limits must be >= 1")
    scheduling = SchedulingConfig(
        global_max_concurrency=global_max,
        default_project_max_concurrency=default_proj_max,
        lease_ttl_seconds=int(sched_raw.get("lease_ttl_seconds", 900)),
        heartbeat_interval_seconds=int(sched_raw.get("heartbeat_interval_seconds", 60)),
        max_retries=int(sched_raw.get("max_retries", 3)),
        retry_base_backoff_seconds=int(sched_raw.get("retry_base_backoff_seconds", 30)),
        retry_max_backoff_seconds=int(sched_raw.get("retry_max_backoff_seconds", 600)),
        fairness_aging_minutes=int(sched_raw.get("fairness_aging_minutes", 30)),
        emergency_stop=bool(sched_raw.get("emergency_stop", False)),
    )

    leadership = org_data.get("leadership") or {}
    for req_leader in ("founder", "engineering_manager", "product_manager", "quality_lead"):
        if req_leader not in leadership:
            raise ConfigError(f"organization.yaml: missing leadership.{req_leader}")

    sm_raw = org_data.get("self_management") or {}
    if sm_raw.get("allow_self_deploy", False):
        raise ConfigError("organization.yaml: self_management.allow_self_deploy must be false")
    self_management = SelfManagementConfig(
        project_id=str(sm_raw.get("project_id") or "carbetech-factory"),
        control_plane_paths=tuple(str(p) for p in (sm_raw.get("control_plane_paths") or [])),
        require_independent_review=bool(sm_raw.get("require_independent_review", True)),
        require_founder_approval=bool(sm_raw.get("require_founder_approval", True)),
        allow_self_deploy=False,
    )

    wf_map = workflows_data.get("workflows") or {}
    if not isinstance(wf_map, dict) or not wf_map:
        raise ConfigError("workflows.yaml: workflows mapping must be non-empty")
    for wf_name, wf_def in wf_map.items():
        if not isinstance(wf_def, dict) or not wf_def.get("stages"):
            raise ConfigError(f"workflows.yaml: workflow {wf_name!r} must define non-empty stages")

    if policies_data.get("default_decision") != "deny":
        raise ConfigError("policies.yaml: default_decision must be 'deny' (deny-by-default governance)")

    if not agents_data.get("providers") or not agents_data.get("roles"):
        raise ConfigError("agents.yaml: providers and roles mappings are required")

    projects_dir = cdir / "projects"
    if not projects_dir.is_dir():
        raise ConfigError(f"Projects directory not found: {projects_dir}")

    projects: dict[str, ProjectConfig] = {}
    for pfile in sorted(projects_dir.glob("*.yaml")):
        pdata = _load_yaml(pfile)
        proj = _parse_project(pdata, pfile, set(wf_map.keys()), scheduling.default_project_max_concurrency)
        if proj.id in projects:
            raise ConfigError(f"Duplicate project id {proj.id!r} in {pfile}")
        projects[proj.id] = proj

    if not projects:
        raise ConfigError(f"No project YAML files found in {projects_dir}")

    return FactoryConfig(
        config_dir=cdir,
        organization=org,
        runtime=runtime,
        scheduling=scheduling,
        leadership=leadership,
        notifications=org_data.get("notifications") or {},
        observability=org_data.get("observability") or {},
        self_management=self_management,
        workflows=workflows_data,
        policies=policies_data,
        agents=agents_data,
        projects=projects,
    )
