import frappe
from frappe import _
from frappe.contacts.doctype.contact.contact import get_default_contact
from frappe.utils import nowdate, now_datetime, add_days, cint, flt

TARGET_SITE = "demo.ag-erp.cloud"


def _is_target_site():
    return (frappe.local.site or "").strip().lower() == TARGET_SITE


# ============================================================
# COMMON: Prevent double creation (ONLY one allowed - SO or SI)
# ============================================================
def _check_existing_links(sr, target=None):
    """Prevent duplicate creations. When target is provided, scope the check."""

    normalized = (target or "").strip().lower()
    check_sales_order = not normalized or normalized in {"sales order", "sales_order", "so"}
    check_sales_invoice = not normalized or normalized in {"sales invoice", "sales_invoice", "si"}

    if check_sales_order and getattr(sr, "sales_order_ref", None):
        frappe.throw(f"❗ Sales Order already exists: <b>{sr.sales_order_ref}</b>")

    if check_sales_invoice and getattr(sr, "sales_invoice_ref", None):
        frappe.throw(f"❗ Sales Invoice already exists: <b>{sr.sales_invoice_ref}</b>")


def _row_total_with_service(row):
    amount = flt(getattr(row, "amount", 0))
    if amount:
        return amount

    qty = flt(getattr(row, "qty", 0))
    gov = flt(getattr(row, "gov_charge", 0))
    service = flt(getattr(row, "service_charge", 0))
    return qty * (gov + service)


def _is_paid_service_row(row):
    paid_status = (getattr(row, "paid_status", "") or "").strip().lower()
    if paid_status == "paid":
        return True

    if getattr(row, "payment_reference", None):
        return True

    return flt(getattr(row, "paid_amount", 0)) > 0


def _get_pending_government_payment_rows(sr):
    pending_rows = []
    for row in sr.get("work_details") or []:
        status = (row.status or "").strip().lower()
        if status != "completed":
            continue

        mode = (row.payment_type or "").strip()
        if not mode:
            continue

        amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)
        if not amount:
            continue

        if _is_paid_service_row(row):
            continue

        pending_rows.append(
            {
                "row_id": cint(row.row_id) if cint(row.row_id) else row.name,
                "item_code": row.item_code,
                "item_name": row.item_name,
                "mode_of_payment": mode,
                "amount": amount,
            }
        )

    return pending_rows


def _ensure_government_payment_prompt_check(sr, target_doctype, ignore_pending_government_payment=0):
    if not _is_target_site():
        return

    if cint(ignore_pending_government_payment):
        return

    pending_rows = _get_pending_government_payment_rows(sr)
    if not pending_rows:
        return

    pending_total = sum(flt(row.get("amount")) for row in pending_rows)
    frappe.throw(
        _(
            "There are {0} pending government-payment row(s) totaling {1}. Record government payment before creating {2}, or confirm continue without payment."
        ).format(len(pending_rows), pending_total, target_doctype),
        title=_("Pending Government Payment"),
    )


def _normalize_row_ids(row_ids):
    if not row_ids:
        return set()

    if isinstance(row_ids, str):
        row_ids = frappe.parse_json(row_ids)

    if not isinstance(row_ids, (list, tuple, set)):
        return set()

    normalized = set()
    for value in row_ids:
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        normalized.add(text)
    return normalized


def _normalize_mode_and_row_ids(mode_or_selection, row_ids=None):
    normalized_mode = mode_or_selection
    normalized_row_ids = _normalize_row_ids(row_ids)

    if isinstance(mode_or_selection, dict):
        normalized_mode = mode_or_selection.get("mode")
        nested_rows = mode_or_selection.get("row_ids")
        if nested_rows:
            normalized_row_ids |= _normalize_row_ids(nested_rows)

    normalized_mode = (str(normalized_mode or "")).strip()
    return normalized_mode, normalized_row_ids


def _compute_sr_totals(sr):
    """Return dict with base and tax-inclusive totals for a Service Request."""

    totals = frappe._dict(
        base_total=0,
        last_tax_total=0,
        additional_tax=0,
        final_total=0,
    )

    rows = getattr(sr, "work_details", []) or []
    for row in rows:
        totals.base_total += _row_total_with_service(row)

    taxes = getattr(sr, "taxes", []) or []
    for idx, tax in enumerate(taxes):
        tax_total = flt(getattr(tax, "total", 0))
        if tax_total:
            totals.last_tax_total = tax_total

        if idx > 0:
            totals.additional_tax += flt(getattr(tax, "tax_amount", 0))

    if totals.last_tax_total:
        totals.final_total = totals.last_tax_total
    elif taxes:
        totals.final_total = totals.base_total + totals.additional_tax
    else:
        totals.final_total = totals.base_total

    return totals


def _get_service_request_total(sr):
    totals = _compute_sr_totals(sr)
    computed = totals.final_total or totals.base_total
    stored = flt(getattr(sr, "total_with_service_charge", 0))
    return computed or stored


def _apply_service_charge_tax(doc, service_total=None):
    items = getattr(doc, "items", []) or []
    if service_total is None:
        service_total = 0
        for row in items:
            qty = flt(getattr(row, "qty", 0))
            service_charge = flt(getattr(row, "custom_service_charge", 0))
            service_total += qty * service_charge

    service_total = flt(service_total)
    if not service_total:
        return

    conversion_rate = flt(getattr(doc, "conversion_rate", 1)) or 1
    taxes = getattr(doc, "taxes", []) or []
    for tax in taxes:
        charge_type = (tax.charge_type or "").strip().lower()
        if charge_type != "actual":
            continue

        tax.tax_amount = service_total
        tax.tax_amount_after_discount_amount = service_total
        base_amount = service_total * conversion_rate
        tax.base_tax_amount = base_amount
        tax.base_tax_amount_after_discount_amount = base_amount
        break


def sync_service_document_totals(doc, method=None):
    """Ensure custom total fields mirror the summed child-table amounts."""
    if not hasattr(doc, "items"):
        return

    total = 0
    service_total = 0
    for row in doc.items:
        qty = flt(getattr(row, "qty", 0))
        rate = flt(getattr(row, "rate", 0))
        service_charge = flt(getattr(row, "custom_service_charge", 0))
        row_total = qty * (rate + service_charge)
        service_total += qty * service_charge

        if hasattr(row, "custom_total_with_service_charge"):
            row.custom_total_with_service_charge = row_total

        total += row_total

    if hasattr(doc, "custom_total_with_service_charge"):
        doc.custom_total_with_service_charge = total

    _apply_service_charge_tax(doc, service_total)


# ============================================================
# LOAD TAX TEMPLATE (Used in client script)
# ============================================================
@frappe.whitelist()
def load_sales_taxes(template_name=None, company=None):
    if not template_name:
        return []

    doc = frappe.get_doc("Sales Taxes and Charges Template", template_name)
    return [
        {
            "charge_type": tax.charge_type,
            "account_head": tax.account_head,
            "description": tax.description,
            "rate": tax.rate,
            "cost_center": tax.cost_center,
        }
        for tax in doc.taxes
    ]


# ============================================================
# Customer contact info helper for client scripts
# ============================================================
@frappe.whitelist()
def get_customer_contact_info(customer):
    if not customer:
        return {}

    fields = ["customer_name", "email_id"]
    for column in ("mobile_no", "phone"):
        if frappe.db.has_column("Customer", column):
            fields.append(column)

    info = frappe.db.get_value("Customer", customer, fields, as_dict=True)
    if not info:
        return {}

    result = {
        "customer": customer,
        "customer_name": info.get("customer_name"),
        "customer_email": info.get("email_id"),
    }

    for column in ("mobile_no", "phone"):
        if info.get(column):
            result["mobile"] = info.get(column)
            break

    contact_name = get_default_contact("Customer", customer)
    if contact_name:
        contact = frappe.db.get_value(
            "Contact",
            contact_name,
            ["name", "email_id", "mobile_no", "phone"],
            as_dict=True,
        )
        if contact:
            result["primary_contact"] = contact_name
            result["contact_email"] = contact.get("email_id")
            contact_mobile = contact.get("mobile_no") or contact.get("phone")
            if contact_mobile:
                result["contact_mobile"] = contact_mobile
                if not result.get("mobile"):
                    result["mobile"] = contact_mobile

            if not result.get("customer_email") and contact.get("email_id"):
                result["customer_email"] = contact.get("email_id")

    return result


@frappe.whitelist()
def find_existing_document_registration(customer, exclude=None):
    if not customer:
        return {}

    filters = {
        "customer": customer,
        "docstatus": ("<", 2),
    }

    if exclude:
        filters["name"] = ("!=", exclude)

    rows = frappe.get_all(
        "Customer Document Registration",
        filters=filters,
        fields=["name", "customer", "customer_name", "active"],
        limit=1,
    )

    return rows[0] if rows else {}


@frappe.whitelist()
def find_document_number_usage(document_number, parent=None, parenttype=None, rowname=None):
    value = (document_number or "").strip()
    if not value:
        return {}

    normalized = value.lower()

    rows = frappe.db.sql(
        """
        select
            name,
            parent,
            parenttype,
            document_number
        from `tabDocument Detail`
        where lower(document_number) = %s
        """,
        normalized,
        as_dict=True,
    )

    for row in rows:
        if (
            parent
            and parenttype
            and row.parenttype == parenttype
            and row.parent == parent
        ):
            if rowname and row.name == rowname:
                continue
        return row

    return {}


@frappe.whitelist()
@frappe.read_only()
def get_uid_length_limits():
    settings = frappe.get_cached_doc("Docupoint Settings")
    min_length = cint(settings.get("uid_min_length")) or 5
    max_length = cint(settings.get("uid_max_length")) or 15

    if min_length < 1:
        min_length = 1
    if max_length < min_length:
        max_length = min_length

    return {"min": min_length, "max": max_length}


def ensure_sales_order_delivery_date(doc, _method=None):
    """Fill delivery date automatically so users aren't blocked by mandatory field."""
    if getattr(doc, "delivery_date", None):
        return

    doc.delivery_date = doc.transaction_date or nowdate()
    for row in getattr(doc, "items", []) or []:
        ensure_sales_order_item_delivery_date(row, doc)


