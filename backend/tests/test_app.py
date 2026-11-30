import os

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.config import Settings
from app.main import create_app


def test_public_contract_and_database_outage() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+psycopg://local:fixture@127.0.0.1:1/fixture")
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/api/v1/").json()["api_version"] == "v1"
        assert client.get("/openapi.json").json()["paths"]["/ready"]
        missing = client.get("/missing")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "http_error"
        readiness = client.get("/ready")
        assert readiness.status_code == 503
        assert readiness.json()["error"]["code"] == "database_unavailable"


def test_migrated_postgres_readiness() -> None:
    url = os.getenv("HANDOS_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "HANDOS_TEST_DATABASE_URL must point to a migrated disposable PostgreSQL DB"
        )
    app = create_app(Settings(database_url=SecretStr(url)))
    with TestClient(app) as client:
        assert client.get("/ready").json() == {"status": "ready"}
        with app.state.engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT '[1,2]'::vector <-> '[1,2]'::vector"))
                == 0
            )
