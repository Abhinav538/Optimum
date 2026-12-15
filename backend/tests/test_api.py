from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def test_health_and_config(client: TestClient) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    config = client.get("/api/config").json()
    assert config["model"]
    assert any(s["id"] == "highs" and s["available"] for s in config["solvers"])


def test_examples_and_schema(client: TestClient) -> None:
    examples = client.get("/api/examples").json()
    assert examples[0]["id"] == "product_mix"
    detail = client.get("/api/examples/product_mix").json()
    assert detail["expected"]["objective"] == 3600
    assert client.get("/api/examples/nope").status_code == 404
    schema = client.get("/api/schema/ir").json()
    assert "constraints" in schema["properties"]


def test_solve_reference(client: TestClient, product_mix_ir: dict[str, Any]) -> None:
    body = client.post("/api/solve", json={"ir": product_mix_ir}).json()
    assert body["validation"]["ok"] is True
    solution = body["solution"]
    assert solution["status"] == "optimal"
    assert solution["objective"] == 3600
    assert {v["label"]: v["value"] for v in solution["variables"]} == {"x": 60, "y": 40}
    assert body["plot"]["kind"] == "region"
    assert body["latex"]["rows"][0]["math"] == r"\max\ Z = 40x + 30y"
    assert {t["id"] for t in body["tunables"]} >= {"param:labor_hours", "param:max_units"}


def test_solve_with_slider_override(client: TestClient, product_mix_ir: dict[str, Any]) -> None:
    body = client.post(
        "/api/solve", json={"ir": product_mix_ir, "overrides": {"param:max_units": 90}}
    ).json()
    # x + y <= 90, 2x + y <= 160  ->  x = 70, y = 20, profit 2800 + 600
    assert body["solution"]["objective"] == 3400


def test_invalid_ir_returns_structured_issues(
    client: TestClient, product_mix_ir: dict[str, Any]
) -> None:
    product_mix_ir["constraints"][0]["lhs"] = "x * y"
    body = client.post("/api/solve", json={"ir": product_mix_ir}).json()
    assert body["validation"]["ok"] is False
    assert body["solution"] is None
    issue = body["validation"]["issues"][0]
    assert issue["code"] == "NONLINEAR"
    assert issue["path"] == "/constraints/0/lhs"


def test_validate_endpoint(client: TestClient, product_mix_ir: dict[str, Any]) -> None:
    body = client.post("/api/validate", json={"ir": product_mix_ir}).json()
    assert body["validation"]["ok"]
    assert body["latex"]["document"].startswith(r"\begin{aligned}")


def test_request_size_limit(client: TestClient) -> None:
    huge = {"ir": {"name": "x" * 600_000}}
    response = client.post("/api/solve", json=huge)
    assert response.status_code == 413
