import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.auth import TokenVerifier
from app.config import Settings
from app.main import create_app

ISSUER = "https://issuer.example"
AUDIENCE = "handos-api"


@pytest.fixture
def signed_token(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda *_: jwt.PyJWK.from_json(
            jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())
        ),
    )

    def issue(subject, **overrides):
        return jwt.encode(
            {
                "sub": subject,
                "iss": ISSUER,
                "aud": AUDIENCE,
                "exp": datetime.now(UTC) + timedelta(minutes=5),
                "email": f"{subject}@example.org",
                "email_verified": True,
                **overrides,
            },
            key,
            algorithm="RS256",
        )

    return issue


def test_tokens_require_issuer_audience_and_freshness(signed_token):
    verifier = TokenVerifier(
        Settings(
            database_url=SecretStr("postgresql+psycopg://unused"),
            oidc_issuer=ISSUER,
            oidc_audience=AUDIENCE,
            oidc_jwks_url=f"{ISSUER}/jwks",
        )
    )
    assert verifier.verify(signed_token("owner")).verified_email == "owner@example.org"
    assert (
        verifier.verify(signed_token("owner", email_verified=False)).verified_email
        is None
    )
    for overrides in ({"iss": "https://other.example"}, {"aud": "other"}, {"exp": 0}):
        with pytest.raises(HTTPException) as exc:
            verifier.verify(signed_token("owner", **overrides))
        assert exc.value.status_code == 401


def test_organization_isolation_and_invitation_redemption(signed_token):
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
    owner_subject = f"owner-{uuid4()}"
    member_subject = f"member-{uuid4()}"
    stranger_subject = f"stranger-{uuid4()}"

    def auth(subject, **claims):
        return {"Authorization": f"Bearer {signed_token(subject, **claims)}"}

    owner, member, stranger = map(
        auth, (owner_subject, member_subject, stranger_subject)
    )
    root = "/api/v1/organizations"
    with TestClient(app) as client:
        assert client.get(root).status_code == 401
        first = client.post(root, json={"name": "First NGO"}, headers=owner)
        second = client.post(root, json={"name": "Second NGO"}, headers=stranger)
        assert first.status_code == second.status_code == 201
        first_id, second_id = first.json()["id"], second.json()["id"]
        assert client.get(f"{root}/{second_id}", headers=owner).status_code == 404
        assert client.get(root, headers=member).json() == []

        invitations = f"{root}/{first_id}/invitations"
        invite = client.post(
            invitations, headers=owner, json={"email": f"{member_subject}@example.org"}
        )
        assert invite.status_code == 201
        token_body = {"token": invite.json()["token"]}
        assert (
            client.post(
                f"{invitations}/accept", headers=stranger, json=token_body
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"{invitations}/accept",
                headers=auth(member_subject, email_verified=False),
                json=token_body,
            ).status_code
            == 403
        )
        accepted = client.post(f"{invitations}/accept", headers=member, json=token_body)
        assert accepted.status_code == 200
        assert accepted.json()["role"] == "member"
        assert (
            client.post(
                f"{invitations}/accept", headers=member, json=token_body
            ).status_code
            == 404
        )
        assert (
            client.post(
                invitations, headers=member, json={"email": "another@example.org"}
            ).status_code
            == 403
        )
        assert [org["id"] for org in client.get(root, headers=member).json()] == [
            first_id
        ]
        assert client.get(f"{root}/{first_id}", headers=member).status_code == 200
        assert client.get(f"{root}/{second_id}", headers=member).status_code == 404

        with app.state.engine.begin() as connection:
            assert connection.scalar(text("SELECT count(*) FROM organizations")) == 0
            connection.execute(
                text("SELECT set_config('handos.subject', :subject, true)"),
                {"subject": member_subject},
            )
            ids = connection.execute(text("SELECT id FROM organizations")).scalars()
            assert [str(organization_id) for organization_id in ids] == [first_id]
            assert connection.scalar(text("SELECT count(*) FROM invitations")) == 0
