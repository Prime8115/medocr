"""Template-driven export mapping.

Makes MediScan compatible with any file-importing pharmacy software by turning
the connection into a *configuration* rather than code: pick a format (CSV / JSON
/ Tally XML), choose or define the column mapping, set delimiter / header / date
format. Popular software ships as ready-made PROFILES; anything else is a custom
column list.

A connector's `config` may contain:
    {
      "format": "csv" | "json" | "tally_xml",   # default csv
      "profile": "marg" | "vyapar" | "tally" | "generic",   # optional preset
      "delimiter": ",",           # csv only
      "include_header": true,     # csv only
      "columns": [ {"header": "Item Name", "field": "medication"}, ... ],
      "output_dir": "C:\\...\\import"   # optional (handled by the connector)
    }

`columns` (if present) overrides the profile. Each `field` references a flat row
key produced from the normalized payload (see FIELD_KEYS below).
"""
import csv
import io
import json
from typing import Dict, List
from xml.sax.saxutils import escape

# Flat row keys available per doc type (produced by flatten_rows).
FIELD_KEYS = {
    "prescription": [
        "document_id", "patient", "prescriber", "medication",
        "strength", "form", "frequency", "duration", "instructions",
    ],
    # `rate` is the billed rate and is always populated; `rate_source` says which
    # column it came from ("RATE", "PTR", "PTS"). ptr/pts/free_quantity/pack/
    # discount_percent are additive - existing profiles are unchanged, but a
    # custom `columns` config can now reference them.
    "invoice": [
        "document_id", "supplier", "supplier_gstin", "total_gst_amount",
        "invoice_no", "invoice_date",
        "description", "product_code", "manufacturer", "pack", "uom", "batch_no",
        "expiry", "mfg_date", "quantity", "free_quantity", "total_quantity",
        "mrp", "ptr", "pts", "rate", "rate_source", "discount_percent",
        "discount_amount", "scheme_percent", "amount", "free_supply", "hsn",
        "gst_percent", "cgst_percent", "cgst_amount", "sgst_percent", "sgst_amount",
        "igst_percent", "igst_amount",
    ],
}


def _v(field) -> str:
    if isinstance(field, dict):
        return "" if field.get("value") is None else str(field.get("value"))
    return "" if field is None else str(field)


