# The partner API and portal

For an ERP partner (SohamERP, say) whose central server sends its clients'
invoices, orders and GRNs to MediScan and gets the fields back. It follows the
partner's integration document v1.4. What was tested: [PARTNER_UAT.md](PARTNER_UAT.md). The partner's own ERP receiver, its client
list and what its admins can see are in [PARTNER_TIER.md](PARTNER_TIER.md).

## Setting up, in the portal

MediScan registers the partner under **ERP partners**, with a short code
(`SOHAM`) and its first admin. The admin signs in by email or mobile number,
sets their own password, and then:

1. **Documents → Business types.** One for each line of software: Manufacturer
   `MFR`, Distributor `DIST`, Field Force `FF`. One in use can be deactivated,
   not deleted.
2. **Clients → Software products.** Each product gets one business type.
3. **Documents.** The kinds of document each business type scans. Each has a
   confidence threshold (85% unless changed), a limit on rechecks (3), and who
   issues it: a sales invoice is issued by the client, a purchase invoice by its
   supplier. The reader uses the client's own GSTIN to tell buyer from seller,
   so this must be right.
4. **Map fields.** The fields each document returns, their order, and which are
   mandatory. The API returns the mapped fields and nothing else. *Copy mapping
   from* repeats another document's. A document with no fields mapped cannot be
   scanned.
5. **Field Master.** MediScan's fields, and the partner's own. A new field can
   have a hint, a format rule and the documents to map it to. A label the hint
   puts in quotes - `Printed under the address, label "D.L. No."` - is looked
   for on the page.
6. **Users.** An *admin* changes all of this; a *user* only sees the dashboard
   and documents. Both start with a temporary password they must change. Five
   wrong passwords pause a login for 15 minutes. These logins use no licence
   seat.

Codes never change once made: programs use them.

### Field numbers

| fieldId | fieldName | Field Master code | |
|---|---|---|---|
| 1 | CompanyName | `supplier` | The seller, at the top |
| 2 | GSTNNO | `supplier_gstin` | |
| 3 | InvoiceAmount | `final_amount` | |
| 4 | Address | `supplier_address` | |
| 5 | DiscountAmount | `total_discount_amount` | Header |
| 6 | ItemCode | `product_code` | |
| 7 | ItemName | `description` | |
| 8 | Batch | `batch_no` | |
| 9 | ExpDate | `expiry` | As `MM/YY` |
| 10 | Qty | `quantity` | |
| 11 | FreeQty | `free_quantity` | |
| 12 | ItemAmount | `amount` | Taxable amount |
| 13 | GstPer | `gst_percent` | |
| 14 | GstAmount | `gst_amount` | CGST + SGST + UTGST + IGST of the line |
| 15 | DiscountAmount | `discount_amount` | Item |
| 16 | DrugLicenceNo | `dl_no_1` | |
| 17 | MRP | `mrp` | |

These are fixed. MediScan's other fields are numbered from 101 (header) and 301
(item), and a partner's own fields from 1001.

### Training a new field

A partner's own field is not returned at once. It is `TRAINING`, with no value and
never counted as missing, until MediScan is shown to read it well on that
document. **Field Master → Training of your fields** shows each one:

- A **sample** is a document with the field's right value: one an admin uploads,
  or a LIVE scan a user confirmed with a value for the field. UAT scans do not
  count.
- MediScan reads the sample by the labels in the field's aliases and hint, then by
  asking the AI in the words of the hint, and compares. It learns the label the
  right value stands under. Each sample is judged only with what the *others*
  taught.
- With at least 10 samples and 90% of the last 20 right, the field is **Active** and
  is returned. With 20 samples and less, it **needs samples**: clearer ones, or a
  better hint. The partner's contact and admins are emailed either way.
- An active field that falls below 75% goes back to training.
- *Return it now anyway* gives the field before that, marked `LOW_CONFIDENCE`.

What is trained is where to find the field, not the AI model itself.

### Format rules

A custom field's format rule is a regular expression the whole value must match.
Rules that could take very long to run are refused: a repeat inside a repeat, a
repeated choice, look-around and back-references.

### Email

