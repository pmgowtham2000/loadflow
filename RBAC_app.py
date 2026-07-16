import json
import os
import uuid

from flask import Flask, request, session, jsonify, render_template, redirect, url_for, g, send_from_directory

from db import get_db, init_db
from auth import (
    hash_password, verify_password, load_current_user, current_user,
    has_permission, require_permission, require_account_type, login_required, log_denied,
)
from permissions import PERMISSION_CATALOG
from logic import STATES, evaluate_compliance, record_audit

app = Flask(__name__)
app.secret_key = os.environ.get("LOADFLOW_SECRET", "dev-secret-change-me")

UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# Forward transitions and which side of the deal is allowed to perform them.   ("either" = a staff member from broker OR carrier org tied to the load)
TRANSITIONS = {
    ("Rate Confirmed", "Dispatched"): "broker",
    ("Dispatched", "In Transit"): "carrier",
    ("In Transit", "Delivered"): "carrier",
    ("Delivered", "POD Verified"): "broker",
    ("POD Verified", "Invoiced/Closed"): "broker",
}


@app.before_request
def _load_user():
    load_current_user()


# Helpers

def row_to_dict(row):
    return dict(row) if row else None


def load_visible_to(user, load_row):
    """Object-level scoping: can this user see this load at all?"""
    if user["account_type"] == "shipper":
        return load_row["shipper_id"] == user["id"]
    if user["account_type"] == "broker":
        return load_row["broker_org_id"] == user["org_id"]
    if user["account_type"] == "carrier":
        return load_row["carrier_org_id"] == user["org_id"]
    return False


def serialize_load(db, load_row):
    d = row_to_dict(load_row)
    broker = db.execute("SELECT name FROM orgs WHERE id=?", (d["broker_org_id"],)).fetchone()
    d["broker_org_name"] = broker["name"] if broker else None
    if d["carrier_org_id"]:
        carrier = db.execute("SELECT name FROM orgs WHERE id=?", (d["carrier_org_id"],)).fetchone()
        d["carrier_org_name"] = carrier["name"] if carrier else None
    else:
        d["carrier_org_name"] = None
    shipper = db.execute("SELECT name, email FROM users WHERE id=?", (d["shipper_id"],)).fetchone()
    d["shipper_name"] = shipper["name"] if shipper else None
    if d["active_rate_confirmation_id"]:
        rc = db.execute("SELECT * FROM rate_confirmations WHERE id=?", (d["active_rate_confirmation_id"],)).fetchone()
        d["active_rate_confirmation"] = row_to_dict(rc)
        if d["active_rate_confirmation"]:
            d["active_rate_confirmation"]["accessorials"] = json.loads(d["active_rate_confirmation"]["accessorials"])
    else:
        d["active_rate_confirmation"] = None
    return d


@app.route("/")
def index():
    if current_user():
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/register/org", methods=["GET", "POST"])
def register_org():
    """Bootstrap: creates a brand new Broker or Carrier org along with its first
    Admin user. This is the ONLY way an org Admin account is created."""
    if request.method == "GET":
        return render_template("register_org.html")
    data = request.form
    org_type = data.get("org_type")
    if org_type not in ("broker", "carrier"):
        return render_template("register_org.html", error="Choose Broker or Carrier")
    db = get_db()
    try:
        if db.execute("SELECT 1 FROM users WHERE email=?", (data["email"],)).fetchone():
            return render_template("register_org.html", error="Email already registered")
        cur = db.execute("INSERT INTO orgs (name, type) VALUES (?,?)", (data["org_name"], org_type))
        org_id = cur.lastrowid
        db.execute(
            "INSERT INTO users (email, password_hash, name, account_type, org_id, is_admin) "
            "VALUES (?,?,?,?,?,1)",
            (data["email"], hash_password(data["password"]), data["admin_name"], org_type, org_id),
        )
        db.commit()
    finally:
        db.close()
    return redirect(url_for("login"))


