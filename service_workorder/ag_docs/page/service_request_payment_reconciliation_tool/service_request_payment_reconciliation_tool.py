import frappe
from frappe import _
from frappe.utils import cint, flt
import importlib


def _resolve_api_method(method_name):
    module_paths = (
        "service_workorder.api",
        "service_workorder.service_workorder.api",
    )
    for module_path in module_paths:
        try:
            module = importlib.import_module(module_path)
            module = importlib.reload(module)
            method = getattr(module, method_name, None)
            if callable(method):
                return method
        except Exception:
            pass

    for module_path in module_paths:
        try:
            method = frappe.get_attr(f"{module_path}.{method_name}")
            if callable(method):
                return method
        except Exception:
            pass

    return None


@frappe.whitelist()
def fetch_unpaid_entries(company, customer=None, mode_of_payment=None, limit=5000):
    if not company:
        frappe.throw(_("Company is required."))

    # Prefer dedicated helper when available, else fallback to base bulk API.
    method = _resolve_api_method("fetch_service_request_reconciliation_unpaid_entries")
    if method:
        return method(
            company=company,
            customer=customer,
            mode_of_payment=mode_of_payment,
            limit=limit,
        )

    base_method = _resolve_api_method("get_bulk_pending_government_payment_rows")
    if not base_method:
        frappe.throw(_("Required API method is missing: get_bulk_pending_government_payment_rows"))

    response = base_method(
        company=company,
        customer=customer,
        mode_of_payment=mode_of_payment,
        limit=limit,
    )
    rows = response.get("rows") or []
    transformed_rows = []
    for row in rows:
        transformed_rows.append(
            {
                "select_row": 1,
                "service_request": row.get("service_request"),
                "service_request_date": row.get("service_request_date"),
                "customer": row.get("customer"),
                "mode_of_payment": row.get("mode_of_payment"),
                "item_code": row.get("item_code") or row.get("item_name"),
                "amount": row.get("amount"),
                "row_id": row.get("row_id"),
                "service_request_item": row.get("row_name"),
            }
        )

    return {
        "rows": transformed_rows,
        "total_rows": len(transformed_rows),
        "selected_rows": len(transformed_rows),
        "total_amount": sum(flt(row.get("amount")) for row in transformed_rows),
    }


@frappe.whitelist()
def reconcile_unpaid_entries(posting_date, entries):
    if isinstance(entries, str):
        entries = frappe.parse_json(entries)
    if not isinstance(entries, list):
        frappe.throw(_("Entries must be a list."))

    # Prefer dedicated helper when available, else fallback to base bulk create API.
    method = _resolve_api_method("reconcile_service_request_unpaid_entries")
    if method:
        return method(
            posting_date=posting_date,
            entries=entries,
        )

    base_method = _resolve_api_method("create_bulk_government_charge_journal_entries")
    if not base_method:
        frappe.throw(_("Required API method is missing: create_bulk_government_charge_journal_entries"))

    payload = []
    for row in entries:
        if not isinstance(row, dict):
            continue
        if not cint(row.get("select_row")):
            continue
        if row.get("journal_entry"):
            continue
        payload.append(
            {
                "service_request": row.get("service_request"),
                "row_id": row.get("row_id"),
                "row_name": row.get("service_request_item"),
                "mode_of_payment": row.get("mode_of_payment"),
            }
        )

    if not payload:
        frappe.throw(_("Select at least one unpaid row to reconcile."))

    return base_method(
        entries=payload,
        posting_date=posting_date,
    )