A forgotten password is reset with a code by email. The partner is also emailed when
a field's training ends and 30 days before a key expires. All of it needs `SMTP_HOST` and
`SMTP_FROM` (and usually `SMTP_USER` and `SMTP_PASSWORD`) on the server. Without
them, an admin resets the password in **Users**.

## Keys and tokens

**API credentials** makes one key for each software product and environment. The
client ID, client secret and webhook signing secret are shown once.

- A **LIVE** key works only from the addresses listed for it. A **UAT** key with
  none listed works from anywhere. Both run on the same MediScan server; a scan
  belongs to the environment of the key that sent it, and neither sees the
  other's.
- **Regenerate** makes a new secret; the old one works for 7 more days. If the
  old one leaked, *replace it now* stops it at once. Either way the tokens
  already given stop, so the next call gets `401 INVALID_TOKEN` and a new token.
- **Disable** stops the key and its tokens immediately.
- Five wrong secrets in a row, from an allowed address, lock the key for 15
  minutes. Tokens already given keep working.

Base URL: `https://<mediscan-host>/api/partner/v1`. JSON in UTF-8, names in
camelCase, HTTPS only.

```
POST /auth/token
{ "clientId": "ms_soham_mfr_live", "clientSecret": "..." }

200 { "accessToken": "...", "tokenType": "Bearer", "expiresIn": 3600, "partnerId": 1,
      "software": {...}, "businessType": { "id": 1, "code": "MFR", "name": "Manufacturer" } }
```

Keep the token and use it for every client and every invoice of that software
until fewer than 5 minutes remain. Send it as `Authorization: Bearer ...`.

| Method and path | |
|---|---|
| `GET /business-types` | The business type of this key |
| `GET /documents?businessTypeCode=MFR` | Its documents, with threshold and recheck limit |
| `GET /documents/{documentCode}/fields` | The fields a scan returns, in order |

### Behind a proxy

MediScan takes the caller's address from the `X-Real-IP` header its own proxy
sets, and only when the connection comes from this machine or a private network.
The proxy must overwrite that header, as `partner-deploy/Caddyfile` does (nginx:
`proxy_set_header X-Real-IP $remote_addr;`), and must take bodies of 26 MB and wait
60 seconds for an answer.

## Sending a document

```
POST /scan/upload        multipart/form-data
file             = INV_7781.pdf          PDF, JPG or PNG, up to 10 MB
businessTypeCode = MFR
documentCode     = PURCH_INV
wauid            = WA-MFR-CMP001-20261225-000123
softwareInfo     = { "softwareName": "Soham Pharma ERP", "softwareVersion": "5.2.1",
                     "clientCompanyCode": "CMP001", "clientCompanyName": "ABC Pharma Ltd.",
                     "userCode": "U045", "userName": "Ramesh",
                     "branchCode", "machineName" or "deviceId", "financialYear", "referenceNo", "extra": {} }
callbackUrl      = https://...           optional; replaces the key's webhook URL
waitSeconds      = 0-30                  optional; 25 unless given
```

- **200** with the result when it is ready in time. **202** with
  `"status": "PROCESSING"` when it is not: it goes on, and the result follows by
  webhook, `/status` or the changes feed.
- **A WAUID** is 1 to 50 letters, digits, `-` and `_`, unique for the partner in
  each environment. The same WAUID with the same file gives the scan already
  there, with `"duplicate": true`; with a different file, `409
  WAUID_ALREADY_USED`. So a call that timed out is always safe to send again.
- **One WAUID is one document.** A PDF holding several invoices is not split.
- **The client** is made in MediScan the first time its `clientCompanyCode`
  arrives, or found when the partner already has a client whose ERP client ID is
  that code. A client suspended in MediScan gets `403 CLIENT_COMPANY_SUSPENDED`.
  Its LIVE and UAT scans are kept apart, so tests never teach real readings.
- These scans are followed in the partner's portal. They do not appear in the
  client's own MediScan review queue.

## The result

`GET /scan/{wauid}`, and the answer of an upload that finished in time:

