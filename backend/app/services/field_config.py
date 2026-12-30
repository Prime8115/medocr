"""Field settings: the Field Master, software defaults, client overrides, and
what they mean for one bill (models/field_config.py, docs/FIELD_SETTINGS.md).

Every bill is read in full - the checks need every column - and the settings
decide what goes out: a disabled field is left out of the API and of the data
sent to the software; a mandatory field left empty keeps the bill in review.
"""
from __future__ import annotations

import copy
import re
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.field_config import (
    DATA_TYPES, DETAIL, HEADER, MANDATORY, OPTIONAL, ClientFieldOverride, FieldDefinition, FieldSettingChange,
    SoftwareFieldSetting,
)
from app.models.hierarchy import ClientSoftware, SoftwareProduct
from app.services import invoice_fields, partner_fields

REQUIREMENTS = (MANDATORY, OPTIONAL)


class FieldConfigError(ValueError):
    """A change refused, in words to show the person."""


# --- the Field Master ---------------------------------------------------------------

def _builtin_aliases(code: str, path: str) -> List[str]:
    """How suppliers print a built-in header field (ocr/field_dictionary.py)."""
    try:
        from app.services.ocr import field_dictionary as fd
    except Exception:  # noqa: BLE001
        return []
    key = path.partition(".")[2] if "." in path else code
    for table in (fd.REFERENCE_LABELS, fd.DATE_LABELS, fd.TOTAL_LABELS):
        if key in table:
            return list(table[key])[:12]
    return []


def ensure_builtins(db: Session) -> None:
    """Every field the reader stores has its Field Master row."""
    rows = (db.query(FieldDefinition.code, FieldDefinition.number)
            .filter(FieldDefinition.is_builtin.is_(True), FieldDefinition.partner_id.is_(None)).all())
    have = {code for code, _ in rows}
    for code, number in rows:
        if number is None and code in partner_fields.NUMBERS:
            db.query(FieldDefinition).filter(FieldDefinition.code == code, FieldDefinition.is_builtin.is_(True),
                                             FieldDefinition.partner_id.is_(None)).update(
                {"number": partner_fields.NUMBERS[code]}, synchronize_session=False)
    added = False
    for f in invoice_fields.builtin_fields():
        if f["code"] in have:
            continue
        db.add(FieldDefinition(number=partner_fields.NUMBERS.get(f["code"]), code=f["code"], name=f["name"], field_type=f["type"], data_type=f["data_type"],
                               aliases=_builtin_aliases(f["code"], f["path"]), sample_values=[],
                               default_requirement=OPTIONAL, enabled_by_default=True, is_builtin=True,
                               is_active=True, partner_id=None))
        added = True
    if added:
        db.flush()


def fields_visible(db: Session, partner_id: Optional[str]) -> List[FieldDefinition]:
    """MediScan's fields and, for a partner, its own - in Field Master order:
    header before detail, built-in before custom."""
    ensure_builtins(db)
    q = db.query(FieldDefinition)
    q = q.filter(or_(FieldDefinition.partner_id.is_(None), FieldDefinition.partner_id == partner_id)) \
        if partner_id else q.filter(FieldDefinition.partner_id.is_(None))
    order = {f["code"]: i for i, f in enumerate(invoice_fields.builtin_fields())}
    return sorted(q.all(), key=lambda f: (f.field_type != HEADER, not f.is_builtin,
                                          order.get(f.code, 10_000), f.name.lower()))


def field_view(f: FieldDefinition) -> dict:
    return {"id": f.id, "code": f.code, "name": f.name, "field_type": f.field_type, "data_type": f.data_type,
            "description": f.description, "aliases": list(f.aliases or []),
            "sample_values": list(f.sample_values or []), "default_requirement": f.default_requirement,
            "enabled_by_default": bool(f.enabled_by_default), "is_builtin": bool(f.is_builtin),
            "is_active": bool(f.is_active), "partner_id": f.partner_id, "number": f.number,
            "api_name": partner_fields.api_name(f.code, f.api_name), "validation_rule": f.validation_rule}


def _clean_list(values: Optional[Iterable]) -> List[str]:
    out = []
    for value in values or []:
        text = " ".join(str(value or "").split())
        if text and text.lower() not in {x.lower() for x in out}:
            out.append(text[:120])
    return out[:40]


