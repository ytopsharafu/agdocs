import frappe
from frappe import _
from frappe.contacts.doctype.contact.contact import get_default_contact
from frappe.utils import nowdate, add_days, cint, flt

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


# ============================================================
# Get service charge for an item from a slab
# ============================================================
@frappe.whitelist()
def get_service_charge_from_slab(slab=None, item=None, slab_name=None, item_code=None):
    # Support both naming styles
    slab = slab or slab_name
    item = item or item_code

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


def _get_mode_of_payment_account(mode_of_payment, company):
    if not mode_of_payment or not company:
        return ""

    return frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": mode_of_payment, "company": company},
        "default_account",
    ) or ""


@frappe.whitelist()
def create_government_charge_journal_entry(service_request, mode_of_payment, posting_date=None):
    posting_date = posting_date or nowdate()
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
    posting_date = posting_date or nowdate()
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
    je.user_remark = _("Government charges for Service Request {0}").format(sr.name)

    for row, amount, _row_identifier in matching_rows:
        description = row.item_code or row.item_name or row.get("name")
        je.append(
            "accounts",
            {
                "account": gov_account,
                "debit_in_account_currency": amount,
                "credit_in_account_currency": 0,
                "description": description,
            },
        )
        je.append(
            "accounts",
            {
                "account": mop_account,
                "credit_in_account_currency": amount,
                "debit_in_account_currency": 0,
                "description": description,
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
    so.custom_service_charge_slab = sr.service_charge_slab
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
    si.custom_service_charge_slab = sr.service_charge_slab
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
                    "options": "Unpaid\nPaid",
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
