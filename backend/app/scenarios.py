from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints

from app.tenancy import Tenant

router = APIRouter(
    prefix="/organizations/{organization_id}/scenarios", tags=["scenarios"]
)

# Keep 20-year totals within the exact integer range of common JSON clients.
MinorUnits = Annotated[int, Field(strict=True, ge=0, le=100_000_000_000_000)]


class AnnualAssumption(BaseModel):
    baseline_funding: MinorUnits
    planned_cost: MinorUnits
    reduction_bps: Annotated[int, Field(strict=True, ge=0, le=10_000)]


class FundingScenario(BaseModel):
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    years: Annotated[list[AnnualAssumption], Field(min_length=1, max_length=20)]


class FundingBalance(BaseModel):
    baseline_funding: int
    scenario_funding: int
    planned_cost: int
    baseline_gap: int
    scenario_gap: int


class AnnualBalance(FundingBalance):
    year: int


class FundingProjection(BaseModel):
    currency: str
    years: list[AnnualBalance]
    totals: FundingBalance


def project_funding(scenario: FundingScenario) -> FundingProjection:
    years = []
    for year, assumption in enumerate(scenario.years, start=1):
        # Round remaining funding to the nearest minor unit, with half rounded up.
        scenario_funding = (
            assumption.baseline_funding * (10_000 - assumption.reduction_bps) + 5_000
        ) // 10_000
        years.append(
            AnnualBalance(
                year=year,
                baseline_funding=assumption.baseline_funding,
                scenario_funding=scenario_funding,
                planned_cost=assumption.planned_cost,
                baseline_gap=max(
                    0, assumption.planned_cost - assumption.baseline_funding
                ),
                scenario_gap=max(0, assumption.planned_cost - scenario_funding),
            )
        )

    return FundingProjection(
        currency=scenario.currency,
        years=years,
        totals=FundingBalance(
            baseline_funding=sum(row.baseline_funding for row in years),
            scenario_funding=sum(row.scenario_funding for row in years),
            planned_cost=sum(row.planned_cost for row in years),
            baseline_gap=sum(row.baseline_gap for row in years),
            scenario_gap=sum(row.scenario_gap for row in years),
        ),
    )


@router.post("/funding-disruption")
def calculate_funding_disruption(
    body: FundingScenario, _organization: Tenant
) -> FundingProjection:
    return project_funding(body)