def check_field_code(code: str) -> str:
    value = re.sub(r"\s+", "_", str(code or "").strip().lower())
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", value):
        raise FieldConfigError("A field code starts with a letter and uses lowercase letters, digits and '_' "
                               "(2 to 64 characters), e.g. purchase_order_number.")
    return value


def _history(db: Session, scope: str, code: str, before, after, actor_id: Optional[str],
             software_id: Optional[str] = None, org_id: Optional[str] = None) -> None:
    if before != after:
        db.add(FieldSettingChange(scope=scope, field_code=code, software_id=software_id, org_id=org_id,
                                  before=before, after=after, actor_id=actor_id))


def create_field(db: Session, values: dict, partner_id: Optional[str], actor_id: Optional[str]) -> FieldDefinition:
    ensure_builtins(db)
    code = check_field_code(values.get("code") or values.get("name") or "")
    if invoice_fields_code(code):
        raise FieldConfigError(f"'{code}' is a field MediScan already reads; edit that one instead.")
    clash = db.query(FieldDefinition).filter(FieldDefinition.code == code).filter(
        or_(FieldDefinition.partner_id.is_(None), FieldDefinition.partner_id == partner_id)).first()
    if clash:
        raise FieldConfigError(f"There is already a field with code {code}.")
    last = db.query(func.max(FieldDefinition.number)).scalar() or 0
    field = FieldDefinition(number=max(last + 1, partner_fields.FIRST_CUSTOM_NUMBER), code=code, partner_id=partner_id, is_builtin=False, enabled_by_default=False,
                            name="", field_type=HEADER, data_type="string", default_requirement=OPTIONAL,
                            aliases=[], sample_values=[], is_active=True)
    _apply_field_values(field, values, creating=True)
    db.add(field)
    db.flush()
    _history(db, "master", code, None, field_view(field), actor_id)
    return field


def invoice_fields_code(code: str) -> bool:
    return code in invoice_fields.HEADER_PATHS or code in invoice_fields.DETAIL_CODES


def _apply_field_values(field: FieldDefinition, values: dict, creating: bool = False) -> None:
    if "name" in values or creating:
        name = " ".join(str(values.get("name") or "").split())
        if not name:
            raise FieldConfigError("A field needs a display name.")
        field.name = name[:255]
    if "field_type" in values or creating:
        kind = values.get("field_type") or HEADER
        if field.is_builtin and not creating and kind != field.field_type:
            raise FieldConfigError("A built-in field stays a header or detail field.")
        if kind not in (HEADER, DETAIL):
            raise FieldConfigError("Field type is header or detail.")
        field.field_type = kind
    if "data_type" in values or creating:
        kind = values.get("data_type") or "string"
        if kind not in DATA_TYPES:
            raise FieldConfigError(f"Data type is one of: {', '.join(DATA_TYPES)}.")
        if field.is_builtin and not creating and kind != field.data_type:
            raise FieldConfigError("A built-in field keeps its data type.")
        field.data_type = kind
    if "description" in values:
        field.description = " ".join(str(values.get("description") or "").split()) or None
    if "api_name" in values:
        name = str(values.get("api_name") or "").strip()
        if name and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name):
            raise FieldConfigError("The API name is letters, digits and '_', e.g. DrugLicenceNo.")
        if field.is_builtin and name:
            raise FieldConfigError("A built-in field keeps its API name.")
        field.api_name = name or None
    if "validation_rule" in values:
        if field.is_builtin and values.get("validation_rule"):
            raise FieldConfigError("A built-in field has its own checks.")
        try:
            field.validation_rule = partner_fields.check_rule(values.get("validation_rule"))
        except ValueError as exc:
            raise FieldConfigError(str(exc))
    if "aliases" in values:
        field.aliases = _clean_list(values.get("aliases"))
    if "sample_values" in values:
        field.sample_values = _clean_list(values.get("sample_values"))
    if "default_requirement" in values and values.get("default_requirement") is not None:
        if values["default_requirement"] not in REQUIREMENTS:
            raise FieldConfigError("Default type is mandatory or optional.")
        field.default_requirement = values["default_requirement"]
    if "is_active" in values and values.get("is_active") is not None:
        field.is_active = bool(values["is_active"])


