# MediScan — External Integration Guide

How to receive approved documents from MediScan into your pharmacy software.
There are three connector types; all deliver the **same versioned payload**.

## Push payload (v1.0)

Every delivery — webhook body, exported JSON file, or agent payload — has this shape:

```json
{
  "payload_version": "1.0",
  "event": "document.approved",
  "document_id": "doc_ab12cd34ef56",
  "shop_id": "…",
  "org_id": "…",                       // the client organisation
  "partner_id": null,                  // the ERP partner the client came through, if any
  "workspace": { "id": "…", "name": "Krush Pharma", "erp_ref": "SOHAM-0042" },
  "doc_type": "prescription",          // or "invoice"
  "overall_confidence": 0.91,
  "schema_version": "1.0",
  "data": { … type-specific fields … },
  "meta": { "overall_confidence": 0.91, "language": "en",
            "pipeline": "gemini", "warnings": ["prescriber.registration_no"] }
}
```

`org_id`, `partner_id` and `workspace` say whose bill it is. `workspace.id`
equals `shop_id`; `workspace.erp_ref` is the ERP's own ID for that client
workspace, set by the ERP partner ([PARTNER_TIER.md](PARTNER_TIER.md)), and is
`null` when none is set. They were added within v1.0: receivers that ignore
unknown fields are unaffected.

Each leaf field in `data` is `{ "value": <string|null>, "confidence": <0..1> }`.
Normalized companions may appear (e.g. `strength.normalized = {amount, unit}`,
dates as `normalized: "YYYY-MM-DD"`).

### Prescription `data`
`patient{name,age,gender}`, `prescriber{name,registration_no}`,
`medications[]{name,strength,form,frequency,duration,instructions}`.

### Invoice `data`
`supplier{name,gstin,address}`, `invoice{invoice_no,invoice_date,total_amount,round_off}`,
`line_items[]{description,pack,batch_no,expiry,quantity,free_quantity,mrp,ptr,pts,`
`rate,rate_source,discount_percent,amount,hsn,gst_percent}`.

`total_amount` is the bill's **Net Amount** - its final value after round-off,
as the review screens label it. `round_off` is the round-off the bill prints,
signed (`"0.04"`, `"-0.36"`), or null when the bill prints none; it is never
invented. In flat export rows they are `invoice_net_amount` (also
`final_amount`) and `round_off`; a line's own `net_amount` is that line's.

**Prices are not interchangeable.** An Indian pharma invoice prints several per
line, so each has its own field:

| Field | Meaning |
|---|---|
| `mrp` | Maximum Retail Price — what the customer pays |
| `ptr` | Price To Retailer — what the pharmacy pays per unit |
| `pts` | Price To Stockist |
| `rate` | **The rate the line was billed at.** Always populated — this is the field to import. |
| `rate_source` | Which column `rate` came from, as the supplier printed it: `"RATE"`, `"PTR"` or `"PTS"`. Carries `confidence: null` (it is a label, not a reading). |

`quantity` is the billed quantity only; scheme/bonus goods are in
`free_quantity` and must be added to stock separately.

### Invoice integrity (`meta`)
Every invoice is cross-checked before it can be approved. Read these if you
reconcile on your side:

| Key | Meaning |
|---|---|
| `copies_detected` | Printed copies found in one file (GST invoices are often Original/Duplicate/Triplicate). Only the first is extracted. |
| `duplicates_removed` | Identical rows collapsed after extraction. |
| `stated_item_count` | The item count the invoice prints about itself, when present. |
| `line_items_total` | Sum of the line `amount` values. |
| `total_reconciles` | `true` when the printed total matches either the taxable sum or that sum plus per-line GST (tolerance: the greater of ₹5 or 2%) — an Indian grand total is tax-inclusive while line amounts are taxable value. `false` when neither matches, `null` when no total could be read at all. |
| `billed_rate_column` | Which printed price column the bill turned out to be charged on (`rate`, `ptr`, `pts`), decided from amount ÷ quantity rather than from the column's name. |

Any mismatch also appears in plain language in `meta.warnings`.

> **Versioning:** additive fields may appear within v1. Renames/removals bump
> `payload_version`. Pin to the major version and ignore unknown fields.
> `ptr`, `pts`, `pack`, `free_quantity`, `discount_percent` and `rate_source`
> were added in this way; `rate` keeps its meaning and is still always set.

---

## Export profiles

### Tally purchase XML pilot

Choose a `file_export` connector with `format: "tally_prime_xml"` to enable the
purchase-specific preflight and download on an invoice review page. This is a
separate format; existing `tally_xml`, CSV and JSON mappings are unchanged.
The shop owner maps the Tally company, supplier ledger, purchase ledger, unit,
tax ledgers and each stock item in the review panel. Every pharmaceutical
batch/expiry pair must also be confirmed against the existing Tally batch
master. The XML references that batch but **does not create or update its expiry
date**. The export blocks on non-invoices, a malformed or missing quantity,
missing batch/expiry, missing mapping, or a total that does not balance exactly.
An approved invoice can be downloaded, including one already delivered through
a separate automatic connector.

The first download records an export revision and its XML hash. Another
download of that invoice is blocked while its outcome is unknown. After trying
the import, the shop owner records either **not imported**, with the reason,
or **reported imported**, with the Tally voucher reference, matching stock-line
count and total, and confirmation that billed/free quantities, batches and
expiries were checked. A not-imported outcome permits a new reviewed download
revision. A reported import blocks further downloads. The ordinary document
Push action skips this manual pilot connector; it cannot turn a generated XML
file into a successful Tally delivery. Disabling the connector preserves its
download and outcome history.