```
{ "scanId": 50231, "wauid": "...", "businessType": "MFR", "documentCode": "PURCH_INV",
  "status": "RECHECK_REQUIRED", "attemptNo": 1, "resultAttemptNo": 1, "overallConfidence": 91.4, "pages": 2,
  "header":  [ { "fieldId": 1, "fieldName": "CompanyName", "value": "...", "confidence": 98.2,
                 "mandatory": true, "fieldStatus": "OK" }, ... ],
  "details": [ { "rowNo": 1, "fields": [ ... ] } ],
  "validations": [ { "code": "LOW_CONFIDENCE", "fieldId": 9, "fieldName": "ExpDate", "rowNo": 1, "message": "..." } ],
  "documentUrl": "https://.../files/...", "processedOn": "2026-12-25T10:42:18+05:30" }
```

| Status | |
|---|---|
| `PROCESSING` | Being read |
| `SUCCESS` | Every mandatory field found, every value at or above the threshold, no check failed |
| `RECHECK_REQUIRED` | Something in `validations` needs a look |
| `RECHECK_IN_PROGRESS` | `header` and `details` are still the attempt before, named by `resultAttemptNo` |
| `RECHECKED` | The new result; what is still in doubt is in `validations` |
| `CONFIRMED` | Accepted, with the final values |
| `FAILED` | `error` says why: `UNREADABLE_DOCUMENT` (scan it again) or `READING_UNAVAILABLE` (ask for a document recheck later) |

`fieldStatus` is `OK`, `LOW_CONFIDENCE`, `MISSING`, `INVALID`, `TRAINING` or
`CORRECTED`. An optional field that is `MISSING` does not ask for a recheck.

`validations` codes: `MANDATORY_MISSING`, `LOW_CONFIDENCE`, `INVALID_GSTIN`,
`INVALID_FORMAT`, `INVALID_DATE`, `TOTAL_MISMATCH`, `ITEM_COUNT_MISMATCH`,
`UNREADABLE_PAGE`, `NOT_RECHECKED`, and `CHECK_FAILED` for MediScan's other
checks. A check is told only when it is about a mapped field.

Values are text: money as `18450.00`, dates as `2026-12-20`, `ExpDate` as
`08/28`, quantities and percents without trailing zeros. A value that is not of
its kind comes back as printed, `INVALID`.

`documentUrl` opens the file for 15 minutes without a token.
`GET /scan/{wauid}/file?attemptNo=` gives it with one.
`GET /scan/{wauid}/attempts` gives every attempt with its own values and the
recheck that asked for it.

## Recheck

```
POST /scan/{wauid}/recheck
{ "level": "FIELD", "reason": "Address missing, expiry unclear", "waitSeconds": 30,
  "requestedBy": { "userCode": "U045", "userName": "Ramesh" },
  "fields": [ { "fieldId": 4 }, { "fieldId": 9, "rowNo": 1, "userValue": "08/28" } ] }
```

- `FIELD` asks again about up to 12 fields and leaves the rest alone.
- `DOCUMENT` reads the whole document again, then asks about each field still in
  doubt. To send a clearer file, use multipart/form-data with `level`, `file`,
  and `requestedBy` as JSON.
- Without `waitSeconds` the answer is always **202** with `recheckId`. With it,
  **200** and the full result when it is ready in time.
- A changed field has `previousValue` and `correctedBy`; `changedFields` lists them.
- A `userValue` is checked against the page. Where the two agree it is accepted;
  where they differ, the page's value stays, marked `LOW_CONFIDENCE`. The user's
  own value goes in with the confirmation.
- Asking again for the recheck already running gives that one. Otherwise a scan
  being checked gives `409 STILL_PROCESSING`; after the document's limit,
  `409 RECHECK_LIMIT_REACHED`.

### When MediScan's people check it

MediScan can put a partner's rechecks through its own review, under **ERP partners
→ Our people check its rechecks**. A recheck the automatic pass cannot settle then
waits in **Partner rechecks**, the longest wait first, and `retryAfterSeconds` is
300. A reviewer compares the document with the reading and finishes it; what they
corrected has `correctedBy: MEDISCAN_REVIEW`. Switch it on only when someone is
there: these rechecks wait for a person. Switching it off finishes them as they are.

## Confirm