def ensure_sales_order_item_delivery_date(row, parent_doc=None):
    """Fill delivery date on the child row if missing."""
    reference_date = None
    if parent_doc:
        reference_date = getattr(parent_doc, "delivery_date", None) or getattr(parent_doc, "transaction_date", None)

    if reference_date is None:
        reference_date = nowdate()

    if getattr(row, "delivery_date", None):
        return

    row.delivery_date = reference_date


def get_effective_service_charge_slab(customer=None, company=None):
    """Return customer slab, otherwise default slab."""
    customer = (customer or "").strip()
    company = (company or "").strip()

    if customer and frappe.db.has_column("Customer", "custom_service_charge_slab"):
        slab = frappe.db.get_value("Customer", customer, "custom_service_charge_slab")
        if slab:
            return slab

    if not frappe.db.has_column("Service Charge Slab", "is_default"):
        return ""

    if company:
        slab = frappe.db.get_value(
            "Service Charge Slab",
            {"enabled": 1, "is_default": 1, "company": company},
            "name",
        )
        if slab:
            return slab

    slab = frappe.db.get_value(
        "Service Charge Slab",
        {"enabled": 1, "is_default": 1, "company": ""},
        "name",
    )
    if slab:
        return slab

    return (
        frappe.db.get_value(
            "Service Charge Slab",
            {"enabled": 1, "is_default": 1},
            "name",
        )
        or ""
    )


@frappe.whitelist()
@frappe.read_only()
def get_effective_service_charge_slab_for_customer(customer=None, company=None):
    return {
        "service_charge_slab": get_effective_service_charge_slab(
            customer=customer,
            company=company,
        )
    }


# ============================================================
# Get service charge for an item from a slab
# ============================================================
@frappe.whitelist()
def get_service_charge_from_slab(
    slab=None,
    item=None,
    slab_name=None,
    item_code=None,
    customer=None,
    company=None,
):
    # Support both naming styles
    slab = slab or slab_name
    item = item or item_code

    slab = slab or get_effective_service_charge_slab(customer=customer, company=company)

    if not slab or not item:
        return {}

    row = frappe.db.get_value(
        "Service Charge Slab Item",
        {"parent": slab, "item": item},
        ["service_charge", "tax_applicable"],
        as_dict=True
    )

    return row or {}


# ============================================================
# PRODUCT BUNDLE HELPER FOR SERVICE REQUEST JOBS
# ============================================================
@frappe.whitelist()
def get_product_bundle_items(product_bundle):
    if not product_bundle:
        return []

    bundle = frappe.get_doc("Product Bundle", product_bundle)
    items = []
    for row in bundle.items:
        if not row.item_code:
            continue
        item_info = frappe.db.get_value(
            "Item",
            row.item_code,
            ["item_name", "is_sales_item"],
            as_dict=True,
        )
        if not (item_info and cint(item_info.is_sales_item) != 0):
            continue
        items.append(
            {
                "item_code": row.item_code,
                "item_name": item_info.item_name or row.item_code,
                "qty": row.qty or 1,
                "description": row.description or "",
            }
        )
    return items


@frappe.whitelist()
def check_employee_completion_warning(employee=None, service_request=None, completed_in_doc=0):
    if not employee:
        return {}

    details = frappe.db.get_value(
        "Customer Employee Registration",
        employee,
        ["new_employee"],
        as_dict=True,
    )
    if not details or cint(details.get("new_employee")) == 0:
        return {}

    settings = frappe.get_cached_doc("Docupoint Settings")
    if not cint(settings.get("enable_completion_warning")):
        return {}

    threshold = cint(settings.get("completion_warning_threshold")) or 4
    if threshold <= 0:
        threshold = 4

    window_days = cint(settings.get("completion_warning_window")) or 0

    completed_in_doc = cint(completed_in_doc or 0)

    exclude_clause = ""
    filters = [employee]
    if service_request:
        exclude_clause = "and sr.name != %s"
        filters.append(service_request)

    date_clause = ""
    if window_days > 0:
        cutoff_date = add_days(nowdate(), -window_days)
        date_clause = "and coalesce(item.item_date, sr.modified) >= %s"
        filters.append(cutoff_date)

    count = frappe.db.sql(
        f"""
        select count(*)
        from `tabService Request Item` item
        inner join `tabService Request` sr on sr.name = item.parent
        where item.status = 'Completed'
          and sr.dep_emp_name = %s
          and coalesce(sr.docstatus, 0) < 2
          {exclude_clause}
          {date_clause}
        """,
        filters,
    )[0][0]

    total = count + completed_in_doc
    if total >= threshold:
        timeframe = ""
        if window_days > 0:
            timeframe = _(" in the last {0} days").format(window_days)
        return {
            "warning": _(
                "Employee {0} already has {1} completed work items{2} across Service Requests. Please update the UID number as soon as possible."
            ).format(employee, total, timeframe)
        }

    return {}


# ============================================================
# GET SALES TAX TEMPLATE USING CORRECT FIELD
# ============================================================
@frappe.whitelist()
def get_sales_tax_template(company, tax_category):
    if not company or not tax_category:
        return ""

    return frappe.db.get_value(
        "Tax Rule",
        {
            "company": company,
            "tax_type": "Sales",
            "tax_category": tax_category,
        },
        "sales_tax_template"
    ) or ""


def _derive_tax_bucket(customer=None, tax_category=None):
    """Return simplified VAT bucket based on tax category (preferred) or customer group."""
    category = (tax_category or "").strip().upper()
    if category:
        if "NO VAT" in category or "NON VAT" in category:
            return "NON VAT"
        if "VAT" in category:
            return "VAT"

    if customer:
        group = frappe.db.get_value("Customer", customer, "customer_group") or ""
        group = (group or "").strip().upper()
        if group in {"VAT", "NON VAT"}:
            return group

    return ""


def _get_sales_order_series(customer=None, tax_category=None):
    tax_bucket = _derive_tax_bucket(customer, tax_category)
    if tax_bucket == "NON VAT":
        return "SAL-ORD-NV-.YYYY.-"

    # Default (and VAT) path
    return "SAL-ORD-.YYYY.-"


def _get_sales_invoice_series(customer=None, tax_category=None):
    tax_bucket = _derive_tax_bucket(customer, tax_category)
    if tax_bucket == "VAT":
        return "ACC-SINV-.YYYY.-"

    # Default to non-VAT naming unless explicitly VAT
    return "INV-.YYYY.-"


def _assert_can_create(doctype):
    if frappe.has_permission(doctype, "create"):
        return

    frappe.throw(
        _("You are not permitted to create {0}.").format(frappe.bold(doctype)),
        frappe.PermissionError,
    )


def _assert_bulk_reconciliation_permission():
    roles = set(frappe.get_roles() or [])
    has_role = "System Manager" in roles or "Accounts User" in roles
    if has_role:
        return

    frappe.throw(
        _("You are not permitted to perform bulk government reconciliation."),
        frappe.PermissionError,
    )


def _get_mode_of_payment_account(mode_of_payment, company):
    if not mode_of_payment or not company:
        return ""

    return frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": mode_of_payment, "company": company},
        "default_account",
    ) or ""


def _derive_service_request_payment_status(sr_doc):
    payable_rows = 0
    paid_rows = 0

    for row in sr_doc.get("work_details") or []:
        item_status = (row.status or "").strip().lower()
        mode = (row.payment_type or "").strip()
        amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)
        if item_status != "completed" or not mode or amount <= 0:
            continue

        payable_rows += 1
        if _is_paid_service_row(row):
            paid_rows += 1

    if payable_rows == 0:
        return "No Payment"
    if paid_rows == 0:
        return "Unpaid"
    if paid_rows == payable_rows:
        return "Paid"
    return "Partially Paid"


def _create_bulk_reconciliation_log(posting_date, journals, rows):
    log = frappe.new_doc("Service Request Reconciliation Log")
    log.posting_date = posting_date
    log.status = "Completed"
    log.total_journals = len(journals or [])
    log.total_rows = len(rows or [])
    log.total_amount = sum(flt(row.get("amount")) for row in (rows or []))

    for row in rows or []:
        log.append(
            "entries",
            {
                "company": row.get("company"),
                "customer": row.get("customer"),
                "service_request": row.get("service_request"),
                "row_id": row.get("row_id"),
                "service_request_item": row.get("service_request_item"),
                "mode_of_payment": row.get("mode_of_payment"),
                "amount": row.get("amount"),
                "journal_entry": row.get("journal_entry"),
            },
        )

    log.insert(ignore_permissions=True)
    return log.name


def _validate_not_future_posting_date(posting_date):
    posting_date = posting_date or nowdate()
    if posting_date > nowdate():
        frappe.throw(_("Posting Date cannot be in the future."))
    return posting_date


@frappe.whitelist()
@frappe.read_only()
def get_bulk_pending_government_payment_rows(
    service_requests=None,
    company=None,
    customer=None,
    mode_of_payment=None,
    limit=500,
):
    _assert_bulk_reconciliation_permission()

    if isinstance(service_requests, str):
        service_requests = frappe.parse_json(service_requests)

    requested = []
    if isinstance(service_requests, (list, tuple, set)):
        requested = [str(v).strip() for v in service_requests if str(v or "").strip()]

    rows = []
    query_filters = {"docstatus": 1}
    if company:
        query_filters["company"] = company
    if customer:
        query_filters["customer"] = customer
    if requested:
        query_filters["name"] = ("in", requested)

    requests = frappe.get_all(
        "Service Request",
        filters=query_filters,
        fields=["name", "company", "customer", "date"],
        limit_page_length=max(1, cint(limit or 500)),
    )

    for request_row in requests:
        sr = frappe.get_doc("Service Request", request_row.name)
        for row in _get_pending_government_payment_rows(sr):
            mode = (row.get("mode_of_payment") or "").strip()
            if mode_of_payment and mode != mode_of_payment:
                continue

            row_identifier = str(row.get("row_id") or "").strip()
            row_name = row_identifier if not row_identifier.isdigit() else ""
            rows.append(
                {
                    "service_request": sr.name,
                    "service_request_date": request_row.date,
                    "company": request_row.company,
                    "customer": request_row.customer,
                    "row_id": row_identifier,
                    "row_name": row_name,
                    "item_code": row.get("item_code"),
                    "item_name": row.get("item_name"),
                    "mode_of_payment": mode,
                    "amount": flt(row.get("amount")),
                }
            )

    rows.sort(
        key=lambda d: (
            d.get("mode_of_payment") or "",
            d.get("service_request") or "",
            d.get("row_id") or "",
        )
    )

    by_mode = {}
    for row in rows:
        mode = row["mode_of_payment"]
        by_mode[mode] = by_mode.get(mode, 0) + flt(row["amount"])

    return {
        "count": len(rows),
        "total_amount": sum(flt(row["amount"]) for row in rows),
        "rows": rows,
        "modes": [{"mode": mode, "amount": amount} for mode, amount in by_mode.items()],
    }