For manual import, use TallyPrime's Import → Transactions flow and check the
Exceptions report and Purchase Register afterwards. An XML download confirms
only that MediScan's preflight passed; it does not confirm Tally accepted the
voucher. Import behavior, ledger names and batch settings must be validated
against a pilot Tally company before calling this integration certified. See
[Tally's XML sample and prerequisites](https://help.tallysolutions.com/sample-xml/)
and [Tally's import instructions](https://help.tallysolutions.com/import-data-from-xml-or-json/).
The owner report is an attestation, **not** a response from Tally. Re-importing
the same XML outside MediScan can still duplicate or alter a voucher depending
on Tally's import settings. A corrected invoice that was already imported needs
the corresponding Tally entry reviewed or reversed before a new purchase is
entered; the pilot does not automate that reconciliation.

`profile` picks a ready-made column layout; `columns` overrides it entirely.

| Profile | Use it for |
|---|---|
| `generic` | A stable, minimal column set. **Its shape never changes** — safe to import against. |
| `detailed` | Everything we extract: pack, free qty, MRP, PTR, PTS, rate + rate source, discount, HSN, GST. |
| `marg` / `vyapar` / `tally` | Matched to those products' import layouts. |
| `client_full` | 68 columns: 33 original invoice-header fields, `TotalGSTAmount`, then 34 line fields, under an integrating client's own names (`CustomerName`, `BillToGSTINNO`, `SCGSTAmount`, ...). In this profile **`Customer*` means the SUPPLIER** - on a purchase import that is the party master your software needs, and the party whose drug licence numbers the invoice prints. Your own details are on `BillTo*` / `ShipTo*`. |
| `client_full_dl4` | The same columns and order as `client_full`, followed by `CustomerDLNo4` and `CustomerDLDate4`. Select this profile only after the ERP importer accepts the two extra trailing columns. |

**If your shop receives scheme goods (10+2), use `detailed` or add
`free_quantity` to a custom `columns` list.** `generic` carries only the billed
quantity, so scheme units would never reach your stock.

---

## The same columns over the API

A webhook connector normally receives the nested `data` above. Set a `profile`
(or your own `columns`) on the connector and the payload additionally carries:

```json
{
  "data":        { "...": "the full nested extraction, unchanged" },
  "row_columns": ["CustomerName", "InvoiceNo", "...", "SchemeValue"],
  "rows":        [ { "CustomerName": "ACME PHARMA LTD", "ProductName": "MED 1", "...": "..." } ]
}
```

One object per line item, keyed by that profile's column names, with the
invoice-level fields repeated on each row - the same values the CSV export
produces, so a shop reconciling one against the other cannot see two answers.
`data` is untouched, so existing integrations keep working.

---

## Monitoring

`GET /v1/documents/stats?days=30` returns extraction health for your shop:
counts by status / doc type / pipeline, and for invoices the share that
reconcile against their printed total, the share handled by the exact PDF
parser rather than the AI fallback, duplicate rows removed, and multi-copy PDFs
seen. `warnings` carries plain-language flags worth acting on.

`POST /v1/documents/{id}/report` with `{"note": "..."}` flags an extraction as
wrong. The note is stored with what the pipeline produced and the stored file
reference, so the case can be reproduced exactly.

---

## Connector 1 — Webhook

MediScan sends `POST <your-url>` with the JSON payload. Configure a **secret** to
enable HMAC-SHA256 signing.

**Headers**
- `X-MediScan-Signature: sha256=<hex>` — HMAC-SHA256 of the **raw body** using your secret
- `X-MediScan-Payload-Version: 1.0`

**Verify (Python)**
```python
import hmac, hashlib

def verify(secret: str, raw_body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)
```

Respond `2xx` to acknowledge receipt. For confirmed ERP import, return JSON
`{"status":"imported","external_reference":"<ERP voucher ID>"}`; a plain `2xx`
or `{"status":"received"}` confirms only transport receipt. A JSON
`{"status":"rejected","reason":"..."}` on `2xx` records a failed delivery.
Non-2xx / timeouts are retried with exponential backoff (default 3 attempts).
The delivery record keeps the attempt count and latest response. See the
[partner implementation guide and example files](ERP_WEBHOOK_PARTNER_GUIDE.md).

---

## Connector 2 — File export (CSV / JSON)

MediScan renders `<document_id>.csv` and/or `<document_id>.json` into a folder
accessible to the **MediScan server**. Without that configured output folder,
delivery fails rather than reporting success. CSV is flattened to one row per
medication / invoice line item. For a folder on a shop PC, use the desktop agent.
The TallyPrime pilot has its own manual XML download on the invoice review page.

---

## Connector 3 — Desktop agent

For software with no API and no shared folder reachable from the cloud. A small
Windows companion app pairs once with a one-time code, then pulls approved
documents and writes CSV/JSON locally. A queued job remains approved until
the agent confirms the file write. That acknowledgement does not prove the ERP
imported it. See `desktop-agent/README.md`.

---

## Idempotency

Delivery is idempotent per `(document_id, connector)`. Re-pushing never
double-posts an already-delivered document; previously failed deliveries are
retried. Use `document_id` as your dedupe key on the receiving side.
