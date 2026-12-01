from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text

from app.sources import SourceUrl
from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/policy-developments", tags=["policy"]
)
Jurisdiction = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$"
    ),
]


class DevelopmentInput(BaseModel):
    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$"
        ),
    ]
    jurisdiction: Jurisdiction
    published_on: date
    source_url: SourceUrl
    summary: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$"
        ),
    ]


class Development(DevelopmentInput):
    id: UUID


@router.post("", status_code=201, dependencies=[Depends(require_editor)])
def create_development(
    body: DevelopmentInput,
    organization: Tenant,
    session: Database,
) -> Development:
    record = Development(id=uuid4(), **body.model_dump())
    session.execute(
        text("""
        INSERT INTO policy_developments
            (organization_id, id, title, jurisdiction, published_on,
             source_url, summary)
        VALUES (:org, :id, :title, :jurisdiction, :published_on, :source_url, :summary)
    """),
        {
            "org": organization.id,
            **record.model_dump(),
            "source_url": str(body.source_url),
        },
    )
    return record


@router.get("")
def list_developments(
    organization: Tenant,
    session: Database,
    jurisdiction: Annotated[Jurisdiction | None, Query()] = None,
    published_from: date | None = None,
    published_through: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Development]:
    if published_from and published_through and published_from > published_through:
        raise HTTPException(422, "Publication range must be in chronological order")
    rows = session.execute(
        text("""
        SELECT id, title, jurisdiction, published_on, source_url, summary
        FROM policy_developments
        WHERE organization_id = :org
          AND (CAST(:jurisdiction AS text) IS NULL
               OR lower(jurisdiction) = lower(:jurisdiction))
          AND (CAST(:published_from AS date) IS NULL OR published_on >= :published_from)
          AND (CAST(:published_through AS date) IS NULL
               OR published_on <= :published_through)
        ORDER BY published_on DESC, id
        LIMIT :limit OFFSET :offset
    """),
        {
            "org": organization.id,
            "jurisdiction": jurisdiction,
            "published_from": published_from,
            "published_through": published_through,
            "limit": limit,
            "offset": offset,
        },
    ).mappings()
    return [Development.model_validate(row) for row in rows]


@router.get("/{development_id}")
def read_development(
    development_id: UUID,
    organization: Tenant,
    session: Database,
) -> Development:
    row = (
        session.execute(
            text("""
        SELECT id, title, jurisdiction, published_on, source_url, summary
        FROM policy_developments WHERE organization_id = :org AND id = :id
    """),
            {"org": organization.id, "id": development_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Policy development not found")
    return Development.model_validate(row)
