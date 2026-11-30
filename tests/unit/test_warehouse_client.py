"""HTTP warehouse client. A 500 is not the same as a timeout."""

import uuid

import httpx
import pytest

from app.services.warehouse import HttpWarehouse, WarehouseUnavailable


def test_create_500_is_not_ambiguous():
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(500, json={"detail": "down"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://warehouse")
    warehouse = HttpWarehouse("http://warehouse", client=client)
    with pytest.raises(WarehouseUnavailable) as caught:
        warehouse.create(idempotency_key="replacement-k", request_id=str(uuid.uuid4()))
    assert caught.value.ambiguous is False


def test_create_timeout_is_ambiguous():
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        raise httpx.ReadTimeout("slow")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://warehouse")
    warehouse = HttpWarehouse("http://warehouse", client=client)
    with pytest.raises(WarehouseUnavailable) as caught:
        warehouse.create(idempotency_key="replacement-k", request_id=str(uuid.uuid4()))
    assert caught.value.ambiguous is True


def test_lookup_404_means_no_record():
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(404, json={"detail": "missing"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://warehouse")
    warehouse = HttpWarehouse("http://warehouse", client=client)
    assert warehouse.lookup(idempotency_key="replacement-k") is None