```
POST /scan/{wauid}/confirm
{ "confirmedBy": { "userCode": "U045" }, "erpVoucherNo": "PI/26-27/00981",
  "header": [ { "fieldId": 4, "value": "..." } ],
  "details": [ { "rowNo": 1, "fields": [ { "fieldId": 9, "value": "08/28" } ] } ] }
```

Send only what the user changed; the rest is accepted as it was. A `rowNo` one
past the last adds a row. The corrections teach MediScan this client's supplier.
A confirmed scan is closed: it cannot be rechecked or confirmed again.

## Getting results

Each key is set to `WEBHOOK`, `POLLING` or `BOTH`.

**Webhook.** MediScan posts to the callback URL when a scan or recheck is done:

```
X-MediScan-Timestamp: 1798188000
X-MediScan-Signature: sha256=<HMAC-SHA256(webhook secret, timestamp + "." + body)>
{ "event": "RECHECK_COMPLETED", "wauid": "...", "scanId": 50231, "status": "RECHECKED", "attemptNo": 2, "timestamp": "..." }
```

Events: `SCAN_COMPLETED`, `RECHECK_COMPLETED`, `SCAN_FAILED`. Compute the
signature over the body exactly as received, refuse a timestamp older than 5
minutes, answer 2xx within 10 seconds, then read the result with the API. An
unanswered callback is sent again after 1 minute, 5 minutes, 30 minutes and 2
hours.

**Polling.** `GET /scans/changes?afterChangeId=N&limit=200` gives every change of
status since N, in order. Keep `nextAfterChangeId` and send it next time. Once a
minute for each key, or at once while `hasMore` is true. Changes are kept for 90
days. For a user waiting on screen, `GET /scan/{wauid}/status` once in 5 seconds.

`GET /scans?from=&to=&documentCode=&status=&clientCompanyCode=&search=&page=&pageSize=`
lists the key's scans, newest first.

`GET /dashboard/summary?from=&to=` gives the portal's counts for this key's software.

## The portal's dashboard

Every login of the partner sees it. Live scans and UAT tests are shown apart.

- **Scans**: totals, uploads by day, one line for each document type with its most
  troublesome field, and the list, with filters for date, business type, document,
  software, client, branch, user, status and WAUID or reference number. The list and
  the summary download as Excel or CSV (up to 20,000 scans).
- **One scan**: the document beside its result. Choosing a value outlines where it
  stands on the page: from the PDF's own words, or by the server's local OCR for a
  photo or scan. Also its recheck history, software details, and downloads.
- **Recheck queue**: results in doubt nobody has settled, the longest wait first.
- **Field accuracy**: how often each field was right the first time.
- **Result delivery**: finished results the partner's server has not read, and
  webhook callbacks not taken, which an admin can send again.

Days are Indian days, 12 midnight to 12 midnight.

## What is not in this version

- A one-time code at sign-in (the document marks it optional).
- Training of the AI model itself: a new field is learned by its labels and hint.
- Limits are counted in one server process. Running several needs a shared store.

## Errors

Every error has the same body, and `X-Trace-Id` in the headers:

```
{ "error": { "code": "WAUID_ALREADY_USED", "message": "...", "traceId": "8c1f..." } }
```

| HTTP | Code |
|---|---|
| 400 | `INVALID_REQUEST`, `INVALID_FILE_TYPE`, `FILE_TOO_LARGE`, `INVALID_WAUID` |
| 401 | `INVALID_CREDENTIALS`, `TOKEN_EXPIRED`, `INVALID_TOKEN`, `CLIENT_LOCKED` |
| 403 | `BUSINESS_TYPE_NOT_ALLOWED`, `IP_NOT_ALLOWED`, `CLIENT_DISABLED`, `CLIENT_COMPANY_SUSPENDED` |
| 404 | `WAUID_NOT_FOUND`, `DOCUMENT_NOT_FOUND` |
| 409 | `WAUID_ALREADY_USED`, `RECHECK_LIMIT_REACHED`, `ALREADY_CONFIRMED`, `STILL_PROCESSING`, `SCAN_FAILED` |
| 422 | `DOC_NOT_CONFIGURED`, `UNREADABLE_DOCUMENT` |
| 429 | `RATE_LIMITED`, with `Retry-After` |
| 500, 503 | `SERVER_ERROR`: send it again with the same WAUID |