def flatten_rows(payload: dict) -> List[Dict[str, str]]:
    """Flatten a push payload into one row per medication / invoice line item."""
    data = payload.get("data", {}) or {}
    doc_type = payload.get("doc_type")
    doc_id = payload.get("document_id", "")
    rows: List[Dict[str, str]] = []

    if doc_type == "invoice":
        sup = data.get("supplier") or {}
        bill_to = data.get("bill_to") or {}
        ship_to = data.get("ship_to") or {}
        inv = data.get("invoice") or {}
        supplier = _v(sup.get("name"))
        supplier_gstin = _v(sup.get("gstin"))
        # Header values repeat on every row: a flat CSV has no place else to put
        # them, and the importer reads them from the first line.
        header = {
            "supplier_pan": _v(sup.get("pan")),
            "supplier_email": _v(sup.get("email")),
            "supplier_address": _v(sup.get("address")),
            "bill_to_name": _v(bill_to.get("name")),
            "bill_to_gstin": _v(bill_to.get("gstin")),
            "bill_to_pan": _v(bill_to.get("pan")),
            "ship_to_name": _v(ship_to.get("name")),
            "ship_to_gstin": _v(ship_to.get("gstin")),
            "ship_to_pan": _v(ship_to.get("pan")),
        }
        for i in (1, 2, 3, 4):
            header[f"dl_no_{i}"] = _v(sup.get(f"dl_no_{i}"))
            header[f"dl_date_{i}"] = _v(sup.get(f"dl_date_{i}"))
        for key in ("due_date", "irn", "eway_bill_no", "lr_no", "lr_date", "transport",
                    "po_no", "po_date", "total_taxable_amount", "total_discount_amount",
                    "total_gst_amount", "total_cgst_amount", "total_sgst_amount",
                    "total_igst_amount", "total_utgst_amount"):
            header[key] = _v(inv.get(key))
        header["final_amount"] = _v(inv.get("total_amount"))
        # The same figure as shown to reviewers, and the round-off in it. For
        # a custom column list; no ready-made profile changes shape.
        header["invoice_net_amount"] = header["final_amount"]   # each line has its own net_amount
        header["round_off"] = _v(inv.get("round_off"))
        header["tcs_amount"] = _v(inv.get("tcs_amount"))   # included in final_amount
        # A credit note or challan must not be imported as a purchase unseen.
        header["document_kind"] = (payload.get("meta") or {}).get("document_kind") or ""
        invoice_no = _v(inv.get("invoice_no"))
        invoice_date = _v(inv.get("invoice_date"))
        for item in data.get("line_items", []) or []:
            rows.append({
                **header,
                "document_id": doc_id, "supplier": supplier,
                "invoice_no": invoice_no, "invoice_date": invoice_date,
                "description": _v(item.get("description")), "batch_no": _v(item.get("batch_no")),
                "expiry": _v(item.get("expiry")), "quantity": _v(item.get("quantity")),
                "free_quantity": _v(item.get("free_quantity")), "pack": _v(item.get("pack")),
                "mrp": _v(item.get("mrp")), "ptr": _v(item.get("ptr")), "pts": _v(item.get("pts")),
                "rate": _v(item.get("rate")), "rate_source": _v(item.get("rate_source")),
                "discount_percent": _v(item.get("discount_percent")),
                "amount": _v(item.get("amount")), "hsn": _v(item.get("hsn")),
                "gst_percent": _v(item.get("gst_percent")),
                "supplier_gstin": supplier_gstin,
                "product_code": _v(item.get("product_code")),
                "manufacturer": _v(item.get("manufacturer")),
                "uom": _v(item.get("uom")), "mfg_date": _v(item.get("mfg_date")),
                "total_quantity": _v(item.get("total_quantity")),
                "discount_amount": _v(item.get("discount_amount")),
                "scheme_percent": _v(item.get("scheme_percent")),
                "free_supply": _v(item.get("free_supply")),
                "cgst_percent": _v(item.get("cgst_percent")),
                "cgst_amount": _v(item.get("cgst_amount")),
                "sgst_percent": _v(item.get("sgst_percent")),
                "sgst_amount": _v(item.get("sgst_amount")),
                "igst_percent": _v(item.get("igst_percent")),
                "igst_amount": _v(item.get("igst_amount")),
                "utgst_percent": _v(item.get("utgst_percent")),
                "utgst_amount": _v(item.get("utgst_amount")),
                "gross_amount": _v(item.get("gross_amount")),
                "net_amount": _v(item.get("net_amount")),
                "scheme": _v(item.get("scheme")),
                "scheme_value": _v(item.get("scheme_value")),
                "cd_percent": _v(item.get("cd_percent")),
                "cd_amount": _v(item.get("cd_amount")),
                "wp_percent": _v(item.get("wp_percent")),
                "wp_amount": _v(item.get("wp_amount")),
                # Columns we had no name for, flattened as "Heading: value" so a
                # layout we have never seen still reaches the shop's software.
                "extra_columns": "; ".join(
                    f"{e.get('label')}: {e.get('value')}"
                    for e in (item.get("extras") or [])
                    if e.get("label") and e.get("value")
                ),
                # ...and each one on its own, for a column list that names it:
                # "extra:Q.Dis." is the line's value under that printed heading.
                **{extra_key(e.get("label")): _v(e.get("value"))
                   for e in (item.get("extras") or []) if e.get("label")},
            })
    else:  # prescription
        patient = _v((data.get("patient") or {}).get("name"))
        prescriber = _v((data.get("prescriber") or {}).get("name"))
        for med in data.get("medications", []) or []:
            rows.append({
                "document_id": doc_id, "patient": patient, "prescriber": prescriber,
                "medication": _v(med.get("name")), "strength": _v(med.get("strength")),
                "form": _v(med.get("form")), "frequency": _v(med.get("frequency")),
                "duration": _v(med.get("duration")), "instructions": _v(med.get("instructions")),
            })
    return rows