@app.route("/register/shipper", methods=["GET", "POST"])
def register_shipper():
    if request.method == "GET":
        return render_template("register_shipper.html")
    data = request.form
    db = get_db()
    try:
        if db.execute("SELECT 1 FROM users WHERE email=?", (data["email"],)).fetchone():
            return render_template("register_shipper.html", error="Email already registered")
        db.execute(
            "INSERT INTO users (email, password_hash, name, account_type) VALUES (?,?,?,'shipper')",
            (data["email"], hash_password(data["password"]), data["name"]),
        )
        db.commit()
    finally:
        db.close()
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email=?", (request.form["email"],)).fetchone()
    db.close()
    if not user or not verify_password(request.form["password"], user["password_hash"]):
        return render_template("login.html", error="Invalid credentials")
    session.clear()
    session["user_id"] = user["id"]
    return redirect(url_for("dashboard"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    u = current_user()
    if u["account_type"] == "broker":
        return render_template("broker_dashboard.html", user=u, permissions=sorted(g.permissions),
                                catalog=PERMISSION_CATALOG)
    if u["account_type"] == "carrier":
        return render_template("carrier_dashboard.html", user=u, permissions=sorted(g.permissions),
                                catalog=PERMISSION_CATALOG)
    return render_template("shipper_dashboard.html", user=u)

#For Admin: roles & staff

@app.route("/api/roles", methods=["GET"])
@login_required
def list_roles():
    u = current_user()
    if u["account_type"] not in ("broker", "carrier"):
        return jsonify({"error": "not applicable"}), 403
    db = get_db()
    roles = db.execute("SELECT * FROM roles WHERE org_id=?", (u["org_id"],)).fetchall()
    db.close()
    out = []
    for r in roles:
        d = row_to_dict(r)
        d["permissions"] = json.loads(d["permissions"])
        out.append(d)
    return jsonify({"roles": out, "catalog": PERMISSION_CATALOG})


@app.route("/api/roles", methods=["POST"])
@require_permission("staff.manage")
def create_role():
    u = current_user()
    body = request.get_json(force=True)
    name = body.get("name", "").strip()
    perms = [p for p in body.get("permissions", []) if p in PERMISSION_CATALOG]
    if not name:
        return jsonify({"error": "role name required"}), 400
    db = get_db()
    try:
        db.execute("INSERT INTO roles (org_id, name, permissions) VALUES (?,?,?)",
                   (u["org_id"], name, json.dumps(perms)))
        db.commit()
    except Exception as e:
        db.close()
        return jsonify({"error": str(e)}), 400
    db.close()
    return jsonify({"ok": True})


@app.route("/api/staff", methods=["GET"])
@login_required
def list_staff():
    u = current_user()
    if u["account_type"] not in ("broker", "carrier"):
        return jsonify({"error": "not applicable"}), 403
    db = get_db()
    rows = db.execute(
        "SELECT u.id, u.name, u.email, u.is_admin, u.role_id, r.name as role_name "
        "FROM users u LEFT JOIN roles r ON u.role_id=r.id WHERE u.org_id=?",
        (u["org_id"],),
    ).fetchall()
    db.close()
    return jsonify({"staff": [row_to_dict(r) for r in rows]})


@app.route("/api/staff", methods=["POST"])
@require_permission("staff.manage")
def invite_staff():
    """Admin (or a delegate holding staff.manage) creates a staff account with a role."""
    u = current_user()
    body = request.get_json(force=True)
    email = body.get("email", "").strip().lower()
    name = body.get("name", "").strip()
    role_id = body.get("role_id")
    password = body.get("password", "")
    if not email or not name or not password:
        return jsonify({"error": "name, email, password required"}), 400
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        db.close()
        return jsonify({"error": "email already registered"}), 400
    if role_id:
        role = db.execute("SELECT * FROM roles WHERE id=? AND org_id=?", (role_id, u["org_id"])).fetchone()
        if not role:
            db.close()
            return jsonify({"error": "invalid role"}), 400
    db.execute(
        "INSERT INTO users (email, password_hash, name, account_type, org_id, role_id, is_admin) "
        "VALUES (?,?,?,?,?,?,0)",
        (email, hash_password(password), name, u["account_type"], u["org_id"], role_id),
    )
    db.commit()
    db.close()
    return jsonify({"ok": True})


#For Carrier directory & compliance

@app.route("/api/carriers", methods=["GET"])
@require_permission("load.assign_carrier")
def list_carriers():
    """Broker staff assigning a carrier need to see the carrier directory with a
    compliance-at-a-glance summary -- but nothing else about the carrier org."""
    db = get_db()
    orgs = db.execute("SELECT * FROM orgs WHERE type='carrier'").fetchall()
    out = []
    for o in orgs:
        comp = db.execute("SELECT * FROM carrier_compliance WHERE carrier_org_id=?", (o["id"],)).fetchone()
        out.append({
            "id": o["id"],
            "name": o["name"],
            "has_compliance_record": comp is not None,
            "insurance_expiry": comp["insurance_expiry"] if comp else None,
            "mc_dot_status": comp["mc_dot_status"] if comp else None,
        })
    db.close()
    return jsonify({"carriers": out})


@app.route("/api/compliance", methods=["GET"])
@require_account_type("carrier")
def get_compliance():
    u = current_user()
    db = get_db()
    row = db.execute("SELECT * FROM carrier_compliance WHERE carrier_org_id=?", (u["org_id"],)).fetchone()
    db.close()
    if not row:
        return jsonify({"compliance": None})
    d = row_to_dict(row)
    d["approved_equipment"] = json.loads(d["approved_equipment"])
    d["approved_commodities"] = json.loads(d["approved_commodities"])
    return jsonify({"compliance": d})


@app.route("/api/compliance", methods=["POST"])
@require_account_type("carrier")
def upsert_compliance():
    u = current_user()
    if not u["is_admin"]:
        log_denied("compliance record edits require carrier org Admin")
        return jsonify({"error": "only the carrier Admin can edit the compliance record"}), 403
    body = request.get_json(force=True)
    db = get_db()
    existing = db.execute("SELECT id FROM carrier_compliance WHERE carrier_org_id=?", (u["org_id"],)).fetchone()
    equipment = json.dumps(body.get("approved_equipment", []))
    commodities = json.dumps(body.get("approved_commodities", []))
    if existing:
        db.execute(
            "UPDATE carrier_compliance SET insurance_expiry=?, mc_dot_status=?, approved_equipment=?, "
            "approved_commodities=?, updated_at=datetime('now'), updated_by=? WHERE carrier_org_id=?",
            (body.get("insurance_expiry"), body.get("mc_dot_status", "active"), equipment, commodities,
             u["id"], u["org_id"]),
        )
    else:
        db.execute(
            "INSERT INTO carrier_compliance (carrier_org_id, insurance_expiry, mc_dot_status, "
            "approved_equipment, approved_commodities, updated_by) VALUES (?,?,?,?,?,?)",
            (u["org_id"], body.get("insurance_expiry"), body.get("mc_dot_status", "active"),
             equipment, commodities, u["id"]),
        )
    db.commit()
    db.close()
    return jsonify({"ok": True})


@app.route("/api/shippers", methods=["GET"])
@require_permission("load.create")
def list_shippers():
    db = get_db()
    rows = db.execute("SELECT id, name, email FROM users WHERE account_type='shipper'").fetchall()
    db.close()
    return jsonify({"shippers": [row_to_dict(r) for r in rows]})


#Loads

@app.route("/api/loads", methods=["GET"])
@login_required
def list_loads():
    u = current_user()
    db = get_db()
    if u["account_type"] == "broker":
        base = "SELECT * FROM loads WHERE broker_org_id=?"
        params = [u["org_id"]]
    elif u["account_type"] == "carrier":
        base = "SELECT * FROM loads WHERE carrier_org_id=?"
        params = [u["org_id"]]
    else:
        base = "SELECT * FROM loads WHERE shipper_id=?"
        params = [u["id"]]

    status = request.args.get("status")
    q = request.args.get("q")
    carrier_org_id = request.args.get("carrier_org_id")
    flagged_only = request.args.get("flagged_only")

    if status:
        base += " AND status=?"
        params.append(status)
    if q:
        base += " AND (origin LIKE ? OR destination LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%"])
    if carrier_org_id and u["account_type"] == "broker":
        base += " AND carrier_org_id=?"
        params.append(carrier_org_id)
    if flagged_only == "1":
        base += " AND compliance_flag=1"
    base += " ORDER BY created_at DESC"

    rows = db.execute(base, params).fetchall()
    out = [serialize_load(db, r) for r in rows]
    db.close()
    return jsonify({"loads": out})


