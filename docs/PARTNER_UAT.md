# Acceptance test of the Soham requirements

Run on 31 December 2026 against a real server on PostgreSQL 16, over HTTP as Soham's server would call it, and in
a browser as MediScan's admin, a partner admin and a view-only user. Every document in it was made up. A stand-in
answered for the AI in these runs. The real AI was then asked, the same day, for a phone photo, a recheck of its
fields, a sales order, and a partner's own field known only by its hint: all right
(`backend/tests/live/test_live_partner.py`, which runs again every night).

| Part | Requirements checked | Pass |
|---|---|---|
| Integration document v1.4, steps 1-6: portal, masters, mapping, keys, tokens | 37 | 37 |
| Steps 7-10 and the API reference: scan, result, recheck A and B, confirm, delivery, review, training, dashboard | 49 | 49 |
| First requirements document: hierarchy, Field Master, defaults, overrides, correction, the nine MRBuddy APIs | 30 | 30 |
| 40 invoices at once, AI outage, server restart during a reading, rate limit | 5 | 5 |
| The portal's screens | 20 | 20 |

## What it found, now corrected

| Found | Now |
|---|---|
| `GST% \| CGST \| SGST` columns: the whole rate was read as the CGST rate (5% became 7.5%) | Read as the whole rate; 48 column layouts are tested |
| A supplier that prints no GSTIN was given the buyer's, with full confidence | Left missing, so the scan asks for a recheck |
| Two training samples read at the same moment: a field could stay "1 sample short" for good | Each is counted |
| A `Sch.` column beside the quantity was not read | Read as free quantity |
| The supplier's address ran on into "Bill To" or the GRN number | Ends where it ends |
| `TOTAL_MISMATCH` named one figure | Names both |
| `GstAmount` was missing from the partner's Field Master list | Listed |

## Not covered

- **Real documents from Soham's clients.** Send a few GRNs, sales orders and photos of each kind through a UAT key.
- **Email** in production, until the server has an SMTP account.
- **A one-time code at sign-in**, optional in the document, is not built.

## Soham's own test

Use a **UAT** key; UAT scans are kept apart from LIVE ones and teach nothing.

1. In the portal: business types, documents, *Map fields*, software products, then **API credentials** → UAT.
2. `POST /auth/token`, then `GET /documents` and `GET /documents/{code}/fields`. Check the names and order.
3. Upload one clean PDF, one phone photo, one of several pages. Compare every value with the paper.
4. Send the same file again with the same WAUID: `"duplicate": true`. A different file: `409 WAUID_ALREADY_USED`.
5. Recheck a field with `waitSeconds: 30` (Concept B), and one without it (Concept A): check the callback's signature.
6. Turn your callback server off, scan, turn it on: the callback comes again within a minute or five.
7. `GET /scans/changes` from your stored ID: no change is missing.
8. Confirm with one changed value, then read the scan again.
9. **Partner dashboard** → *UAT tests*: every scan is there, with its page, result and history.
10. From an address not in the list, a LIVE key must answer `403 IP_NOT_ALLOWED`.
