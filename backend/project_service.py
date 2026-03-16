from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.auth.database import AuthDB
    from backend.management.projects import ProjectManager
    from backend.paper_service import PaperService

logger = logging.getLogger(__name__)


class ProjectLifecycleService:
    """Atomic project/user lifecycle operations.

    Constructor-injected, same pattern as PaperService.
    """

    def __init__(self, db: AuthDB, pm: ProjectManager, paper_service: PaperService):
        self.db = db
        self.pm = pm
        self.paper_service = paper_service

    # ------------------------------------------------------------------
    # delete_project
    # ------------------------------------------------------------------

    def delete_project(self, name: str) -> dict:
        """Delete a project atomically with post-commit garbage collection.

        Pre-commit (all reversible):
          1. Snapshot DOIs + members
          2. Delete members (reversible via restore)
          3. Stage directory rename (reversible via rollback_delete)
          4. Delete papers metadata from DB

        Post-commit (best-effort, irreversible):
          5. cleanup_project_papers — Chroma, BM25, log, PDFs
          6. commit_delete — remove staged directory
        """
        # 1. Snapshot before any mutations
        paper_dois = self.pm.get_paper_dois(name)
        paper_entries = self.pm.get_papers(name)
        member_snapshot = [
            {"project_name": name, "user_id": m["id"], "is_creator": m["is_creator"]}
            for m in self.db.list_project_members(name)
        ]

        # 2-4. Pre-commit mutations (all reversible)
        staged = None
        self.db.delete_project_members(name)
        try:
            staged = self.pm.stage_delete(name)
            if staged is None:
                raise RuntimeError(f"stage_delete returned None for project '{name}'")
            self.pm.delete_papers_metadata(name)
        except Exception:
            if staged:
                try:
                    self.pm.rollback_delete(name, staged)
                except Exception as rb_err:
                    logger.error("Rollback stage_delete for %s failed: %s", name, rb_err)
                    # Force-restore: direct rename as last resort
                    try:
                        staged.rename(staged.parent / name)
                    except Exception as force_err:
                        logger.error("Force restore for %s also failed: %s", name, force_err)
            self.db.restore_project_members(member_snapshot)
            for entry in paper_entries:
                try:
                    self.pm.add_paper(name, entry)
                except Exception as rb_err:
                    logger.error("Rollback add_paper for %s failed: %s", name, rb_err)
            raise

        # --- point of no return ---

        # 5. Post-commit: cleanup paper artifacts (best-effort)
        deleted_papers = 0
        cleanup_ok = True
        try:
            deleted_papers = self.paper_service.cleanup_project_papers(
                name, paper_dois=paper_dois,
            )
        except Exception as e:
            cleanup_ok = False
            logger.error("Post-commit paper cleanup for %s failed: %s", name, e)

        # 6. Post-commit: remove staged directory (best-effort)
        # Only remove tombstone if cleanup succeeded; otherwise leave it
        # to block name reuse (stale store entries may still reference this name).
        if staged:
            if cleanup_ok:
                try:
                    self.pm.commit_delete(staged)
                except Exception as e:
                    logger.error(
                        "Commit staged delete for %s failed (manual cleanup: rm -rf %s): %s",
                        name, staged, e,
                    )
            else:
                logger.warning(
                    "Leaving tombstone %s to prevent stale data reattachment", staged,
                )

        return {"deleted": True, "deleted_papers": deleted_papers}

    # ------------------------------------------------------------------
    # remove_member
    # ------------------------------------------------------------------

    def remove_member(
        self, project_name: str, user_id: int, *, new_creator_id: int | None = None,
    ) -> dict:
        """Remove a member from a project atomically.

        Case A: Non-creator — single remove.
        Case B: Creator with remaining members — transfer then remove, rollback on failure.
        Case C: Last member — delegate to delete_project.
        """
        is_creator = self.db.is_project_creator(project_name, user_id)

        if not is_creator:
            # Case A: non-creator
            try:
                self.db.remove_project_member(project_name, user_id)
            except ValueError as e:
                from fastapi import HTTPException
                raise HTTPException(status_code=404, detail=str(e))
            return {"removed": user_id}

        # Creator removal — check remaining members BEFORE removing
        members = self.db.list_project_members(project_name)
        other_members = [m for m in members if m["id"] != user_id]

        if other_members:
            # Case B: creator with remaining members — transfer then remove
            if new_creator_id is not None:
                chosen = next((m for m in other_members if m["id"] == new_creator_id), None)
                if chosen is None:
                    from fastapi import HTTPException
                    raise HTTPException(
                        status_code=400,
                        detail=f"Requested new creator {new_creator_id} is not a member of this project",
                    )
                new_creator = chosen
            else:
                new_creator = other_members[0]

            # Transfer first (atomic invariant — project always has a creator).
            # Member removal is best-effort cleanup afterward.
            try:
                self.db.transfer_creator(project_name, new_creator["id"])
            except ValueError as e:
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail=str(e))
            try:
                self.db.remove_project_member(project_name, user_id)
            except Exception as e:
                logger.error("Creator removal for %s in %s failed (ownership transferred): %s", user_id, project_name, e)
                return {"removed": False, "new_creator": new_creator["username"],
                        "warning": "Ownership transferred but old creator could not be removed"}
            return {"removed": user_id, "new_creator": new_creator["username"]}

        # Case C: last member — delegate to delete_project
        result = self.delete_project(project_name)
        return {"removed": user_id, "project_deleted": True, "deleted_papers": result["deleted_papers"]}

    # ------------------------------------------------------------------
    # transfer_creator
    # ------------------------------------------------------------------

    def transfer_creator(
        self,
        project_name: str,
        new_creator_id: int,
        caller_user_id: int,
        *,
        caller_is_creator: bool,
        caller_is_admin: bool,
    ) -> dict:
        """Transfer project ownership. Remove caller if they are creator (non-admin).

        Transfer is the atomic invariant (project always has a creator).
        Caller removal is best-effort cleanup afterward — never rolled back.
        """
        try:
            self.db.transfer_creator(project_name, new_creator_id)
        except ValueError as e:
            from fastapi import HTTPException
            raise HTTPException(status_code=409, detail=str(e))

        caller_removed = caller_is_creator and not caller_is_admin
        warning = None
        if caller_removed:
            try:
                self.db.remove_project_member(project_name, caller_user_id)
            except Exception as e:
                caller_removed = False
                warning = "Ownership transferred but old creator could not be removed"
                logger.error("Caller removal for %s in %s failed (ownership transferred): %s",
                             caller_user_id, project_name, e)

        new_creator = self.db.get_user(new_creator_id)
        if new_creator is None:
            # Transfer already committed — return the ID since we can't look up the name
            result: dict = {"new_creator": str(new_creator_id), "caller_removed": caller_removed}
        else:
            result = {"new_creator": new_creator["username"], "caller_removed": caller_removed}
        if warning:
            result["warning"] = warning
        return result

    # ------------------------------------------------------------------
    # delete_user
    # ------------------------------------------------------------------

    def delete_user(self, user_id: int) -> dict:
        """Delete a user atomically with full rollback on failure.

        Phase 1: Plan — classify projects into transfers and solo_projects.
        Phase 2: Execute all reversible mutations with rollback tracking.
          - Paper cleanup is NOT run here (irreversible).
        Phase 3: Post-commit garbage collection (best-effort, irreversible).
          - cleanup_project_papers + commit_delete for each solo project.
        """
        # Phase 1: Plan
        transfers: list[dict] = []  # {"project_name", "new_creator_id"}
        solo_projects: list[str] = []

        for project_name in self.db.get_created_projects(user_id):
            members = self.db.list_project_members(project_name)
            other_members = [m for m in members if m["id"] != user_id]
            if other_members:
                transfers.append({"project_name": project_name, "new_creator_id": other_members[0]["id"]})
            else:
                solo_projects.append(project_name)

        # Phase 2: Execute with rollback tracking (all reversible)
        transfer_snapshots: list[dict] = []  # {"project_name", "members_snapshot"}
        solo_snapshots: list[dict] = []  # {"name", "paper_dois", "members_snapshot", "staged_path"}
        deleted_projects: list[str] = []

        try:
            # 2a: Execute all transfers (snapshot members first for rollback)
            for t in transfers:
                members_snap = [
                    {"project_name": t["project_name"], "user_id": m["id"], "is_creator": m["is_creator"]}
                    for m in self.db.list_project_members(t["project_name"])
                ]
                try:
                    self.db.transfer_creator(t["project_name"], t["new_creator_id"])
                except ValueError as e:
                    from fastapi import HTTPException
                    raise HTTPException(status_code=409, detail=str(e))
                transfer_snapshots.append({"project_name": t["project_name"], "members_snapshot": members_snap})

            # 2b: For each solo project — snapshot, then reversible mutations only
            for name in solo_projects:
                paper_dois = self.pm.get_paper_dois(name)
                paper_entries = self.pm.get_papers(name)
                snapshot = [
                    {"project_name": name, "user_id": m["id"], "is_creator": m["is_creator"]}
                    for m in self.db.list_project_members(name)
                ]
                entry = {
                    "name": name,
                    "paper_dois": paper_dois,
                    "paper_entries": paper_entries,
                    "members_snapshot": snapshot,
                    "staged_path": None,
                }
                solo_snapshots.append(entry)

                self.db.delete_project_members(name)
                staged = self.pm.stage_delete(name)
                if staged is None:
                    raise RuntimeError(f"stage_delete returned None for project '{name}'")
                entry["staged_path"] = staged
                self.pm.delete_papers_metadata(name)
                deleted_projects.append(name)

            # 2c: Final pre-commit irreversible step
            self.db.delete_user(user_id)

        except Exception:
            # Rollback all solo project staging
            for s in reversed(solo_snapshots):
                try:
                    if s["staged_path"]:
                        self.pm.rollback_delete(s["name"], s["staged_path"])
                    self.db.restore_project_members(s["members_snapshot"])
                    for pe in s["paper_entries"]:
                        self.pm.add_paper(s["name"], pe)
                except Exception as rb_err:
                    logger.error("Rollback solo project %s failed: %s", s["name"], rb_err)

            # Rollback all transfers via snapshot restore
            for ts in reversed(transfer_snapshots):
                try:
                    self.db.delete_project_members(ts["project_name"])
                    self.db.restore_project_members(ts["members_snapshot"])
                except Exception as rb_err:
                    logger.error("Rollback transfer for %s failed: %s", ts["project_name"], rb_err)

            raise

        # Phase 3: Post-commit garbage collection (best-effort, irreversible)
        for s in solo_snapshots:
            cleanup_ok = True
            try:
                self.paper_service.cleanup_project_papers(
                    s["name"], paper_dois=s["paper_dois"],
                )
            except Exception as e:
                cleanup_ok = False
                logger.error("Post-commit paper cleanup for %s failed: %s", s["name"], e)
            if s["staged_path"]:
                if cleanup_ok:
                    try:
                        self.pm.commit_delete(s["staged_path"])
                    except Exception as e:
                        logger.error(
                            "Commit staged delete for %s failed (manual cleanup: rm -rf %s): %s",
                            s["name"], s["staged_path"], e,
                        )
                else:
                    logger.warning(
                        "Leaving tombstone %s to prevent stale data reattachment",
                        s["staged_path"],
                    )

        return {"deleted_user_id": user_id, "deleted_projects": deleted_projects}