# --- Ready-made profiles: {profile: {doc_type: [ {header, field}, ... ] }} ---
# Column headers chosen to match each software's typical import layout. These are
# sensible starting points; exact headers can be overridden per connection.
PROFILES: Dict[str, Dict[str, List[dict]]] = {
    "generic": {
        "invoice": [
            {"header": "Supplier", "field": "supplier"},
            {"header": "Invoice No", "field": "invoice_no"},
            {"header": "Item", "field": "description"},
            {"header": "Batch", "field": "batch_no"},
            {"header": "Expiry", "field": "expiry"},
            {"header": "Qty", "field": "quantity"},
            {"header": "MRP", "field": "mrp"},
            {"header": "Rate", "field": "rate"},
            {"header": "Amount", "field": "amount"},
            {"header": "HSN", "field": "hsn"},
            {"header": "GST%", "field": "gst_percent"},
        ],
        "prescription": [
            {"header": "Patient", "field": "patient"},
            {"header": "Doctor", "field": "prescriber"},
            {"header": "Medicine", "field": "medication"},
            {"header": "Strength", "field": "strength"},
            {"header": "Frequency", "field": "frequency"},
            {"header": "Duration", "field": "duration"},
        ],
    },
    # Everything we extract, for shops whose software can take it. Scheme goods
    # (free_quantity) are the reason this exists: a shop that receives 10+2 and
    # imports only the billed 10 has wrong stock from day one. Kept as a separate
    # profile rather than added to "generic", because changing the column shape
    # of a profile a shop already imports would break their import.
    "detailed": {
        "invoice": [
            {"header": "Supplier", "field": "supplier"},
            {"header": "Invoice No", "field": "invoice_no"},
            {"header": "Invoice Date", "field": "invoice_date"},
            {"header": "Item", "field": "description"},
            {"header": "Pack", "field": "pack"},
            {"header": "Batch", "field": "batch_no"},
            {"header": "Expiry", "field": "expiry"},
            {"header": "Qty", "field": "quantity"},
            {"header": "Free Qty", "field": "free_quantity"},
            {"header": "MRP", "field": "mrp"},
            {"header": "PTR", "field": "ptr"},
            {"header": "PTS", "field": "pts"},
            {"header": "Rate", "field": "rate"},
            {"header": "Rate Source", "field": "rate_source"},
            {"header": "Disc%", "field": "discount_percent"},
            {"header": "Amount", "field": "amount"},
            {"header": "HSN", "field": "hsn"},
            {"header": "GST%", "field": "gst_percent"},
            {"header": "Product Code", "field": "product_code"},
            {"header": "Manufacturer", "field": "manufacturer"},
            {"header": "UOM", "field": "uom"},
            {"header": "Mfg Date", "field": "mfg_date"},
            {"header": "Total Qty", "field": "total_quantity"},
            {"header": "Disc Amt", "field": "discount_amount"},
            {"header": "Scheme%", "field": "scheme_percent"},
            {"header": "Free Supply", "field": "free_supply"},
            {"header": "CGST%", "field": "cgst_percent"},
            {"header": "CGST Amt", "field": "cgst_amount"},
            {"header": "SGST%", "field": "sgst_percent"},
            {"header": "SGST Amt", "field": "sgst_amount"},
            {"header": "IGST%", "field": "igst_percent"},
            {"header": "IGST Amt", "field": "igst_amount"},
            {"header": "Supplier GSTIN", "field": "supplier_gstin"},
            {"header": "Other Columns", "field": "extra_columns"},
        ],
        "prescription": [
            {"header": "Patient", "field": "patient"},
            {"header": "Doctor", "field": "prescriber"},
            {"header": "Medicine", "field": "medication"},
            {"header": "Strength", "field": "strength"},
            {"header": "Form", "field": "form"},
            {"header": "Frequency", "field": "frequency"},
            {"header": "Duration", "field": "duration"},
            {"header": "Instructions", "field": "instructions"},
        ],
    },
    # The exact column set an integrating client asked for (33 header fields
    # repeated on every row, then 35 line fields), under their own names. Their
    # "Customer*" fields mean the SUPPLIER - on a purchase import that is the
    # party master the shop's software needs, and the party whose drug licence
    # numbers the invoice prints. HSN appears twice because their list does.
    "client_full": {
        "invoice": [
            {"header": "CustomerName", "field": "supplier"},
            {"header": "InvoiceNo", "field": "invoice_no"},
            {"header": "InvoiceDate", "field": "invoice_date"},
            {"header": "FinalAmount", "field": "final_amount"},
            {"header": "BillToName", "field": "bill_to_name"},
            {"header": "ShipToName", "field": "ship_to_name"},
            {"header": "CustomerGSTINNO", "field": "supplier_gstin"},
            {"header": "BillToGSTINNO", "field": "bill_to_gstin"},
            {"header": "ShipToGSTINNO", "field": "ship_to_gstin"},
            {"header": "TotalIGSTAmount", "field": "total_igst_amount"},
            {"header": "TotalCGSTAmount", "field": "total_cgst_amount"},
            {"header": "TotalSGSTAmount", "field": "total_sgst_amount"},
            {"header": "TotalUTGSTAmount", "field": "total_utgst_amount"},
            {"header": "LRNO", "field": "lr_no"},
            {"header": "LRDate", "field": "lr_date"},
            {"header": "CustomerDLNo1", "field": "dl_no_1"},
            {"header": "CustomerDLDate1", "field": "dl_date_1"},
            {"header": "CustomerDLNo2", "field": "dl_no_2"},
            {"header": "CustomerDLDate2", "field": "dl_date_2"},
            {"header": "CustomerDLNo3", "field": "dl_no_3"},
            {"header": "CustomerDLDate3", "field": "dl_date_3"},
            {"header": "TotalDiscountAmount", "field": "total_discount_amount"},
            {"header": "TotalTaxableAmount", "field": "total_taxable_amount"},
            {"header": "CustomerPANNO", "field": "supplier_pan"},
            {"header": "Transport", "field": "transport"},
            {"header": "BillToPanNo", "field": "bill_to_pan"},
            {"header": "ShipToPanNo", "field": "ship_to_pan"},
            {"header": "Email", "field": "supplier_email"},
            {"header": "EwaybillNo", "field": "eway_bill_no"},
            {"header": "IRNNO", "field": "irn"},
            {"header": "PONO", "field": "po_no"},
            {"header": "PODATE", "field": "po_date"},
            {"header": "DueDate", "field": "due_date"},
            # Appended rather than inserted: the 33 columns above keep the exact
            # positions first specified, so an importer already built against
            # them does not shift by one.
            {"header": "TotalGSTAmount", "field": "total_gst_amount"},
            {"header": "ProductCode", "field": "product_code"},
            {"header": "ProductName", "field": "description"},
            {"header": "HSN", "field": "hsn"},
            {"header": "Qty", "field": "quantity"},
            {"header": "FreeQty", "field": "free_quantity"},
            {"header": "HsnCode", "field": "hsn"},
            {"header": "BatchNo", "field": "batch_no"},
            {"header": "ExpDate", "field": "expiry"},
            {"header": "MRP", "field": "mrp"},
            {"header": "PTR", "field": "ptr"},
            {"header": "PTS", "field": "pts"},
            {"header": "Rate", "field": "rate"},
            {"header": "SGST%", "field": "sgst_percent"},
            {"header": "CGST%", "field": "cgst_percent"},
            {"header": "IGST%", "field": "igst_percent"},
            {"header": "UTGST%", "field": "utgst_percent"},
            {"header": "GrossAmount", "field": "gross_amount"},
            {"header": "TaxableAmount", "field": "amount"},
            {"header": "Scheme%", "field": "scheme_percent"},
            {"header": "Scheme", "field": "scheme"},
            {"header": "CD%", "field": "cd_percent"},
            {"header": "CDAmount", "field": "cd_amount"},
            {"header": "WP%", "field": "wp_percent"},
            {"header": "WPAmount", "field": "wp_amount"},
            {"header": "IGSTAmount", "field": "igst_amount"},
            {"header": "CGSTAmount", "field": "cgst_amount"},
            {"header": "SCGSTAmount", "field": "sgst_amount"},
            {"header": "UTGSTAmount", "field": "utgst_amount"},
            {"header": "UOM", "field": "uom"},
            {"header": "MfgDate", "field": "mfg_date"},
            {"header": "NetAmount", "field": "net_amount"},
            {"header": "MfgName", "field": "manufacturer"},
            {"header": "Pack", "field": "pack"},
            {"header": "SchemeValue", "field": "scheme_value"},
        ],
    },
    "marg": {  # Marg ERP purchase import (item-wise)
        "invoice": [
            {"header": "ItemName", "field": "description"},
            {"header": "Batch", "field": "batch_no"},
            {"header": "Exp", "field": "expiry"},
            {"header": "Qty", "field": "quantity"},
            {"header": "MRP", "field": "mrp"},
            {"header": "PRate", "field": "rate"},
            {"header": "Amount", "field": "amount"},
            {"header": "HSN", "field": "hsn"},
            {"header": "GST", "field": "gst_percent"},
        ],
    },
    "vyapar": {  # Vyapar item/purchase import
        "invoice": [
            {"header": "Item Name", "field": "description"},
            {"header": "Batch Number", "field": "batch_no"},
            {"header": "Expiry Date", "field": "expiry"},
            {"header": "Quantity", "field": "quantity"},
            {"header": "MRP", "field": "mrp"},
            {"header": "Purchase Price", "field": "rate"},
            {"header": "Amount", "field": "amount"},
            {"header": "HSN", "field": "hsn"},
            {"header": "GST %", "field": "gst_percent"},
        ],
    },
    "tally": {  # Tally is handled specially via tally_xml, but provide CSV too
        "invoice": [
            {"header": "Stock Item", "field": "description"},
            {"header": "Batch", "field": "batch_no"},
            {"header": "Expiry", "field": "expiry"},
            {"header": "Quantity", "field": "quantity"},
            {"header": "Rate", "field": "rate"},
            {"header": "Amount", "field": "amount"},
        ],
    },
}

