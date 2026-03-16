from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.metadata_db import MetadataDB


class ProjectManager:
    def __init__(self, projects_dir: Path, db: MetadataDB):
        self._dir = projects_dir
        self._db = db

    # -- Project CRUD (filesystem, config.json) --

    def create(self, name: str, description: str = "") -> dict:
        project_dir = self._dir / name
        staged = project_dir.with_name(f".deleting-{name}")
        if staged.exists():
            raise ValueError(f"Project '{name}' already exists")
        try:
            project_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise ValueError(f"Project '{name}' already exists")
        config = {
            "name": name,
            "description": description,
            "created_date": datetime.now(timezone.utc).isoformat(),
        }
        try:
            (project_dir / "config.json").write_text(json.dumps(config, indent=2))
        except Exception:
            shutil.rmtree(project_dir, ignore_errors=True)
            raise
        return config

    def list_all(self) -> list[dict]:
        if not self._dir.exists():
            return []
        projects = []
        for config_path in sorted(self._dir.glob("*/config.json")):
            if config_path.parent.name.startswith(".deleting-"):
                continue
            try:
                projects.append(json.loads(config_path.read_text()))
            except (json.JSONDecodeError, OSError):
                continue
        return projects

    def get(self, name: str) -> dict | None:
        config_path = self._dir / name / "config.json"
        if not config_path.exists():
            return None
        try:
            return json.loads(config_path.read_text())
        except (json.JSONDecodeError, OSError):
            return None

    def delete_directory(self, name: str) -> bool:
        """Delete only the filesystem directory. No metadata side effects."""
        project_dir = self._dir / name
        if project_dir.exists():
            shutil.rmtree(project_dir)
            return True
        return False

    def delete_papers_metadata(self, name: str) -> None:
        """Delete project paper rows from MetadataDB."""
        self._db.project_delete_all_papers(name)

    def stage_delete(self, name: str) -> Path | None:
        """Rename project directory to staging path. Reversible."""
        project_dir = self._dir / name
        if not project_dir.exists():
            return None
        staged = project_dir.with_name(f".deleting-{name}")
        project_dir.rename(staged)
        return staged

    def commit_delete(self, staged: Path) -> None:
        """Permanently remove a staged directory."""
        if staged.exists():
            shutil.rmtree(staged)

    def rollback_delete(self, name: str, staged: Path) -> None:
        """Restore a staged directory to its original name."""
        original = self._dir / name
        if staged.exists() and not original.exists():
            staged.rename(original)

    # -- Paper methods (SQLite via MetadataDB) --

    def add_paper(self, project: str, paper: dict) -> None:
        """Add a paper entry to a project. Deduplicates by DOI."""
        self._db.project_add_paper(project, paper)

    def remove_paper(self, project: str, doi: str) -> None:
        self._db.project_remove_paper(project, doi)

    def remove_paper_from_all(self, doi: str) -> None:
        self._db.project_remove_paper_from_all(doi)

    def get_paper_dois(self, project: str) -> list[str]:
        return self._db.project_get_paper_dois(project)

    def get_papers(self, project: str) -> list[dict]:
        return self._db.project_get_papers(project)