@frappe.whitelist()
@frappe.read_only()
def get_unpaid_entries_grouped_by_payment_method(company=None, posting_date=None):
    """Dashboard helper: unpaid government-payment entries grouped by payment mode."""
    posting_date = posting_date or nowdate()

    response = get_bulk_pending_government_payment_rows(
        company=company,
        limit=5000,
    )

    grouped = {}
    for row in response.get("rows") or []:
        row_date = str(row.get("service_request_date") or "").strip()
        if row_date and row_date > posting_date:
            continue

        mode = (row.get("mode_of_payment") or _("Not Set")).strip() or _("Not Set")
        data = grouped.setdefault(
            mode,
            {
                "mode_of_payment": mode,
                "entry_count": 0,
                "service_requests": set(),
                "total_amount": 0.0,
            },
        )
        data["entry_count"] += 1
        data["total_amount"] += flt(row.get("amount"))
        if row.get("service_request"):
            data["service_requests"].add(row.get("service_request"))

    rows = []
    for mode, data in grouped.items():
        rows.append(
            {
                "mode_of_payment": mode,
                "entry_count": data["entry_count"],
                "service_request_count": len(data["service_requests"]),
                "total_amount": flt(data["total_amount"]),
            }
        )

    rows.sort(key=lambda d: d["total_amount"], reverse=True)
    return {
        "posting_date": posting_date,
        "company": company,
        "total_modes": len(rows),
        "total_entries": sum(d["entry_count"] for d in rows),
        "total_amount": sum(flt(d["total_amount"]) for d in rows),
        "rows": rows,
    }


@frappe.whitelist()
def create_bulk_government_charge_journal_entries(entries, posting_date=None):
    _assert_bulk_reconciliation_permission()

    if isinstance(entries, str):
        entries = frappe.parse_json(entries)
    if not isinstance(entries, list) or not entries:
        frappe.throw(_("Select at least one unpaid row."))

    posting_date = _validate_not_future_posting_date(posting_date)
    _assert_can_create("Journal Entry")

    indexed = {}
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        service_request = (raw.get("service_request") or "").strip()
        if not service_request:
            continue

        mode = (raw.get("mode_of_payment") or "").strip()
        row_id = str(raw.get("row_id") or "").strip()
        row_name = str(raw.get("row_name") or "").strip()
        key_id = row_id or row_name
        if not key_id:
            continue

        unique_key = f"{service_request}::{key_id}"
        indexed[unique_key] = {
            "service_request": service_request,
            "mode_of_payment": mode,
            "row_id": row_id,
            "row_name": row_name,
        }

    if not indexed:
        frappe.throw(_("Select at least one unpaid row."))

    settings = frappe.get_cached_doc("Docupoint Settings")
    gov_account = settings.get("government_charge_account")
    if not gov_account:
        frappe.throw(_("Please set the Government Charge Account in Docupoint Settings."))

    grouped = {}
    impacted_sr = {}

    for entry in indexed.values():
        sr = frappe.get_doc("Service Request", entry["service_request"])
        if sr.docstatus != 1:
            frappe.throw(
                _("Service Request {0} must be submitted before reconciliation.").format(sr.name)
            )

        selected_row = None
        selected_row_key = ""
        for row in sr.get("work_details") or []:
            current_row_id = str(cint(row.row_id or 0) or "").strip()
            row_name = str(row.name or "").strip()
            if entry["row_id"] and entry["row_id"] == current_row_id:
                selected_row = row
                selected_row_key = current_row_id or row_name
                break
            if entry["row_id"] and entry["row_id"] == row_name:
                selected_row = row
                selected_row_key = current_row_id or row_name
                break
            if entry["row_name"] and entry["row_name"] == row_name:
                selected_row = row
                selected_row_key = current_row_id or row_name
                break

        if not selected_row:
            frappe.throw(
                _("Row {0} was not found in Service Request {1}.").format(
                    entry["row_id"] or entry["row_name"], sr.name
                )
            )

        status = (selected_row.status or "").strip().lower()
        if status != "completed":
            frappe.throw(
                _("Row {0} in {1} is not Completed.").format(
                    selected_row_key or selected_row.idx, sr.name
                )
            )

        row_mode = (selected_row.payment_type or "").strip()
        if not row_mode:
            frappe.throw(
                _("Payment Type is required on row {0} in {1}.").format(
                    selected_row_key or selected_row.idx, sr.name
                )
            )

        if entry["mode_of_payment"] and row_mode != entry["mode_of_payment"]:
            frappe.throw(
                _("Mode mismatch on row {0} in {1}.").format(
                    selected_row_key or selected_row.idx, sr.name
                )
            )

        if _is_paid_service_row(selected_row):
            frappe.throw(
                _("Row {0} in {1} is already paid.").format(
                    selected_row_key or selected_row.idx, sr.name
                )
            )

        amount = (flt(selected_row.gov_charge) or 0) * (flt(selected_row.qty) or 0)
        if amount <= 0:
            frappe.throw(
                _("Government amount must be greater than zero for row {0} in {1}.").format(
                    selected_row_key or selected_row.idx, sr.name
                )
            )

        mop_account = _get_mode_of_payment_account(row_mode, sr.company)
        if not mop_account:
            frappe.throw(
                _("Mode of Payment {0} has no account for company {1}.").format(
                    row_mode, sr.company
                )
            )

        bucket_key = (sr.company, row_mode)
        grouped.setdefault(bucket_key, []).append(
            {
                "sr_name": sr.name,
                "sr_doc": sr,
                "row": selected_row,
                "row_key": selected_row_key,
                "amount": amount,
                "mop_account": mop_account,
            }
        )
        impacted_sr[sr.name] = sr

    created = []
    log_rows = []
    for (entry_company, mode), bucket_rows in grouped.items():
        sr_names = sorted({d["sr_name"] for d in bucket_rows})
        je = frappe.new_doc("Journal Entry")
        je.voucher_type = "Journal Entry"
        je.company = entry_company
        je.posting_date = posting_date
        je.user_remark = _("Bulk government charges reconciliation ({0}) - SR: {1}").format(
            mode, ", ".join(sr_names)
        )

        total_amount = 0
        for payload in bucket_rows:
            row = payload["row"]
            amount = flt(payload["amount"])
            total_amount += amount
            line_note = _("SR {0} | {1}").format(
                payload["sr_name"], row.item_code or row.item_name or row.name
            )

            je.append(
                "accounts",
                {
                    "account": gov_account,
                    "debit_in_account_currency": amount,
                    "credit_in_account_currency": 0,
                    "description": line_note,
                    "user_remark": line_note,
                },
            )
            je.append(
                "accounts",
                {
                    "account": payload["mop_account"],
                    "credit_in_account_currency": amount,
                    "debit_in_account_currency": 0,
                    "description": line_note,
                    "user_remark": line_note,
                },
            )

        je.flags.ignore_permissions = True
        je.insert()
        je.submit()

        per_sr_totals = {}
        for payload in bucket_rows:
            sr_name = payload["sr_name"]
            row = payload["row"]
            amount = flt(payload["amount"])
            per_sr_totals[sr_name] = per_sr_totals.get(sr_name, 0) + amount

            row.paid_status = "Paid"
            row.paid_amount = amount
            row.payment_reference = je.name
            log_rows.append(
                {
                    "company": entry_company,
                    "customer": payload["sr_doc"].customer,
                    "service_request": sr_name,
                    "row_id": str(cint(row.row_id or 0) or ""),
                    "service_request_item": row.name,
                    "mode_of_payment": mode,
                    "amount": amount,
                    "journal_entry": je.name,
                }
            )

        for sr_name, amount in per_sr_totals.items():
            sr_doc = impacted_sr[sr_name]
            sr_doc.flags.ignore_validate_update_after_submit = True
            sr_doc.append(
                "government_payments",
                {
                    "mode_of_payment": mode,
                    "amount": amount,
                    "posting_date": posting_date,
                    "journal_entry": je.name,
                },
            )

        created.append(
            {
                "journal_entry": je.name,
                "company": entry_company,
                "mode_of_payment": mode,
                "amount": total_amount,
                "row_count": len(bucket_rows),
                "service_request_count": len({d["sr_name"] for d in bucket_rows}),
            }
        )

    for sr in impacted_sr.values():
        sr.payment_status = _derive_service_request_payment_status(sr)
        sr.save(ignore_permissions=True)

    log_name = _create_bulk_reconciliation_log(posting_date, created, log_rows)
    return {"journals": created, "log_name": log_name}


