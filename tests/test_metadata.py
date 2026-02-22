from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from backend.ingestion.metadata import resolve_doi


@pytest.mark.anyio
async def test_resolve_doi_returns_metadata():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "message": {
            "title": ["FLIM Analysis Methods"],
            "author": [
                {"given": "John", "family": "Smith"},
                {"given": "Alice", "family": "Doe"},
            ],
            "published-print": {"date-parts": [[2023]]},
            "container-title": ["Nature Methods"],
        }
    }

    with patch("backend.ingestion.metadata.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        meta = await resolve_doi("10.1234/test")

    assert meta["title"] == "FLIM Analysis Methods"
    assert meta["authors"] == ["Smith, John", "Doe, Alice"]
    assert meta["year"] == 2023
    assert meta["journal"] == "Nature Methods"
