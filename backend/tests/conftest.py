import pytest


@pytest.fixture(autouse=True)
def no_database_url_from_environment(monkeypatch):
    """A DATABASE_URL in the developer's shell must never send test rows to a real database."""
    monkeypatch.setattr("agentdesk.__main__.DATABASE_URL", None)
