from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import backend.config
from backend.ingestion.router import upload_pdf
from backend.paper_service import PaperService


class ChunkedOnlyUpload:
    """Fake upload that rejects unbounded reads.

    Future-safe behavior is to read in bounded chunks and stop once the size
    limit is exceeded. Calling read() without a size argument models the current
    unbounded allocation path.

    ``total_bytes`` controls how much data the fake upload produces. Data is
    returned in chunks of whatever ``size`` the caller requests.
    """

    def __init__(self, filename: str = "large.pdf", total_bytes: int = 1537):
        self.filename = filename
        self._remaining = total_bytes
        self.read_sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size == -1:
            raise AssertionError("upload handler must not read the entire file into memory at once")
        if self._remaining <= 0:
            return b""
        n = min(size, self._remaining)
        self._remaining -= n
        return b"x" * n


@pytest.mark.anyio
async def test_upload_pdf_rejects_oversize_without_unbounded_read(tmp_path):
    file = ChunkedOnlyUpload()

    mock_ingest = AsyncMock()

    service = PaperService(store=MagicMock(), log=MagicMock(), catalog=MagicMock(), pm=MagicMock(), auth_db=MagicMock())
    with patch.object(backend.config.settings, "data_dir", Path(tmp_path)), \
         patch("backend.ingestion.router.MAX_UPLOAD_BYTES", 1024), \
         patch("backend.ingestion.router.get_paper_service", return_value=service), \
         patch.object(PaperService, "ingest_and_route", mock_ingest):
        with pytest.raises(HTTPException) as excinfo:
            await upload_pdf(
                file=file,
                project=None,
                core=False,
                force=False,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

    assert excinfo.value.status_code == 413
    assert file.read_sizes
    assert all(size != -1 for size in file.read_sizes), file.read_sizes
    mock_ingest.assert_not_awaited()
