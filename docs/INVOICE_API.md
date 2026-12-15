# MediScan Invoice API

For partner apps such as MRBuddy that show their own screens and use MediScan to read
supplier invoices. Live Swagger: `https://<your-mediscan-host>/docs` (section **Invoice API**).

Base path: `/api/v1/invoices`

## Signing in

Either of:

| Method | Header | When |
|---|---|---|
| API key | `X-API-Key: msk_…` | A program acting for one workspace. An organisation admin makes the key in **Organisation → API keys**. It is shown once. |
| User token | `Authorization: Bearer <token>` | A person signed in with their MediScan email and password (`POST /v1/auth/login`, form fields `username`, `password`). |

A key works in its one workspace and acts for the admin who made it. Revoke it in the same screen; it stops working at once.

## The calls

| # | API | Method and path |
|---|---|---|
| 1 | Upload invoice | `POST /api/v1/invoices/upload` |
| 2 | Process invoice | `POST /api/v1/invoices/{invoiceId}/process` |
| 3 | Processing status | `GET /api/v1/invoices/{invoiceId}/status` |
| 4 | Get invoice result | `GET /api/v1/invoices/{invoiceId}/result` |
| 5 | Update invoice result | `PUT /api/v1/invoices/{invoiceId}/result` |
| 6 | Approve invoice | `POST /api/v1/invoices/{invoiceId}/approve` |
| 7 | Invoice history | `GET /api/v1/invoices/history` |
| 8 | Invoice details | `GET /api/v1/invoices/{invoiceId}` |
| 9 | Cancel invoice | `POST /api/v1/invoices/{invoiceId}/cancel` |

### 1. Upload

`multipart/form-data`: `file` (PDF, JPG or PNG), optional `allow_duplicate` (`true` to read a file uploaded before again).

```json
{
  "invoice_id": "doc_45e970964bb4",
  "invoice_ids": ["doc_45e970964bb4"],
  "status": "queued",
  "duplicate": false,
  "message": null
}
```

Reading starts at once. A PDF holding several invoices gives one invoice each (`invoice_ids`). The same file
uploaded again returns the earlier invoice with `"duplicate": true`.

### 2. Process

Reading starts on upload, so this reports where it is. It reads again when the reading failed, or when the body
is `{"reprocess": true}` and the invoice is still in review. Response as in 3.

### 3. Status

```json
{ "invoice_id": "doc_45e970964bb4", "status": "processing", "ready": false, "progress": "3/12", "message": null }
```

