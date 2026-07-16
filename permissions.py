"""
Fixed permission catalog. Code checks permissions, never role names.
Roles are admin-defined bundles of these keys (see roles table).
"""

PERMISSION_CATALOG = {
    "load.create": "Post new loads",
    "load.assign_carrier": "Assign a carrier to a load",
    "load.override_compliance_flag": "Override a compliance flag to force a load forward",
    "rate.confirm": "Create / confirm rate confirmations",
    "load.update_status": "Advance or roll back a load's status",
    "staff.manage": "Create staff accounts and define roles",
    "pod.upload": "Upload proof of delivery documents",
}

def valid_permissions(perm_list):
    """Filter a list down to only recognized permission keys."""
    return [p for p in perm_list if p in PERMISSION_CATALOG]
