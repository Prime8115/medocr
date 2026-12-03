"""The round-off backfill touches only invoices still waiting for review."""
from io import BytesIO

import pytest

from app.models.document import Document
from app.models.shop import Shop
from scripts import backfill_round_off


def _pdf(text: str) -> bytes:
    pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas

    buf = BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(text.split("\n")):
        c.drawString(40, 800 - 14 * i, line)
    c.save()
    return buf.getvalue()


def test_only_pending_invoices_gain_a_round_off(db_session, monkeypatch, capsys, tmp_path):
    files = {}

    class Store:
        def load(self, ref):
            return files[ref]

    monkeypatch.setattr(backfill_round_off, "storage", Store())
    monkeypatch.setattr(backfill_round_off, "SessionLocal", db_session)
    files["a.pdf"] = _pdf("Taxable 100.00\nRound Off -0.36\nNet Amount 117.00")
    files["b.pdf"] = _pdf("Total 50.00")
    payload = lambda: {"fields": {"invoice": {"total_amount": {"value": "117.00"}}}, "meta": {}}  # noqa: E731
    with db_session() as db:
        shop = Shop(name="S")
        db.add(shop)
        db.flush()
        pending = Document(shop_id=shop.id, doc_type="invoice", status="needs_review", image_ref="a.pdf", payload=payload())
        approved = Document(shop_id=shop.id, doc_type="invoice", status="approved", image_ref="a.pdf", payload=payload())
        blank = Document(shop_id=shop.id, doc_type="invoice", status="needs_review", image_ref="b.pdf", payload=payload())
        db.add_all([pending, approved, blank])
        db.commit()
        ids = pending.id, approved.id, blank.id

    monkeypatch.setattr("sys.argv", ["backfill"])
    backfill_round_off.main()
    assert "Would fill: 1" in capsys.readouterr().out
    with db_session() as db:
        assert "round_off" not in db.get(Document, ids[0]).payload["fields"]["invoice"]

    monkeypatch.setattr("sys.argv", ["backfill", "--apply"])
    backfill_round_off.main()
    assert "Filled: 1. Print none: 1." in capsys.readouterr().out
    with db_session() as db:
        assert db.get(Document, ids[0]).payload["fields"]["invoice"]["round_off"]["value"] == "-0.36"
        assert "round_off" not in db.get(Document, ids[1]).payload["fields"]["invoice"]
        assert "round_off" not in db.get(Document, ids[2]).payload["fields"]["invoice"]
