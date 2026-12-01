from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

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
