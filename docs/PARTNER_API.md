# The partner API and portal

For an ERP partner (SohamERP, say) whose central server sends its clients'
invoices, orders and GRNs to MediScan and gets the fields back. It follows the
partner's integration document v1.4. The partner's own ERP receiver, its client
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

### Format rules

A custom field's format rule is a regular expression the whole value must match.
Rules that could take very long to run are refused: a repeat inside a repeat, a
repeated choice, look-around and back-references.

### Email

A forgotten password is reset with a code by email, which needs `SMTP_HOST` and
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
The proxy must overwrite that header, as `deploy/nginx.example.conf` and
`partner-deploy/Caddyfile` do.

### Errors

Every error has the same body, and `X-Trace-Id` in the headers:

```
{ "error": { "code": "WAUID_ALREADY_USED", "message": "...", "traceId": "8c1f..." } }
```

| HTTP | Code |
|---|---|
| 400 | `INVALID_REQUEST`, `INVALID_FILE_TYPE`, `FILE_TOO_LARGE`, `INVALID_WAUID` |
| 401 | `INVALID_CREDENTIALS`, `TOKEN_EXPIRED`, `INVALID_TOKEN`, `CLIENT_LOCKED` |
| 403 | `BUSINESS_TYPE_NOT_ALLOWED`, `IP_NOT_ALLOWED`, `CLIENT_DISABLED` |
| 404 | `WAUID_NOT_FOUND`, `DOCUMENT_NOT_FOUND` |
| 409 | `WAUID_ALREADY_USED`, `RECHECK_LIMIT_REACHED`, `ALREADY_CONFIRMED` |
| 422 | `DOC_NOT_CONFIGURED`, `UNREADABLE_DOCUMENT` |
| 429 | `RATE_LIMITED`, with `Retry-After` |
| 500, 503 | `SERVER_ERROR`: send it again with the same WAUID |