@app.route("/api/loads/<int:load_id>", methods=["GET"])
@login_required
def get_load(load_id):
    u = current_user()
    db = get_db()
    row = db.execute("SELECT * FROM loads WHERE id=?", (load_id,)).fetchone()
    if not row or not load_visible_to(u, row):
        db.close()
        log_denied(f"load {load_id} not visible to this account")
        return jsonify({"error": "not found"}), 404
    d = serialize_load(db, row)
    audit = db.execute("SELECT * FROM load_audit WHERE load_id=? ORDER BY id", (load_id,)).fetchall()
    d["audit"] = [row_to_dict(a) for a in audit]
    db.close()
    return jsonify({"load": d})


@app.route("/api/loads", methods=["POST"])
@require_permission("load.create")
def create_load():
    u = current_user()
    body = request.get_json(force=True)
    required = ["shipper_id", "origin", "destination"]
    if any(not body.get(f) for f in required):
        return jsonify({"error": "shipper_id, origin, destination required"}), 400
    db = get_db()
    shipper = db.execute("SELECT * FROM users WHERE id=? AND account_type='shipper'",
                          (body["shipper_id"],)).fetchone()
    if not shipper:
        db.close()
        return jsonify({"error": "invalid shipper"}), 400
    cur = db.execute(
        "INSERT INTO loads (shipper_id, broker_org_id, origin, destination, equipment_type, commodity, "
        "pickup_date, delivery_date, created_by) VALUES (?,?,?,?,?,?,?,?,?)",
        (shipper["id"], u["org_id"], body["origin"], body["destination"],
         body.get("equipment_type", "Dry Van"), body.get("commodity", "General"),
         body.get("pickup_date"), body.get("delivery_date"), u["id"]),
    )
    load_id = cur.lastrowid
    record_audit(db, load_id, None, "Posted", u["id"], "Load posted")
    db.commit()
    db.close()
    return jsonify({"ok": True, "load_id": load_id})