def change_field(db: Session, field: FieldDefinition, values: dict, actor_id: Optional[str]) -> FieldDefinition:
    before = field_view(field)
    if "code" in values and values["code"] and check_field_code(values["code"]) != field.code:
        raise FieldConfigError("A field's code cannot change; integrations use it.")
    _apply_field_values(field, values)
    _history(db, "master", field.code, before, field_view(field), actor_id)
    return field


# --- effective settings -----------------------------------------------------------------

def _setting(enabled: bool, requirement: str, source: str) -> dict:
    return {"enabled": bool(enabled), "requirement": requirement if enabled else OPTIONAL, "source": source}


def _master_setting(f: FieldDefinition) -> dict:
    return _setting(bool(f.is_active and f.enabled_by_default), f.default_requirement or OPTIONAL, "master")


def software_rows(db: Session, software: SoftwareProduct) -> List[dict]:
    """Every field with the Field Master default and this software's setting."""
    settings = {s.field_code: s for s in db.query(SoftwareFieldSetting)
                .filter(SoftwareFieldSetting.software_id == software.id)}
    rows = []
    for f in fields_visible(db, software.partner_id):
        master = _master_setting(f)
        own = settings.get(f.code)
        effective = master if own is None or not f.is_active else _setting(own.enabled, own.requirement, "software")
        rows.append({**field_view(f), "master": master,
                     "software": ({"enabled": own.enabled, "requirement": own.requirement} if own else None),
                     "effective": effective})
    return rows


def client_rows(db: Session, org_id: str, software: SoftwareProduct) -> List[dict]:
    """Every field with the software default, the client's override and the result."""
    overrides = {o.field_code: o for o in db.query(ClientFieldOverride).filter(
        ClientFieldOverride.org_id == org_id, ClientFieldOverride.software_id == software.id)}
    rows = []
    for row in software_rows(db, software):
        default = row["effective"]
        own = overrides.get(row["code"])
        effective = default
        if own is not None and row["is_active"]:
            enabled = default["enabled"] if own.enabled is None else own.enabled
            requirement = own.requirement or default["requirement"]
            if own.enabled is not None or own.requirement is not None:
                effective = _setting(enabled, requirement, "client")
        rows.append({**{k: v for k, v in row.items() if k not in ("effective",)}, "default": default,
                     "client": ({"enabled": own.enabled, "requirement": own.requirement} if own else None),
                     "effective": effective})
    return rows


def effective(db: Session, org_id: Optional[str], software: SoftwareProduct) -> Dict[str, dict]:
    """code -> {enabled, requirement, source, field_type, name} for one client and software."""
    rows = client_rows(db, org_id, software) if org_id else software_rows(db, software)
    return {r["code"]: {**r["effective"], "field_type": r["field_type"], "name": r["name"],
                        "is_builtin": r["is_builtin"], "aliases": r["aliases"], "description": r["description"],
                        "data_type": r["data_type"], "sample_values": r["sample_values"]}
            for r in rows}


# --- changing settings ------------------------------------------------------------------

def _check_requirement(value) -> Optional[str]:
    if value is None:
        return None
    if value not in REQUIREMENTS:
        raise FieldConfigError("Each field is mandatory or optional.")
    return value


def set_software(db: Session, software: SoftwareProduct, changes: List[dict], actor_id: Optional[str]) -> None:
    codes = {f.code for f in fields_visible(db, software.partner_id)}
    current = {s.field_code: s for s in db.query(SoftwareFieldSetting)
               .filter(SoftwareFieldSetting.software_id == software.id)}
    for change in changes:
        code = change.get("code")
        if code not in codes:
            raise FieldConfigError(f"Unknown field '{code}'.")
        if change.get("reset"):
            row = current.get(code)
            if row is not None:
                _history(db, "software", code, {"enabled": row.enabled, "requirement": row.requirement}, None,
                         actor_id, software_id=software.id)
                db.delete(row)
            continue
        enabled = change.get("enabled")
        requirement = _check_requirement(change.get("requirement")) or OPTIONAL
        if enabled is None:
            raise FieldConfigError(f"Say whether '{code}' is enabled.")
        row = current.get(code)
        before = {"enabled": row.enabled, "requirement": row.requirement} if row else None
        if row is None:
            row = SoftwareFieldSetting(software_id=software.id, field_code=code)
            db.add(row)
        row.enabled, row.requirement = bool(enabled), requirement
        _history(db, "software", code, before, {"enabled": row.enabled, "requirement": row.requirement}, actor_id,
                 software_id=software.id)
    db.flush()


