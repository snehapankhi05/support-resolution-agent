"""Mock warehouse. Its SQLite file is not the replacement ledger.

Postgres records the fulfillment row. This process only remembers one attempt
per idempotency key. It does not take a payment.
"""

import asyncio
import sqlite3
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["accepted", "dispatched", "timeout_after_accept", "error_500"]
DEFAULT_STORE = Path(__file__).resolve().parent / "data" / "fulfillments.sqlite"


class FulfillmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1)
    request_id: str = Field(min_length=1)


class FulfillmentRecord(BaseModel):
    idempotency_key: str
    request_id: str
    status: str
    provider_reference: str


class ControlBody(BaseModel):
    mode: Mode
    delay_seconds: float = Field(default=0, ge=0, le=30)


class WarehouseStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fulfillments (
                idempotency_key TEXT PRIMARY KEY,
                request_id TEXT NOT NULL,
                status TEXT NOT NULL,
                provider_reference TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def get(self, idempotency_key: str) -> FulfillmentRecord | None:
        row = self._conn.execute(
            """
            SELECT idempotency_key, request_id, status, provider_reference
            FROM fulfillments WHERE idempotency_key = ?
            """,
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        return FulfillmentRecord(
            idempotency_key=row["idempotency_key"],
            request_id=row["request_id"],
            status=row["status"],
            provider_reference=row["provider_reference"],
        )

    def insert(self, body: FulfillmentBody, status: str) -> FulfillmentRecord:
        record = FulfillmentRecord(
            idempotency_key=body.idempotency_key,
            request_id=body.request_id,
            status=status,
            provider_reference=f"wh_{uuid.uuid4().hex}",
        )
        try:
            self._conn.execute(
                """
                INSERT INTO fulfillments (
                    idempotency_key, request_id, status, provider_reference
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    record.idempotency_key,
                    record.request_id,
                    record.status,
                    record.provider_reference,
                ),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            self._conn.rollback()
            raise
        return record

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM fulfillments").fetchone()[0])

    def close(self) -> None:
        self._conn.close()


def create_app(store_path: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="Mock warehouse")
    app.state.store = WarehouseStore(Path(store_path) if store_path else DEFAULT_STORE)
    app.state.mode = "accepted"
    app.state.delay_seconds = 0.0
    app.state.attempts = 0
    app.state.lock = asyncio.Lock()

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/control")
    async def control(body: ControlBody) -> dict:
        async with app.state.lock:
            app.state.mode = body.mode
            app.state.delay_seconds = body.delay_seconds
        return {"mode": body.mode, "delay_seconds": body.delay_seconds}

    @app.get("/stats")
    async def stats() -> dict:
        async with app.state.lock:
            return {"attempts": app.state.attempts, "fulfillments": app.state.store.count()}

    @app.get("/fulfillments/{idempotency_key}")
    async def get_fulfillment(idempotency_key: str) -> FulfillmentRecord:
        async with app.state.lock:
            found = app.state.store.get(idempotency_key)
        if found is None:
            raise HTTPException(status_code=404, detail="fulfillment not found")
        return found

    @app.post("/fulfillments")
    async def create_fulfillment(body: FulfillmentBody) -> FulfillmentRecord:
        async with app.state.lock:
            existing = _existing_or_conflict(app.state.store, body)
            if existing is not None:
                return existing
            mode = app.state.mode
            delay = app.state.delay_seconds
            if mode == "error_500":
                app.state.attempts += 1
                raise HTTPException(status_code=500, detail="mock warehouse failure")
            stored_status = "dispatched" if mode == "dispatched" else "accepted"
            record = app.state.store.insert(body, stored_status)
            app.state.attempts += 1
        if mode == "timeout_after_accept" and delay > 0:
            await asyncio.sleep(delay)
        return record

    return app


def _existing_or_conflict(store: WarehouseStore, body: FulfillmentBody) -> FulfillmentRecord | None:
    existing = store.get(body.idempotency_key)
    if existing is None:
        return None
    if existing.request_id != body.request_id:
        raise HTTPException(
            status_code=409, detail="idempotency key reused with a different request"
        )
    return existing