`status` is one of `queued`, `processing`, `needs_review`, `approved`, `pushed` (sent to the shop's software),
`failed` or `cancelled`. Fetch the result once `ready` is `true`. Poll every 2–3 seconds; most bills are read
within seconds, long scanned PDFs take longer.

### 4. Result

Fields are named by code - the same names as the export columns.

```json
{
  "invoice_id": "doc_45e970964bb4",
  "status": "needs_review",
  "document_kind": "invoice",
  "overall_confidence": 0.98,
  "header": {
    "supplier": { "value": "SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED", "confidence": 1.0 },
    "supplier_gstin": { "value": "24AAKCM3927B1ZQ", "confidence": 1.0 },
    "invoice_no": { "value": "D-00004", "confidence": 1.0 },
    "invoice_date": { "value": "16-10-2023", "confidence": 1.0 },
    "po_no": { "value": null, "confidence": null },
    "tcs_amount": { "value": "60.29", "confidence": 1.0 },
    "final_amount": { "value": "602989.00", "confidence": 1.0 }
  },
  "details": [
    {
      "line": 1,
      "fields": {
        "description": { "value": "PERACETAMOL 0", "confidence": 1.0 },
        "batch_no": { "value": "PK01", "confidence": 1.0 },
        "expiry": { "value": "Mar-26", "confidence": 1.0 },
        "quantity": { "value": "9850", "confidence": 1.0 },
        "mrp": { "value": "95.00", "confidence": 1.0 }
      },
      "extras": [{ "label": "Q.Dis.", "value": "1" }]
    }
  ],
  "open_checks": [
    { "id": "bill_to_gstin_valid", "label": "Bill-to GSTIN is valid", "message": "…" }
  ],
  "missing_mandatory": []
}
```

(Shortened: every header and detail code is always present, with `null` when the bill does not print it.)
`extras` are columns the bill printed that have no field of their own, by their printed heading.
`open_checks` are checks that did not add up; each must be confirmed to approve (6).

Header codes: `supplier`, `supplier_gstin`, `supplier_pan`, `supplier_email`, `supplier_address`,
`dl_no_1`…`dl_no_4`, `dl_date_1`…`dl_date_4`, `bill_to_name`, `bill_to_gstin`, `bill_to_pan`, `bill_to_address`,
`ship_to_name`, `ship_to_gstin`, `ship_to_pan`, `ship_to_address`, `document_title`, `invoice_no`, `invoice_date`,
`due_date`, `irn`, `eway_bill_no`, `lr_no`, `lr_date`, `transport`, `po_no`, `po_date`, `total_taxable_amount`,
`total_discount_amount`, `total_gst_amount`, `total_cgst_amount`, `total_sgst_amount`, `total_igst_amount`,
`total_utgst_amount`, `round_off`, `tcs_amount`, `final_amount`, `amount_payable`.

Detail codes: `description`, `product_code`, `manufacturer`, `pack`, `uom`, `hsn`, `batch_no`, `expiry`,
`mfg_date`, `quantity`, `free_quantity`, `total_quantity`, `mrp`, `ptr`, `pts`, `rate`, `rate_source`,
`discount_percent`, `discount_amount`, `scheme`, `scheme_percent`, `scheme_value`, `cd_percent`, `cd_amount`,
`gross_amount`, `amount`, `gst_percent`, `cgst_percent`, `cgst_amount`, `sgst_percent`, `sgst_amount`,
`igst_percent`, `igst_amount`, `utgst_percent`, `utgst_amount`, `net_amount`, `free_supply`, `wp_percent`,
`wp_amount`.

### 5. Update result

```json
{
  "header": { "po_no": "PO-2026-1052" },
  "details": [
    { "line": 1, "batch_no": "PK01" },
    { "line": 2 },
    { "description": "NEW ITEM", "quantity": "10", "batch_no": "NB1" }
  ]
}
```

- `header`: only the codes named change. `null` clears a field.
- `details`, when sent, is the whole list of lines. `{"line": n, …}` keeps line n as read and changes the codes
  named; an entry without `line` is a new line; a line left out is removed. Leave `details` out to keep every line.

Saving re-runs the bill's checks and returns the result as in 4. Changing an approved invoice sends it back to
`needs_review`. Each change is stored with the value read, the value corrected, who and when.

### 6. Approve

```json
{ "acknowledged": ["bill_to_gstin_valid"] }
```

Every id in `open_checks` must be listed - confirmed against the paper - or the approval is refused with
`409` and the checks still open. Response as in 3, with `"status": "approved"`.

### 7. History

`GET /api/v1/invoices/history?status=&from_date=2026-12-01&to_date=2026-12-31&search=&limit=50&offset=0`

```json
{
  "total": 1,
  "items": [{
    "invoice_id": "doc_45e970964bb4", "status": "needs_review", "uploaded_at": "2026-12-15T09:12:03Z",
    "supplier": "SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED", "supplier_gstin": "24AAKCM3927B1ZQ",
    "invoice_no": "D-00004", "invoice_date": "16-10-2023", "final_amount": "602989.00",
    "line_count": 4, "part_no": null, "part_count": null
  }]
}
```

Newest first. Cancelled invoices appear only with `status=cancelled`. `search` matches part of the supplier
name, GSTIN or invoice number.

### 8. Details

A history item, plus `result` (as in 4, once read), `pages`, `other_parts` (other invoices from the same file),
`deliveries` (where it was sent: `connection`, `state`, `reference` - the software's voucher number - and
`message`) and `cancelled` (`at`, `reason`) for a cancelled invoice.

### 9. Cancel

```json
{ "reason": "Uploaded twice" }
```

The invoice is kept, marked `cancelled`, and leaves the history list. Asking again changes nothing. An invoice
already sent to the shop's software (`pushed`) is cancelled in that software instead: `409`.

## Errors

Errors return an HTTP status and `{"detail": "…"}` in plain words, safe to show to the user.

| Status | Meaning |
|---|---|
| 400 | The file cannot be read (wrong type, blank, damaged). `detail` says why. |
| 401 | No sign-in, or the key or token is wrong, revoked or expired. |
| 403 | The organisation's licence does not allow this (inactive, expired). |
| 404 | No such invoice in this workspace. |
| 409 | Not possible in the invoice's state: still reading, cancelled, checks to confirm, already sent. |
| 413 | The file is larger than the upload limit. |
| 422 | A field code or line number in an update is not known. |
| 429 | Too many requests; wait a moment. |

## Learning from corrections

Corrections teach how a supplier's bills are read. For a partner's clients this happens only once the invoice is
approved (an owner can change it in **Settings → Learn only from approved bills**), so a correction typed and
then abandoned teaches nothing.
