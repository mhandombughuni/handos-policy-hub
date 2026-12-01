from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text

from app.auth import CurrentIdentity
from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/review-drafts", tags=["governance"]
)


DraftPurpose = Literal["internal", "public"]


class DraftInput(BaseModel):
    purpose: DraftPurpose = "internal"
    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=200,
            pattern=r"^[^\x00]+$",
        ),
    ]
    content: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=12000,
            pattern=r"^[^\x00]+$",
        ),
    ]


class DecisionInput(BaseModel):
    outcome: Literal["approved", "rejected"]
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=2000,
            pattern=r"^[^\x00]+$",
        ),
    ]


class Decision(DecisionInput):
    decided_by: str
    decided_at: datetime


class DraftSummary(BaseModel):
    id: UUID
    purpose: DraftPurpose
    title: str
    submitted_by: str
    submitted_at: datetime
    outcome: Literal["approved", "rejected"] | None = None


class Draft(DraftSummary):
    content: str
    decision: Decision | None = None


@router.post("", status_code=201)
def submit(
    body: DraftInput,
    organization: Tenant,
    identity: CurrentIdentity,
    session: Database,
) -> Draft:
    draft_id = uuid4()
    submitted_at = session.execute(
        text("""
        INSERT INTO review_drafts
            (organization_id, id, title, content, submitted_by, purpose)
        VALUES (:org, :id, :title, :content, :subject, :purpose)
        RETURNING submitted_at
    """),
        {
            "org": organization.id,
            "id": draft_id,
            "subject": identity.subject,
            **body.model_dump(),
        },
    ).scalar_one()
    return Draft(
        id=draft_id,
        submitted_by=identity.subject,
        submitted_at=submitted_at,
        **body.model_dump(),
    )


@router.get("")
def list_drafts(
    organization: Tenant,
    session: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[DraftSummary]:
    rows = session.execute(
        text("""
        SELECT d.id, d.title, d.submitted_by, d.submitted_at, d.purpose, r.outcome
        FROM review_drafts d
        LEFT JOIN review_decisions r
            ON r.organization_id = d.organization_id AND r.draft_id = d.id
        WHERE d.organization_id = :org
        ORDER BY d.submitted_at DESC, d.id LIMIT :limit OFFSET :offset
    """),
        {"org": organization.id, "limit": limit, "offset": offset},
    ).mappings()
    return [DraftSummary.model_validate(row) for row in rows]


@router.get("/{draft_id}")
def read_draft(draft_id: UUID, organization: Tenant, session: Database) -> Draft:
    row = (
        session.execute(
            text("""
        SELECT d.id, d.title, d.content, d.submitted_by, d.submitted_at, d.purpose,
               r.outcome, r.reason, r.decided_by, r.decided_at
        FROM review_drafts d
        LEFT JOIN review_decisions r
            ON r.organization_id = d.organization_id AND r.draft_id = d.id
        WHERE d.organization_id = :org AND d.id = :id
    """),
            {"org": organization.id, "id": draft_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Draft not found")
    decision = Decision.model_validate(row) if row["outcome"] is not None else None
    return Draft.model_validate({**row, "decision": decision})


@router.post(
    "/{draft_id}/decision", status_code=201, dependencies=[Depends(require_editor)]
)
def decide(
    draft_id: UUID,
    body: DecisionInput,
    organization: Tenant,
    identity: CurrentIdentity,
    session: Database,
) -> Decision:
    scope = {"org": organization.id, "id": draft_id}
    submitter = session.scalar(
        text("""
        SELECT submitted_by FROM review_drafts WHERE organization_id = :org AND id = :id
    """),
        scope,
    )
    if submitter is None:
        raise HTTPException(404, "Draft not found")
    if submitter == identity.subject:
        raise HTTPException(403, "The submitter cannot review their own draft")
    decided_at = session.scalar(
        text("""
        INSERT INTO review_decisions
            (organization_id, draft_id, outcome, reason, decided_by)
        VALUES (:org, :id, :outcome, :reason, :subject)
        ON CONFLICT (organization_id, draft_id) DO NOTHING
        RETURNING decided_at
    """),
        {**scope, **body.model_dump(), "subject": identity.subject},
    )
    if decided_at is None:
        raise HTTPException(409, "The draft already has a decision")
    return Decision(
        decided_by=identity.subject, decided_at=decided_at, **body.model_dump()
    )