def _get_scoped_load(db, u, load_id):
    row = db.execute("SELECT * FROM loads WHERE id=?", (load_id,)).fetchone()
    if not row or not load_visible_to(u, row):
        return None
    return row


@app.route("/api/loads/<int:load_id>/assign_carrier", methods=["POST"])
@require_permission("load.assign_carrier")
def assign_carrier(load_id):
    u = current_user()
    body = request.get_json(force=True)
    carrier_org_id = body.get("carrier_org_id")
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load or load["broker_org_id"] != u["org_id"]:
        db.close()
        log_denied(f"load {load_id} not in broker's org")
        return jsonify({"error": "not found"}), 404
    if load["status"] != "Posted":
        db.close()
        return jsonify({"error": f"cannot assign a carrier while status is '{load['status']}'"}), 400
    carrier_org = db.execute("SELECT * FROM orgs WHERE id=? AND type='carrier'", (carrier_org_id,)).fetchone()
    if not carrier_org:
        db.close()
        return jsonify({"error": "invalid carrier"}), 400
    comp = db.execute("SELECT * FROM carrier_compliance WHERE carrier_org_id=?", (carrier_org_id,)).fetchone()
    flagged, reason = evaluate_compliance(comp, load["equipment_type"], load["commodity"])
    db.execute(
        "UPDATE loads SET carrier_org_id=?, status='Carrier Assigned', compliance_flag=?, compliance_reason=? "
        "WHERE id=?",
        (carrier_org_id, 1 if flagged else 0, reason, load_id),
    )
    record_audit(db, load_id, load["status"], "Carrier Assigned", u["id"],
                 f"Assigned {carrier_org['name']}" + (f" (COMPLIANCE FLAG: {reason})" if flagged else ""))
    db.commit()
    db.close()
    return jsonify({"ok": True, "compliance_flag": flagged, "compliance_reason": reason})


