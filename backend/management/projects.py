from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class ProjectManager:
    def __init__(self, path: Path):
        self._path = path
        self._projects: list[dict] = []
        if path.exists():
            self._projects = json.loads(path.read_text())

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._projects, indent=2))

    def create(self, name: str, description: str = "") -> dict:
        if any(p["name"] == name for p in self._projects):
            raise ValueError(f"Project '{name}' already exists")
        project = {
            "name": name,
            "description": description,
            "created_date": datetime.now(timezone.utc).isoformat(),
        }
        self._projects.append(project)
        self._save()
        return project

    def list_all(self) -> list[dict]:
        return list(self._projects)

    def get(self, name: str) -> dict | None:
        return next((p for p in self._projects if p["name"] == name), None)

    def delete(self, name: str) -> bool:
        before = len(self._projects)
        self._projects = [p for p in self._projects if p["name"] != name]
        if len(self._projects) < before:
            self._save()
            return True
        return False