# The original client_full CSV is an exact import contract. Shops wanting DL4
# opt in to a version with two trailing columns; existing imports stay byte-
# for-byte compatible in shape and order.
PROFILES["client_full_dl4"] = {
    "invoice": [*PROFILES["client_full"]["invoice"],
                {"header": "CustomerDLNo4", "field": "dl_no_4"},
                {"header": "CustomerDLDate4", "field": "dl_date_4"}],
}


EXTRA_PREFIX = "extra:"


def extra_key(label) -> str:
    """The row key of a printed column we have no name for: "extra:Q.Dis."."""
    return EXTRA_PREFIX + " ".join(str(label or "").split())


# Every invoice field a column list may use: (row key, label, header or line).
# A row repeats the header fields on each line, as a flat import file does.
INVOICE_FIELDS = [
    ("document_id", "MediScan document ID", "header"),
    ("supplier", "Supplier name", "header"), ("supplier_gstin", "Supplier GSTIN", "header"),
    ("supplier_pan", "Supplier PAN", "header"), ("supplier_email", "Supplier email", "header"),
    ("supplier_address", "Supplier address", "header"),
    *[(f"dl_no_{i}", f"Drug licence {i}", "header") for i in (1, 2, 3, 4)],
    *[(f"dl_date_{i}", f"Drug licence {i} date", "header") for i in (1, 2, 3, 4)],
    ("bill_to_name", "Bill-to name", "header"), ("bill_to_gstin", "Bill-to GSTIN", "header"),
    ("bill_to_pan", "Bill-to PAN", "header"), ("ship_to_name", "Ship-to name", "header"),
    ("ship_to_gstin", "Ship-to GSTIN", "header"), ("ship_to_pan", "Ship-to PAN", "header"),
    ("invoice_no", "Invoice no", "header"), ("invoice_date", "Invoice date", "header"),
    ("due_date", "Due date", "header"), ("irn", "IRN", "header"), ("eway_bill_no", "E-way bill no", "header"),
    ("lr_no", "LR no", "header"), ("lr_date", "LR date", "header"), ("transport", "Transport", "header"),
    ("po_no", "Order no", "header"), ("po_date", "Order date", "header"),
    ("total_taxable_amount", "Taxable total", "header"), ("total_discount_amount", "Discount total", "header"),
    ("total_gst_amount", "GST total", "header"), ("total_cgst_amount", "CGST total", "header"),
    ("total_sgst_amount", "SGST total", "header"), ("total_igst_amount", "IGST total", "header"),
    ("total_utgst_amount", "UTGST total", "header"), ("round_off", "Round off", "header"),
    ("tcs_amount", "TCS", "header"), ("final_amount", "Net Amount (bill total)", "header"),
    ("document_kind", "Document kind (invoice, credit note...)", "header"),
    ("description", "Product", "line"), ("product_code", "Product code", "line"),
    ("manufacturer", "Manufacturer", "line"), ("pack", "Pack", "line"), ("uom", "Unit", "line"),
    ("hsn", "HSN", "line"), ("batch_no", "Batch", "line"), ("expiry", "Expiry", "line"),
    ("mfg_date", "Mfg date", "line"), ("quantity", "Quantity", "line"), ("free_quantity", "Free quantity", "line"),
    ("total_quantity", "Total quantity", "line"), ("mrp", "MRP", "line"), ("ptr", "PTR", "line"),
    ("pts", "PTS", "line"), ("rate", "Rate (billed)", "line"), ("rate_source", "Rate column", "line"),
    ("discount_percent", "Discount %", "line"), ("discount_amount", "Discount amount", "line"),
    ("scheme", "Scheme", "line"), ("scheme_percent", "Scheme %", "line"), ("scheme_value", "Scheme value", "line"),
    ("cd_percent", "Cash discount %", "line"), ("cd_amount", "Cash discount", "line"),
    ("gross_amount", "Gross amount", "line"), ("amount", "Amount (taxable)", "line"),
    ("gst_percent", "GST %", "line"), ("cgst_percent", "CGST %", "line"), ("cgst_amount", "CGST", "line"),
    ("sgst_percent", "SGST %", "line"), ("sgst_amount", "SGST", "line"), ("igst_percent", "IGST %", "line"),
    ("igst_amount", "IGST", "line"), ("utgst_percent", "UTGST %", "line"), ("utgst_amount", "UTGST", "line"),
    ("net_amount", "Line net amount", "line"), ("free_supply", "Free supply", "line"),
    ("wp_percent", "WP %", "line"), ("wp_amount", "WP amount", "line"),
    ("extra_columns", "All unnamed columns, as text", "line"),
]
_INVOICE_KEYS = {k for k, _, _ in INVOICE_FIELDS}
MAX_COLUMNS = 120


