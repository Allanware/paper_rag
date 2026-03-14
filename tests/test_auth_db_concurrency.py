import subprocess
import sys
import textwrap
import time

from backend.auth.database import AuthDB


_WORKER_SCRIPT = textwrap.dedent("""
from pathlib import Path
import sys
import time

from backend.auth.database import AuthDB

try:
    start_at = float(sys.argv[4])
    delay = start_at - time.time()
    if delay > 0:
        time.sleep(delay)
    db = AuthDB(Path(sys.argv[1]))
    db.seed_admin(sys.argv[2], sys.argv[3])
    print("ok")
except Exception as exc:
    print(f"{type(exc).__name__}: {exc}")
""")


def _run_process_workers(args_list):
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WORKER_SCRIPT, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for args in args_list
    ]
    results = []
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=20)
        results.append((proc.returncode, stdout.strip(), stderr.strip()))
    return results


class TestAuthDBProcessSafety:
    def test_concurrent_first_start_seed_admin_succeeds(self, tmp_path):
        """Fresh multi-worker startup should not fail on users.db init/admin seeding."""
        db_path = tmp_path / "users.db"
        start_at = time.time() + 0.5

        results = _run_process_workers(
            [(str(db_path), "admin", "pw", str(start_at))] * 12,
        )

        assert all(returncode == 0 and stdout == "ok" for returncode, stdout, _ in results), results

        db = AuthDB(db_path)
        users = [u for u in db.list_all_users() if u["username"] == "admin"]
        assert len(users) == 1
        assert users[0]["is_admin"] is True