@app.route("/api/loads/<int:load_id>/decline", methods=["POST"])
@require_permission("load.update_status")
def decline_assignment(load_id):
    u = current_user()
    if u["account_type"] != "carrier":
        log_denied("only carrier staff can decline an assignment")
        return jsonify({"error": "only carrier staff can decline"}), 403
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load or load["carrier_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    if load["status"] not in ("Carrier Assigned", "Rate Confirmed"):
        db.close()
        return jsonify({"error": f"cannot decline while status is '{load['status']}'"}), 400
    db.execute(
        "UPDATE loads SET carrier_org_id=NULL, status='Posted', compliance_flag=0, compliance_reason=NULL, "
        "active_rate_confirmation_id=NULL WHERE id=?",
        (load_id,),
    )
    db.execute("UPDATE rate_confirmations SET is_active=0 WHERE load_id=?", (load_id,))
    record_audit(db, load_id, load["status"], "Posted", u["id"], "Carrier declined assignment")
    db.commit()
    db.close()
    return jsonify({"ok": True})


@app.route("/api/loads/<int:load_id>/override_compliance", methods=["POST"])
@require_permission("load.override_compliance_flag")
def override_compliance(load_id):
    u = current_user()
    body = request.get_json(force=True) or {}
    note = body.get("note", "").strip()
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load or load["broker_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    if not load["compliance_flag"]:
        db.close()
        return jsonify({"error": "load is not currently flagged"}), 400
    db.execute("UPDATE loads SET compliance_flag=0 WHERE id=?", (load_id,))
    record_audit(db, load_id, load["status"], load["status"], u["id"],
                 f"Compliance flag OVERRIDDEN by {u['name']}: {load['compliance_reason']}"
                 + (f" | note: {note}" if note else ""))
    db.commit()
    db.close()
    return jsonify({"ok": True})


@app.route("/api/loads/<int:load_id>/confirm_rate", methods=["POST"])
@require_permission("rate.confirm")
def confirm_rate(load_id):
    u = current_user()
    body = request.get_json(force=True)
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load:
        db.close()
        return jsonify({"error": "not found"}), 404
    if u["account_type"] == "broker" and load["broker_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    if u["account_type"] == "carrier" and load["carrier_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    if load["status"] != "Carrier Assigned":
        db.close()
        return jsonify({"error": f"cannot confirm a rate while status is '{load['status']}'"}), 400
    if load["compliance_flag"]:
        db.close()
        log_denied(f"load {load_id} blocked by compliance flag")
        return jsonify({"error": "blocked: unresolved compliance flag on this carrier. "
                                  "An Ops Lead must override before the rate can be confirmed.",
                         "compliance_reason": load["compliance_reason"]}), 409
    try:
        base_rate = float(body.get("base_rate"))
    except (TypeError, ValueError):
        db.close()
        return jsonify({"error": "base_rate must be a number"}), 400
    accessorials = body.get("accessorials", [])

    prev = db.execute("SELECT MAX(version) as v FROM rate_confirmations WHERE load_id=?", (load_id,)).fetchone()
    next_version = (prev["v"] or 0) + 1
    db.execute("UPDATE rate_confirmations SET is_active=0 WHERE load_id=?", (load_id,))
    cur = db.execute(
        "INSERT INTO rate_confirmations (load_id, version, base_rate, accessorials, confirmed_by) "
        "VALUES (?,?,?,?,?)",
        (load_id, next_version, base_rate, json.dumps(accessorials), u["id"]),
    )
    rc_id = cur.lastrowid
    db.execute("UPDATE loads SET status='Rate Confirmed', active_rate_confirmation_id=? WHERE id=?",
               (rc_id, load_id))
    record_audit(db, load_id, load["status"], "Rate Confirmed", u["id"],
                 f"Rate confirmed v{next_version}: ${base_rate}")
    db.commit()
    db.close()
    return jsonify({"ok": True, "version": next_version})


@app.route("/api/loads/<int:load_id>/advance", methods=["POST"])
@require_permission("load.update_status")
def advance_status(load_id):
    u = current_user()
    body = request.get_json(force=True)
    to_status = body.get("to_status")
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load:
        db.close()
        return jsonify({"error": "not found"}), 404
    if u["account_type"] == "broker" and load["broker_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    if u["account_type"] == "carrier" and load["carrier_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404

    key = (load["status"], to_status)
    if key not in TRANSITIONS:
        db.close()
        return jsonify({"error": f"'{load['status']}' -> '{to_status}' is not a legal transition"}), 400
    required_side = TRANSITIONS[key]
    if u["account_type"] != required_side:
        db.close()
        log_denied(f"transition {key} requires account_type={required_side}")
        return jsonify({"error": f"only {required_side} staff can perform this transition"}), 403
    if load["compliance_flag"]:
        db.close()
        return jsonify({"error": "blocked by an unresolved compliance flag"}), 409

    db.execute("UPDATE loads SET status=? WHERE id=?", (to_status, load_id))
    record_audit(db, load_id, load["status"], to_status, u["id"])
    db.commit()
    db.close()
    return jsonify({"ok": True})


@app.route("/api/loads/<int:load_id>/pod", methods=["POST"])
@require_permission("pod.upload")
def upload_pod(load_id):
    u = current_user()
    if "file" not in request.files:
        return jsonify({"error": "file required"}), 400
    f = request.files["file"]
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load or load["carrier_org_id"] != u["org_id"]:
        db.close()
        return jsonify({"error": "not found"}), 404
    stored_name = f"{uuid.uuid4().hex}_{f.filename}"
    f.save(os.path.join(UPLOAD_DIR, stored_name))
    db.execute(
        "INSERT INTO pod_files (load_id, filename, original_name, uploaded_by) VALUES (?,?,?,?)",
        (load_id, stored_name, f.filename, u["id"]),
    )
    record_audit(db, load_id, load["status"], load["status"], u["id"], f"POD uploaded: {f.filename}")
    db.commit()
    db.close()
    return jsonify({"ok": True})


@app.route("/api/loads/<int:load_id>/pod", methods=["GET"])
@login_required
def list_pods(load_id):
    u = current_user()
    db = get_db()
    load = _get_scoped_load(db, u, load_id)
    if not load:
        db.close()
        return jsonify({"error": "not found"}), 404
    rows = db.execute("SELECT * FROM pod_files WHERE load_id=?", (load_id,)).fetchall()
    db.close()
    return jsonify({"pods": [row_to_dict(r) for r in rows]})


@app.route("/uploads/<path:filename>")
@login_required
def get_upload(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/me")
@login_required
def me():
    u = current_user()
    d = row_to_dict(u)
    d.pop("password_hash", None)
    d["permissions"] = sorted(g.permissions)
    return jsonify(d)


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5050, debug=True)
