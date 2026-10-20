"""RFC-003: `CalComClient` contra HTTP mockeado (`httpx.MockTransport`) —
NUNCA contra `api.cal.com` real (no existe cuenta todavía, ver docstring de
`infrastructure/calcom/calcom_client.py`). Se prueba la lógica PROPIA del
cliente (construcción de URL/headers/payload, mapeo de errores, reintentos),
no el contrato exacto de Cal.com (ese es el gap documentado y explícito).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest

from domain.errors import CalComError
from domain.value_objects import DateRange, TimeSlot
from infrastructure.calcom.calcom_client import CalComClient, CalComServiceMapping

_NOW = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)


class _FakeIdResolver:
    def __init__(self, mapping: dict) -> None:
        self._mapping = mapping

    async def resolve_service(self, service_id):
        return self._mapping[service_id]


def _client_with_handler(handler, id_resolver) -> CalComClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport)
    return CalComClient(api_key="test-key", id_resolver=id_resolver, http_client=http_client)


async def test_list_slots_parses_grouped_by_date_response() -> None:
    service_id, staff_id = uuid4(), uuid4()
    resolver = _FakeIdResolver({service_id: CalComServiceMapping("42", 30)})

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/slots"
        assert request.url.params["eventTypeId"] == "42"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert request.headers["cal-api-version"]
        return httpx.Response(
            200,
            json={
                "data": {
                    "2026-11-01": [
                        {"time": "2026-11-01T14:00:00.000Z"},
                        {"time": "2026-11-01T15:00:00.000Z"},
                    ]
                }
            },
        )

    client = _client_with_handler(handler, resolver)
    slots = await client.list_slots(
        service_id, staff_id, DateRange(_NOW, _NOW + timedelta(days=1))
    )
    assert slots == [
        TimeSlot(
            staff_id=staff_id,
            starts_at=datetime(2026, 11, 1, 14, 0, tzinfo=timezone.utc),
            ends_at=datetime(2026, 11, 1, 14, 30, tzinfo=timezone.utc),
        ),
        TimeSlot(
            staff_id=staff_id,
            starts_at=datetime(2026, 11, 1, 15, 0, tzinfo=timezone.utc),
            ends_at=datetime(2026, 11, 1, 15, 30, tzinfo=timezone.utc),
        ),
    ]


async def test_create_booking_returns_booking_result_with_metadata() -> None:
    service_id, staff_id = uuid4(), uuid4()
    resolver = _FakeIdResolver({service_id: CalComServiceMapping("42", 30)})
    slot = TimeSlot(
        staff_id=staff_id,
        starts_at=datetime(2026, 11, 1, 14, 0, tzinfo=timezone.utc),
        ends_at=datetime(2026, 11, 1, 14, 30, tzinfo=timezone.utc),
    )
    metadata = {"idempotency_key": "abc"}
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/bookings"
        body = json.loads(request.content)
        captured["body"] = body
        return httpx.Response(200, json={"data": {"uid": "booking-uid-1", "status": "accepted"}})

    client = _client_with_handler(handler, resolver)
    result = await client.create_booking(
        service_id, staff_id, slot, "Juanita Pérez", "+573001234567", metadata
    )

    assert result.booking_uid == "booking-uid-1"
    assert result.status == "accepted"
    assert result.metadata == metadata
    # Email sintético determinístico a partir del teléfono (ver docstring).
    assert captured["body"]["attendee"]["email"] == "wa-573001234567@quickcita.invalid"
    assert captured["body"]["metadata"] == metadata


async def test_create_booking_without_uid_raises_calcom_error() -> None:
    service_id, staff_id = uuid4(), uuid4()
    resolver = _FakeIdResolver({service_id: CalComServiceMapping("42", 30)})
    slot = TimeSlot(
        staff_id=staff_id,
        starts_at=_NOW,
        ends_at=_NOW + timedelta(minutes=30),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"status": "accepted"}})

    client = _client_with_handler(handler, resolver)
    with pytest.raises(CalComError):
        await client.create_booking(service_id, staff_id, slot, "X", "+573000000000", {})


async def test_cancel_booking_posts_to_cancel_endpoint() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        return httpx.Response(200, json={"status": "cancelled"})

    client = _client_with_handler(handler, _FakeIdResolver({}))
    await client.cancel_booking("booking-uid-1")
    assert requested_paths == ["/v2/bookings/booking-uid-1/cancel"]


async def test_find_booking_by_metadata_filters_client_side() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "uid": "no-match",
                        "status": "accepted",
                        "startTime": "2026-11-01T10:00:00.000Z",
                        "endTime": "2026-11-01T10:30:00.000Z",
                        "metadata": {"idempotency_key": "other"},
                    },
                    {
                        "uid": "match-1",
                        "status": "accepted",
                        "startTime": "2026-11-01T14:00:00.000Z",
                        "endTime": "2026-11-01T14:30:00.000Z",
                        "metadata": {"idempotency_key": "abc"},
                    },
                ]
            },
        )

    client = _client_with_handler(handler, _FakeIdResolver({}))
    result = await client.find_booking_by_metadata({"idempotency_key": "abc"})
    assert result is not None
    assert result.booking_uid == "match-1"


async def test_find_booking_by_metadata_returns_none_when_no_match() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    client = _client_with_handler(handler, _FakeIdResolver({}))
    result = await client.find_booking_by_metadata({"idempotency_key": "does-not-exist"})
    assert result is None


async def test_4xx_response_raises_calcom_error_with_status_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "event type not found"})

    client = _client_with_handler(handler, _FakeIdResolver({}))
    with pytest.raises(CalComError) as exc_info:
        await client.cancel_booking("nope")
    assert exc_info.value.status_code == 404


async def test_5xx_is_retried_then_succeeds() -> None:
    call_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(200, json={"status": "cancelled"})

    client = _client_with_handler(handler, _FakeIdResolver({}))
    await client.cancel_booking("booking-uid-1")
    assert call_count["n"] == 2


async def test_5xx_exhausts_retries_and_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    client = _client_with_handler(handler, _FakeIdResolver({}))
    with pytest.raises(CalComError):
        await client.cancel_booking("booking-uid-1")


def test_client_requires_non_empty_api_key() -> None:
    with pytest.raises(CalComError):
        CalComClient(api_key="", id_resolver=_FakeIdResolver({}))
