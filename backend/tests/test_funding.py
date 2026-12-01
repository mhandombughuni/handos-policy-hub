import os
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.config import Settings
from app.main import create_app


def test_funding_tracking_filters_and_isolation(signed_token):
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
    owner, outsider, member = [f"synthetic-{uuid4()}" for _ in range(3)]

    def auth(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    root = "/api/v1/organizations"
    with TestClient(app) as client:

        def register(subject):
            response = client.post(
                root, headers=auth(subject), json={"name": "Test NGO"}
            )
            assert response.status_code == 201
            return f"{root}/{response.json()['id']}"

        org, other = register(owner), register(outsider)
        invite = client.post(
            f"{org}/invitations",
            headers=auth(owner),
            json={"email": f"{member}@example.org"},
        )
        assert invite.status_code == 201
        assert (
            client.post(
                f"{org}/invitations/accept",
                headers=auth(member),
                json={"token": invite.json()["token"]},
            ).status_code
            == 200
        )

        collection = f"{org}/funding-opportunities"
        payload = {
            "title": "School meal program grants",
            "funder": "Synthetic Donor",
            "source_url": "https://example.org/grants/1",
            "deadline": "2027-03-15",
        }
        for invalid_url in ("http://example.org/a", "https://user:pass@example.org"):
            assert (
                client.post(
                    collection,
                    headers=auth(owner),
                    json={**payload, "source_url": invalid_url},
                ).status_code
                == 422
            )
        created = client.post(collection, headers=auth(owner), json=payload)
        assert created.status_code == 201
        record = created.json()
        assert record["status"] == "watching"
        path = f"{collection}/{record['id']}"
        assert client.get(path, headers=auth(member)).json() == record
        assert client.put(path, headers=auth(member), json=payload).status_code == 403
        other_path = f"{other}/funding-opportunities/{record['id']}"
        assert client.get(other_path, headers=auth(outsider)).status_code == 404
        assert (
            client.put(other_path, headers=auth(outsider), json=payload).status_code
            == 404
        )

        updated = client.put(
            path, headers=auth(owner), json={**payload, "status": "reviewing"}
        )
        assert updated.status_code == 200
        assert updated.json()["created_at"] == record["created_at"]
        assert (
            client.post(
                collection, headers=auth(owner), json={**payload, "deadline": None}
            ).status_code
            == 201
        )
        assert client.get(collection, headers=auth(member)).json()[0] == updated.json()
        found = client.get(
            collection,
            headers=auth(member),
            params={
                "deadline_from": payload["deadline"],
                "deadline_through": payload["deadline"],
            },
        )
        assert found.json() == [updated.json()]
        assert (
            client.get(
                collection, headers=auth(member), params={"status": "archived"}
            ).json()
            == []
        )
        assert (
            client.get(
                collection,
                headers=auth(member),
                params={
                    "deadline_from": "2027-05-01",
                    "deadline_through": "2027-04-01",
                },
            ).status_code
            == 422
        )

        with app.state.engine.begin() as connection:
            connection.execute(
                text("""
                SELECT set_config('handos.organization', :org, true),
                       set_config('handos.subject', :subject, true)
            """),
                {"org": org.rsplit("/", 1)[1], "subject": outsider},
            )
            assert (
                connection.scalar(text("SELECT count(*) FROM funding_opportunities"))
                == 0
            )
