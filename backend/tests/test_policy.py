import os
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app


def test_policy_register_filters_and_isolation(signed_token):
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

    root = "/api/v1/organizations"
    payload = {
        "title": "Synthetic regulation",
        "jurisdiction": "Example country",
        "published_on": "2026-10-01",
        "source_url": "https://example.org/policy",
        "summary": "Synthetic note for testing.",
    }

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
        collection = f"{org}/policy-developments"
        assert (
            client.post(collection, headers=auth(reader), json=payload).status_code
            == 403
        )
        created = client.post(collection, headers=auth(owner), json=payload)
        assert created.status_code == 201
        record = created.json()
        assert client.get(
            collection,
            headers=auth(reader),
            params={"jurisdiction": "EXAMPLE COUNTRY", "published_from": "2026-10-01"},
        ).json() == [record]
        assert (
            client.get(
                collection,
                headers=auth(reader),
                params={"published_through": "2026-09-30"},
            ).json()
            == []
        )
        assert (
            client.get(
                f"{collection}/{record['id']}",
                headers=auth(reader),
            ).json()
            == record
        )
        assert (
            client.get(
                f"{other}/policy-developments/{record['id']}",
                headers=auth(outsider),
            ).status_code
            == 404
        )
