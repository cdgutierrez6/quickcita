"""`StubMessagingProvider` (RFC-006 bloqueado): nunca toca una API real,
pero SÍ persiste de verdad en un archivo `.jsonl` lo que habría enviado —
se prueba esa persistencia real (no un mock), igual que el resto del
proyecto prueba invariantes frágiles contra el comportamiento real."""

from __future__ import annotations

import json
from pathlib import Path

from infrastructure.whatsapp.stub_messaging_provider import StubMessagingProvider


async def test_send_text_persists_a_json_line(tmp_path: Path) -> None:
    provider = StubMessagingProvider(log_path=tmp_path / "outbox.jsonl")
    message_id = await provider.send_text("+573001234567", "Hola, tu cita quedó confirmada.")

    lines = (tmp_path / "outbox.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["kind"] == "text"
    assert record["to"] == "+573001234567"
    assert record["provider_message_id"] == message_id
    assert message_id.startswith("stub-")


async def test_send_buttons_persists_options() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "outbox.jsonl"
        provider = StubMessagingProvider(log_path=log_path)
        await provider.send_buttons(
            "+573001234567", "¿Confirmas?", [("yes", "Sí"), ("no", "No")]
        )
        record = json.loads(log_path.read_text(encoding="utf-8").strip())
        assert record["kind"] == "buttons"
        assert record["options"] == [["yes", "Sí"], ["no", "No"]]


async def test_multiple_sends_append_multiple_lines(tmp_path: Path) -> None:
    provider = StubMessagingProvider(log_path=tmp_path / "outbox.jsonl")
    await provider.send_text("+573001111111", "primero")
    await provider.send_template("+573002222222", "recordatorio_cita", {"x": "y"})

    lines = (tmp_path / "outbox.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["kind"] == "template"


async def test_each_send_gets_a_unique_provider_message_id(tmp_path: Path) -> None:
    provider = StubMessagingProvider(log_path=tmp_path / "outbox.jsonl")
    first_id = await provider.send_text("+573001111111", "a")
    second_id = await provider.send_text("+573001111111", "b")
    assert first_id != second_id