def set_client(db: Session, org_id: str, software: SoftwareProduct, changes: List[dict],
               actor_id: Optional[str]) -> None:
    """Override fields for one client. A change with both parts None, or
    "reset": true, takes the field back to the software default."""
    codes = {f.code for f in fields_visible(db, software.partner_id)}
    current = {o.field_code: o for o in db.query(ClientFieldOverride).filter(
        ClientFieldOverride.org_id == org_id, ClientFieldOverride.software_id == software.id)}
    for change in changes:
        code = change.get("code")
        if code not in codes:
            raise FieldConfigError(f"Unknown field '{code}'.")
        row = current.get(code)
        before = {"enabled": row.enabled, "requirement": row.requirement} if row else None
        enabled = change.get("enabled")
        requirement = _check_requirement(change.get("requirement"))
        if change.get("reset") or (enabled is None and requirement is None):
            if row is not None:
                db.delete(row)
                current.pop(code, None)
                _history(db, "client", code, before, None, actor_id, software_id=software.id, org_id=org_id)
            continue
        if row is None:
            row = ClientFieldOverride(org_id=org_id, software_id=software.id, field_code=code)
            db.add(row)
            current[code] = row
        row.enabled = None if enabled is None else bool(enabled)
        row.requirement = requirement
        _history(db, "client", code, before, {"enabled": row.enabled, "requirement": row.requirement}, actor_id,
                 software_id=software.id, org_id=org_id)
    db.flush()


def history(db: Session, software_id: Optional[str] = None, org_id: Optional[str] = None,
            codes: Optional[Iterable[str]] = None, limit: int = 100) -> List[dict]:
    from app.models.user import User

    q = db.query(FieldSettingChange)
    if software_id:
        q = q.filter(FieldSettingChange.software_id == software_id)
    if org_id is not None:
        q = q.filter(FieldSettingChange.org_id == org_id)
    if codes is not None:
        q = q.filter(FieldSettingChange.field_code.in_(list(codes) or [""]))
    rows = q.order_by(FieldSettingChange.created_at.desc()).limit(limit).all()
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_({r.actor_id for r in rows if r.actor_id} or {""}))}
    return [{"at": r.created_at.isoformat() if r.created_at else None, "scope": r.scope, "field_code": r.field_code,
             "software_id": r.software_id, "org_id": r.org_id, "before": r.before, "after": r.after,
             "by": emails.get(r.actor_id)} for r in rows]


# --- which software a bill is for ------------------------------------------------------

def software_for_upload(db: Session, org_id: Optional[str], code: Optional[str]) -> Optional[SoftwareProduct]:
    """The software named by code among those the organisation uses; with no
    code, the only one it uses, if it uses exactly one."""
    if not org_id:
        if code:
            raise FieldConfigError("This organisation uses no software product.")
        return None
    used = (db.query(SoftwareProduct).join(ClientSoftware, ClientSoftware.software_id == SoftwareProduct.id)
            .filter(ClientSoftware.org_id == org_id).all())
    if code:
        wanted = str(code).strip().upper()
        for product in used:
            if product.code == wanted:
                return product
        raise FieldConfigError(f"This organisation does not use software '{wanted}'.")
    return used[0] if len(used) == 1 else None


def for_document(db: Session, document) -> Optional[Dict[str, dict]]:
    """The effective settings for a bill, or None when it is for no software."""
    if getattr(document, "partner_document_id", None):
        # Scanned for a partner's document type: its field mapping decides.
        from app.services import partner_setup

        return partner_setup.config_of(db, document.partner_document_id)
    if not getattr(document, "software_id", None):
        return None
    software = db.get(SoftwareProduct, document.software_id)
    if software is None:
        return None
    from app.models.shop import Shop

    shop = db.get(Shop, document.shop_id)
    return effective(db, shop.org_id if shop else None, software)


# --- what the settings mean for a reading ---------------------------------------------

