"""Warehouse boundary. Fulfillment calls this only after the local row commits."""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote

import httpx

WAREHOUSE_STATUSES = frozenset({"accepted", "dispatched", "failed"})


class WarehouseUnavailable(Exception):
    """The warehouse call did not return a usable record.

    ``ambiguous`` is true when the warehouse may already have stored the attempt.
    A definite HTTP 500 before a stored record is not ambiguous.
    """

    def __init__(self, message: str, *, ambiguous: bool) -> None:
        super().__init__(message)
        self.ambiguous = ambiguous


class WarehousePayloadConflict(Exception):
    """The idempotency key already belongs to a different replacement request."""


@dataclass(frozen=True)
class WarehouseRecord:
    """One warehouse result. There is no amount."""

    status: str
    request_id: str
    provider_reference: str | None = None


class WarehouseProvider(Protocol):
    def lookup(self, *, idempotency_key: str) -> WarehouseRecord | None:
        """Return the stored attempt. None means the warehouse confirmed it has none."""

    def create(self, *, idempotency_key: str, request_id: str) -> WarehouseRecord:
        """Send one attempt. The same idempotency key must be reused."""


class HttpWarehouse:
    """POST /fulfillments on the mock warehouse. This client does not refund."""

    def __init__(self, base_url: str, client: httpx.Client | None = None, timeout: float = 5.0):
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def lookup(self, *, idempotency_key: str) -> WarehouseRecord | None:
        try:
            response = self._client.get(f"/fulfillments/{quote(idempotency_key, safe='')}")
        except httpx.TimeoutException as exc:
            raise WarehouseUnavailable("warehouse lookup timed out", ambiguous=True) from exc
        except httpx.HTTPError as exc:
            raise WarehouseUnavailable("warehouse lookup failed", ambiguous=True) from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 500:
            raise WarehouseUnavailable(
                f"warehouse lookup status {response.status_code}", ambiguous=True
            )
        return _record(response, ambiguous=True)

    def create(self, *, idempotency_key: str, request_id: str) -> WarehouseRecord:
        body = {"idempotency_key": idempotency_key, "request_id": request_id}
        try:
            response = self._client.post("/fulfillments", json=body)
        except httpx.TimeoutException as exc:
            raise WarehouseUnavailable("warehouse request timed out", ambiguous=True) from exc
        except httpx.HTTPError as exc:
            raise WarehouseUnavailable("warehouse request failed", ambiguous=True) from exc
        if response.status_code == 409:
            raise WarehousePayloadConflict("idempotency key reused with a different request")
        if response.status_code >= 500:
            raise WarehouseUnavailable(
                f"warehouse status {response.status_code}", ambiguous=False
            )
        record = _record(response, ambiguous=True)
        if record.request_id != request_id:
            raise WarehouseUnavailable("warehouse response did not match the request", ambiguous=True)
        return record


def _record(response: httpx.Response, *, ambiguous: bool) -> WarehouseRecord:
    try:
        payload = response.json()
    except ValueError as exc:
        raise WarehouseUnavailable("warehouse returned no JSON", ambiguous=ambiguous) from exc
    status = payload.get("status")
    request_id = payload.get("request_id")
    reference = payload.get("provider_reference")
    if status not in WAREHOUSE_STATUSES or not isinstance(request_id, str):
        raise WarehouseUnavailable("warehouse returned an unusable record", ambiguous=ambiguous)
    if reference is not None and not isinstance(reference, str):
        raise WarehouseUnavailable("warehouse reference was not a string", ambiguous=ambiguous)
    if "amount" in payload or "amount_minor" in payload:
        raise WarehouseUnavailable("warehouse returned an amount", ambiguous=ambiguous)
    return WarehouseRecord(status=status, request_id=request_id, provider_reference=reference)
