import json
from datetime import date

STATES = [
    "Posted",
    "Carrier Assigned",
    "Rate Confirmed",
    "Dispatched",
    "In Transit",
    "Delivered",
    "POD Verified",
    "Invoiced/Closed",
]


def evaluate_compliance(compliance_row, equipment_type, commodity):
    """Returns (flagged: bool, reason: str|None) for assigning this carrier to a load
    with the given equipment/commodity needs."""
    if compliance_row is None:
        return True, "No compliance record on file for this carrier"

    reasons = []
    expiry = compliance_row["insurance_expiry"]
    if not expiry:
        reasons.append("insurance expiry not on file")
    else:
        try:
            if date.fromisoformat(expiry) < date.today():
                reasons.append(f"insurance expired {expiry}")
        except ValueError:
            reasons.append("insurance expiry date unreadable")

    if compliance_row["mc_dot_status"] != "active":
        reasons.append(f"MC/DOT authority is '{compliance_row['mc_dot_status']}'")

    approved_equipment = json.loads(compliance_row["approved_equipment"] or "[]")
    if approved_equipment and equipment_type not in approved_equipment:
        reasons.append(f"not approved for equipment type '{equipment_type}'")

    approved_commodities = json.loads(compliance_row["approved_commodities"] or "[]")
    if approved_commodities and commodity not in approved_commodities:
        reasons.append(f"not approved for commodity '{commodity}'")

    if reasons:
        return True, "; ".join(reasons)
    return False, None


def record_audit(db, load_id, from_status, to_status, user_id, note=None):
    db.execute(
        "INSERT INTO load_audit (load_id, from_status, to_status, changed_by_user_id, note) "
        "VALUES (?,?,?,?,?)",
        (load_id, from_status, to_status, user_id, note),
    )
