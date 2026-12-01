import os
from uuid import uuid4

import pytest
from conftest import AUDIENCE, ISSUER
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.main import create_app
from app.scenarios import FundingScenario, project_funding


def test_funding_projection_rounding_and_yearly_gaps():
    scenario = FundingScenario(
        currency="USD",
        years=[
            {"baseline_funding": 101, "planned_cost": 90, "reduction_bps": 5000},
            {"baseline_funding": 200, "planned_cost": 100, "reduction_bps": 0},
            {"baseline_funding": 110, "planned_cost": 120, "reduction_bps": 10000},
        ],
    )
    projection = project_funding(scenario)
    assert [year.scenario_funding for year in projection.years] == [51, 200, 0]
    assert projection.totals.model_dump() == {
        "baseline_funding": 411,
        "scenario_funding": 251,
        "planned_cost": 310,
        "baseline_gap": 10,
        "scenario_gap": 159,
    }


@pytest.mark.parametrize(
    "invalid",
    [
        {"reduction_bps": 10_001},
        {"planned_cost": -1},
        {"baseline_funding": 1.5},
        {"planned_cost": True},
    ],
)
def test_invalid_assumptions(invalid):
    assumption = {"baseline_funding": 10, "planned_cost": 10, "reduction_bps": 0}
    with pytest.raises(ValidationError):
        FundingScenario(currency="USD", years=[{**assumption, **invalid}])


def test_funding_scenario_requires_tenant_membership(signed_token):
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
    member = {"Authorization": f"Bearer {signed_token(f'synthetic-{uuid4()}')}"}
    outsider = {"Authorization": f"Bearer {signed_token(f'synthetic-{uuid4()}')}"}

    with TestClient(app) as client:
        org = client.post(
            "/api/v1/organizations", headers=member, json={"name": "Test NGO"}
        )
        assert org.status_code == 201
        org_id = org.json()["id"]
        path = f"/api/v1/organizations/{org_id}/scenarios/funding-disruption"
        body = {
            "currency": "USD",
            "years": [
                {"baseline_funding": 100, "planned_cost": 95, "reduction_bps": 1000}
            ],
        }
        response = client.post(path, headers=member, json=body)
        assert response.status_code == 200
        assert response.json()["totals"]["scenario_gap"] == 5
        assert client.post(path, headers=outsider, json=body).status_code == 404
