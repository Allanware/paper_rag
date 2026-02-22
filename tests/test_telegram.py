from backend.telegram.bot import create_bot


def test_bot_creates_without_error():
    """Smoke test: bot creation doesn't crash."""
    import backend.config
    backend.config.settings.telegram_bot_token = "fake:token"
    bot = create_bot()
    assert bot is not None