@frappe.whitelist()
def fetch_service_request_reconciliation_unpaid_entries(company, customer=None, mode_of_payment=None, limit=5000):
    """Tool API: return unpaid government-payment rows for Service Request reconciliation UI."""
    if not company:
        frappe.throw(_("Company is required."))

    response = get_bulk_pending_government_payment_rows(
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
def reconcile_service_request_unpaid_entries(posting_date, entries):
    """Tool API: reconcile selected unpaid government-payment rows into grouped Journal Entries."""
    posting_date = _validate_not_future_posting_date(posting_date)

    if isinstance(entries, str):
        entries = frappe.parse_json(entries)

    if not isinstance(entries, list):
        frappe.throw(_("Entries must be a list."))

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

    return create_bulk_government_charge_journal_entries(
        entries=payload,
        posting_date=posting_date,
    )


@frappe.whitelist()
def cleanup_service_request_reconciliation_test_data():
    """One-time cleanup for old test batches/logs/journals created by SR reconciliation tool."""
    roles = set(frappe.get_roles() or [])
    if "System Manager" not in roles:
        frappe.throw(_("Only System Manager can run cleanup."), frappe.PermissionError)

    removed_batches = []
    removed_logs = []
    removed_journals = []
    touched_requests = set()

    # Remove existing batch docs
    if frappe.db.exists("DocType", "Service Request Payment Reconciliation"):
        batches = frappe.get_all(
            "Service Request Payment Reconciliation",
            fields=["name"],
            limit_page_length=1000,
        )
        for row in batches:
            try:
                frappe.delete_doc(
                    "Service Request Payment Reconciliation",
                    row.name,
                    ignore_permissions=True,
                    force=True,
                )
                removed_batches.append(row.name)
            except Exception:
                pass

    # Collect target JEs from reconciliation logs and JE remarks
    target_journals = set()
    logs = frappe.get_all(
        "Service Request Reconciliation Log",
        fields=["name"],
        limit_page_length=1000,
    )
    for log_row in logs:
        try:
            log_doc = frappe.get_doc("Service Request Reconciliation Log", log_row.name)
            for item in log_doc.get("entries") or []:
                if item.journal_entry:
                    target_journals.add(item.journal_entry)
            frappe.delete_doc(
                "Service Request Reconciliation Log",
                log_row.name,
                ignore_permissions=True,
                force=True,
            )
            removed_logs.append(log_row.name)
        except Exception:
            pass

    journals_by_remark = frappe.get_all(
        "Journal Entry",
        filters={"user_remark": ("like", "Bulk government charges reconciliation%")},
        fields=["name"],
        limit_page_length=1000,
    )
    for je_row in journals_by_remark:
        target_journals.add(je_row.name)

    # Unlink references from Service Request before cancel/delete
    requests = frappe.get_all(
        "Service Request",
        filters={"docstatus": ("<", 2)},
        fields=["name"],
        limit_page_length=5000,
    )
    for request_row in requests:
        sr = frappe.get_doc("Service Request", request_row.name)
        changed = False
        for row in sr.get("work_details") or []:
            if row.payment_reference and row.payment_reference in target_journals:
                # Direct DB update avoids update-after-submit guard for one-time cleanup.
                frappe.db.set_value(
                    "Service Request Item",
                    row.name,
                    "payment_reference",
                    "",
                    update_modified=False,
                )
                changed = True

        for pay_row in sr.get("government_payments") or []:
            if pay_row.journal_entry in target_journals:
                frappe.db.delete("Service Request Government Payment", {"name": pay_row.name})
                changed = True

        if changed:
            touched_requests.add(sr.name)

    # Cancel and delete matched Journal Entries
    for je_name in sorted(target_journals):
        status = cint(frappe.db.get_value("Journal Entry", je_name, "docstatus") or 0)
        if status == 1:
            try:
                frappe.get_doc("Journal Entry", je_name).cancel()
            except Exception:
                continue
        try:
            frappe.delete_doc("Journal Entry", je_name, ignore_permissions=True, force=True)
            removed_journals.append(je_name)
        except Exception:
            pass

    return {
        "removed_batches": removed_batches,
        "removed_logs": removed_logs,
        "removed_journals": removed_journals,
        "touched_requests": sorted(touched_requests),
    }


@frappe.whitelist()
def sync_service_request_payment_status(service_request=None):
    """Recompute and persist payment_status from row-level government payment state."""
    roles = set(frappe.get_roles() or [])
    if "System Manager" not in roles:
        frappe.throw(_("Only System Manager can run payment status sync."), frappe.PermissionError)

    filters = {}
    if service_request:
        filters["name"] = service_request

    names = frappe.get_all(
        "Service Request",
        filters=filters,
        pluck="name",
        limit_page_length=5000,
    )

    updated = []
    for name in names:
        sr = frappe.get_doc("Service Request", name)
        new_status = _derive_service_request_payment_status(sr)
        if (sr.payment_status or "") == new_status:
            continue

        sr.payment_status = new_status
        if sr.docstatus == 1:
            sr.flags.ignore_validate_update_after_submit = True
        sr.save(ignore_permissions=True)
        updated.append({"service_request": name, "payment_status": new_status})

    return {"updated_count": len(updated), "updated": updated}


@frappe.whitelist()
def sync_service_request_row_payment_state(service_request=None):
    """Re-run Service Request row payment-state logic (Paid/Unpaid/No Payment)."""
    roles = set(frappe.get_roles() or [])
    if "System Manager" not in roles:
        frappe.throw(_("Only System Manager can run row payment-state sync."), frappe.PermissionError)

    filters = {}
    if service_request:
        filters["name"] = service_request

    names = frappe.get_all(
        "Service Request",
        filters=filters,
        pluck="name",
        limit_page_length=5000,
    )

    touched = []
    for name in names:
        sr = frappe.get_doc("Service Request", name)
        row_changed = False
        for row in sr.get("work_details") or []:
            item_status = (row.status or "").strip().lower()
            mode = (row.payment_type or "").strip()
            amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)

            if item_status == "completed" and mode and amount <= 0:
                updates = {}
                if (row.paid_status or "") != "No Payment":
                    updates["paid_status"] = "No Payment"
                if flt(row.paid_amount) != 0:
                    updates["paid_amount"] = 0
                if row.payment_reference:
                    updates["payment_reference"] = ""
                if updates:
                    frappe.db.set_value(
                        "Service Request Item",
                        row.name,
                        updates,
                        update_modified=False,
                    )
                    row_changed = True

        new_status = _derive_service_request_payment_status(sr)
        if (sr.payment_status or "") != new_status:
            frappe.db.set_value(
                "Service Request",
                sr.name,
                "payment_status",
                new_status,
                update_modified=False,
            )
            row_changed = True

        if row_changed:
            touched.append(name)

    return {"updated_count": len(touched), "updated": touched}


@frappe.whitelist()
def ensure_docupoint_reconciliation_tool_shortcut():
    """Ensure DocuPoint workspace has a shortcut card for the reconciliation Page tool."""
    if not frappe.db.exists("Workspace", "DocuPoint"):
        return {"updated": False, "reason": "Workspace not found"}

    workspace = frappe.get_doc("Workspace", "DocuPoint")
    shortcut_label = "Payment Reconciliation Tool"
    page_name = "service_request_payment_reconciliation_tool"

    existing = {row.label for row in (workspace.shortcuts or []) if row.label}
    if shortcut_label not in existing:
        workspace.append(
            "shortcuts",
            {
                "type": "URL",
                "label": shortcut_label,
                "url": f"/app/{page_name}",
                "color": "Blue",
            },
        )
    else:
        for row in workspace.shortcuts or []:
            if row.label != shortcut_label:
                continue
            row.type = "URL"
            row.url = f"/app/{page_name}"
            row.link_to = ""

    try:
        content = frappe.parse_json(workspace.content) if workspace.content else []
        if not isinstance(content, list):
            content = []
    except Exception:
        content = []

    exists_in_content = any(
        block.get("type") == "shortcut"
        and (block.get("data") or {}).get("shortcut_name") == shortcut_label
        for block in content
    )
    if not exists_in_content:
        content.append(
            {
                "id": "srprtool01",
                "type": "shortcut",
                "data": {"shortcut_name": shortcut_label, "col": 3},
            }
        )
        workspace.content = frappe.as_json(content)

    workspace.save(ignore_permissions=True)
    frappe.clear_cache(doctype="Workspace")
    return {"updated": True, "workspace": "DocuPoint", "shortcut": shortcut_label}


@frappe.whitelist()
def ensure_docupoint_government_payment_doctype_shortcut():
    """Backwards-compatible helper: map government payment shortcut to reconciliation page."""
    if not frappe.db.exists("Workspace", "DocuPoint"):
        return {"updated": False, "reason": "Workspace not found"}

    workspace = frappe.get_doc("Workspace", "DocuPoint")
    shortcut_label = "Service Request Government Payment"
    page_route = "/app/service_request_payment_reconciliation_tool"

    existing = {row.label for row in (workspace.shortcuts or []) if row.label}
    if shortcut_label not in existing:
        workspace.append(
            "shortcuts",
            {
                "type": "URL",
                "label": shortcut_label,
                "url": page_route,
                "color": "Blue",
            },
        )
    else:
        for row in workspace.shortcuts or []:
            if row.label != shortcut_label:
                continue
            row.type = "URL"
            row.url = page_route
            row.link_to = ""

    try:
        content = frappe.parse_json(workspace.content) if workspace.content else []
        if not isinstance(content, list):
            content = []
    except Exception:
        content = []

    exists_in_content = any(
        block.get("type") == "shortcut"
        and (block.get("data") or {}).get("shortcut_name") == shortcut_label
        for block in content
    )
    if not exists_in_content:
        content.append(
            {
                "id": "srgpshort01",
                "type": "shortcut",
                "data": {"shortcut_name": shortcut_label, "col": 3},
            }
        )
        workspace.content = frappe.as_json(content)

    workspace.save(ignore_permissions=True)
    frappe.clear_cache(doctype="Workspace")
    return {"updated": True, "workspace": "DocuPoint", "shortcut": shortcut_label}


@frappe.whitelist()
def force_fix_docupoint_government_payment_shortcut():
    """Force-fix DocuPoint government payment shortcut route in DB."""
    label = "Service Request Government Payment"
    route = "/app/service_request_payment_reconciliation_tool"

    rows = frappe.get_all(
        "Workspace Shortcut",
        filters={"parent": "DocuPoint", "label": label},
        fields=["name"],
        limit_page_length=20,
    )
    updated = []
    for row in rows:
        frappe.db.set_value(
            "Workspace Shortcut",
            row.name,
            {"type": "URL", "url": route, "link_to": ""},
            update_modified=False,
        )
        updated.append(row.name)

    frappe.db.commit()
    frappe.clear_cache(doctype="Workspace")
    return {"updated_count": len(updated), "updated": updated, "url": route}


