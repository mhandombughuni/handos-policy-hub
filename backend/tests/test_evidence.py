import os
from decimal import Decimal
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.config import Settings
from app.main import create_app


def test_program_indicators_and_observations(signed_token):
    url = os.getenv("HANDOS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated database and restricted runtime role are required")
    app = create_app(
        Settings(
            database_url=SecretStr(url),
            oidc_issuer=ISSUER,
            oidc_audience=AUDIENCE,
            oidc_jwks_url=f"{ISSUER}/jwks",
        )
    )
    owner, outsider, reader = [f"synthetic-{uuid4()}" for _ in range(3)]

    def auth(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    with TestClient(app) as client:

        def register(subject):
            response = client.post(
                "/api/v1/organizations",
                headers=auth(subject),
                json={"name": "Test NGO"},
            )
            assert response.status_code == 201
            return f"/api/v1/organizations/{response.json()['id']}"

        org, other = register(owner), register(outsider)
        invite = client.post(
            f"{org}/invitations",
            headers=auth(owner),
            json={"email": f"{reader}@example.org"},
        )
        assert invite.status_code == 201
        assert (
            client.post(
                f"{org}/invitations/accept",
                headers=auth(reader),
                json={"token": invite.json()["token"]},
            ).status_code
            == 200
        )

        programs = f"{org}/programs"
        created = client.post(
            programs, headers=auth(owner), json={"name": "School meals"}
        )
        assert created.status_code == 201
        program_id = created.json()["id"]
        assert client.get(programs, headers=auth(reader)).json() == [created.json()]
        assert (
            client.post(
                programs, headers=auth(reader), json={"name": "Unauthorized"}
            ).status_code
            == 403
        )

        indicators = f"{programs}/{program_id}/indicators"
        body = {
            "name": "School attendance",
            "result_level": "outcome",
            "unit": "percent",
            "baseline": "76.125",
            "target": "90",
        }
        assert (
            client.post(
                indicators, headers=auth(owner), json={**body, "result_level": "causal"}
            ).status_code
            == 422
        )
        response = client.post(indicators, headers=auth(owner), json=body)
        assert response.status_code == 201
        indicator_id = response.json()["id"]
        assert (
            client.get(f"{indicators}?result_level=output", headers=auth(reader)).json()
            == []
        )
        listed = client.get(f"{indicators}?result_level=outcome", headers=auth(reader))
        assert Decimal(listed.json()[0]["baseline"]) == Decimal("76.125")
        assert (
            client.get(
                f"{other}/programs/{program_id}/indicators", headers=auth(outsider)
            ).status_code
            == 404
        )

        observations = f"{indicators}/{indicator_id}/observations"
        record = {
            "observed_on": "2026-10-01",
            "value": "82.123456",
            "source": "Synthetic attendance register, October",
        }
        assert (
            client.post(
                observations,
                headers=auth(owner),
                json={**record, "value": "82.1234567"},
            ).status_code
            == 422
        )
        assert (
            client.post(observations, headers=auth(owner), json=record).status_code
            == 201
        )
        assert (
            client.post(
                observations, headers=auth(owner), json={**record, "value": "83"}
            ).status_code
            == 409
        )
        assert client.get(observations, headers=auth(reader)).json() == [record]

        with app.state.engine.begin() as connection:
            connection.execute(
                text("""
                SELECT set_config('handos.organization', :org, true),
                       set_config('handos.subject', :subject, true)
            """),
                {"org": org.rsplit("/", 1)[1], "subject": outsider},
            )
            assert (
                connection.scalar(text("SELECT count(*) FROM indicator_observations"))
                == 0
            )
