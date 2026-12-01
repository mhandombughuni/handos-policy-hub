from collections.abc import Iterator
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import CurrentIdentity
from app.tenancy import Database, Tenant, require_editor

public = APIRouter(prefix="/public/briefs", tags=["public policy"])
editorial = APIRouter(
    prefix="/organizations/{organization_id}",
    tags=["publications"],
    dependencies=[Depends(require_editor)],
)


class BriefSummary(BaseModel):
    id: UUID
    title: str
    published_at: datetime


class Brief(BriefSummary):
    content: str


def anonymous_session(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as session:
        yield session


PublicDatabase = Annotated[Session, Depends(anonymous_session, scope="function")]


@public.get("")
def list_briefs(
    session: PublicDatabase,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[BriefSummary]:
    rows = session.execute(
        text("""
        SELECT id, title, published_at FROM publications
        WHERE withdrawn_at IS NULL
        ORDER BY published_at DESC, id LIMIT :limit OFFSET :offset
    """),
        {"limit": limit, "offset": offset},
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [BriefSummary.model_validate(row) for row in rows]


@public.get("/{brief_id}")
def read_brief(brief_id: UUID, session: PublicDatabase, response: Response) -> Brief:
    row = (
        session.execute(
            text("""
        SELECT id, title, content, published_at FROM publications
        WHERE id = :id AND withdrawn_at IS NULL
    """),
            {"id": brief_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Brief not found")
    response.headers["Cache-Control"] = "no-store"
    return Brief.model_validate(row)


@editorial.post("/review-drafts/{draft_id}/publication", status_code=201)
def publish(
    draft_id: UUID,
    organization: Tenant,
    session: Database,
    identity: CurrentIdentity,
) -> Brief:
    scope = {"org": organization.id, "draft": draft_id}
    ready = session.scalar(
        text("""
        SELECT 1 FROM review_drafts d
        JOIN review_decisions r
            ON r.organization_id = d.organization_id AND r.draft_id = d.id
        WHERE d.organization_id = :org AND d.id = :draft
          AND d.purpose = 'public' AND r.outcome = 'approved'
    """),
        scope,
    )
    if ready is None:
        raise HTTPException(404, "Approved public draft not found")
    row = (
        session.execute(
            text("""
        INSERT INTO publications
            (id, organization_id, draft_id, title, content, published_by)
        SELECT :id, organization_id, id, title, content, :subject FROM review_drafts
        WHERE organization_id = :org AND id = :draft
        ON CONFLICT (organization_id, draft_id) DO NOTHING
        RETURNING id, title, content, published_at
    """),
            {**scope, "id": uuid4(), "subject": identity.subject},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(409, "This draft already has a publication")
    return Brief.model_validate(row)


@editorial.delete("/publications/{brief_id}", status_code=204, response_class=Response)
def withdraw(
    brief_id: UUID,
    organization: Tenant,
    session: Database,
    identity: CurrentIdentity,
) -> Response:
    withdrawn = session.scalar(
        text("""
        UPDATE publications
        SET withdrawn_at = CURRENT_TIMESTAMP, withdrawn_by = :subject
        WHERE organization_id = :org AND id = :id AND withdrawn_at IS NULL
        RETURNING id
    """),
        {"org": organization.id, "id": brief_id, "subject": identity.subject},
    )
    if withdrawn is None:
        raise HTTPException(404, "Active publication not found")
    return Response(status_code=204)