@frappe.whitelist()
def ensure_docupoint_unpaid_by_mode_custom_block():
    """Create/update unpaid-by-mode dashboard block and attach it to DocuPoint workspace."""
    if not frappe.db.exists("Workspace", "DocuPoint"):
        return {"updated": False, "reason": "Workspace not found"}

    block_name = "SR Unpaid By Payment Method"
    block_html = """
<div class="sr-unpaid-mode-widget">
  <div class="sr-unpaid-header">
    <div>
      <h4>Unpaid Entries by Payment Method</h4>
      <div class="sr-unpaid-sub">Government payment pending entries up to today</div>
    </div>
    <button class="btn btn-xs btn-default" type="button" data-action="refresh">Refresh</button>
  </div>
  <div class="sr-unpaid-summary" data-role="summary">Loading...</div>
  <div class="sr-unpaid-table-wrap">
    <table class="sr-unpaid-table">
      <thead>
        <tr>
          <th>Mode of Payment</th>
          <th>Entries</th>
          <th>Service Requests</th>
          <th class="text-right">Amount</th>
        </tr>
      </thead>
      <tbody data-role="rows">
        <tr><td colspan="4">Loading...</td></tr>
      </tbody>
    </table>
  </div>
</div>
""".strip()
    block_script = """
(function () {
  const summary = root_element.querySelector('[data-role="summary"]');
  const rowsEl = root_element.querySelector('[data-role="rows"]');
  const refreshBtn = root_element.querySelector('[data-action="refresh"]');

  const fmtMoney = (v) => {
    const amount = flt(v || 0);
        const formatted = frappe.format(amount, { fieldtype: "Currency" }) || "";
        return String(formatted).replace(/<[^>]*>/g, "").trim();
  };

  const render = (data) => {
    const rows = data.rows || [];
    summary.textContent =
      `Modes: ${data.total_modes || 0} | Entries: ${data.total_entries || 0} | Total: ${fmtMoney(data.total_amount)}`;

    if (!rows.length) {
      rowsEl.innerHTML = '<tr><td colspan="4" class="text-muted">No unpaid entries.</td></tr>';
      return;
    }

    rowsEl.innerHTML = rows
      .map((d) => `
        <tr>
          <td>${frappe.utils.escape_html(d.mode_of_payment || "")}</td>
          <td>${d.entry_count || 0}</td>
          <td>${d.service_request_count || 0}</td>
          <td class="text-right">${fmtMoney(d.total_amount)}</td>
        </tr>
      `)
      .join('');
  };

  const load = () => {
    rowsEl.innerHTML = '<tr><td colspan="4" class="text-muted">Loading...</td></tr>';
    const company = frappe.defaults.get_user_default("Company") || undefined;
    frappe.call({
      method: "service_workorder.api.get_unpaid_entries_grouped_by_payment_method",
      args: {
        company: company,
        posting_date: frappe.datetime.get_today(),
      },
    }).then((r) => {
      render(r.message || {});
    }).catch((e) => {
      console.error(e);
      summary.textContent = "Unable to load unpaid entries.";
      rowsEl.innerHTML = '<tr><td colspan="4" class="text-danger">Failed to load data.</td></tr>';
    });
  };

  if (refreshBtn) refreshBtn.addEventListener("click", load);
  load();
})();
""".strip()
    block_style = """
:host .sr-unpaid-mode-widget {
  border: 1px solid var(--border-color);
  border-radius: 10px;
  padding: 12px;
  background: var(--fg-color);
}
:host .sr-unpaid-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
:host .sr-unpaid-header h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}
:host .sr-unpaid-sub {
  font-size: 11px;
  color: var(--text-muted);
}
:host .sr-unpaid-summary {
  font-size: 12px;
  margin: 8px 0 10px;
  color: var(--text-muted);
}
:host .sr-unpaid-table {
  width: 100%;
  border-collapse: collapse;
}
:host .sr-unpaid-table th,
:host .sr-unpaid-table td {
  border-top: 1px solid var(--border-color);
  padding: 6px;
  font-size: 12px;
}
:host .sr-unpaid-table thead th {
  border-top: none;
  text-align: left;
  color: var(--text-muted);
  font-weight: 600;
}
:host .text-right {
  text-align: right;
}
""".strip()

    if frappe.db.exists("Custom HTML Block", block_name):
        block = frappe.get_doc("Custom HTML Block", block_name)
    else:
        block = frappe.new_doc("Custom HTML Block")
        block.name = block_name
        block.private = 0

    block.html = block_html
    block.script = block_script
    block.style = block_style
    block.save(ignore_permissions=True)

    updated_workspaces = []
    for workspace_name in ("DocuPoint", "Home"):
        if not frappe.db.exists("Workspace", workspace_name):
            continue

        workspace = frappe.get_doc("Workspace", workspace_name)
        existing = {
            row.custom_block_name for row in (workspace.custom_blocks or []) if row.custom_block_name
        }
        if block_name not in existing:
            workspace.append(
                "custom_blocks",
                {
                    "custom_block_name": block_name,
                    "label": "Unpaid Entries by Payment Method",
                },
            )

        try:
            content = frappe.parse_json(workspace.content) if workspace.content else []
            if not isinstance(content, list):
                content = []
        except Exception:
            content = []

        content = [
            row
            for row in content
            if not (
                row.get("type") == "custom_block"
                and (row.get("data") or {}).get("custom_block_name") == block_name
            )
        ]

        new_block = {
            "id": f"srunpaidmode{workspace_name.lower()}",
            "type": "custom_block",
            "data": {"custom_block_name": block_name, "col": 6},
        }

        insert_at = len(content)
        for idx, row in enumerate(content):
            row_type = (row.get("type") or "").strip().lower()
            if workspace_name == "Home" and row_type == "paragraph":
                insert_at = idx
                break
            if workspace_name == "DocuPoint" and row_type == "shortcut":
                insert_at = idx
                break
            if row_type == "spacer":
                insert_at = idx + 1
                break

        content.insert(insert_at, new_block)
        workspace.content = frappe.as_json(content)

        workspace.save(ignore_permissions=True)
        updated_workspaces.append(workspace_name)

    frappe.clear_cache(doctype="Workspace")
    return {"updated": True, "workspaces": updated_workspaces, "custom_block": block_name}


@frappe.whitelist()
def ensure_reconciliation_page_access():
    """Allow all logged-in users to open reconciliation page route."""
    page_name = "service_request_payment_reconciliation_tool"
    if not frappe.db.exists("Page", page_name):
        return {"updated": False, "reason": "Page not found", "page": page_name}

    frappe.db.delete(
        "Has Role",
        {
            "parenttype": "Page",
            "parent": page_name,
        },
    )
    frappe.db.set_value(
        "Page",
        page_name,
        "modified",
        now_datetime(),
        update_modified=False,
    )
    frappe.db.commit()
    frappe.clear_cache(doctype="Page")
    return {"updated": True, "page": page_name}


@frappe.whitelist()
def ensure_reconciliation_page_route_alias():
    """Create underscore route alias page and redirect to canonical reconciliation route."""
    alias_name = "service-request-payment-reconciliation-tool"
    canonical_route = "service_request_payment_reconciliation_tool"

    if frappe.db.exists("Page", alias_name):
        doc = frappe.get_doc("Page", alias_name)
    else:
        doc = frappe.new_doc("Page")
        doc.name = alias_name
        doc.title = "Service Request Payment Reconciliation Tool"
        doc.module = "Ag Docs"
        doc.standard = "No"
        doc.system_page = 0

    doc.script = (
        f'frappe.pages["{alias_name}"].on_page_load = function() {{'
        f'frappe.set_route("app", "{canonical_route}");'
        "};"
    )
    doc.content = "<div></div>"
    doc.save(ignore_permissions=True)
    frappe.clear_cache(doctype="Page")
    return {"updated": True, "alias": alias_name, "redirect_to": canonical_route}


@frappe.whitelist()
def reverse_bulk_government_reconciliation(log_name):
    _assert_bulk_reconciliation_permission()

    log = frappe.get_doc("Service Request Reconciliation Log", log_name)
    if (log.status or "").strip().lower() == "reversed":
        frappe.throw(_("Reconciliation log {0} is already reversed.").format(log.name))

    journals = []
    for row in log.get("entries") or []:
        if row.journal_entry:
            journals.append(row.journal_entry)
    journals = sorted(set(journals))

    for journal_entry in journals:
        je_status = cint(frappe.db.get_value("Journal Entry", journal_entry, "docstatus") or 0)
        if je_status == 2:
            continue
        if je_status != 1:
            frappe.throw(
                _("Journal Entry {0} is not submitted. Reverse it manually first.").format(
                    journal_entry
                )
            )

        je = frappe.get_doc("Journal Entry", journal_entry)
        je.cancel()

    by_sr = {}
    for row in log.get("entries") or []:
        by_sr.setdefault(row.service_request, []).append(row)

    for sr_name, rows in by_sr.items():
        sr = frappe.get_doc("Service Request", sr_name)
        journal_set = {r.journal_entry for r in rows if r.journal_entry}

        item_by_name = {d.name: d for d in (sr.get("work_details") or [])}
        item_by_row_id = {
            str(cint(d.row_id or 0)): d for d in (sr.get("work_details") or []) if cint(d.row_id or 0)
        }

        for row in rows:
            target = None
            if row.service_request_item and row.service_request_item in item_by_name:
                target = item_by_name[row.service_request_item]
            elif row.row_id and row.row_id in item_by_row_id:
                target = item_by_row_id[row.row_id]

            if not target:
                continue

            if row.journal_entry and (target.payment_reference or "") != row.journal_entry:
                continue

            target.paid_status = "Unpaid"
            target.paid_amount = 0
            target.payment_reference = ""

        remaining = []
        for payment_row in sr.get("government_payments") or []:
            if payment_row.journal_entry in journal_set:
                continue
            remaining.append(payment_row)

        sr.set("government_payments", remaining)
        sr.payment_status = _derive_service_request_payment_status(sr)
        sr.flags.ignore_validate_update_after_submit = True
        sr.save(ignore_permissions=True)

    log.status = "Reversed"
    log.reversed_on = now_datetime()
    log.reversed_by = frappe.session.user
    log.save(ignore_permissions=True)

    return {"log_name": log.name, "reversed_journals": journals}


