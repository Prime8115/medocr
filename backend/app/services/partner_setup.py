"""What a partner sets up in its portal: business types, the documents each
one scans, and the fields each document returns (models/partner_portal.py).

A document's field mapping is complete: the partner API returns the mapped
fields, in their order, and nothing else.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.field_config import DETAIL, HEADER, MANDATORY, OPTIONAL
from app.models.field_training import FieldTraining, FieldTrainingSample
from app.models.hierarchy import SoftwareProduct
from app.models.partner import Partner
from app.models.partner_portal import DocumentFieldMapping, PartnerBusinessType, PartnerDocument
from app.services import field_config, partner_fields


class SetupError(ValueError):
    """A change refused, in words to show the person."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def next_number(db: Session, model) -> int:
    return (db.query(func.max(model.number)).scalar() or 0) + 1


def clean_name(value, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise SetupError(f"{what} needs a name.")
    if len(text) > 100:
        raise SetupError("A name is at most 100 characters.")
    return text


def clean_code(value, longest: int) -> str:
    text = re.sub(r"\s+", "_", str(value or "").strip().upper())
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", text) or len(text) > longest:
        raise SetupError(f"A code uses letters, digits, '_' or '-', up to {longest} characters.")
    return text


# --- business types ----------------------------------------------------------------------

def business_types(db: Session, partner_id: str) -> List[PartnerBusinessType]:
    return (db.query(PartnerBusinessType).filter(PartnerBusinessType.partner_id == partner_id)
            .order_by(PartnerBusinessType.id).all())


def business_type_views(db: Session, partner_id: str) -> List[dict]:
    rows = business_types(db, partner_id)
    ids = [b.id for b in rows] or [0]
    documents = dict(db.query(PartnerDocument.business_type_id, func.count(PartnerDocument.id))
                     .filter(PartnerDocument.business_type_id.in_(ids))
                     .group_by(PartnerDocument.business_type_id).all())
    software = dict(db.query(SoftwareProduct.business_type_id, func.count(SoftwareProduct.id))
                    .filter(SoftwareProduct.business_type_id.in_(ids))
                    .group_by(SoftwareProduct.business_type_id).all())
    return [{"id": b.id, "code": b.code, "name": b.name, "is_active": bool(b.is_active),
             "documents": documents.get(b.id, 0), "software": software.get(b.id, 0)} for b in rows]


def business_type(db: Session, partner_id: str, type_id: int) -> PartnerBusinessType:
    row = db.get(PartnerBusinessType, type_id)
    if row is None or row.partner_id != partner_id:
        raise SetupError("Business type not found.", 404)
    return row


def _free_name(db: Session, partner_id: str, name: str, but: Optional[int] = None) -> None:
    for other in business_types(db, partner_id):
        if other.id != but and other.name.lower() == name.lower():
            raise SetupError(f"There is already a business type named {other.name}.", 409)


def add_business_type(db: Session, partner_id: str, name: str, code: str) -> PartnerBusinessType:
    name, code = clean_name(name, "A business type"), clean_code(code, 10)
    _free_name(db, partner_id, name)
    if any(b.code == code for b in business_types(db, partner_id)):
        raise SetupError(f"There is already a business type with code {code}.", 409)
    row = PartnerBusinessType(partner_id=partner_id, name=name, code=code, is_active=True)
    db.add(row)
    db.flush()
    return row


def change_business_type(db: Session, row: PartnerBusinessType, values: dict) -> PartnerBusinessType:
    if values.get("code") and clean_code(values["code"], 10) != row.code:
        raise SetupError("A business type's code cannot change; the API uses it.")
    if "name" in values:
        name = clean_name(values["name"], "A business type")
        _free_name(db, row.partner_id, name, but=row.id)
        row.name = name
    if values.get("is_active") is not None:
        row.is_active = bool(values["is_active"])
    db.flush()
    return row


def delete_business_type(db: Session, row: PartnerBusinessType) -> None:
    used = (db.query(PartnerDocument.id).filter(PartnerDocument.business_type_id == row.id).first()
            or db.query(SoftwareProduct.id).filter(SoftwareProduct.business_type_id == row.id).first())
    if used:
        raise SetupError(f"{row.name} is in use. Deactivate it instead.", 409)
    db.delete(row)
    db.flush()


# --- documents ---------------------------------------------------------------------------

def documents(db: Session, partner_id: str, type_id: Optional[int] = None) -> List[PartnerDocument]:
    q = (db.query(PartnerDocument)
         .join(PartnerBusinessType, PartnerBusinessType.id == PartnerDocument.business_type_id)
         .filter(PartnerBusinessType.partner_id == partner_id))
    if type_id is not None:
        q = q.filter(PartnerDocument.business_type_id == type_id)
    return q.order_by(PartnerDocument.id).all()


def document_views(db: Session, partner_id: str, type_id: Optional[int] = None) -> List[dict]:
    types = {b.id: b for b in business_types(db, partner_id)}
    rows = documents(db, partner_id, type_id)
    mapped: Dict[int, list] = {}
    for m in db.query(DocumentFieldMapping).filter(
            DocumentFieldMapping.document_id.in_([d.id for d in rows] or [0])):
        mapped.setdefault(m.document_id, []).append(m)
    return [document_view(d, types[d.business_type_id], mapped.get(d.id, [])) for d in rows]


def document_view(d: PartnerDocument, b: PartnerBusinessType, mapped: list) -> dict:
    return {"id": d.id, "code": d.code, "name": d.name, "business_type_id": b.id, "business_type": b.name,
            "business_type_code": b.code, "confidence_threshold": d.confidence_threshold,
            "max_rechecks": d.max_rechecks, "issued_by_client": bool(d.issued_by_client),
            "is_active": bool(d.is_active), "fields": len(mapped),
            "mandatory_fields": sum(1 for m in mapped if m.mandatory)}


def document(db: Session, partner_id: str, document_id: int) -> PartnerDocument:
    row = db.get(PartnerDocument, document_id)
    if row is None or db.get(PartnerBusinessType, row.business_type_id).partner_id != partner_id:
        raise SetupError("Document not found.", 404)
    return row


def _apply_document(row: PartnerDocument, values: dict) -> None:
    if "name" in values:
        row.name = clean_name(values["name"], "A document")
    if values.get("confidence_threshold") is not None:
        threshold = float(values["confidence_threshold"])
        if not 1 <= threshold <= 100:
            raise SetupError("The confidence threshold is a percent from 1 to 100.")
        row.confidence_threshold = threshold
    if values.get("max_rechecks") is not None:
        limit = int(values["max_rechecks"])
        if not 0 <= limit <= 10:
            raise SetupError("Rechecks allowed is a number from 0 to 10.")
        row.max_rechecks = limit
    if values.get("issued_by_client") is not None:
        row.issued_by_client = bool(values["issued_by_client"])
    if values.get("is_active") is not None:
        row.is_active = bool(values["is_active"])


def add_document(db: Session, b: PartnerBusinessType, values: dict) -> PartnerDocument:
    code = clean_code(values.get("code"), 30)
    if db.query(PartnerDocument.id).filter(PartnerDocument.business_type_id == b.id,
                                           PartnerDocument.code == code).first():
        raise SetupError(f"{b.name} already has a document with code {code}.", 409)
    row = PartnerDocument(business_type_id=b.id, code=code, is_active=True)
    _apply_document(row, {**values, "name": values.get("name")})
    db.add(row)
    db.flush()
    return row


def change_document(db: Session, row: PartnerDocument, values: dict) -> PartnerDocument:
    if values.get("code") and clean_code(values["code"], 30) != row.code:
        raise SetupError("A document's code cannot change; the API uses it.")
    _apply_document(row, values)
    db.flush()
    return row


def delete_document(db: Session, row: PartnerDocument) -> None:
    if db.query(Document.id).filter(Document.partner_document_id == row.id).first():
        raise SetupError(f"{row.name} has scans. Deactivate it instead.", 409)
    if db.query(FieldTrainingSample.id).join(FieldTraining, FieldTraining.id == FieldTrainingSample.training_id) \
            .filter(FieldTraining.document_id == row.id).first():
        raise SetupError(f"{row.name} has training samples. Deactivate it instead.", 409)
    db.query(FieldTraining).filter(FieldTraining.document_id == row.id).delete()
    db.query(DocumentFieldMapping).filter(DocumentFieldMapping.document_id == row.id).delete()
    db.delete(row)
    db.flush()


# --- the fields a document returns -----------------------------------------------------------

def available_fields(db: Session, partner_id: str) -> List[dict]:
    """Every field a mapping may use, in Field Master order: MediScan's, the
    partner's own, and the line's whole GST, which is worked out from its parts."""
    rows = [field_config.field_view(f) for f in field_config.fields_visible(db, partner_id)]
    number, name, _ = partner_fields.AGREED[partner_fields.GST_AMOUNT]
    gst = {"id": partner_fields.GST_AMOUNT, "code": partner_fields.GST_AMOUNT, "name": "GST amount",
           "field_type": DETAIL, "data_type": "decimal",
           "description": "The line's CGST, SGST, UTGST and IGST together", "aliases": [], "sample_values": [],
           "default_requirement": OPTIONAL, "enabled_by_default": False, "is_builtin": True, "is_active": True,
           "partner_id": None, "number": number, "api_name": name, "validation_rule": None}
    at = next((i for i, r in enumerate(rows) if r["code"] == "gst_percent"), len(rows) - 1)
    return rows[:at + 1] + [gst] + rows[at + 1:]


def _mapping(db: Session, document_id: int) -> Dict[str, DocumentFieldMapping]:
    return {m.field_code: m for m in db.query(DocumentFieldMapping)
            .filter(DocumentFieldMapping.document_id == document_id)}


def mapping_view(db: Session, partner_id: str, row: PartnerDocument) -> List[dict]:
    """Every field, each with its place in this document's mapping or None."""
    mapped = _mapping(db, row.id)
    out = []
    for f in available_fields(db, partner_id):
        m = mapped.get(f["code"])
        if m is None and not f["is_active"]:
            continue
        out.append({**f, "mapped": m is not None, "mandatory": bool(m.mandatory) if m else False,
                    "sequence": m.sequence if m else None})
    return out


def set_mapping(db: Session, partner_id: str, row: PartnerDocument, chosen: List[dict]) -> None:
    """The document returns exactly these fields, in the order given."""
    known = {f["code"]: f for f in available_fields(db, partner_id)}
    current = _mapping(db, row.id)
    place = {HEADER: 0, DETAIL: 0}
    seen = set()
    for item in chosen:
        code = item.get("code")
        field = known.get(code)
        if field is None:
            raise SetupError(f"Unknown field '{code}'.")
        if code in seen:
            raise SetupError(f"{field['name']} is listed twice.")
        if not field["is_active"] and code not in current:
            raise SetupError(f"{field['name']} is switched off in the Field Master.")
        seen.add(code)
        place[field["field_type"]] += 1
        m = current.get(code)
        if m is None:
            m = DocumentFieldMapping(document_id=row.id, field_code=code)
            db.add(m)
        m.mandatory = bool(item.get("mandatory"))
        m.sequence = place[field["field_type"]]
    for code, m in current.items():
        if code not in seen:
            db.delete(m)
    db.flush()
    from app.services import field_training

    field_training.ensure(db, row.id, [code for code in seen if not known[code]["is_builtin"]])


def map_field(db: Session, partner_id: str, row: PartnerDocument, code: str) -> None:
    """Add one field, optional, after those the document already has."""
    current = sorted(_mapping(db, row.id).values(), key=lambda m: m.sequence)
    if code not in {m.field_code for m in current}:
        set_mapping(db, partner_id, row, [{"code": m.field_code, "mandatory": m.mandatory} for m in current]
                    + [{"code": code, "mandatory": False}])


def copy_mapping(db: Session, partner_id: str, source: PartnerDocument, target: PartnerDocument) -> None:
    rows = sorted(_mapping(db, source.id).values(), key=lambda m: m.sequence)
    if not rows:
        raise SetupError(f"{source.name} has no fields mapped yet.")
    set_mapping(db, partner_id, target, [{"code": m.field_code, "mandatory": m.mandatory} for m in rows])


def config_of(db: Session, document_id: int, taught: bool = True) -> Optional[Dict[str, dict]]:
    """The field settings a scan of this document is read with: the shape
    services/field_config.effective gives, header fields first, in order.
    `taught` adds the labels its training samples showed."""
    from app.services import field_training

    row = db.get(PartnerDocument, document_id)
    if row is None:
        return None
    partner_id = db.get(PartnerBusinessType, row.business_type_id).partner_id
    mapped = _mapping(db, row.id)
    trainings = field_training.of_document(db, row.id) if taught else {}
    out = {}
    for f in available_fields(db, partner_id):
        m = mapped.get(f["code"])
        on = m is not None and bool(f["is_active"])
        aliases = list(f["aliases"])
        if not f["is_builtin"]:
            aliases += [a for a in partner_fields.quoted_labels(f["description"]) if a not in aliases]
            if f["code"] in trainings:
                aliases += [a for a in trainings[f["code"]].labels or [] if a not in aliases]
        out[f["code"]] = {
            "enabled": on, "requirement": MANDATORY if on and m.mandatory else OPTIONAL, "source": "document",
            "sequence": m.sequence if m else 0, "aliases": aliases,
            **{k: f[k] for k in ("field_type", "name", "is_builtin", "description", "data_type", "sample_values",
                                 "number", "api_name", "validation_rule")}}
    return dict(sorted(out.items(), key=lambda kv: (kv[1]["field_type"] != HEADER, not kv[1]["enabled"],
                                                    kv[1]["sequence"])))


def software_type(db: Session, partner: Partner, type_id: Optional[int]) -> Optional[int]:
    """A software product's business type, checked to be this partner's."""
    return None if type_id is None else business_type(db, partner.id, type_id).id


def issued_by_client(db: Session, document_id: Optional[int]) -> bool:
    row = db.get(PartnerDocument, document_id) if document_id else None
    return bool(row and row.issued_by_client)
