import frappe
from frappe.model.rename_doc import rename_doc
from frappe.utils import getdate, nowdate


NEW_SERIES = "SRV-ORD-.YYYY.-"
OLD_LITERAL_PREFIX = "SRV-ORD-YYYY-"


def execute():
    _rename_existing_requests()


def _rename_existing_requests():
    rows = frappe.db.get_all(
        "Service Request",
        filters={"name": ["like", f"{OLD_LITERAL_PREFIX}%"]},
        fields=["name", "date"],
        order_by="creation asc",
    )

    if not rows:
        return

    today = getdate(nowdate())

    for row in rows:
        name = row["name"]
        suffix = name.rsplit("-", 1)[-1]
        doc_date = None
        if row.get("date"):
            try:
                doc_date = getdate(row["date"])
            except Exception:
                doc_date = None
        doc_date = doc_date or today
        year = doc_date.year
        new_name = f"SRV-ORD-{year}-{suffix}"

        if new_name == name:
            frappe.db.set_value("Service Request", name, "naming_series", NEW_SERIES, update_modified=False)
            continue

        if frappe.db.exists("Service Request", new_name):
            frappe.log_error(
                title="Service Request rename skipped",
                message=f"{name} -> {new_name} (target already exists)",
            )
            continue

        rename_doc("Service Request", name, new_name, force=True, show_alert=False, merge=False)
        frappe.db.set_value("Service Request", new_name, "naming_series", NEW_SERIES, update_modified=False)
