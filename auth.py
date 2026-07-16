import json
import logging
import os
from functools import wraps

from flask import session, g, jsonify, request
from werkzeug.security import generate_password_hash, check_password_hash

from db import get_db
from permissions import PERMISSION_CATALOG

LOG_PATH = os.path.join(os.path.dirname(__file__), "access.log")
logger = logging.getLogger("loadflow.rbac")
logger.setLevel(logging.INFO)
if not logger.handlers:
    fh = logging.FileHandler(LOG_PATH)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(fh)                                                             # It is echo to console
    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(ch)


def hash_password(pw):
    return generate_password_hash(pw)


def verify_password(pw, pw_hash):
    return check_password_hash(pw_hash, pw)


def load_current_user():
    """Load the current user + effective permissions fresh from the DB every request.
    This guarantees server-side enforcement always reflects the latest role/permission
    state (no stale cached permissions in the session)."""
    uid = session.get("user_id")
    if not uid:
        g.user = None
        g.permissions = set()
        return
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not user:
        session.clear()
        g.user = None
        g.permissions = set()
        db.close()
        return
    g.user = user
    if user["is_admin"]:
        # Org Admins implicitly hold every permission within their own org.
        g.permissions = set(PERMISSION_CATALOG.keys())
    elif user["role_id"]:
        role = db.execute("SELECT * FROM roles WHERE id=?", (user["role_id"],)).fetchone()
        g.permissions = set(json.loads(role["permissions"])) if role else set()
    else:
        g.permissions = set()
    db.close()


def current_user():
    return g.get("user")


def has_permission(perm):
    return perm in g.get("permissions", set())


def log_denied(reason):
    uid = g.user["id"] if g.get("user") else None
    email = g.user["email"] if g.get("user") else "anonymous"
    logger.warning(
        "PERMISSION DENIED user_id=%s email=%s path=%s method=%s reason=%s",
        uid, email, request.path, request.method, reason,
    )


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user():
            log_denied("not authenticated")
            return jsonify({"error": "authentication required"}), 401
        return f(*args, **kwargs)
    return wrapper


def require_permission(perm):
    """Decorator enforcing a permission at the API layer (never trusts the client)."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not current_user():
                log_denied("not authenticated")
                return jsonify({"error": "authentication required"}), 401
            if not has_permission(perm):
                log_denied(f"missing permission '{perm}'")
                return jsonify({"error": f"permission denied: '{perm}' required"}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator


def require_account_type(*account_types):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not current_user():
                log_denied("not authenticated")
                return jsonify({"error": "authentication required"}), 401
            if current_user()["account_type"] not in account_types:
                log_denied(f"account_type '{current_user()['account_type']}' not in {account_types}")
                return jsonify({"error": "not permitted for this account type"}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator
