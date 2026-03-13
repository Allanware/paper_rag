import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_tests(tmp_path, monkeypatch):
    """Each test gets its own data directory and fresh singletons."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")

    import backend.config
    backend.config.settings = backend.config.Settings(
        data_dir=data_dir,
        telegram_bot_token="",
        jwt_secret="test-secret",
    )

    from backend.ingestion import dependencies
    dependencies.reset()

    # Disable rate limiting during tests
    from backend.rate_limit import limiter
    limiter.enabled = False

    yield

    limiter.enabled = True
    dependencies.reset()
