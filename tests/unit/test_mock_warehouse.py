"""Mock warehouse idempotency. This process is not the replacement ledger."""

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from mock_services.warehouse.app import create_app


def _client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(tmp_path / "fulfillments.sqlite"))


def test_same_key_returns_the_stored_attempt(tmp_path: Path):
    client = _client(tmp_path)
    body = {"idempotency_key": "replacement-one", "request_id": str(uuid.uuid4())}
    first = client.post("/fulfillments", json=body)
    second = client.post("/fulfillments", json=body)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["provider_reference"] == second.json()["provider_reference"]
    assert first.json()["status"] == "accepted"
    assert "amount" not in first.json()
    assert client.get("/stats").json()["fulfillments"] == 1


def test_same_key_with_a_different_request_is_rejected(tmp_path: Path):
    client = _client(tmp_path)
    key = "replacement-shared"
    first = str(uuid.uuid4())
    assert client.post(
        "/fulfillments", json={"idempotency_key": key, "request_id": first}
    ).status_code == 200
    conflict = client.post(
        "/fulfillments", json={"idempotency_key": key, "request_id": str(uuid.uuid4())}
    )
    assert conflict.status_code == 409
    stored = client.get(f"/fulfillments/{key}")
    assert stored.status_code == 200
    assert stored.json()["request_id"] == first


def test_error_500_does_not_store_a_row(tmp_path: Path):
    client = _client(tmp_path)
    assert client.post("/control", json={"mode": "error_500"}).status_code == 200
    key = "replacement-failed"
    created = client.post(
        "/fulfillments", json={"idempotency_key": key, "request_id": str(uuid.uuid4())}
    )
    assert created.status_code == 500
    assert client.get(f"/fulfillments/{key}").status_code == 404
    assert client.get("/stats").json()["fulfillments"] == 0
    assert client.get("/stats").json()["attempts"] == 1


def test_missing_key_is_404(tmp_path: Path):
    client = _client(tmp_path)
    assert client.get("/fulfillments/missing").status_code == 404
