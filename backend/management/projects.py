from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path


class ProjectManager:
    def __init__(self, projects_dir: Path):
        self._dir = projects_dir

    def create(self, name: str, description: str = "") -> dict:
        project_dir = self._dir / name
        if project_dir.exists():
            raise ValueError(f"Project '{name}' already exists")
        project_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "name": name,
            "description": description,
            "created_date": datetime.now(timezone.utc).isoformat(),
        }
        (project_dir / "config.json").write_text(json.dumps(config, indent=2))
        (project_dir / "papers.json").write_text("[]")
        return config

    def list_all(self) -> list[dict]:
        if not self._dir.exists():
            return []
        projects = []
        for config_path in sorted(self._dir.glob("*/config.json")):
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

    def delete(self, name: str) -> bool:
        project_dir = self._dir / name
        if project_dir.exists():
            shutil.rmtree(project_dir)
            return True
        return False

    def add_paper(self, project: str, doi: str) -> None:
        papers_path = self._dir / project / "papers.json"
        dois = self._load_papers(papers_path)
        if doi not in dois:
            dois.append(doi)
            self._save_papers(papers_path, dois)

    def remove_paper(self, project: str, doi: str) -> None:
        papers_path = self._dir / project / "papers.json"
        dois = self._load_papers(papers_path)
        if doi in dois:
            dois.remove(doi)
            self._save_papers(papers_path, dois)

    def remove_paper_from_all(self, doi: str) -> None:
        if not self._dir.exists():
            return
        for papers_path in self._dir.glob("*/papers.json"):
            dois = self._load_papers(papers_path)
            if doi in dois:
                dois.remove(doi)
                self._save_papers(papers_path, dois)

    def get_paper_dois(self, project: str) -> list[str]:
        papers_path = self._dir / project / "papers.json"
        return self._load_papers(papers_path)

    def _load_papers(self, path: Path) -> list[str]:
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return []

    def _save_papers(self, path: Path, dois: list[str]) -> None:
        path.write_text(json.dumps(dois, indent=2))
