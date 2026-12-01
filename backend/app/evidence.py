from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/programs", tags=["evidence"]
)
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]+$"
    ),
]
ResultLevel = Literal["input", "activity", "output", "outcome", "impact"]
Measure = Annotated[
    Decimal, Field(max_digits=20, decimal_places=6, allow_inf_nan=False)
]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2147483647)]
WRITE = [Depends(require_editor)]


class ProgramInput(BaseModel):
    name: Name


class Program(ProgramInput):
    id: UUID


class IndicatorInput(BaseModel):
    name: Name
    result_level: ResultLevel
    unit: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$"
        ),
    ]
    baseline: Measure | None = None
    target: Measure | None = None


class Indicator(IndicatorInput):
    id: UUID


class Observation(BaseModel):
    observed_on: date
    value: Measure
    source: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
        ),
    ]


def program_scope(
    program_id: UUID, organization: Tenant, session: Database
) -> dict[str, UUID]:
    scope = {"org": organization.id, "program": program_id}
    exists = session.scalar(
        text("""
        SELECT 1 FROM programs WHERE organization_id = :org AND id = :program
    """),
        scope,
    )
    if exists is None:
        raise HTTPException(404, "Program not found")
    return scope


ProgramScope = Annotated[dict[str, UUID], Depends(program_scope)]


def indicator_scope(
    indicator_id: UUID,
    scope: ProgramScope,
    session: Database,
) -> dict[str, UUID]:
    scope = {**scope, "indicator": indicator_id}
    exists = session.scalar(
        text("""
        SELECT 1 FROM indicators
        WHERE organization_id = :org AND program_id = :program AND id = :indicator
    """),
        scope,
    )
    if exists is None:
        raise HTTPException(404, "Indicator not found")
    return scope


IndicatorScope = Annotated[dict[str, UUID], Depends(indicator_scope)]


@router.post("", status_code=201, dependencies=WRITE)
def create_program(
    body: ProgramInput, organization: Tenant, session: Database
) -> Program:
    program = Program(id=uuid4(), name=body.name)
    session.execute(
        text("""
        INSERT INTO programs (organization_id, id, name) VALUES (:org, :id, :name)
    """),
        {"org": organization.id, **program.model_dump()},
    )
    return program


@router.get("")
def list_programs(
    organization: Tenant,
    session: Database,
    limit: Limit = 25,
    offset: Offset = 0,
) -> list[Program]:
    rows = session.execute(
        text("""
        SELECT id, name FROM programs WHERE organization_id = :org
        ORDER BY name, id LIMIT :limit OFFSET :offset
    """),
        {"org": organization.id, "limit": limit, "offset": offset},
    ).mappings()
    return [Program.model_validate(row) for row in rows]


@router.post("/{program_id}/indicators", status_code=201, dependencies=WRITE)
def create_indicator(
    body: IndicatorInput,
    scope: ProgramScope,
    session: Database,
) -> Indicator:
    indicator = Indicator(id=uuid4(), **body.model_dump())
    session.execute(
        text("""
        INSERT INTO indicators
            (organization_id, program_id, id, name, result_level,
             unit, baseline, target)
        VALUES (:org, :program, :id, :name, :result_level, :unit, :baseline, :target)
    """),
        {**scope, **indicator.model_dump()},
    )
    return indicator


@router.get("/{program_id}/indicators")
def list_indicators(
    scope: ProgramScope,
    session: Database,
    limit: Limit = 25,
    offset: Offset = 0,
    result_level: ResultLevel | None = None,
) -> list[Indicator]:
    rows = session.execute(
        text("""
        SELECT id, name, result_level, unit, baseline, target FROM indicators
        WHERE organization_id = :org AND program_id = :program
          AND (CAST(:level AS text) IS NULL OR result_level = :level)
        ORDER BY name, id LIMIT :limit OFFSET :offset
    """),
        {**scope, "level": result_level, "limit": limit, "offset": offset},
    ).mappings()
    return [Indicator.model_validate(row) for row in rows]


@router.post(
    "/{program_id}/indicators/{indicator_id}/observations",
    status_code=201,
    dependencies=WRITE,
)
def create_observation(
    body: Observation,
    scope: IndicatorScope,
    session: Database,
) -> Observation:
    inserted = session.scalar(
        text("""
        INSERT INTO indicator_observations
            (organization_id, program_id, indicator_id, observed_on, value, source)
        VALUES (:org, :program, :indicator, :observed_on, :value, :source)
        ON CONFLICT (organization_id, program_id, indicator_id, observed_on) DO NOTHING
        RETURNING observed_on
    """),
        {**scope, **body.model_dump()},
    )
    if inserted is None:
        raise HTTPException(409, "An observation already exists for this date")
    return body


@router.get("/{program_id}/indicators/{indicator_id}/observations")
def list_observations(
    scope: IndicatorScope,
    session: Database,
    limit: Limit = 25,
    offset: Offset = 0,
) -> list[Observation]:
    rows = session.execute(
        text("""
        SELECT observed_on, value, source FROM indicator_observations
        WHERE organization_id = :org AND program_id = :program
          AND indicator_id = :indicator
        ORDER BY observed_on DESC LIMIT :limit OFFSET :offset
    """),
        {**scope, "limit": limit, "offset": offset},
    ).mappings()
    return [Observation.model_validate(row) for row in rows]