def _empty(leaf) -> bool:
    value = leaf.get("value") if isinstance(leaf, dict) else leaf
    return value is None or str(value).strip() == ""


def _header_leaf(fields: dict, code: str, builtin: bool):
    if builtin and code in invoice_fields.HEADER_PATHS:
        section, _, key = invoice_fields.HEADER_PATHS[code].partition(".")
        return (fields.get(section) or {}).get(key)
    return ((fields.get("custom") or {}).get("header") or {}).get(code)


def _detail_leaf(item: dict, code: str, builtin: bool):
    if builtin and code == partner_fields.GST_AMOUNT:
        return invoice_fields.gst_amount_of(item)
    if builtin and code in invoice_fields.DETAIL_CODES:
        return item.get(code)
    custom = item.get("custom") if isinstance(item.get("custom"), dict) else {}
    return custom.get(code)


def missing_mandatory(fields: dict, config: Optional[Dict[str, dict]]) -> List[dict]:
    """Each enabled mandatory field the reading left empty: header fields by
    name, detail fields with the lines that lack them."""
    if not config:
        return []
    out = []
    lines = fields.get("line_items") or []
    for code, s in config.items():
        if not (s["enabled"] and s["requirement"] == MANDATORY):
            continue
        if s["field_type"] == HEADER:
            if _empty(_header_leaf(fields, code, s["is_builtin"])):
                out.append({"code": code, "name": s["name"], "lines": []})
        else:
            gaps = [n for n, item in enumerate(lines, start=1)
                    if _empty(_detail_leaf(item or {}, code, s["is_builtin"]))]
            if gaps or not lines:
                out.append({"code": code, "name": s["name"], "lines": gaps})
    return out


def disabled_codes(config: Optional[Dict[str, dict]]) -> set:
    return {code for code, s in (config or {}).items() if not s["enabled"]}


def filter_fields(fields: dict, config: Optional[Dict[str, dict]]) -> dict:
    """The reading without the fields these settings disable. Fields the
    settings do not know (no Field Master row) pass unchanged."""
    if not config:
        return fields
    off = disabled_codes(config)
    if not off:
        return fields
    out = copy.deepcopy(fields or {})
    for code in off:
        s = config[code]
        if s["field_type"] == HEADER:
            if s["is_builtin"] and code in invoice_fields.HEADER_PATHS:
                section, _, key = invoice_fields.HEADER_PATHS[code].partition(".")
                (out.get(section) or {}).pop(key, None)
            else:
                ((out.get("custom") or {}).get("header") or {}).pop(code, None)
        else:
            for item in out.get("line_items") or []:
                if not isinstance(item, dict):
                    continue
                if s["is_builtin"]:
                    item.pop(code, None)
                elif isinstance(item.get("custom"), dict):
                    item["custom"].pop(code, None)
    return out


def custom_codes(config: Optional[Dict[str, dict]]) -> tuple:
    """(header, detail) codes of the enabled custom fields."""
    header, detail = set(), set()
    for code, s in (config or {}).items():
        if s["enabled"] and not s["is_builtin"]:
            (header if s["field_type"] == HEADER else detail).add(code)
    return header, detail


def annotate(db: Session, document, payload: dict) -> dict:
    """The payload with meta.field_settings: which software's settings apply,
    and the mandatory fields still empty. Never fails a reading or a save."""
    import logging

    try:
        if (payload or {}).get("doc_type", getattr(document, "doc_type", None)) != "invoice":
            return payload
        config = for_document(db, document)
        meta = payload.setdefault("meta", {})
        if config is None:
            meta.pop("field_settings", None)
            return payload
        software = db.get(SoftwareProduct, document.software_id)
        custom_header, custom_detail = custom_codes(config)
        meta["field_settings"] = {
            "software": {"id": software.id, "code": software.code, "name": software.name},
            "missing_mandatory": missing_mandatory(payload.get("fields") or {}, config),
            # The custom fields this bill should show, and what they are called.
            "custom_header": sorted(custom_header), "custom_detail": sorted(custom_detail),
            "labels": {code: config[code]["name"] for code in custom_header | custom_detail},
            "disabled": sorted(disabled_codes(config)),
        }
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("could not apply field settings to %s", getattr(document, "id", "?"))
    return payload
