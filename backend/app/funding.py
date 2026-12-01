from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, HttpUrl, StringConstraints, field_validator
from sqlalchemy import text

from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/funding-opportunities", tags=["funding"]
)
Status = Literal["watching", "reviewing", "archived"]
WRITE = [Depends(require_editor)]


class OpportunityInput(BaseModel):
    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$"
        ),
    ]
    funder: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]+$"
        ),
    ]
    source_url: HttpUrl
    deadline: date | None = None
    status: Status = "watching"

    @field_validator("source_url")
    @classmethod
    def validate_source(cls, url: HttpUrl) -> HttpUrl:
        if (
            url.scheme != "https"
            or url.username is not None
            or url.password is not None
        ):
            raise ValueError("Use an HTTPS source URL without URL user information")
        if len(str(url)) > 2048:
            raise ValueError("Source URL must be at most 2048 characters")
        return url


class Opportunity(OpportunityInput):
    id: UUID
    created_at: datetime


@router.post("", status_code=201, dependencies=WRITE)
def create_opportunity(
    body: OpportunityInput,
    organization: Tenant,
    session: Database,
) -> Opportunity:
    row = (
        session.execute(
            text("""
            INSERT INTO funding_opportunities
                (organization_id, id, title, funder, source_url, deadline, status)
            VALUES (:org, :id, :title, :funder, :source_url, :deadline, :status)
            RETURNING id, title, funder, source_url, deadline, status, created_at
        """),
            {
                **body.model_dump(),
                "source_url": str(body.source_url),
                "org": organization.id,
                "id": uuid4(),
            },
        )
        .mappings()
        .one()
    )
    return Opportunity.model_validate(row)


@router.get("")
def list_opportunities(
    organization: Tenant,
    session: Database,
    status: Status | None = None,
    deadline_from: date | None = None,
    deadline_through: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Opportunity]:
    if deadline_from and deadline_through and deadline_from > deadline_through:
        raise HTTPException(422, "Deadline range must be in chronological order")
    rows = session.execute(
        text("""
            SELECT id, title, funder, source_url, deadline, status, created_at
            FROM funding_opportunities
            WHERE organization_id = :org
              AND (CAST(:status AS text) IS NULL OR status = :status)
              AND (CAST(:deadline_from AS date) IS NULL OR deadline >= :deadline_from)
              AND (
                  CAST(:deadline_through AS date) IS NULL
                  OR deadline <= :deadline_through
              )
            ORDER BY deadline ASC NULLS LAST, id
            LIMIT :limit OFFSET :offset
        """),
        {
            "org": organization.id,
            "status": status,
            "deadline_from": deadline_from,
            "deadline_through": deadline_through,
            "limit": limit,
            "offset": offset,
        },
    ).mappings()
    return [Opportunity.model_validate(row) for row in rows]


@router.get("/{opportunity_id}")
def read_opportunity(
    opportunity_id: UUID,
    organization: Tenant,
    session: Database,
) -> Opportunity:
    row = (
        session.execute(
            text("""
            SELECT id, title, funder, source_url, deadline, status, created_at
            FROM funding_opportunities WHERE organization_id = :org AND id = :id
        """),
            {"org": organization.id, "id": opportunity_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Funding opportunity not found")
    return Opportunity.model_validate(row)


@router.put("/{opportunity_id}", dependencies=WRITE)
def replace_opportunity(
    opportunity_id: UUID,
    body: OpportunityInput,
    organization: Tenant,
    session: Database,
) -> Opportunity:
    row = (
        session.execute(
            text("""
            UPDATE funding_opportunities
            SET title = :title, funder = :funder, source_url = :source_url,
                deadline = :deadline, status = :status
            WHERE organization_id = :org AND id = :id
            RETURNING id, title, funder, source_url, deadline, status, created_at
        """),
            {
                **body.model_dump(),
                "source_url": str(body.source_url),
                "org": organization.id,
                "id": opportunity_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Funding opportunity not found")
    return Opportunity.model_validate(row)
