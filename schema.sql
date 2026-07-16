-- LoadFlow schema

CREATE TABLE orgs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('broker','carrier'))
);

CREATE TABLE roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL REFERENCES orgs(id),
    name TEXT NOT NULL,
    permissions TEXT NOT NULL DEFAULT '[]', -- JSON array of permission keys
    UNIQUE(org_id, name)
);

CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    account_type TEXT NOT NULL CHECK(account_type IN ('broker','carrier','shipper')),
    org_id INTEGER REFERENCES orgs(id),      -- null for shipper
    role_id INTEGER REFERENCES roles(id),    -- null for shipper and for org admins (admins get implicit full access)
    is_admin INTEGER NOT NULL DEFAULT 0,     -- 1 if org Admin (broker/carrier only)
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE carrier_compliance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_org_id INTEGER NOT NULL UNIQUE REFERENCES orgs(id),
    insurance_expiry TEXT,          -- ISO date
    mc_dot_status TEXT NOT NULL DEFAULT 'active' CHECK(mc_dot_status IN ('active','suspended','revoked')),
    approved_equipment TEXT NOT NULL DEFAULT '[]',   -- JSON array
    approved_commodities TEXT NOT NULL DEFAULT '[]', -- JSON array
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by INTEGER REFERENCES users(id)
);

CREATE TABLE loads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shipper_id INTEGER NOT NULL REFERENCES users(id),
    broker_org_id INTEGER NOT NULL REFERENCES orgs(id),
    carrier_org_id INTEGER REFERENCES orgs(id),
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    equipment_type TEXT NOT NULL DEFAULT 'Dry Van',
    commodity TEXT NOT NULL DEFAULT 'General',
    pickup_date TEXT,
    delivery_date TEXT,
    status TEXT NOT NULL DEFAULT 'Posted' CHECK(status IN
        ('Posted','Carrier Assigned','Rate Confirmed','Dispatched','In Transit','Delivered','POD Verified','Invoiced/Closed')),
    compliance_flag INTEGER NOT NULL DEFAULT 0,
    compliance_reason TEXT,
    active_rate_confirmation_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE load_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    load_id INTEGER NOT NULL REFERENCES loads(id),
    from_status TEXT,
    to_status TEXT NOT NULL,
    changed_by_user_id INTEGER REFERENCES users(id),
    note TEXT,
    timestamp TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE rate_confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    load_id INTEGER NOT NULL REFERENCES loads(id),
    version INTEGER NOT NULL,
    base_rate REAL NOT NULL,
    accessorials TEXT NOT NULL DEFAULT '[]', -- JSON array of {name, amount}
    confirmed_by INTEGER REFERENCES users(id),
    confirmed_at TEXT NOT NULL DEFAULT (datetime('now')),
    is_active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(load_id, version)
);

CREATE TABLE pod_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    load_id INTEGER NOT NULL REFERENCES loads(id),
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    uploaded_by INTEGER REFERENCES users(id),
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now'))
);
