"""Partner → software products; client → software, companies, locations
(workspaces) and customers (models/hierarchy.py, docs/HIERARCHY.md)."""
from __future__ import annotations

import re
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.hierarchy import ClientSoftware, Company, Customer, SoftwareProduct
from app.models.organization import Organization
from app.models.shop import Shop


class HierarchyError(ValueError):
    """A change refused, in words to show the person."""


def clean(text: Optional[str]) -> Optional[str]:
    text = " ".join(str(text or "").split())
    return text or None


def check_gstin(gstin: Optional[str]) -> Optional[str]:
    from app.services.ocr.invoice_header import gstin_is_valid

    value = clean(gstin)
    if value is None:
        return None
    value = value.upper().replace(" ", "")
    if not gstin_is_valid(value):
        raise HierarchyError(f"Not a valid GSTIN: {value}")
    return value


def check_code(code: str) -> str:
    value = clean(code) or ""
    value = value.upper().replace(" ", "_")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,63}", value):
        raise HierarchyError("A code uses letters, digits, '_', '-' or '.', up to 64 characters.")
    return value


# --- companies and locations ---------------------------------------------------------

def first_company(db: Session, org: Organization) -> Company:
    """The organisation's first company, made (named after it) if it has none."""
    company = (db.query(Company).filter(Company.org_id == org.id)
               .order_by(Company.created_at, Company.id).first())
    if company is None:
        company = Company(org_id=org.id, name=org.name or "Company", is_active=True)
        db.add(company)
        db.flush()
    return company


def company_of_org(db: Session, org: Organization, company_id: Optional[str]) -> Company:
    if not company_id:
        return first_company(db, org)
    company = db.get(Company, company_id)
    if company is None or company.org_id != org.id:
        raise HierarchyError("That company is not in this organisation.")
    return company


def place_workspace(db: Session, org: Organization, shop: Shop, company_id: Optional[str] = None) -> None:
    shop.company_id = company_of_org(db, org, company_id).id


def companies_view(db: Session, org: Organization) -> List[dict]:
    """Each company with its locations, in order. A workspace not yet placed is
    shown under the first company, where it is placed on its next change."""
    companies = (db.query(Company).filter(Company.org_id == org.id)
                 .order_by(Company.created_at, Company.id).all())
    shops = db.query(Shop).filter(Shop.org_id == org.id).order_by(Shop.name).all()
    counts = {}
    if shops:
        from sqlalchemy import func

        counts = dict(db.query(Customer.shop_id, func.count(Customer.id))
                      .filter(Customer.shop_id.in_([s.id for s in shops]), Customer.is_active.is_(True))
                      .group_by(Customer.shop_id).all())
    out = []
    for i, company in enumerate(companies):
        mine = [s for s in shops if s.company_id == company.id or (i == 0 and s.company_id is None)]
        out.append({"id": company.id, "name": company.name, "gstin": company.gstin, "pan": company.pan,
                    "address": company.address, "is_active": bool(company.is_active),
                    "locations": [{"id": s.id, "name": s.name, "erp_ref": s.erp_ref,
                                   "customers": counts.get(s.id, 0)} for s in mine]})
    return out


def change_company(company: Company, *, name=None, gstin=None, pan=None, address=None, is_active=None,
                   given: set) -> dict:
    changed = {}
    if "name" in given:
        value = clean(name)
        if not value:
            raise HierarchyError("A company needs a name.")
        changed["name"], company.name = value, value
    if "gstin" in given:
        changed["gstin"] = company.gstin = check_gstin(gstin)
    if "pan" in given:
        value = (clean(pan) or "").upper() or None
        if value and not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", value):
            raise HierarchyError(f"Not a valid PAN: {value}")
        changed["pan"] = company.pan = value
    if "address" in given:
        changed["address"] = company.address = clean(address)
    if "is_active" in given and is_active is not None:
        changed["is_active"] = company.is_active = bool(is_active)
    return changed


# --- customers -------------------------------------------------------------------------

_CUSTOMER_FIELDS = ("name", "code", "gstin", "mobile", "email", "address", "is_active")


def customer_view(c: Customer) -> dict:
    return {"id": c.id, "location_id": c.shop_id, "name": c.name, "code": c.code, "gstin": c.gstin,
            "mobile": c.mobile, "email": c.email, "address": c.address, "is_active": bool(c.is_active)}


def change_customer(customer: Customer, values: dict) -> dict:
    changed = {}
    for key in _CUSTOMER_FIELDS:
        if key not in values:
            continue
        value = values[key]
        if key == "name":
            value = clean(value)
            if not value:
                raise HierarchyError("A customer needs a name.")
        elif key == "gstin":
            value = check_gstin(value)
        elif key == "mobile":
            value = clean(value)
            if value and not re.fullmatch(r"\+?[0-9 -]{6,20}", value):
                raise HierarchyError(f"Not a phone number: {value}")
        elif key == "email":
            value = (clean(value) or "").lower() or None
            if value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
                raise HierarchyError(f"Not an email address: {value}")
        elif key == "is_active":
            value = bool(value)
        else:
            value = clean(value)
        setattr(customer, key, value)
        changed[key] = value
    return changed


# --- software products -------------------------------------------------------------

def software_view(product: SoftwareProduct, clients: Optional[int] = None) -> dict:
    out = {"id": product.id, "code": product.code, "name": product.name, "description": product.description,
           "is_active": bool(product.is_active), "number": product.number,
           "business_type_id": product.business_type_id}
    if clients is not None:
        out["clients"] = clients
    return out


def software_of_client(db: Session, org: Organization) -> List[SoftwareProduct]:
    return (db.query(SoftwareProduct).join(ClientSoftware, ClientSoftware.software_id == SoftwareProduct.id)
            .filter(ClientSoftware.org_id == org.id).order_by(SoftwareProduct.name).all())


def set_client_software(db: Session, partner_id: str, org: Organization, software_ids: List[str]) -> List[str]:
    """The client uses exactly these of the partner's products."""
    wanted = list(dict.fromkeys(software_ids or []))
    found = {p.id for p in db.query(SoftwareProduct).filter(SoftwareProduct.partner_id == partner_id,
                                                           SoftwareProduct.id.in_(wanted or [""]))}
    if set(wanted) - found:
        raise HierarchyError("A software product given is not this partner's.")
    current = {row.software_id: row for row in db.query(ClientSoftware).filter(ClientSoftware.org_id == org.id)}
    for software_id, row in current.items():
        if software_id not in wanted:
            db.delete(row)
    for software_id in wanted:
        if software_id not in current:
            db.add(ClientSoftware(org_id=org.id, software_id=software_id))
    db.flush()
    return wanted
