# Partners, software, clients, companies, locations and customers

```
Partner ─┬─ Software products        PDISPLUS, Drugplus, MonitorPlus, MRBuddy
         └─ Clients (organisations) ─┬─ Software they use (several)
                                     └─ Companies ── Locations (workspaces) ── Customers
Direct customer (no partner) ──────────── Companies ── Locations (workspaces) ── Customers
```

A **location** is a workspace: where bills are scanned, with its own users, bills, connections and API keys.
Every organisation - a partner's client or a direct customer - has at least one company; every location
belongs to one company. Organisations that existed before this change got one company, named after them,
holding all their workspaces.

| Who | Where | Does |
|---|---|---|
| MediScan platform admin | Admin → ERP partners | Registers a partner: name, contact person, email, mobile and, optionally, its first admin (an existing user, or a new login made there). |
| Partner admin | Partner console | Adds software products (a code that never changes, and a name). Onboards clients, ticks the software each uses, adds companies (name, GSTIN) and locations under them. Never sees bills. |
| Client admin | Organisation | Adds and renames companies (GSTIN, PAN), adds locations under a company and moves them between companies, keeps each location's customers (name, code, GSTIN, mobile, email). Sees which software the partner set. |
| Members | Organisation | See the companies, locations and customers of the workspaces they use. |

## API

Partner admin (`/v1/partner`):

- `GET/POST /software`, `PATCH /software/{id}` (name, description, is_active; the code cannot change)
- `PUT /clients/{org_id}/software` with `{"software_ids": [...]}` - exactly the products the client uses
- `POST /clients/{org_id}/companies` with `{"name", "gstin", "pan", "address"}`
- `POST /clients/{org_id}/workspaces` with `{"name", "company_id", "erp_ref"}` - within the client's plan; connected to the partner's receiver when one is set
- `GET /clients` rows carry `software_ids`, `companies` and each workspace's `company_id`

Client admin (`/v1/org`):

- `GET /companies` (each with its locations and customer counts), `POST /companies`, `PATCH /companies/{id}`
- `POST /workspaces` takes an optional `company_id`; `PUT /workspaces/{id}/company` moves one
- `GET/POST /workspaces/{id}/customers`, `PATCH /customers/{id}` (`is_active: false` removes one from lists)
- `GET /v1/org` carries `software`: the products the partner set for this organisation

Platform admin (`/v1/platform/partners`): `POST` takes `contact_person`, `email`, `mobile`, `admin_email`,
`admin_password`; `PATCH` changes the contact details.

GSTINs are checked (check digit) and PANs, phone numbers and emails by their shape; a wrong one is refused
with the reason.
