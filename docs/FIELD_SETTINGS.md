# Field settings: Field Master, software defaults, client overrides

MediScan reads every field a bill prints, every time - its checks (qty × rate, GST, totals) need every column,
and a digital PDF is read without AI anyway. The settings decide what each client **gets** and what it **must
have**:

| Setting | Result |
|---|---|
| Enabled + Mandatory | Delivered. Left empty, the bill stays in review: approval is refused until it is filled in. |
| Enabled + Optional | Delivered when the bill has it. Empty does not block anything. |
| Disabled | Left out of the invoice API and of what is sent to the software. |

## The three levels

1. **Field Master** (Admin → Field Master). Every field, with code, display name, header or detail, data type,
   description, aliases (how bills print it), sample values, default type (mandatory or optional) and status.
   - The fields MediScan reads are listed as built-in (41 header, 40 detail). Their aliases, description, default
     type and status can be changed; their code and type cannot.
   - A new field takes effect at once, with no code change. It starts disabled everywhere until a software
     enables it.
   - MediScan's admin keeps fields for everyone; a partner can add fields of its own, seen only by its software
     and clients.
2. **Software defaults** (Partner console → Software products → Field settings). For each field: use the
   Field Master default, or Enabled · Mandatory, Enabled · Optional, Disabled. Every client using the software
   gets these.
3. **Client overrides** (Partner console → a client → Field settings next to a software it uses). Only the
   fields changed for that client are stored. Every other field follows the software default, including later
   changes to it. **Reset** takes a field back to the software default.

Priority: client override, then software default, then Field Master default. Every change at levels 2 and 3 is
kept with who made it, when, and the setting before and after (shown under each table; also
`GET …/fields/history`).

## How custom fields are read

Without an extra AI call, so the free AI tier is not used up:

- **Header field:** the value printed after one of its aliases, on the same line or alone on the line below. For
  example, "P.O. Number: PO-2026-1052", "PO No. PO-2026-1052", or "Order Ref." with "PO/2026/77" on the next
  line.
- **Detail field:** each line's value in the column whose printed heading is one of its aliases (the reader
  already keeps every column it has no field for, by its heading).
- **Supplier's own words:** also tried, once learned (below).

A value is taken only when it has the field's data type (a reference has a digit; a date is a date) and the
labels lead to that one value. It arrives at 80% confidence for the reviewer to confirm; anything uncertain is
left empty. Only the custom fields the bill's software enables are read.

**Learning from approved corrections.** When a reviewer types a custom value and the bill is approved, the
words printed in front of it ("Cust Order Ref"), or the column it sits in, are remembered for that supplier in
that workspace. That supplier's next bill arrives filled in. The approved value is also added to the field's
sample values in the Field Master. A correction that is never approved teaches nothing. No model is retrained.

## Which software a bill is for

A client may use several software products. A bill is for:

- the `software` code given at upload (`POST /api/v1/invoices/upload`, form field `software`, or the web/app upload);
- else the software set on the API key that uploaded it;
- else the client's only software, when it uses exactly one;
- else none, and the bill behaves exactly as before: every field, nothing mandatory.

## Where it shows

- **Invoice API**:
  - `GET …/result` leaves out disabled fields and includes each enabled custom field.
  - `missing_mandatory` lists the codes still empty, and `software` names the software.
  - `PUT …/result` accepts custom field codes, and `approve` answers `409` with `missing_mandatory` until they
    are filled.
- **Delivery to the software**: `data` leaves out disabled fields and `software` names it. A bill for no
  software is sent exactly as before.
- **Review screens** (web and app): custom fields appear with the bill's fields and each line's. A note says
  which mandatory fields are still empty.

## API

| Who | Call |
|---|---|
| Platform admin | `GET/POST /v1/platform/fields`, `PATCH /v1/platform/fields/{id}` |
| Partner admin | `GET/POST /v1/partner/fields`, `PATCH /v1/partner/fields/{id}` (own fields) |
| Partner admin | `GET/PUT /v1/partner/software/{id}/fields`, `GET …/fields/history` |
| Partner admin | `GET/PUT /v1/partner/clients/{org}/software/{id}/fields`, `GET …/fields/history` |
| Any user | `GET /v1/org/field-settings` - what applies to their organisation |

`PUT` takes `{"fields": [{"code": "supplier_gstin", "enabled": true, "requirement": "mandatory"},
{"code": "expiry", "enabled": false}, {"code": "mrp", "reset": true}]}`.