class ColumnsError(ValueError):
    """A column list that cannot be used, said plainly."""


def check_columns(columns, doc_type: str = "invoice") -> List[dict]:
    """A connection's own column list, checked: each column a heading and a
    field this export produces - or "extra:<printed heading>" - with no heading
    twice. Returns it tidied; raises ColumnsError naming the problem."""
    if columns in (None, []):
        return []
    if not isinstance(columns, list) or len(columns) > MAX_COLUMNS:
        raise ColumnsError(f"A column list has 1 to {MAX_COLUMNS} columns.")
    known = _INVOICE_KEYS if doc_type == "invoice" else set(FIELD_KEYS.get(doc_type, []))
    out, seen = [], set()
    for n, col in enumerate(columns, start=1):
        header = " ".join(str((col or {}).get("header") or "").split()) if isinstance(col, dict) else ""
        field = str((col or {}).get("field") or "").strip() if isinstance(col, dict) else ""
        if not header or len(header) > 80:
            raise ColumnsError(f"Column {n} needs a heading of up to 80 characters.")
        if header.lower() in seen:
            raise ColumnsError(f'The heading "{header}" is used twice.')
        if field.startswith(EXTRA_PREFIX):
            label = " ".join(field[len(EXTRA_PREFIX):].split())
            if not label or len(label) > 60:
                raise ColumnsError(f'Column "{header}": name the printed heading of the extra column.')
            field = EXTRA_PREFIX + label
        elif field not in known:
            raise ColumnsError(f'Column "{header}": "{field}" is not a field MediScan exports.')
        seen.add(header.lower())
        out.append({"header": header, "field": field})
    return out