@frappe.whitelist()
def create_government_charge_journal_entry(service_request, mode_of_payment, posting_date=None):
    posting_date = _validate_not_future_posting_date(posting_date)
    return _create_government_payment_entry(service_request, mode_of_payment, posting_date)


@frappe.whitelist()
def get_pending_government_payment_summary(service_request):
    sr = frappe.get_doc("Service Request", service_request)
    pending_rows = _get_pending_government_payment_rows(sr)

    by_mode = {}
    for row in pending_rows:
        mode = row.get("mode_of_payment") or ""
        by_mode[mode] = by_mode.get(mode, 0) + flt(row.get("amount"))

    return {
        "count": len(pending_rows),
        "total_amount": sum(flt(row.get("amount")) for row in pending_rows),
        "rows": pending_rows,
        "modes": [{"mode": mode, "amount": amount} for mode, amount in by_mode.items()],
    }


@frappe.whitelist()
def create_batch_government_charge_journal_entries(service_request, modes, posting_date=None):
    if isinstance(modes, str):
        modes = frappe.parse_json(modes)
    if not modes:
        frappe.throw(_("Select at least one Mode of Payment."))
    posting_date = _validate_not_future_posting_date(posting_date)
    created = []
    for entry in modes:
        mode_of_payment, selected_row_ids = _normalize_mode_and_row_ids(entry)
        if not mode_of_payment:
            continue
        created.append(
            _create_government_payment_entry(
                service_request,
                mode_of_payment,
                posting_date,
                row_ids=list(selected_row_ids) if selected_row_ids else None,
            )
        )

    if not created:
        frappe.throw(_("Select at least one Mode of Payment."))
    return created


def _create_government_payment_entry(service_request, mode_of_payment, posting_date, row_ids=None):
    posting_date = _validate_not_future_posting_date(posting_date)
    mode_of_payment, selected_row_ids = _normalize_mode_and_row_ids(mode_of_payment, row_ids)
    if not service_request:
        frappe.throw(_("Service Request is required."))
    if not mode_of_payment:
        frappe.throw(_("Mode of Payment is required."))

    sr = frappe.get_doc("Service Request", service_request)

    if sr.docstatus != 1:
        frappe.throw(_("Please submit the Service Request before recording the payment."))

    if not sr.company:
        frappe.throw(_("Please set the Company before recording the payment."))

    recorded_modes = {row.mode_of_payment for row in (sr.get("government_payments") or []) if row.mode_of_payment}
    if not _is_target_site() and mode_of_payment in recorded_modes:
        frappe.throw(_("Government payment already recorded for {0}.").format(mode_of_payment))

    rows = sr.get("work_details") or []
    matching_rows = []
    matched_row_ids = set()
    total_amount = 0
    for row in rows:
        constatus = (row.status or "").strip().lower()
        if constatus != "completed":
            continue
        if (row.payment_type or "").strip() != mode_of_payment:
            continue
        row_identifier = str(cint(row.row_id or 0) or row.name or "").strip()
        if selected_row_ids and row_identifier not in selected_row_ids:
            continue

        if _is_target_site() and _is_paid_service_row(row):
            row_label = row.item_code or row.item_name or row.idx or row.name
            if selected_row_ids:
                frappe.throw(
                    _("Government payment is already recorded for row {0}.").format(row_label)
                )
            continue
        amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)
        if not amount:
            continue
        matching_rows.append((row, amount, row_identifier))
        if row_identifier:
            matched_row_ids.add(row_identifier)
        total_amount += amount

    if selected_row_ids:
        missing = selected_row_ids - matched_row_ids
        if missing:
            frappe.throw(
                _("Some selected rows are not eligible for payment in mode {0}: {1}").format(
                    mode_of_payment, ", ".join(sorted(missing))
                )
            )

    if not matching_rows:
        frappe.throw(_("No completed rows with Mode of Payment {0} were found.").format(mode_of_payment))

    settings = frappe.get_cached_doc("Docupoint Settings")
    gov_account = settings.get("government_charge_account")
    if not gov_account:
        frappe.throw(_("Please set the Government Charge Account in Docupoint Settings."))

    mop_account = _get_mode_of_payment_account(mode_of_payment, sr.company)
    if not mop_account:
        frappe.throw(_("Mode of Payment {0} does not have a default account for company {1}.").format(mode_of_payment, sr.company))

    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.company = sr.company
    je.posting_date = posting_date
    je.user_remark = _("Government charges for Service Request {0} ({1})").format(
        sr.name, mode_of_payment
    )

    for row, amount, _row_identifier in matching_rows:
        line_note = _("SR {0} | {1}").format(sr.name, row.item_code or row.item_name or row.get("name"))
        je.append(
            "accounts",
            {
                "account": gov_account,
                "debit_in_account_currency": amount,
                "credit_in_account_currency": 0,
                "description": line_note,
                "user_remark": line_note,
            },
        )
        je.append(
            "accounts",
            {
                "account": mop_account,
                "credit_in_account_currency": amount,
                "debit_in_account_currency": 0,
                "description": line_note,
                "user_remark": line_note,
            },
        )

    je.flags.ignore_permissions = True
    je.insert()
    je.submit()

    sr.flags.ignore_validate_update_after_submit = True
    if _is_target_site():
        for row, amount, _row_identifier in matching_rows:
            row.paid_status = "Paid"
            row.paid_amount = amount
            row.payment_reference = je.name

    sr.payment_status = _derive_service_request_payment_status(sr)
    sr.append(
        "government_payments",
        {
            "mode_of_payment": mode_of_payment,
            "amount": total_amount,
            "posting_date": posting_date,
            "journal_entry": je.name,
        },
    )
    sr.save(ignore_permissions=True)

    return je.name


# ============================================================
# 1️⃣ CREATE SALES ORDER FROM SERVICE REQUEST
# ============================================================
@frappe.whitelist()
def create_sales_order_from_service_request(service_request, ignore_pending_government_payment=0):
    _assert_can_create("Sales Order")
    sr = frappe.get_doc("Service Request", service_request)
    _ensure_government_payment_prompt_check(
        sr, "Sales Order", ignore_pending_government_payment=ignore_pending_government_payment
    )

    _check_existing_links(sr, target="Sales Order")

    so = frappe.new_doc("Sales Order")
    so.customer = sr.customer
    so.company = sr.company
    so.transaction_date = nowdate()
    so.delivery_date = add_days(nowdate(), 1)

    so.tax_category = sr.tax_category
    so.selling_price_list = sr.price_list
    so.price_list_currency = frappe.db.get_value("Price List", sr.price_list, "currency")
    so.custom_service_charge_slab = sr.service_charge_slab or get_effective_service_charge_slab(
        customer=sr.customer,
        company=sr.company,
    )
    so.taxes_and_charges = sr.sales_taxes_and_charges_template

    so.custom_employee = sr.dep_emp_name or ""
    so.custom_employee_type = sr.employee_type or ""
    so.custom_dep_no = sr.department_no or ""
    so.custom_uid_no = sr.uid_no or ""
    so.custom_service_request = sr.name
    so.custom_total_with_service_charge = _get_service_request_total(sr)

    so.naming_series = _get_sales_order_series(sr.customer, sr.tax_category)

    for row in sr.work_details:
        item_name, stock_uom = frappe.db.get_value(
            "Item", row.item_code, ["item_name", "stock_uom"]
        )
        so.append("items", {
            "item_code": row.item_code,
            "item_name": item_name,
            "qty": row.qty,
            "uom": stock_uom,
            "rate": row.gov_charge,
            "custom_service_charge": row.service_charge,
            "custom_total_with_service_charge": _row_total_with_service(row),
            "description": row.item_code,
            "delivery_date": add_days(nowdate(), 1),
        })

    so.set("taxes", [])
    if sr.sales_taxes_and_charges_template:
        template = frappe.get_doc("Sales Taxes and Charges Template", sr.sales_taxes_and_charges_template)

        for idx, t in enumerate(template.taxes, start=1):
            tax_row = {
                "charge_type": t.charge_type,
                "account_head": t.account_head,
                "rate": t.rate,
                "description": t.description,
                "cost_center": t.cost_center
            }

            if t.charge_type in ["On Previous Row Amount", "On Previous Row Total"]:
                tax_row["row_id"] = idx - 1

            so.append("taxes", tax_row)

    sync_service_document_totals(so)

    so.insert()

    frappe.db.set_value("Service Request", sr.name, {
        "sales_order_ref": so.name,
        "billing_status": "Sales Order Created",
    })
    _refresh_service_request_billing(sr.name)

    # Return the synced document so client scripts can route without extra fetches
    return so.as_dict()


# ============================================================
# 2️⃣ CREATE SALES INVOICE FROM SERVICE REQUEST
# ============================================================
@frappe.whitelist()
def create_sales_invoice_from_service_request(service_request, ignore_pending_government_payment=0):
    _assert_can_create("Sales Invoice")
    sr = frappe.get_doc("Service Request", service_request)
    _ensure_government_payment_prompt_check(
        sr, "Sales Invoice", ignore_pending_government_payment=ignore_pending_government_payment
    )

    _check_existing_links(sr, target="Sales Invoice")

    incomplete = [
        row.idx or row.item_code
        for row in sr.work_details
        if (row.status or "").strip().lower() != "completed"
    ]
    if incomplete:
        frappe.throw(
            _("Cannot create Sales Invoice while the following rows are not Completed: {0}").format(
                ", ".join(str(v) for v in incomplete)
            )
        )

    si = frappe.new_doc("Sales Invoice")
    si.customer = sr.customer
    si.company = sr.company
    si.posting_date = nowdate()

    si.tax_category = sr.tax_category
    si.selling_price_list = sr.price_list
    si.price_list_currency = frappe.db.get_value("Price List", sr.price_list, "currency")
    si.custom_service_charge_slab = sr.service_charge_slab or get_effective_service_charge_slab(
        customer=sr.customer,
        company=sr.company,
    )
    si.taxes_and_charges = sr.sales_taxes_and_charges_template

    si.custom_employee = sr.dep_emp_name or ""
    si.custom_employee_type = sr.employee_type or ""
    si.custom_dep_no = sr.department_no or ""
    si.custom_uid_no = sr.uid_no or ""
    si.custom_service_request = sr.name
    si.custom_total_with_service_charge = _get_service_request_total(sr)

    si.naming_series = _get_sales_invoice_series(sr.customer, sr.tax_category)

    for row in sr.work_details:
        item_name, stock_uom = frappe.db.get_value(
            "Item", row.item_code, ["item_name", "stock_uom"]
        )
        si.append("items", {
            "item_code": row.item_code,
            "item_name": item_name,
            "qty": row.qty,
            "uom": stock_uom,
            "rate": row.gov_charge,
            "custom_service_charge": row.service_charge,
            "custom_total_with_service_charge": _row_total_with_service(row),
            "description": row.item_code,
        })

    si.set("taxes", [])
    if sr.sales_taxes_and_charges_template:
        template = frappe.get_doc("Sales Taxes and Charges Template", sr.sales_taxes_and_charges_template)

        for idx, t in enumerate(template.taxes, start=1):
            tax_row = {
                "charge_type": t.charge_type,
                "account_head": t.account_head,
                "rate": t.rate,
                "description": t.description,
                "cost_center": t.cost_center,
            }

            if t.charge_type in ["On Previous Row Amount", "On Previous Row Total"]:
                tax_row["row_id"] = idx - 1

            si.append("taxes", tax_row)

    sync_service_document_totals(si)

    si.insert()

    frappe.db.set_value("Service Request", sr.name, {
        "sales_invoice_ref": si.name,
        "billing_status": "Invoiced",
    })
    _refresh_service_request_billing(sr.name)

    return si.as_dict()


