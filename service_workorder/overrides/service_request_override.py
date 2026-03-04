import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from service_workorder.api import _compute_sr_totals

TARGET_SITE = "demo.ag-erp.cloud"


class ServiceRequestOverride(Document):
    PAID_STATUS_PAID = "Paid"
    PAID_STATUS_UNPAID = "Unpaid"
    PAID_STATUS_NO_PAYMENT = "No Payment"
    ROW_LOCKED_FIELDS_FOR_PAID = ("item_code", "qty", "gov_charge", "service_charge")
    ROW_DETAIL_FIELDS = (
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
    )

    def validate(self):
        self._set_default_service_charge_slab()
        if self._is_target_site():
            self._ensure_row_ids()
            self._sync_row_payment_state()
            self._validate_submitted_row_changes()
        self._update_row_amounts()
        self._sync_totals()
        self._ensure_payment_type_on_completed_rows()
        self._update_billing_status_field()
        self._update_payment_status_field()

    def on_submit(self):
        self._sync_totals()
        self._update_billing_status_field()
        self._update_payment_status_field()

    def on_update_after_submit(self):
        self._sync_totals()
        self._update_billing_status_field()
        self._update_payment_status_field()

    def get_indicator(self):
        # Cancelled → always gray
        if self.docstatus == 2:
            return ("Cancelled", "gray", "")

        # All other statuses → remove green dot
        return ("", "gray", "")

    # -----------------------
    # Internal helpers
    # -----------------------
    def _is_target_site(self):
        return (frappe.local.site or "").strip().lower() == TARGET_SITE

    def _set_default_service_charge_slab(self):
        if self.service_charge_slab:
            return
        if not self.customer:
            return

        slab = ""
        try:
            resolver = frappe.get_attr("service_workorder.api.get_effective_service_charge_slab")
            slab = resolver(customer=self.customer, company=self.company)
        except Exception:
            # Backward-compatible fallback for environments where API symbol is missing.
            if frappe.db.has_column("Customer", "custom_service_charge_slab"):
                slab = frappe.db.get_value(
                    "Customer", self.customer, "custom_service_charge_slab"
                ) or ""

        if slab:
            self.service_charge_slab = slab

    def _ensure_row_ids(self):
        next_row_id = 0
        for row in self.work_details or []:
            next_row_id = max(next_row_id, cint(row.row_id or 0))

        for row in self.work_details or []:
            if cint(row.row_id or 0):
                continue
            next_row_id += 1
            row.row_id = next_row_id

    def _is_paid_row(self, row):
        paid_status = (row.paid_status or "").strip().lower()
        if paid_status == self.PAID_STATUS_PAID.lower():
            return True

        if row.payment_reference:
            return True

        return flt(row.paid_amount) > 0

    def _sync_row_payment_state(self):
        for row in self.work_details or []:
            item_status = (row.status or "").strip().lower()
            mode = (row.payment_type or "").strip()
            amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)

            if item_status == "completed" and mode and amount <= 0:
                row.paid_status = self.PAID_STATUS_NO_PAYMENT
                row.paid_amount = 0
                row.payment_reference = ""
                continue

            if self._is_paid_row(row):
                row.paid_status = self.PAID_STATUS_PAID
            elif not row.paid_status:
                row.paid_status = self.PAID_STATUS_UNPAID

            if not self._is_paid_row(row):
                row.paid_amount = 0
                row.payment_reference = ""

    def _get_row_key(self, row):
        row_id = cint(row.row_id or 0)
        if row_id:
            return f"row_id:{row_id}"
        return f"name:{row.name}"

    def _build_row_map(self, rows):
        row_map = {}
        for row in rows or []:
            row_map[self._get_row_key(row)] = row
        return row_map

    def _has_row_detail_change(self, previous_row, current_row, fields):
        for fieldname in fields:
            old_val = previous_row.get(fieldname)
            new_val = current_row.get(fieldname)
            if str(old_val or "") != str(new_val or ""):
                return fieldname
        return ""

    def _validate_submitted_row_changes(self):
        previous = self.get_doc_before_save()
        if not previous:
            return

        previous_rows = self._build_row_map(previous.work_details)
        current_rows = self._build_row_map(self.work_details)

        linked_with_sales = bool(
            self.sales_order_ref
            or self.sales_invoice_ref
            or previous.sales_order_ref
            or previous.sales_invoice_ref
        )

        if linked_with_sales:
            if set(previous_rows.keys()) != set(current_rows.keys()):
                frappe.throw(
                    _(
                        "Cannot add or remove items because this Service Request is linked to Sales Order/Sales Invoice."
                    )
                )

            for row_key, previous_row in previous_rows.items():
                current_row = current_rows.get(row_key)
                changed_field = self._has_row_detail_change(previous_row, current_row, self.ROW_DETAIL_FIELDS)
                if changed_field:
                    frappe.throw(
                        _(
                            "Cannot modify item details because this Service Request is linked to Sales Order/Sales Invoice."
                        )
                    )

        if self.docstatus != 1:
            return

        for row_key, previous_row in previous_rows.items():
            if not self._is_paid_row(previous_row):
                continue

            current_row = current_rows.get(row_key)
            if not current_row:
                frappe.throw(
                    _("Paid item rows cannot be removed. Cancel and Amend the Service Request to change paid items.")
                )

            changed_field = self._has_row_detail_change(previous_row, current_row, self.ROW_LOCKED_FIELDS_FOR_PAID)
            if changed_field:
                frappe.throw(
                    _(
                        "Paid item rows cannot be edited ({0}). Cancel and Amend the Service Request to change paid items."
                    ).format(changed_field)
                )

    def _ensure_payment_type_on_completed_rows(self):
        missing = []
        for row in self.work_details or []:
            status = (row.status or "").strip().lower()
            if status == "completed" and not row.payment_type:
                missing.append(str(row.idx or row.item_code or row.name))

        if missing:
            frappe.throw(
                _("Select Payment Type for completed rows: {0}").format(", ".join(missing))
            )

    def _update_row_amounts(self):
        if self.docstatus == 1:
            return
        for row in self.work_details or []:
            qty = flt(row.qty) or 0
            gov = flt(row.gov_charge) or 0
            service = flt(row.service_charge) or 0
            row.amount = qty * (gov + service)

    def _sync_totals(self):
        totals = _compute_sr_totals(self)
        base_total = totals.base_total
        grand_total = totals.final_total or base_total

        if self.total_with_service_charge != base_total:
            self.total_with_service_charge = base_total

        if self.grand_total_with_service_charge != grand_total:
            self.grand_total_with_service_charge = grand_total

    def _update_billing_status_field(self):
        status = self._derive_billing_status()
        if status != self.get("billing_status"):
            self.billing_status = status

    def _update_payment_status_field(self):
        status = self._derive_payment_status()
        if status != self.get("payment_status"):
            self.payment_status = status

    def _derive_payment_status(self):
        payable_rows = []
        paid_rows = 0

        for row in self.work_details or []:
            item_status = (row.status or "").strip().lower()
            mode = (row.payment_type or "").strip()
            amount = (flt(row.gov_charge) or 0) * (flt(row.qty) or 0)
            if item_status != "completed" or not mode or amount <= 0:
                continue

            payable_rows.append(row)
            if self._is_paid_row(row):
                paid_rows += 1

        if not payable_rows:
            return "No Payment"
        if paid_rows == 0:
            return "Unpaid"
        if paid_rows == len(payable_rows):
            return "Paid"
        return "Partially Paid"

    def _derive_billing_status(self):
        if self.sales_invoice_ref:
            return "Invoiced"
        if self.sales_order_ref:
            return "Sales Order Created"

        rows = self.work_details or []
        if not rows:
            return "No Work Items"

        all_completed = all(
            (row.status or "").strip().lower() == "completed" for row in rows
        )

        if all_completed:
            return "Ready for Billing"

        return "In Progress"
