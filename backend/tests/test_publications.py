import os
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app


def test_publication_requires_approval_and_explicit_publish(signed_token):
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
    owner, admin = [f"synthetic-{uuid4()}" for _ in range(2)]

    def auth(subject):
        return {"Authorization": f"Bearer {signed_token(subject)}"}

    with TestClient(app) as client:
        base = "/api/v1/organizations"
        org = client.post(base, headers=auth(owner), json={"name": "Test NGO"})
        assert org.status_code == 201
        root = f"{base}/{org.json()['id']}"
        invite = client.post(
            f"{root}/invitations",
            headers=auth(owner),
            json={"email": f"{admin}@example.org", "role": "admin"},
        )
        assert invite.status_code == 201
        assert (
            client.post(
                f"{root}/invitations/accept",
                headers=auth(admin),
                json={"token": invite.json()["token"]},
            ).status_code
            == 200
        )
        content = "Synthetic narrative for the public publication test."
        title = f"Synthetic brief {uuid4()}"
        public = "/api/v1/public/briefs"

        def submit(purpose):
            response = client.post(
                f"{root}/review-drafts",
                headers=auth(owner),
                json={"title": title, "content": content, "purpose": purpose},
            )
            assert response.status_code == 201
            return f"{root}/review-drafts/{response.json()['id']}"

        def approve(draft):
            response = client.post(
                f"{draft}/decision",
                headers=auth(admin),
                json={"outcome": "approved", "reason": "Publication review completed"},
            )
            assert response.status_code == 201

        internal = submit("internal")
        approve(internal)
        assert (
            client.post(f"{internal}/publication", headers=auth(owner)).status_code
            == 404
        )
        draft = submit("public")
        assert (
            client.post(f"{draft}/publication", headers=auth(owner)).status_code == 404
        )
        approve(draft)
        assert title not in [record["title"] for record in client.get(public).json()]
        published = client.post(f"{draft}/publication", headers=auth(owner))
        assert published.status_code == 201
        brief = published.json()
        assert set(brief) == {"id", "title", "content", "published_at"}
        assert client.get(f"{public}/{brief['id']}").json() == brief
        assert title in [record["title"] for record in client.get(public).json()]
        assert (
            client.post(f"{draft}/publication", headers=auth(owner)).status_code == 409
        )

        assert (
            client.delete(
                f"{root}/publications/{brief['id']}",
                headers=auth(owner),
            ).status_code
            == 204
        )
        assert client.get(f"{public}/{brief['id']}").status_code == 404
        assert title not in [record["title"] for record in client.get(public).json()]