# ============================================================
# HANDLE DELETE / CANCEL / AMEND: CLEAR OR UPDATE LINKS
# ============================================================
@frappe.whitelist()
def clear_sr_links(doc, event=None):
    if doc.doctype == "Sales Order":
        sr = frappe.db.get_value("Service Request", {"sales_order_ref": doc.name}, "name")
        if sr:
            frappe.db.set_value("Service Request", sr, "sales_order_ref", "")
            _refresh_service_request_billing(sr)

    if doc.doctype == "Sales Invoice":
        sr = frappe.db.get_value("Service Request", {"sales_invoice_ref": doc.name}, "name")
        if sr:
            frappe.db.set_value("Service Request", sr, "sales_invoice_ref", "")
            _refresh_service_request_billing(sr)


@frappe.whitelist()
def update_amended_link(doc, event=None):
    if not doc.amended_from:
        return

    old = doc.amended_from
    new = doc.name

    if doc.doctype == "Sales Order":
        sr = frappe.db.get_value("Service Request", {"sales_order_ref": old}, "name")
        if sr:
            frappe.db.set_value("Service Request", sr, "sales_order_ref", new)
            _refresh_service_request_billing(sr)

    if doc.doctype == "Sales Invoice":
        sr = frappe.db.get_value("Service Request", {"sales_invoice_ref": old}, "name")
        if sr:
            frappe.db.set_value("Service Request", sr, "sales_invoice_ref", new)
            _refresh_service_request_billing(sr)

@frappe.whitelist()
def validate_sr_cancel_or_delete(sr_name):
    doc = frappe.get_doc("Service Request", sr_name)
    _validate_active_service_request_links(doc)


def _validate_active_service_request_links(doc):
    # Sales Order check
    if doc.sales_order_ref:
        so_status = frappe.db.get_value("Sales Order", doc.sales_order_ref, "docstatus")
        if so_status and so_status != 2:
            frappe.throw(
                f"❗ Cannot cancel/delete Service Request while Sales Order <b>{doc.sales_order_ref}</b> is active."
            )

    # Sales Invoice check
    if doc.sales_invoice_ref:
        si_status = frappe.db.get_value("Sales Invoice", doc.sales_invoice_ref, "docstatus")
        if si_status and si_status != 2:
            frappe.throw(
                f"❗ Cannot cancel/delete Service Request while Sales Invoice <b>{doc.sales_invoice_ref}</b> is active."
            )


def _cancel_linked_government_journal_entries(doc):
    linked_entries = []
    for row in doc.get("government_payments") or []:
        if row.journal_entry:
            linked_entries.append(row.journal_entry)

    if not linked_entries:
        return

    for journal_entry in linked_entries:
        je_status = frappe.db.get_value("Journal Entry", journal_entry, "docstatus")
        if je_status is None:
            frappe.throw(
                _("Linked Journal Entry {0} was not found. Cannot cancel Service Request.").format(
                    frappe.bold(journal_entry)
                )
            )

        if cint(je_status) == 2:
            continue

        if cint(je_status) != 1:
            frappe.throw(
                _("Linked Journal Entry {0} is not submitted. Cannot auto-cancel safely.").format(
                    frappe.bold(journal_entry)
                )
            )

        try:
            je = frappe.get_doc("Journal Entry", journal_entry)
            je.cancel()
        except Exception:
            frappe.throw(
                _("Unable to reverse linked Journal Entry {0}. Cancelation blocked.").format(
                    frappe.bold(journal_entry)
                )
            )


def _refresh_service_request_billing(sr_name):
    try:
        doc = frappe.get_doc("Service Request", sr_name)
    except frappe.DoesNotExistError:
        return

    if hasattr(doc, "_derive_billing_status"):
        status = doc._derive_billing_status()
        frappe.db.set_value(
            "Service Request",
            sr_name,
            "billing_status",
            status,
            update_modified=False,
        )

    return True

def hook_validate_sr_cancel_or_delete(doc, method=None):
    _validate_active_service_request_links(doc)

    if method == "before_cancel" and _is_target_site():
        _cancel_linked_government_journal_entries(doc)


def _reset_service_request_item_payment_fields(row):
    amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)
    item_status = (row.status or "").strip().lower()
    mode = (row.payment_type or "").strip()

    row.paid_amount = 0
    row.payment_reference = ""
    if item_status == "completed" and mode and amount <= 0:
        row.paid_status = "No Payment"
    else:
        row.paid_status = "Unpaid"


def _unlink_service_request_links_for_journal(journal_entry):
    """Detach a JE from Service Requests so JE cancel can proceed safely."""
    if not journal_entry:
        return []

    touched = set()

    payment_rows = frappe.get_all(
        "Service Request Government Payment",
        filters={"journal_entry": journal_entry},
        fields=["name", "parent"],
        limit_page_length=5000,
    )
    for row in payment_rows:
        touched.add(row.parent)

    item_rows = frappe.get_all(
        "Service Request Item",
        filters={"payment_reference": journal_entry},
        fields=["name", "parent"],
        limit_page_length=5000,
    )
    for row in item_rows:
        touched.add(row.parent)

    for sr_name in sorted(touched):
        sr = frappe.get_doc("Service Request", sr_name)

        for row in sr.get("work_details") or []:
            if (row.payment_reference or "") == journal_entry:
                _reset_service_request_item_payment_fields(row)

        remaining = []
        for row in sr.get("government_payments") or []:
            if (row.journal_entry or "") == journal_entry:
                continue
            remaining.append(row)
        sr.set("government_payments", remaining)

        sr.payment_status = _derive_service_request_payment_status(sr)
        if sr.docstatus == 1:
            sr.flags.ignore_validate_update_after_submit = True
        sr.save(ignore_permissions=True)

    return sorted(touched)


@frappe.whitelist()
def get_service_requests_linked_to_journal(journal_entry):
    """Return linked Service Requests for a given Journal Entry."""
    if not journal_entry:
        return {"service_requests": [], "count": 0}

    linked = set()

    payment_rows = frappe.get_all(
        "Service Request Government Payment",
        filters={"journal_entry": journal_entry},
        fields=["parent"],
        limit_page_length=5000,
    )
    for row in payment_rows:
        if row.parent:
            linked.add(row.parent)

    item_rows = frappe.get_all(
        "Service Request Item",
        filters={"payment_reference": journal_entry},
        fields=["parent"],
        limit_page_length=5000,
    )
    for row in item_rows:
        if row.parent:
            linked.add(row.parent)

    service_requests = sorted(linked)
    return {"service_requests": service_requests, "count": len(service_requests)}


@frappe.whitelist()
def ensure_journal_entry_unlink_warning_client_script():
    """Create/update JE cancel warning client script in DB for immediate effect."""
    script_name = "JE Cancel SR Unlink Warning"
    script_body = """
frappe.ui.form.on("Journal Entry", {
    before_cancel(frm) {
        if (frm.__sr_unlink_confirmed) {
            return;
        }

        frappe.validated = false;

        frappe.call({
            method: "service_workorder.api.get_service_requests_linked_to_journal",
            args: { journal_entry: frm.doc.name },
        }).then((r) => {
            const data = r.message || {};
            const serviceRequests = data.service_requests || [];

            const proceed = () => {
                frm.__sr_unlink_confirmed = true;
                frm.save("Cancel");
            };

            if (!serviceRequests.length) {
                proceed();
                return;
            }

            const list = serviceRequests
                .map((sr) => `<li>${frappe.utils.escape_html(sr)}</li>`)
                .join("");
            const message = __(
                "Canceling Journal Entry <b>{0}</b> will unlink government payment from these Service Request(s):<br><ul>{1}</ul><br>Do you want to continue?",
                [frappe.utils.escape_html(frm.doc.name), list]
            );

            frappe.confirm(message, proceed);
        });
    },
});
""".strip()

    if frappe.db.exists("Client Script", script_name):
        doc = frappe.get_doc("Client Script", script_name)
        doc.dt = "Journal Entry"
        doc.view = "Form"
        doc.enabled = 1
        doc.script = script_body
        doc.save(ignore_permissions=True)
        return {"updated": True, "name": doc.name}

    doc = frappe.new_doc("Client Script")
    doc.dt = "Journal Entry"
    doc.view = "Form"
    doc.enabled = 1
    doc.script_type = "Client"
    doc.module = "Ag Docs"
    doc.name = script_name
    doc.script = script_body
    doc.insert(ignore_permissions=True)
    return {"updated": True, "name": doc.name}


