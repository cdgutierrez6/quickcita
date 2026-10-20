"""RFC-009: `application/appointments_service.py` — codificación/decodificación
del cursor de paginación, pura (sin DB). La query (`build_appointments_query`)
se prueba contra Postgres real en
`tests/integration/test_admin_appointments.py` (el invariante que importa de
verdad — orden/paginación correctos — solo se puede confirmar contra datos
reales, no reconstruyendo el SQL a mano aquí)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from application.appointments_service import InvalidCursorError, decode_cursor, encode_cursor


def test_roundtrip_preserves_starts_at_and_id() -> None:
    starts_at = datetime(2026, 11, 3, 14, 30, tzinfo=timezone.utc)
    appointment_id = uuid4()

    cursor = encode_cursor(starts_at, appointment_id)
    decoded_starts_at, decoded_id = decode_cursor(cursor)

    assert decoded_starts_at == starts_at
    assert decoded_id == appointment_id


def test_decode_rejects_garbage_cursor() -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor("esto-no-es-un-cursor-valido")


def test_decode_rejects_cursor_with_malformed_uuid() -> None:
    import base64

    raw = "2026-11-03T14:30:00+00:00|no-es-un-uuid"
    cursor = base64.urlsafe_b64encode(raw.encode()).decode()

    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor)