def resolve_columns(config: dict, doc_type: str) -> List[dict]:
    """Determine the column list: explicit `columns` > profile > generic."""
    if config.get("columns"):
        return config["columns"]
    profile = (config.get("profile") or "generic").lower()
    prof = PROFILES.get(profile) or PROFILES["generic"]
    return prof.get(doc_type) or PROFILES["generic"].get(doc_type, [])


def render_csv(payload: dict, config: dict) -> str:
    doc_type = payload.get("doc_type", "prescription")
    rows = flatten_rows(payload)
    columns = resolve_columns(config, doc_type)
    delimiter = config.get("delimiter", ",")
    include_header = config.get("include_header", True)

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter)
    if include_header:
        writer.writerow([c["header"] for c in columns])
    for row in rows:
        writer.writerow([row.get(c["field"], "") for c in columns])
    return buf.getvalue()


def render_json(payload: dict, config: dict) -> str:
    doc_type = payload.get("doc_type", "prescription")
    rows = flatten_rows(payload)
    columns = resolve_columns(config, doc_type)
    mapped = [{c["header"]: row.get(c["field"], "") for c in columns} for row in rows]
    return json.dumps(mapped, indent=2)


def render_tally_xml(payload: dict, config: dict) -> str:
    """Minimal Tally-importable XML (purchase voucher with inventory entries).

    A pragmatic starting template — real Tally setups often need company-specific
    ledger/godown names, which can be set via config['tally'] overrides.
    """
    data = payload.get("data", {}) or {}
    inv = data.get("invoice") or {}
    supplier = _v((data.get("supplier") or {}).get("name")) or "Sundry Creditor"
    invoice_no = _v(inv.get("invoice_no"))
    tconf = config.get("tally", {}) or {}
    purchase_ledger = tconf.get("purchase_ledger", "Purchase")
    kind = (payload.get("meta") or {}).get("document_kind")
    narration = ""
    if kind and kind != "invoice":
        # Said on the voucher, so a credit note is not booked as a purchase unseen.
        narration = (f"\n          <NARRATION>Supplier document is a {escape(kind.replace('_', ' '))}, "
                     "not a tax invoice - check before posting.</NARRATION>")

    items_xml = []
    for item in data.get("line_items", []) or []:
        name = escape(_v(item.get("description")))
        qty = _v(item.get("quantity")) or "0"
        rate = _v(item.get("rate")) or "0"
        amount = _v(item.get("amount")) or "0"
        items_xml.append(
            f"""      <ALLINVENTORYENTRIES.LIST>
        <STOCKITEMNAME>{name}</STOCKITEMNAME>
        <ACTUALQTY>{escape(qty)}</ACTUALQTY>
        <BILLEDQTY>{escape(qty)}</BILLEDQTY>
        <RATE>{escape(rate)}</RATE>
        <AMOUNT>{escape(amount)}</AMOUNT>
      </ALLINVENTORYENTRIES.LIST>"""
        )

    return f"""<ENVELOPE>
  <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
  <BODY><IMPORTDATA>
    <REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC>
    <REQUESTDATA>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Purchase" ACTION="Create">
          <PARTYLEDGERNAME>{escape(supplier)}</PARTYLEDGERNAME>
          <VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>
          <REFERENCE>{escape(invoice_no)}</REFERENCE>
          <PURCHASELEDGER>{escape(purchase_ledger)}</PURCHASELEDGER>{narration}
{chr(10).join(items_xml)}
        </VOUCHER>
      </TALLYMESSAGE>
    </REQUESTDATA>
  </IMPORTDATA></BODY>
</ENVELOPE>"""


def render(payload: dict, config: dict) -> Dict[str, str]:
    """Return {extension: content} for the configured format(s)."""
    fmt = (config.get("format") or "csv").lower()
    if fmt == "json":
        return {"json": render_json(payload, config)}
    if fmt == "tally_xml":
        return {"xml": render_tally_xml(payload, config)}
    if fmt == "tally_prime_xml":
        from app.services.connectors.tally_purchase import render as render_tally_purchase
        return {"xml": render_tally_purchase(payload, config)}
    if fmt == "both":
        return {"csv": render_csv(payload, config), "json": render_json(payload, config)}
    return {"csv": render_csv(payload, config)}


AVAILABLE_PROFILES = list(PROFILES.keys())
AVAILABLE_FORMATS = ["csv", "json", "tally_xml", "tally_prime_xml", "both"]