@frappe.whitelist()
def backfill_government_journal_line_remarks(journal_entry=None):
    """Backfill line remarks for existing government-payment JEs."""
    filters = {}
    if journal_entry:
        filters["name"] = journal_entry
    else:
        filters["user_remark"] = ("like", "Bulk government charges reconciliation%")

    je_names = frappe.get_all(
        "Journal Entry",
        filters=filters,
        pluck="name",
        limit_page_length=5000,
    )

    updated = []
    for je_name in je_names:
        srs = set()
        for row in frappe.get_all(
            "Service Request Government Payment",
            filters={"journal_entry": je_name},
            fields=["parent"],
            limit_page_length=5000,
        ):
            if row.parent:
                srs.add(row.parent)

        for row in frappe.get_all(
            "Service Request Reconciliation Log Item",
            filters={"journal_entry": je_name},
            fields=["service_request"],
            limit_page_length=5000,
        ):
            if row.service_request:
                srs.add(row.service_request)

        if not srs:
            continue

        line_note = _("SR {0}").format(", ".join(sorted(srs)))
        detail_rows = frappe.get_all(
            "Journal Entry Account",
            filters={"parent": je_name},
            fields=["name", "user_remark"],
            limit_page_length=5000,
        )
        row_updates = 0
        for d in detail_rows:
            if (d.user_remark or "").strip():
                continue
            frappe.db.set_value(
                "Journal Entry Account",
                d.name,
                "user_remark",
                line_note,
                update_modified=False,
            )
            row_updates += 1

        if row_updates:
            current = frappe.db.get_value("Journal Entry", je_name, "user_remark") or ""
            if "SR " not in current:
                frappe.db.set_value(
                    "Journal Entry",
                    je_name,
                    "user_remark",
                    f"{current} | {line_note}" if current else line_note,
                    update_modified=False,
                )
            updated.append({"journal_entry": je_name, "rows_updated": row_updates})

    frappe.db.commit()
    return {"updated_count": len(updated), "updated": updated}


def hook_unlink_sr_on_journal_entry_cancel(doc, method=None):
    """Allow JE cancellation without cancelling SR by unlinking SR references first."""
    if not _is_target_site():
        return
    if (doc.doctype or "") != "Journal Entry":
        return
    _unlink_service_request_links_for_journal(doc.name)


@frappe.whitelist()
def apply_demo_site_service_request_customizations():
    if not _is_target_site():
        frappe.throw(_("This customization is restricted to {0}.").format(TARGET_SITE))

    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    create_custom_fields(
        {
            "Service Request Item": [
                {
                    "fieldname": "paid_status",
                    "label": "Paid Status",
                    "fieldtype": "Select",
                    "options": "Unpaid\nPaid\nNo Payment",
                    "default": "Unpaid",
                    "insert_after": "payment_type",
                    "read_only": 1,
                    "in_list_view": 1,
                },
                {
                    "fieldname": "paid_amount",
                    "label": "Paid Amount",
                    "fieldtype": "Currency",
                    "insert_after": "paid_status",
                    "read_only": 1,
                },
                {
                    "fieldname": "payment_reference",
                    "label": "Payment Reference",
                    "fieldtype": "Link",
                    "options": "Journal Entry",
                    "insert_after": "paid_amount",
                    "read_only": 1,
                },
            ]
        },
        update=True,
    )

    allow_on_submit_fields = {
        "Service Request": ["work_details"],
        "Service Request Item": [
            "item_code",
            "item_name",
            "qty",
            "item_date",
            "gov_charge",
            "service_charge",
            "status",
            "payment_type",
            "item_group",
            "remarks",
        ],
    }

    for doctype, fields in allow_on_submit_fields.items():
        for fieldname in fields:
            make_property_setter(
                doctype,
                fieldname,
                "allow_on_submit",
                "1",
                "Check",
                for_doctype=False,
                validate_fields_for_doctype=False,
            )

    frappe.clear_cache(doctype="Service Request")
    frappe.clear_cache(doctype="Service Request Item")
    return _("Customizations applied on {0}.").format(TARGET_SITE)


@frappe.whitelist()
def apply_demo_site_sales_button_prompt_script():
    if not _is_target_site():
        frappe.throw(_("This customization is restricted to {0}.").format(TARGET_SITE))

    script = """
frappe.ui.form.on("Service Request", {
    refresh(frm) {
        frm.page.remove_inner_button("Sales Order", "Create");
        frm.page.remove_inner_button("Sales Invoice", "Create");
        frm.page.remove_inner_button("Create Sales Order", "Create");
        frm.page.remove_inner_button("Create Sales Invoice", "Create");
        frm.clear_custom_buttons();

        if (frm.is_new()) {
            return;
        }

        const alreadyLinked = frm.doc.sales_order_ref || frm.doc.sales_invoice_ref;

        const pendingCountFromForm = () => {
            return (frm.doc.work_details || []).filter((row) => {
                const status = (row.status || "").trim().toLowerCase();
                const hasMode = Boolean((row.payment_type || "").trim());
                const amount = (flt(row.gov_charge) || 0) * (flt(row.qty) || 0);
                const paidStatus = (row.paid_status || "").trim().toLowerCase();
                const isPaid = paidStatus === "paid" || Boolean(row.payment_reference) || (flt(row.paid_amount) || 0) > 0;
                return status === "completed" && hasMode && amount > 0 && !isPaid;
            }).length;
        };

        const checkPendingAndHandle = (target, proceed) => {
            const count = pendingCountFromForm();
            if (!count) {
                proceed(false);
                return;
            }

            frappe.confirm(
                __(
                    "There are {0} pending government-payment row(s). Do you want to record payment now before creating {1}?",
                    [count, target]
                ),
                () => {
                    if (window.service_workorder_open_government_payment_dialog) {
                        window.service_workorder_open_government_payment_dialog(frm);
                    } else {
                        frappe.msgprint(__("Use Record Government Payment and try again."));
                    }
                },
                () => {
                    frappe.confirm(
                        __("Continue creating {0} without recording government payment now?", [target]),
                        () => proceed(true)
                    );
                }
            );
        };

        frm.add_custom_button("Create Sales Order", () => {
            if (alreadyLinked) {
                frappe.msgprint("This Service Request already has a linked Sales Order or Invoice.");
                return;
            }

            if (frm.doc.docstatus !== 0) {
                frappe.msgprint("Sales Orders can only be created while the Service Request is in Draft.");
                return;
            }

            checkPendingAndHandle("Sales Order", (ignorePending) => {
                frappe.confirm("Do you want to create a Sales Order?", () => {
                    frappe.call({
                        method: "service_workorder.api.create_sales_order_from_service_request",
                        args: {
                            service_request: frm.doc.name,
                            ignore_pending_government_payment: ignorePending ? 1 : 0
                        },
                        freeze: true,
                        freeze_message: "Creating Sales Order...",
                        callback(r) {
                            if (!r.message) {
                                frappe.msgprint("Failed to create Sales Order");
                                return;
                            }
                            const soName = r.message.name;
                            frappe.msgprint("Sales Order Created: " + soName);
                            frappe.set_route("Form", "Sales Order", soName);
                        }
                    });
                });
            });
        }, "Create");

        frm.add_custom_button("Create Sales Invoice", () => {
            if (alreadyLinked) {
                frappe.msgprint("This Service Request already has a linked Sales Order or Invoice.");
                return;
            }

            if (frm.doc.docstatus !== 1) {
                frappe.msgprint("You can only create a Sales Invoice after the Service Request is submitted.");
                return;
            }

            checkPendingAndHandle("Sales Invoice", (ignorePending) => {
                frappe.confirm("Do you want to create a Sales Invoice?", () => {
                    frappe.call({
                        method: "service_workorder.api.create_sales_invoice_from_service_request",
                        args: {
                            service_request: frm.doc.name,
                            ignore_pending_government_payment: ignorePending ? 1 : 0
                        },
                        freeze: true,
                        freeze_message: "Creating Sales Invoice...",
                        callback(r) {
                            if (!r.message) {
                                frappe.msgprint("Failed to create Sales Invoice");
                                return;
                            }
                            const siName = r.message.name;
                            frappe.msgprint("Sales Invoice Created: " + siName);
                            frappe.set_route("Form", "Sales Invoice", siName);
                        }
                    });
                });
            });
        }, "Create");
    }
});

frappe.ui.form.on("Service Request", {
    before_cancel(frm) {
        return frappe.call({
            method: "service_workorder.api.validate_sr_cancel_or_delete",
            args: { sr_name: frm.doc.name },
        });
    },
});
"""

    exists = frappe.db.exists("Client Script", "sales_ord_inv_btn")
    if exists:
        frappe.db.set_value("Client Script", "sales_ord_inv_btn", "script", script)
        frappe.db.set_value("Client Script", "sales_ord_inv_btn", "enabled", 1)
    else:
        doc = frappe.get_doc(
            {
                "doctype": "Client Script",
                "name": "sales_ord_inv_btn",
                "dt": "Service Request",
                "enabled": 1,
                "script": script,
                "module": "Ag Docs",
            }
        )
        doc.insert(ignore_permissions=True)

    frappe.clear_cache(doctype="Client Script")
    return _("Updated sales button prompt script on {0}.").format(TARGET_SITE)
#date_fetch#

import frappe

# ============================================================
# 1. ONE-TIME BACKFILL FOR EXISTING ROWS
# ============================================================
@frappe.whitelist()
def backfill_item_dates():
    """Fill item_date for old rows based on true creation timestamp."""
    items = frappe.get_all(
        "Service Request Item",
        fields=["name", "creation"],
        filters={"item_date": ["in", ["", None]]}
    )

    updated = 0

    for item in items:
        creation_date = item.creation.date()

        frappe.db.set_value(
            "Service Request Item",
            item.name,
            "item_date",
            creation_date,
            update_modified=False
        )
        updated += 1

    return f"Updated {updated} item rows successfully."


# ============================================================
# 2. AUTO-SET ITEM DATE FOR NEW ROWS (AFTER SAVE)
# ============================================================
@frappe.whitelist()
def set_item_creation_dates(docname):
    """After each save, sync item_date with true row creation datetime."""
    items = frappe.get_all(
        "Service Request Item",
        filters={"parent": docname},
        fields=["name", "creation"]
    )

    for item in items:
        creation_date = item.creation.date()

        frappe.db.set_value(
            "Service Request Item",
            item.name,
            "item_date",
            creation_date,
            update_modified=False
        )

    return "ok"
