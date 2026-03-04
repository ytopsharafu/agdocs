import frappe


def execute():
    if not frappe.db.table_exists("Service Request"):
        return
    if not frappe.db.has_column("Service Request", "payment_status"):
        return
    if not frappe.db.table_exists("Service Request Item"):
        return

    rows = frappe.get_all(
        "Service Request",
        fields=["name"],
        filters={"docstatus": ("<", 2)},
        limit_page_length=0,
    )

    for row in rows:
        sr = frappe.get_doc("Service Request", row.name)

        payable_rows = []
        paid_rows = 0
        for item in sr.get("work_details") or []:
            item_status = (item.status or "").strip().lower()
            mode = (item.payment_type or "").strip()
            amount = (float(item.gov_charge or 0) or 0) * (float(item.qty or 0) or 0)
            if item_status != "completed" or not mode or amount <= 0:
                continue

            payable_rows.append(item)

            paid_status = (item.paid_status or "").strip().lower()
            is_paid = paid_status == "paid" or bool(item.payment_reference) or (float(item.paid_amount or 0) or 0) > 0
            if is_paid:
                paid_rows += 1

        if not payable_rows:
            payment_status = "No Payment"
        elif paid_rows == 0:
            payment_status = "Unpaid"
        elif paid_rows == len(payable_rows):
            payment_status = "Paid"
        else:
            payment_status = "Partially Paid"

        frappe.db.set_value(
            "Service Request",
            row.name,
            "payment_status",
            payment_status,
            update_modified=False,
        )
