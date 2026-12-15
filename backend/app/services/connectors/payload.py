"""The normalized, versioned push payload — the stable contract for integrators.

This shape is documented in docs/INTEGRATION.md and must not break within a
major version. Additive fields are fine; removals/renames require a version bump.
"""
from typing import Optional

from app.models.document import Document

PUSH_PAYLOAD_VERSION = "1.0"


def build_push_payload(document: Document, config: Optional[dict] = None) -> dict:
    """The payload delivered to a connector.

    `data` is the full nested extraction and never changes shape - that is the
    contract integrators already build against.

    A connector may additionally set a `profile` (or its own `columns`), and the
    same information then also arrives as `rows`: one flat object per line item,
    keyed by that profile's column names, with the invoice-level fields repeated
    on each. An API consumer then reads exactly the field names it asked for
    rather than walking the nested structure - the same data the CSV export
    produces, over HTTP.
    """
    payload = document.payload or {}
    out = {
        "payload_version": PUSH_PAYLOAD_VERSION,
        "event": "document.approved",
        "document_id": document.id,
        "shop_id": document.shop_id,
        "doc_type": document.doc_type,
        "overall_confidence": document.overall_confidence,
        "schema_version": payload.get("schema_version"),
        "data": payload.get("fields", {}),
        "meta": payload.get("meta", {}),
    }
    out.update(_tenant(document))
    _apply_field_settings(document, out)

    if config and (config.get("profile") or config.get("columns")):
        # Imported here to keep the payload contract free of a mapping import
        # cycle; mapping already depends on nothing in this module.
        from app.services.connectors.mapping import flatten_rows, resolve_columns

        columns = resolve_columns(config, out["doc_type"])
        if columns:
            flat = flatten_rows(out)
            out["rows"] = [
                {c["header"]: row.get(c["field"], "") for c in columns} for row in flat
            ]
            out["row_columns"] = [c["header"] for c in columns]
    return out


def _tenant(document: Document) -> dict:
    """Whose bill this is, for an ERP serving many clients: the workspace
    (with the ERP's own ID for it), its organisation and its ERP partner.
    Added fields only - the v1 contract is unchanged."""
    from sqlalchemy.orm import object_session
    from sqlalchemy.orm.exc import UnmappedInstanceError

    from app.models.shop import Shop

    try:
        session = object_session(document)
    except UnmappedInstanceError:      # a stand-in document, not a database row
        return {}
    shop = session.get(Shop, document.shop_id) if session is not None else None
    if shop is None:
        return {}
    org = shop.organization
    return {
        "org_id": shop.org_id,
        "partner_id": org.partner_id if org is not None else None,
        "workspace": {"id": shop.id, "name": shop.name, "erp_ref": shop.erp_ref},
    }


def _apply_field_settings(document: Document, out: dict) -> None:
    """A bill for a software with field settings: the fields it disables are
    left out of `data`, and the software is named. Added only - a bill for no
    software is sent exactly as before."""
    from sqlalchemy.orm import object_session
    from sqlalchemy.orm.exc import UnmappedInstanceError

    if not getattr(document, "software_id", None) or out.get("doc_type") != "invoice":
        return
    try:
        session = object_session(document)
    except UnmappedInstanceError:
        return
    if session is None:
        return
    from app.models.hierarchy import SoftwareProduct
    from app.services import field_config

    config = field_config.for_document(session, document)
    software = session.get(SoftwareProduct, document.software_id)
    if config is None or software is None:
        return
    out["data"] = field_config.filter_fields(out.get("data") or {}, config)
    out["software"] = {"id": software.id, "code": software.code, "name": software.name}
