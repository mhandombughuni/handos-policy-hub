from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    subject: str
    verified_email: str | None


class TokenVerifier:
    def __init__(self, settings: Settings) -> None:
        self.issuer = settings.oidc_issuer
        self.audience = settings.oidc_audience
        endpoint = settings.oidc_jwks_url
        if any((self.issuer, self.audience, endpoint)):
            if not self.issuer or not self.audience or not endpoint:
                raise ValueError("Configure issuer, audience and JWKS URL together")
            if not endpoint.startswith("https://") or not self.issuer.startswith(
                "https://"
            ):
                raise ValueError("OIDC endpoints must use HTTPS")
        self.keys = jwt.PyJWKClient(endpoint, timeout=3) if endpoint else None

    def verify(self, token: str) -> Identity:
        if self.keys is None:
            raise HTTPException(503, "Identity provider unavailable")
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["sub", "iss", "aud", "exp"]},
            )
        except jwt.PyJWKClientConnectionError:
            raise HTTPException(503, "Identity provider unavailable") from None
        except jwt.PyJWTError:
            raise unauthorized() from None
        subject = claims["sub"]
        if not subject or len(subject) > 255:
            raise unauthorized()
        email = claims.get("email")
        if claims.get("email_verified") is True and isinstance(email, str):
            return Identity(subject, email.strip().casefold())
        return Identity(subject, None)


def unauthorized() -> HTTPException:
    return HTTPException(
        401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"}
    )


def authenticate(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> Identity:
    if credentials is None:
        raise unauthorized()
    verifier: TokenVerifier = request.app.state.token_verifier
    return verifier.verify(credentials.credentials)


CurrentIdentity = Annotated[Identity, Depends(authenticate)]
