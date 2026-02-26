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

    def add_paper(self, project: str, paper: dict) -> None:
        """Add a paper entry to a project. Deduplicates by DOI."""
        papers_path = self._dir / project / "papers.json"
        papers = self._load_papers(papers_path)
        doi = (paper.get("doi") or "").lower().strip()
        if doi and doi not in self._extract_dois(papers):
            papers.append(paper)
            self._save_papers(papers_path, papers)

    def remove_paper(self, project: str, doi: str) -> None:
        papers_path = self._dir / project / "papers.json"
        papers = self._load_papers(papers_path)
        doi_lower = doi.lower().strip()
        filtered = [
            p for p in papers
            if self._entry_doi(p).lower().strip() != doi_lower
        ]
        if len(filtered) != len(papers):
            self._save_papers(papers_path, filtered)

    def remove_paper_from_all(self, doi: str) -> None:
        if not self._dir.exists():
            return
        for papers_path in self._dir.glob("*/papers.json"):
            papers = self._load_papers(papers_path)
            doi_lower = doi.lower().strip()
            filtered = [
                p for p in papers
                if self._entry_doi(p).lower().strip() != doi_lower
            ]
            if len(filtered) != len(papers):
                self._save_papers(papers_path, filtered)

    def get_paper_dois(self, project: str) -> list[str]:
        papers_path = self._dir / project / "papers.json"
        return list(self._extract_dois(self._load_papers(papers_path)))

    def get_papers(self, project: str) -> list[dict]:
        """Return full paper entries for a project."""
        papers_path = self._dir / project / "papers.json"
        entries = self._load_papers(papers_path)
        return [
            p if isinstance(p, dict) else {"doi": p}
            for p in entries
        ]

    @staticmethod
    def _entry_doi(entry) -> str:
        if isinstance(entry, dict):
            return entry.get("doi") or ""
        return str(entry)

    @staticmethod
    def _extract_dois(papers: list) -> set[str]:
        result = set()
        for p in papers:
            if isinstance(p, dict):
                doi = (p.get("doi") or "").lower().strip()
            else:
                doi = str(p).lower().strip()
            if doi:
                result.add(doi)
        return result

    def _load_papers(self, path: Path) -> list:
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return []

    def _save_papers(self, path: Path, papers: list) -> None:
        path.write_text(json.dumps(papers, indent=2))
