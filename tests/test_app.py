import pytest

pytest.importorskip("psycopg2")

from app import create_app  # noqa: E402


def test_app_creation():
    app = create_app({"SECRET_KEY": "test"})

    assert app is not None
    assert app.config["SECRET_KEY"] == "test"


def test_app_requires_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError):
        create_app()


def test_index_page():
    app = create_app({"SECRET_KEY": "test"})
    client = app.test_client()

    response = client.get("/")

    assert response.status_code == 200
