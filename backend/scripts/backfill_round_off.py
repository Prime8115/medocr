"""Fill in the round-off on invoices read before it was a header field.

Only bills still waiting for review, and only the round-off: it is read
from the stored PDF exactly as a new scan reads it, and given the sign its
own figures prove. Approved or sent bills are left as they were reviewed -
changing one would block its next Send as "changed after delivery". Bills
that print no single round-off stay blank. Prints counts only, never values.

Run from backend/:
    python -m scripts.backfill_round_off            # dry run: what would change
    python -m scripts.backfill_round_off --apply    # write it
"""
import argparse
import copy
import io
import logging

from app.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.services.ocr.invoice_checks import sign_round_off
from app.services.ocr.invoice_header import extract_round_off
from app.services.storage import storage

PENDING = ("needs_review",)


def round_off_for(doc: Document) -> str | None:
    """The round-off a scan today would read from this document's PDF."""
    import pdfplumber

    if not doc.image_ref or not doc.image_ref.lower().endswith(".pdf"):
        return None
    data = storage.load(doc.image_ref)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    return extract_round_off(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the round-off (default: dry run)")
    args = parser.parse_args()
    logging.disable(logging.WARNING)

    counts = {"checked": 0, "filled": 0, "none_printed": 0, "unreadable": 0}
    with SessionLocal() as db:
        docs = (db.query(Document)
                .filter(Document.doc_type == "invoice", Document.status.in_(PENDING))
                .yield_per(50))
        for doc in docs:
            payload = doc.payload if isinstance(doc.payload, dict) else {}
            invoice = ((payload.get("fields") or {}).get("invoice") or {})
            if (invoice.get("round_off") or {}).get("value") not in (None, ""):
                continue
            counts["checked"] += 1
            try:
                value = round_off_for(doc)
            except Exception:  # noqa: BLE001 - a missing or damaged file is skipped
                counts["unreadable"] += 1
                continue
            if value is None:
                counts["none_printed"] += 1
                continue
            counts["filled"] += 1
            if args.apply:
                updated = copy.deepcopy(payload)
                updated["fields"]["invoice"]["round_off"] = {"value": value, "confidence": 0.9}
                sign_round_off(updated["fields"])
                doc.payload = updated
                db.add(AuditLog(shop_id=doc.shop_id, actor_id=None, action="document.round_off_backfilled",
                                target=doc.id, detail={"source": "server_cli"}))
        if args.apply:
            db.commit()
    mode = "Filled" if args.apply else "Would fill"
    print(f"Invoices waiting for review without a round-off: {counts['checked']}. "
          f"{mode}: {counts['filled']}. Print none: {counts['none_printed']}. "
          f"Unreadable: {counts['unreadable']}.")


if __name__ == "__main__":
    main()
