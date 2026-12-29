# ERP partners and their clients

MediScan is used two ways:

- **Direct clients**: a pharmacy or distributor signs up with MediScan and
  connects whatever software it uses (Tally, Marg, an ERP webhook, a CSV
  folder).
- **Partner clients**: an ERP vendor, such as SohamERP, brings many of its own
  customers. Each customer gets a MediScan account, and its approved bills flow
  into the partner's ERP under that customer's ERP account.

This document covers the second way: the **partner tier**.

## The tenancy model

```
MediScan platform (platform admin: plans, validity, partners)
├── Partner  (e.g. SohamERP: one ERP receiver, one signing secret, its admins)
│   ├── Organisation  (a client company: licence, users, bills)
│   │   ├── Workspace  (a branch or GSTIN; its own bills; erp_ref = the ERP's client ID)
│   │   └── Workspace …
│   └── Organisation …
└── Organisation  (a direct client: no partner)
    └── Workspace …
```

- An **organisation** is the client company. It holds the licence (plan, seats,
  workspaces, valid until) and its users. Nothing in it changes for partner
  clients: they log in, read and approve bills exactly as direct clients do.
- A **workspace** is where bills live. Every request is scoped to the user's
  selected workspace, which is checked against the token on every call. Bills
  never cross workspaces.
- A **partner** sits above organisations. `organizations.partner_id` links a
  client to its partner; an organisation has at most one.
- A **partner admin** is an ordinary user with `users.partner_id` set. They keep
  their own organisation and workspace, and also see the partner console.

## What a partner admin can and cannot do

| Can | Cannot |
| --- | --- |
| Onboard a client: its organisation, first workspace, admin and plan | Open a client's workspace, bills, stock or suppliers |
| Set each workspace's **ERP client ID** (`erp_ref`) | Change a client's plan or validity after onboarding (MediScan does that) |
| Set one ERP receiver URL and signing secret for all clients | See another partner's clients (they read as not found) |
| Connect a client's workspaces to the receiver in one step | Create other partners or partner admins |
| Suspend and reactivate a client | |
| See usage per client: bills, pages, approvals (counts only) | |

A partner whose own server sends its clients' documents through the **partner API**
sees those scans, and only those, in its dashboard: they are the documents it sent
itself. See [PARTNER_API.md](PARTNER_API.md).

Each client's own admin still manages its users and workspaces on the
Organization page, and may add other connections of its own.

## Connecting a partner's clients to its ERP

1. The partner admin sets its **receiver URL** on the partner console. It may
   contain `{erp_ref}` and `{workspace_id}`, for example
   `https://erp.sohamerp.example/mediscan/{erp_ref}`. The URL is checked like
   any webhook's: HTTPS, no private or local hosts.
2. MediScan makes a **signing secret** and shows it once. The partner puts it
   in its ERP. Every delivery to any of its clients is signed with it
   (`X-MediScan-Signature`, HMAC-SHA256 over the raw body).
3. When a client is onboarded with an ERP client ID, each of its workspaces
   gets a webhook connection named after the partner. The connection carries
   the filled-in URL and the partner's secret.
4. When the receiver URL changes, or the secret is rotated, every connected
   client workspace follows at once. Changing a workspace's ERP client ID
   updates that workspace's connection.

A receiver URL that needs `{erp_ref}` will not connect a workspace that has no
ERP client ID yet. The partner sets the ID and connects afterwards.

## The payload tells the ERP whose bill it is

Every delivery (webhook, file export, desktop agent) carries, within payload
v1.0:

```json
{
  "shop_id": "…",
  "org_id": "…",
  "partner_id": "…",
  "workspace": { "id": "…", "name": "Krush Pharma", "erp_ref": "SOHAM-0042" }
}
```

The ERP routes by `workspace.erp_ref`, after checking the signature. It
de-duplicates on `(workspace.id, document_id)` as before.

## Hosting options

- **A. Shared MediScan cloud (the default).** All partners and direct clients
  share mediscan.maxxcom.in. Isolation comes from the organisation, workspace
  and token checks above. This is the model this tier is built for.
- **B. A dedicated deployment for one partner.** The same code runs on the
  partner's own server ([SOHAMERP_SELF_HOSTING.md](SOHAMERP_SELF_HOSTING.md)).
  Inside it, the partner tier works the same way. Use this when a partner's
  contract requires its data on its own servers.

## API

Partner admin (`require_partner_admin`):

| Method | Path | |
| --- | --- | --- |
| GET | `/v1/partner` | The partner: name, receiver URL, whether a secret is set, client count |
| GET | `/v1/partner/plans` | Plans a client can start on |
| PUT | `/v1/partner/receiver` | `{url, profile?, erp?, rotate_secret?}`; a new secret is returned once |
| GET | `/v1/partner/clients` | Each client: licence, admin email, workspaces with `erp_ref` and `connected` |
| POST | `/v1/partner/clients` | `{name, plan, workspace_name?, erp_ref?, admin_email, admin_password, connect?}` |
| PATCH | `/v1/partner/clients/{org_id}` | `{is_active}` |
| PATCH | `/v1/partner/clients/{org_id}/workspaces/{workspace_id}` | `{erp_ref}` |
| POST | `/v1/partner/clients/{org_id}/connect` | Connect every workspace of the client |
| GET | `/v1/partner/analytics?days=30` | Totals and one line per client (counts only) |

Platform admin:

| Method | Path | |
| --- | --- | --- |
| GET / POST | `/v1/platform/partners` | List partners (with admins) / create one `{name}` |
| PATCH | `/v1/platform/partners/{id}` | `{name?, is_active?}`; a switched-off partner's console closes, its clients keep working |
| POST | `/v1/platform/partners/{id}/admins` | `{email}` of an existing user |
| DELETE | `/v1/platform/partners/{id}/admins/{user_id}` | |
| PATCH | `/v1/platform/orgs/{id}` | `{partner_id}` moves an organisation to a partner; `""` makes it direct again |

All changes are written to the audit log.
