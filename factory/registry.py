"""Declarative multi-project registry for CarbeTech Factory."""
from __future__ import annotations

from typing import Iterable

from factory.config import FactoryConfig, ProjectConfig


class ProjectNotFoundError(KeyError):
    """Raised when a requested project ID or repository is not registered."""


class ProjectRegistry:
    """Manages registered projects, pause/resume overlays, and lookup helpers."""

    def __init__(self, config: FactoryConfig, state_store=None) -> None:
        self._config = config
        self._projects: dict[str, ProjectConfig] = dict(config.projects)
        self._state = state_store

    def list_projects(self) -> list[ProjectConfig]:
        return [self._projects[k] for k in sorted(self._projects.keys())]

    def get(self, project_id: str) -> ProjectConfig:
        if project_id not in self._projects:
            raise ProjectNotFoundError(f"Unknown project: {project_id!r}")
        return self._projects[project_id]

    def find_by_repo(self, repo: str) -> ProjectConfig | None:
        for proj in self._projects.values():
            if proj.repo == repo:
                return proj
        return None

    def is_paused(self, project_id: str) -> bool:
        proj = self.get(project_id)
        if proj.paused:
            return True
        if self._state is not None:
            return self._state.is_project_paused(project_id)
        return False

    def is_active(self, project_id: str) -> bool:
        proj = self.get(project_id)
        return proj.enabled and not self.is_paused(project_id)

    def active_projects(self) -> list[ProjectConfig]:
        return [p for p in self.list_projects() if self.is_active(p.id)]

    def pause(self, project_id: str, reason: str = "", actor: str = "operator") -> None:
        self.get(project_id)  # validate existence
        if self._state is None:
            raise RuntimeError("Cannot dynamically pause a project without a StateStore")
        self._state.set_project_paused(project_id, True, reason=reason, actor=actor)

    def resume(self, project_id: str, actor: str = "operator") -> None:
        self.get(project_id)
        if self._state is None:
            raise RuntimeError("Cannot dynamically resume a project without a StateStore")
        self._state.set_project_paused(project_id, False, reason="resumed", actor=actor)

    def is_self_managed(self, project_id: str) -> bool:
        proj = self.get(project_id)
        return proj.is_self_managed_factory or proj.id == self._config.self_management.project_id

    def iter_ids(self) -> Iterable[str]:
        return sorted(self._projects.keys())
