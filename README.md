# LoadFlow

An operations platform for a freight brokerage: post loads, assign compliant
carriers, confirm versioned rates, and track shipments from posting through
invoicing — with server-enforced RBAC across Broker, Carrier, and Shipper
accounts.

## Stack (and why)

  Python + Flask + SQLite, server-rendered pages with vanilla JS calling a JSON
API. One reason: this is fundamentally a permissions-and-state-machine
problem, not a UI problem — Flask lets every permission/scope check live in
one obvious place per endpoint (a decorator + a couple of `if` statements)
with no framework magic hiding what's enforced where, and SQLite needs zero
setup while still giving real foreign keys and transactions for the audit
trail. No build step, no `npm install` — clone and run.

## Running it

```bash
cd loadflow
pip install flask --break-system-packages   # only dependency
python3 app.py
```

Open http://localhost:5050. 

Auto creation of `loadflow.db` from`schema.sql` is done during first run.

To wipe and start fresh:
```bash
python3 -c "from db import init_db; init_db(reset=True)"
```

## Bootstrapping accounts

-   Broker / Carrier Admin  : `/register/org` — this is the only way an org
  Admin account is created. It creates the org and its first Admin in one
  step. Admins implicitly hold every permission within their own org (someone
  has to be able to grant `staff.manage` in the first place).
-   Invited staff  : an Admin (or any staff member holding the `staff.manage`
  permission) creates staff accounts from the dashboard, assigning one of the
  org's custom roles. There is no self-service staff signup.
-   Shipper  : `/register/shipper` — a single flat account type, no sub-roles.

## RBAC model

- `permissions.py` holds the fixed permission catalog  
  (`load.create`, `load.assign_carrier`, `load.override_compliance_flag`,
  `rate.confirm`, `load.update_status`, `staff.manage`, `pod.upload`).
- `roles` table: admin-defined bundles of those permission keys, scoped to one
  org. Built through the dashboard UI (Roles & staff panel), not hardcoded.
- Every API route decorated with `@require_permission("...")` in `app.py`
  re-reads the caller's current  role from the database on every single
  request (see `auth.load_current_user`) — nothing is cached in the session,
  so a permission revoked mid-session takes effect immediately, and there is
  no way to get a permission the UI merely "hides."
-   Org scoping  : every load query is pre-filtered by `broker_org_id` /
  `carrier_org_id` / `shipper_id` depending on account type — a broker never
  sees another broker's loads, a carrier never sees the marketplace, full
  stop. See `list_loads` / `_get_scoped_load`.
-   Object scoping  : even with a guessed load ID, `_get_scoped_load` /
  `load_visible_to` re-check ownership before every read or write.
-   API-layer enforcement  : all of the above lives in `app.py`/`auth.py`
  behind the JSON API, not in the templates. Hitting an endpoint directly
  with `curl` and a lower-privileged cookie is blocked the same as clicking a
  hidden button would be (verified during build — see below).
-   Logging  : every denied attempt (missing permission, wrong org, wrong
  account type, unauthenticated) is written to `access.log` and echoed to
  stdout via `auth.log_denied`.

## Data model (`schema.sql`)

- `orgs`, `roles`, `users` — org-scoped custom roles, users optionally tied to
  an org and a role.
- `carrier_compliance` — one record per carrier org: insurance expiry,
  MC/DOT authority status, approved equipment/commodity lists.
- `loads` — the 8-state pipeline (`Posted → Carrier Assigned → Rate
  Confirmed → Dispatched → In Transit → Delivered → POD Verified →
  Invoiced/Closed`), plus `compliance_flag`/`compliance_reason` and a pointer
  at the currently-active rate confirmation.
- `load_audit` — one row per state change / compliance override / POD
  upload, timestamped and attributed to a user (`GET /api/loads/<id>` returns
  the full trail; also viewable from each load's detail panel).
- `rate_confirmations` — versioned; confirming a new rate on a load creates a
  new version and deactivates the previous one, and every closed load still
  points at the version that was actually confirmed.
- `pod_files` — stretch: uploaded proof-of-delivery documents per load.
