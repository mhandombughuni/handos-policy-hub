import hashlib
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import CurrentIdentity, Identity

router = APIRouter(prefix="/organizations", tags=["organizations"])

OrganizationName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    ),
]
Role = Literal["owner", "admin", "member"]


class Registration(BaseModel):
    name: OrganizationName


class Organization(BaseModel):
    id: UUID
    name: str
    role: Role


class InvitationRequest(BaseModel):
    email: Email
    role: Literal["admin", "member"] = "member"


class Invitation(BaseModel):
    token: str
    expires_at: datetime


class Acceptance(BaseModel):
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


def transaction(request: Request, identity: CurrentIdentity) -> Iterator[Session]:
    # These settings reset at transaction end, including on rollback.
    with request.app.state.sessions.begin() as session:
        session.execute(
            text("SELECT set_config('handos.subject', :subject, true)"),
            {"subject": identity.subject},
        )
        yield session


Database = Annotated[Session, Depends(transaction, scope="function")]


def scope_tenant(session: Session, organization_id: UUID) -> None:
    session.execute(
        text("SELECT set_config('handos.organization', :organization, true)"),
        {"organization": str(organization_id)},
    )


def get_membership(
    session: Session, organization_id: UUID, identity: Identity
) -> Organization:
    row = (
        session.execute(
            text("""
            SELECT organizations.id, organizations.name, memberships.role
            FROM memberships
            JOIN organizations ON organizations.id = memberships.organization_id
            WHERE memberships.subject = :subject AND organizations.id = :organization
        """),
            {"subject": identity.subject, "organization": organization_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Organization not found")
    return Organization.model_validate(dict(row))


def active_organization(
    organization_id: UUID,
    identity: CurrentIdentity,
    session: Database,
) -> Organization:
    organization = get_membership(session, organization_id, identity)
    scope_tenant(session, organization.id)
    return organization


Tenant = Annotated[Organization, Depends(active_organization)]


def require_editor(organization: Tenant) -> None:
    if organization.role not in ("owner", "admin"):
        raise HTTPException(403, "Insufficient organization permissions")


@router.post("", status_code=201)
def register(
    body: Registration, identity: CurrentIdentity, session: Database
) -> Organization:
    organization = Organization(id=uuid4(), name=body.name, role="owner")
    scope_tenant(session, organization.id)
    session.execute(
        text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
        {"id": organization.id, "name": organization.name},
    )
    session.execute(
        text("""
            INSERT INTO memberships (organization_id, subject, role)
            VALUES (:organization, :subject, 'owner')
        """),
        {"organization": organization.id, "subject": identity.subject},
    )
    return organization


@router.get("")
def list_organizations(
    identity: CurrentIdentity,
    session: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Organization]:
    rows = session.execute(
        text("""
            SELECT organizations.id, organizations.name, memberships.role
            FROM memberships
            JOIN organizations ON organizations.id = memberships.organization_id
            WHERE memberships.subject = :subject
            ORDER BY organizations.name, organizations.id LIMIT :limit OFFSET :offset
        """),
        {"subject": identity.subject, "limit": limit, "offset": offset},
    ).mappings()
    return [Organization.model_validate(dict(row)) for row in rows]


@router.get("/{organization_id}")
def select_organization(organization: Tenant) -> Organization:
    return organization


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


@router.post("/{organization_id}/invitations", status_code=201)
def invite(
    body: InvitationRequest, organization: Tenant, session: Database, response: Response
) -> Invitation:
    if organization.role != "owner" and (
        organization.role != "admin" or body.role == "admin"
    ):
        raise HTTPException(403, "Insufficient organization permissions")
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=7)
    session.execute(
        text("""
            INSERT INTO invitations
                (token_hash, organization_id, email, role, expires_at)
            VALUES (:token, :organization, :email, :role, :expires)
        """),
        {
            "token": digest(token),
            "organization": organization.id,
            "email": body.email.casefold(),
            "role": body.role,
            "expires": expires_at,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return Invitation(token=token, expires_at=expires_at)


@router.post("/{organization_id}/invitations/accept")
def accept(
    organization_id: UUID,
    body: Acceptance,
    identity: CurrentIdentity,
    session: Database,
) -> Organization:
    if identity.verified_email is None:
        raise HTTPException(403, "A verified email is required")
    scope_tenant(session, organization_id)
    params = {
        "organization": organization_id,
        "token": digest(body.token),
        "email": identity.verified_email,
    }
    role = session.execute(
        text("""
            UPDATE invitations SET redeemed_at = CURRENT_TIMESTAMP
            WHERE organization_id = :organization AND token_hash = :token
              AND email = :email
              AND redeemed_at IS NULL AND expires_at > CURRENT_TIMESTAMP
            RETURNING role
        """),
        params,
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(404, "Invitation not found")
    session.execute(
        text("""
            INSERT INTO memberships (organization_id, subject, role)
            VALUES (:organization, :subject, :role)
            ON CONFLICT (organization_id, subject) DO NOTHING
        """),
        {"organization": organization_id, "subject": identity.subject, "role": role},
    )
    return get_membership(session, organization_id, identity)
