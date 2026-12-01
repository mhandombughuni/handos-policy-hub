import os
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app


def test_review_requires_independent_authorized_reviewer(signed_token):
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
    owner, admin, member, outsider = [f"synthetic-{uuid4()}" for _ in range(4)]

    def auth(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    with TestClient(app) as client:
        base = "/api/v1/organizations"
        org = client.post(base, headers=auth(owner), json={"name": "Test NGO"})
        assert org.status_code == 201
        root = f"{base}/{org.json()['id']}"
        for subject, role in ((admin, "admin"), (member, "member")):
            invite = client.post(
                f"{root}/invitations",
                headers=auth(owner),
                json={"email": f"{subject}@example.org", "role": role},
            )
            assert invite.status_code == 201
            assert (
                client.post(
                    f"{root}/invitations/accept",
                    headers=auth(subject),
                    json={"token": invite.json()["token"]},
                ).status_code
                == 200
            )

        collection = f"{root}/review-drafts"
        created = client.post(
            collection,
            headers=auth(owner),
            json={"title": "Synthetic budget note", "content": "Draft narrative"},
        )
        assert created.status_code == 201
        assert created.json()["decision"] is None
        path = f"{collection}/{created.json()['id']}"
        body = {"outcome": "approved", "reason": "Checked all assumptions"}
        assert (
            client.post(f"{path}/decision", headers=auth(owner), json=body).status_code
            == 403
        )
        assert (
            client.post(f"{path}/decision", headers=auth(member), json=body).status_code
            == 403
        )
        assert client.get(path, headers=auth(outsider)).status_code == 404
        approved = client.post(f"{path}/decision", headers=auth(admin), json=body)
        assert approved.status_code == 201
        assert approved.json()["decided_by"] == admin
        assert (
            client.post(
                f"{path}/decision",
                headers=auth(admin),
                json={**body, "outcome": "rejected"},
            ).status_code
            == 409
        )
        assert (
            client.get(path, headers=auth(member)).json()["decision"] == approved.json()
        )
        summary = client.get(collection, headers=auth(member)).json()[0]
        assert summary["outcome"] == "approved"
        assert "content" not in summary
