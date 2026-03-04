// Copyright (c) 2025, Mohamed Sharafudheen and contributors
// For license information, please see license.txt

frappe.ui.form.on("Service Request", {
	async onload(frm) {
		initialize_customer_tracker(frm);
		await ensure_customer_defaults_from_employee(frm);
		await sync_effective_service_charge_slab(frm);
		await update_uid_hint_for_service_request(frm);
		update_total_with_service_charge(frm);
	},
	async refresh(frm) {
		initialize_customer_tracker(frm);
		await ensure_customer_defaults_from_employee(frm);
		await sync_effective_service_charge_slab(frm);
		await update_uid_hint_for_service_request(frm);
		enforce_linked_work_details_lock(frm);
		update_total_with_service_charge(frm);
		setup_government_payment_button(frm);
	},
	async customer(frm) {
		await sync_effective_service_charge_slab(frm, { force: true });
	},
	async company(frm) {
		await sync_effective_service_charge_slab(frm, { force: true });
	},
	async dep_emp_name(frm) {
		await ensure_customer_defaults_from_employee(frm, { force: true });
		await sync_effective_service_charge_slab(frm);
		await update_uid_hint_for_service_request(frm);
	},
	work_details_add(frm, cdt, cdn) {
		if (enforce_linked_work_details_lock(frm)) {
			if (cdn && locals[cdt] && locals[cdt][cdn]) {
				frappe.model.clear_doc(cdt, cdn);
			}
			frm.refresh_field("work_details");
			frappe.msgprint(__("Items cannot be added after Sales Order/Sales Invoice is linked."));
			return;
		}
		update_total_with_service_charge(frm);
	},
	work_details_remove(frm) {
		if (enforce_linked_work_details_lock(frm)) {
			frappe.msgprint(__("Items cannot be removed after Sales Order/Sales Invoice is linked."));
			frm.reload_doc();
			return;
		}
		update_total_with_service_charge(frm);
	},
	taxes_add(frm) {
		update_total_with_service_charge(frm);
	},
	taxes_remove(frm) {
		update_total_with_service_charge(frm);
	},
});

async function sync_effective_service_charge_slab(frm, opts = {}) {
	if (!frm.doc.customer) {
		return;
	}
	if (!opts.force && frm.doc.service_charge_slab) {
		return;
	}

	try {
		let slab = "";

		try {
			const customerRes = await frappe.db.get_value(
				"Customer",
				frm.doc.customer,
				"custom_service_charge_slab"
			);
			slab = customerRes?.message?.custom_service_charge_slab || "";
		} catch (e) {
			// ignore missing custom field / query errors, continue to default slab fallback
		}

		if (!slab) {
			const companyRes = await frappe.db.get_list("Service Charge Slab", {
				filters: {
					enabled: 1,
					is_default: 1,
					company: frm.doc.company || "",
				},
				fields: ["name"],
				limit: 1,
			});
			slab = companyRes?.[0]?.name || "";
		}

		if (!slab) {
			const anyRes = await frappe.db.get_list("Service Charge Slab", {
				filters: {
					enabled: 1,
					is_default: 1,
				},
				fields: ["name"],
				limit: 1,
			});
			slab = anyRes?.[0]?.name || "";
		}

		if (slab && frm.doc.service_charge_slab !== slab) {
			await frm.set_value("service_charge_slab", slab);
		}
	} catch (err) {
		console.warn("Failed to fetch effective service charge slab", err);
	}
}

frappe.ui.form.on("Service Request Item", {
	qty(frm) {
		update_total_with_service_charge(frm);
	},
	gov_charge(frm) {
		update_total_with_service_charge(frm);
	},
	service_charge(frm) {
		update_total_with_service_charge(frm);
	},
});

frappe.ui.form.on("Sales Taxes and Charges", {
	rate(frm) {
		if (is_service_request_form(frm)) {
			update_total_with_service_charge(frm);
		}
	},
	tax_amount(frm) {
		if (is_service_request_form(frm)) {
			update_total_with_service_charge(frm);
		}
	},
	total(frm) {
		if (is_service_request_form(frm)) {
			update_total_with_service_charge(frm);
		}
	},
});

async function ensure_customer_defaults_from_employee(frm, opts = {}) {
	const employee = frm.doc.dep_emp_name;
	if (!employee) {
		frm.__employee_defaults_loaded_for = null;
		return;
	}

	const needsCustomer = !frm.doc.customer;
	const needsType = !frm.doc.employee_type;
	const needsDept = !frm.doc.department_no;
	const needsUID = !frm.doc.uid_no;
	const needsData = opts.force || needsCustomer || needsType || needsDept || needsUID;

	if (!needsData) {
		return;
	}

	if (!opts.force && frm.__employee_defaults_loaded_for === employee) {
		return;
	}

	try {
		const doc = await frappe.db.get_doc("Customer Employee Registration", employee);
		if (!doc) {
			return;
		}

		const updates = {};
		const setWhenAllowed = (fieldname, value) => {
			const incoming = value || "";
			const current = frm.doc[fieldname] || "";
			const shouldSet = opts.force ? current !== incoming : (!current && incoming);
			if (shouldSet) {
				updates[fieldname] = incoming;
			}
		};

		setWhenAllowed("customer", doc.customer_name);
		setWhenAllowed("employee_type", doc.employee_type);
		setWhenAllowed("uid_no", doc.uid_no);

		const departmentNo = build_department_number(doc);
		setWhenAllowed("department_no", departmentNo);

		if (Object.keys(updates).length) {
			const mark = Boolean(updates.customer);
			if (mark) {
				frm.__skip_customer_reset = true;
			}
			try {
				await frm.set_value(updates);
			} finally {
				if (mark) {
					frm.__skip_customer_reset = false;
				}
			}
		}

		frm.__employee_defaults_loaded_for = employee;
	} catch (err) {
		console.warn("Failed to load employee defaults for Service Request", err);
	}
}

function initialize_customer_tracker(frm) {
	if (frm.__last_customer_value === undefined) {
		frm.__last_customer_value = frm.doc.customer || "";
	}

	if (!frm.__customer_init_handled && frm.is_new() && frm.doc.customer && frm.doc.dep_emp_name) {
		frm.__skip_customer_reset = true;
		frm.__initial_employee_prefill = true;
		frm.__customer_init_handled = true;
	}
}

function build_department_number(data) {
	const asText = (value) => {
		if (value === undefined || value === null) {
			return "";
		}
		return String(value).trim();
	};
	const parts = [
		asText(data.dep_no1),
		asText(data.dep_no2),
		asText(data.dep_no_1),
		asText(data.dep_no_2),
	].filter(Boolean);

	const seen = new Set();
	const ordered = [];
	for (const value of parts) {
		if (seen.has(value)) {
			continue;
		}
		seen.add(value);
		ordered.push(value);
	}
	return ordered.join(" / ");
}

async function update_uid_hint_for_service_request(frm) {
	const employeeFieldname = "dep_emp_name";
	const employeeField = frm.fields_dict?.[employeeFieldname];
	if (!employeeField || !employeeField.$wrapper) {
		return;
	}

	if (!frm.doc.dep_emp_name) {
		set_uid_hint(frm, employeeFieldname, "");
		return;
	}

	try {
		const { message } = await frappe.db.get_value(
			"Customer Employee Registration",
			frm.doc.dep_emp_name,
			["new_employee", "uid_no"]
		);
		const isNewEmployee = cint(message?.new_employee) === 1;
		const hasUID = Boolean(frm.doc.uid_no || message?.uid_no);
		const text =
			isNewEmployee && !hasUID
				? __("New Employee selected. Please update the UID No. once it is available.")
				: "";
		set_uid_hint(frm, employeeFieldname, text);
	} catch (err) {
		console.warn("Failed to fetch new_employee flag", err);
		set_uid_hint(frm, employeeFieldname, "");
	}
}

function set_uid_hint(frm, fieldname, text) {
	const field = frm.fields_dict?.[fieldname];
	if (!field || !field.$wrapper) {
		return;
	}

	const existing = field.$wrapper.find(".uid-reminder");
	if (!text) {
		existing.remove();
		return;
	}

	let label = existing;
	if (!label.length) {
		label = $('<div class="uid-reminder" style="font-size:12px;margin-top:4px;color:#c0341d;"></div>');
		field.$wrapper.append(label);
	}
	label.text(text);
}

function update_total_with_service_charge(frm) {
	const isDraft = (frm.doc.docstatus || 0) === 0;
	const rows = frm.doc.work_details || [];
	let total = 0;

	for (const row of rows) {
		const amount = calculate_row_total(row);
		if (isDraft && row.amount !== amount) {
			frappe.model.set_value(row.doctype, row.name, "amount", amount);
		}
		total += amount;
	}

	const baseTotal = total;
	let grandTotal = baseTotal;
	const taxes = frm.doc.taxes || [];
	if (taxes.length) {
		let lastTotal = 0;
		for (const taxRow of taxes) {
			const rowTotal = flt(taxRow.total) || 0;
			if (rowTotal) {
				lastTotal = rowTotal;
			}
		}

		if (lastTotal) {
			grandTotal = lastTotal;
		} else if (taxes.length > 1) {
			let additional = 0;
			for (let i = 1; i < taxes.length; i++) {
				additional += flt(taxes[i].tax_amount) || 0;
			}
			grandTotal = baseTotal + additional;
		}
	}

	if (!isDraft) {
		frm.refresh_field("total_with_service_charge");
		frm.refresh_field("grand_total_with_service_charge");
		return;
	}

	if (frm.doc.total_with_service_charge !== baseTotal) {
		frm.set_value("total_with_service_charge", baseTotal);
	} else {
		frm.refresh_field("total_with_service_charge");
	}

	if (frm.doc.grand_total_with_service_charge !== grandTotal) {
		frm.set_value("grand_total_with_service_charge", grandTotal);
	} else {
		frm.refresh_field("grand_total_with_service_charge");
	}
}

function calculate_row_total(row) {
	if (!row) {
		return 0;
	}
	const qty = flt(row.qty) || 0;
	const gov = flt(row.gov_charge) || 0;
	const service = flt(row.service_charge) || 0;
	return qty * (gov + service);
}

function is_service_request_form(frm) {
	return frm?.doc?.doctype === "Service Request";
}

function enforce_linked_work_details_lock(frm) {
	if (!is_demo_site()) {
		return false;
	}

	const linked = Boolean(frm.doc.sales_order_ref || frm.doc.sales_invoice_ref);
	const field = frm.get_field && frm.get_field("work_details");
	const grid = field && field.grid;
	if (!grid) {
		return linked;
	}

	grid.cannot_add_rows = linked;
	grid.cannot_delete_rows = linked;
	frm.set_df_property("work_details", "read_only", linked ? 1 : 0);
	frm.refresh_field("work_details");
	return linked;
}

function is_demo_site() {
	return (frappe.boot?.sitename || "").trim().toLowerCase() === "demo.ag-erp.cloud";
}

function setup_government_payment_button(frm) {
	const label = __("Record Government Payment");
	const dashboard = frm.dashboard;
	const useItemSelection = is_demo_site();
	const ensureToolbarButton = (enable, handler) => {
		if (frm.remove_custom_button) {
			try {
				frm.remove_custom_button(label, __("Create"));
			} catch (err) {
				// ignore
			}
		}
		if (enable && frm.add_custom_button) {
			frm.add_custom_button(label, handler, __("Create"));
		}
	};

	const payments = frm.doc.government_payments || [];
	const totalRecorded = payments.reduce((sum, row) => sum + (parseFloat(row.amount) || 0), 0);
	const currency =
		frm.doc.currency ||
		(frappe.defaults?.get_default ? frappe.defaults.get_default("currency") : null) ||
		frappe.boot?.sysdefaults?.currency ||
		frappe.sys_defaults?.currency ||
		"";
	const paymentHeadline = payments.length
		? __("Government payments recorded: {0} ({1})", [
				payments.length,
				frappe.format(totalRecorded, { fieldtype: "Currency", options: currency }),
		  ])
		: __("No government payments recorded yet.");

	if (dashboard && dashboard.clear_headline) {
		dashboard.clear_headline();
	}
	if (dashboard && dashboard.set_headline) {
		dashboard.set_headline(paymentHeadline);
	}

	const buttonContainer = get_government_payment_action_container(frm);
	if (!buttonContainer) {
		buttonContainer?.empty?.();
	}
	const dashboardSection = get_government_payment_dashboard_section(frm);
	if (dashboardSection) {
		dashboardSection.empty();
		const dashboardSummary = $("<div class='text-muted small mb-2'></div>").text(paymentHeadline);
		dashboardSection.append(dashboardSummary);
	}

	const pendingRows = useItemSelection ? get_pending_payment_rows(frm) : [];
	const modes = useItemSelection
		? get_pending_payment_modes(frm, pendingRows)
		: get_pending_payment_modes_legacy(frm);
	const openDialog = () => {
		if (!frm.doc || frm.doc.docstatus !== 1) {
			frappe.msgprint(__("Submit the Service Request before recording government payments."));
			return;
		}
		if (useItemSelection) {
			const refreshedRows = get_pending_payment_rows(frm);
			if (!refreshedRows.length) {
				frappe.msgprint(__("All government payments have already been recorded."));
				return;
			}
			prompt_government_payment(frm, refreshedRows);
			return;
		}

		const refreshedModes = get_pending_payment_modes_legacy(frm);
		if (!refreshedModes.length) {
			frappe.msgprint(__("All government payments have already been recorded."));
			return;
		}
		prompt_government_payment_legacy(frm, refreshedModes);
	};
	const attachToolbarButton = () => ensureToolbarButton(true, openDialog);
	run_government_payment_button_retries(attachToolbarButton);
	if (frappe.after_ajax) {
		frappe.after_ajax(() => run_government_payment_button_retries(attachToolbarButton));
	}

	if (dashboardSection) {
		const summary = $("<div class='text-muted small mb-2'></div>").text(
			useItemSelection
				? pendingRows.length
					? __("Pending payable rows: {0}", [pendingRows.length])
					: frm.doc.docstatus === 1
						? __("All government payments have been recorded.")
						: __("Submit the Service Request to record government payments.")
				: modes.length
					? __("Pending payment modes: {0}", [modes.map((m) => m.mode).join(", ")])
					: frm.doc.docstatus === 1
						? __("All government payments have been recorded.")
						: __("Submit the Service Request to record government payments.")
		);
		dashboardSection.append(summary);

		const enabled = frm.doc.docstatus === 1 && (useItemSelection ? pendingRows.length : modes.length);
		const dashboardButton = $(
			`<button class='btn btn-sm ${
				enabled ? "btn-primary" : "btn-default"
			}' style='margin-bottom:8px;'>${label}</button>`
		);
		dashboardButton.toggleClass("disabled", !enabled);
		dashboardButton.prop("disabled", !enabled);
		dashboardButton.on("click", (e) => {
			e.preventDefault();
			openDialog();
		});
		dashboardSection.append(dashboardButton);
	}

	if (buttonContainer) {
		buttonContainer.append($("<div class='text-muted small mb-2'></div>").text(paymentHeadline));
		const summary = $("<div class='text-muted small mb-2'></div>").text(
			useItemSelection
				? pendingRows.length
					? __("Pending payable rows: {0}", [pendingRows.length])
					: frm.doc.docstatus === 1
						? __("All government payments have been recorded.")
						: __("Submit the Service Request to record government payments.")
				: modes.length
					? __("Pending payment modes: {0}", [modes.map((m) => m.mode).join(", ")])
					: frm.doc.docstatus === 1
						? __("All government payments have been recorded.")
						: __("Submit the Service Request to record government payments.")
		);
		buttonContainer.append(summary);

		const enabled = frm.doc.docstatus === 1 && (useItemSelection ? pendingRows.length : modes.length);
		const inlineButton = $(`<button class='btn btn-primary btn-sm'>${label}</button>`);
		inlineButton.toggleClass("disabled", !enabled);
		inlineButton.prop("disabled", !enabled);
		inlineButton.on("click", (e) => {
			e.preventDefault();
			openDialog();
		});
		buttonContainer.append(inlineButton);
	}
}

function get_government_payment_action_container(frm) {
	const field = frm.fields_dict?.government_payment_section;
	if (!field || !field.$wrapper) {
		return null;
	}

	let container = field.$wrapper.find(".gov-payment-action");
	if (!container.length) {
		container = $('<div class="gov-payment-action" style="margin-top:8px;"></div>').appendTo(field.$wrapper);
	}
	return container;
}

function get_government_payment_dashboard_section(frm) {
	const dashboard = frm.dashboard;
	if (!dashboard || !dashboard.add_section) {
		return null;
	}

	let section = frm.__government_payment_dashboard_section;
	const sectionExists = section && section.length && section.closest("body").length;
	if (!sectionExists) {
		section = dashboard.add_section("", __("Government Payments"));
		frm.__government_payment_dashboard_section = section;
	}
	dashboard.show();
	return section;
}

function run_government_payment_button_retries(fn) {
	try {
		fn();
	} catch (err) {
		console.warn("Failed to register government payment button", err);
	}

	[75, 250].forEach((delay) => {
		setTimeout(() => {
			try {
				fn();
			} catch (err) {
				console.warn("Retry failed for government payment button", err);
			}
		}, delay);
	});
}

function get_row_identifier(row) {
	const rowId = parseInt(row.row_id, 10) || 0;
	if (rowId) {
		return String(rowId);
	}
	return String(row.name || "");
}

function is_row_paid(row) {
	const paidStatus = (row.paid_status || "").trim().toLowerCase();
	if (paidStatus === "paid") {
		return true;
	}
	if (row.payment_reference) {
		return true;
	}
	return (parseFloat(row.paid_amount) || 0) > 0;
}

function get_pending_payment_rows(frm) {
	const rows = [];
	(frm.doc.work_details || []).forEach((row, index) => {
		const status = (row.status || "").trim().toLowerCase();
		if (status !== "completed") {
			return;
		}

		const mode = (row.payment_type || "").trim();
		if (!mode) {
			return;
		}

		if (is_row_paid(row)) {
			return;
		}

		const qty = parseFloat(row.qty) || 0;
		const gov = parseFloat(row.gov_charge) || 0;
		const amount = qty * gov;
		if (!amount) {
			return;
		}

		rows.push({
			id: get_row_identifier(row),
			rowNo: row.row_id || row.idx || index + 1,
			item: row.item_code || row.item_name || __("Row {0}", [index + 1]),
			mode,
			amount,
		});
	});

	return rows;
}

function get_pending_payment_modes(frm, pendingRows = null) {
	const totals = {};
	const rows = pendingRows || get_pending_payment_rows(frm);
	rows.forEach((row) => {
		totals[row.mode] = (totals[row.mode] || 0) + row.amount;
	});

	return Object.keys(totals).map((mode) => ({
		mode,
		amount: totals[mode],
	}));
}

function get_pending_payment_modes_legacy(frm) {
	const totals = {};
	(frm.doc.work_details || []).forEach((row) => {
		const status = (row.status || "").trim().toLowerCase();
		if (status !== "completed") {
			return;
		}
		const mode = (row.payment_type || "").trim();
		if (!mode) {
			return;
		}
		const qty = parseFloat(row.qty) || 0;
		const gov = parseFloat(row.gov_charge) || 0;
		totals[mode] = (totals[mode] || 0) + qty * gov;
	});

	const recorded = new Set();
	(frm.doc.government_payments || []).forEach((row) => {
		if (row.mode_of_payment) {
			recorded.add(row.mode_of_payment);
		}
	});

	return Object.keys(totals)
		.filter((mode) => !recorded.has(mode))
		.map((mode) => ({
			mode,
			amount: totals[mode],
		}));
}

function prompt_government_payment(frm, payableRows) {
	if (!payableRows.length) {
		const recorded = frm.doc.government_payments || [];
		if (recorded.length) {
			frappe.msgprint({
				title: __("Government Payments"),
				indicator: "green",
				message: __("All government payments have already been recorded."),
			});
		} else {
			frappe.msgprint(__("No completed rows with payment types available."));
		}
		return;
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Record Government Payment"),
		fields: [
			{
				label: __("Posting Date"),
				fieldname: "posting_date",
				fieldtype: "Date",
				reqd: 1,
				default: frappe.datetime.get_today(),
			},
			{
				fieldname: "modes_html",
				fieldtype: "HTML",
			},
		],
		primary_action_label: __("Record"),
		primary_action(values) {
			const grouped = {};
			dialog.$wrapper.find(".gov-payment-select:checked").each((_, el) => {
				const rowId = String($(el).val() || "").trim();
				const mode = String($(el).data("mode") || "").trim();
				if (!rowId || !mode) {
					return;
				}
				if (!grouped[mode]) {
					grouped[mode] = [];
				}
				grouped[mode].push(rowId);
			});

			const selections = Object.keys(grouped).map((mode) => ({
				mode,
				row_ids: grouped[mode],
			}));

			if (!selections.length) {
				frappe.msgprint(__("Please select at least one item row."));
				return;
			}
			create_government_payment_entry(frm, values.posting_date, selections);
			dialog.hide();
		},
	});

	const rows = payableRows
		.map((entry, index) => {
			const formatted = frappe.format(entry.amount, { fieldtype: "Currency", options: frm.doc.currency });
			return `<tr>
					<td class="text-center">
						<input type="checkbox" class="gov-payment-select" value="${entry.id}" data-mode="${frappe.utils.escape_html(entry.mode)}" ${index === 0 ? "checked" : ""}>
					</td>
					<td>${frappe.utils.escape_html(String(entry.rowNo))}</td>
					<td>${frappe.utils.escape_html(entry.item)}</td>
					<td>${frappe.utils.escape_html(entry.mode)}</td>
					<td class="text-right">${formatted}</td>
				</tr>`;
		})
		.join("");

	const html = `<div class="mb-3">${__("Select one or more item rows to record payment.")}</div>
		<table class="table table-bordered table-sm">
			<thead>
				<tr>
					<th class="text-center" style="width:50px;"><input type="checkbox" class="gov-payment-select-all"></th>
					<th>${__("Row")}</th>
					<th>${__("Item")}</th>
					<th>${__("Mode of Payment")}</th>
					<th class="text-right">${__("Amount")}</th>
				</tr>
			</thead>
			<tbody>${rows}</tbody>
		</table>`;

	const recorded = frm.doc.government_payments || [];
	let recordedHtml = "";
	if (recorded.length) {
		const recordedRows = recorded
			.map((row) => {
				const formatted = frappe.format(row.amount, { fieldtype: "Currency", options: frm.doc.currency });
				const link = row.journal_entry
					? `<a href="/app/journal-entry/${row.journal_entry}" target="_blank">${frappe.utils.escape_html(row.journal_entry)}</a>`
					: __("Not Available");
				return `<tr>
						<td>${frappe.utils.escape_html(row.mode_of_payment || "")}</td>
						<td class="text-right">${formatted}</td>
						<td>${frappe.datetime.str_to_user(row.posting_date || "") || ""}</td>
						<td>${link}</td>
					</tr>`;
			})
			.join("");

		recordedHtml = `<hr>
			<div class="mb-2">${__("Existing government payment entries")}:</div>
			<table class="table table-bordered table-sm">
				<thead>
					<tr>
						<th>${__("Mode of Payment")}</th>
						<th class="text-right">${__("Amount")}</th>
						<th>${__("Posting Date")}</th>
						<th>${__("Journal Entry")}</th>
					</tr>
				</thead>
				<tbody>${recordedRows}</tbody>
			</table>`;
	}

	dialog.fields_dict.modes_html.$wrapper.html(html + recordedHtml);
	dialog.$wrapper.find(".gov-payment-select-all").on("change", function () {
		const checked = $(this).is(":checked");
		dialog.$wrapper.find(".gov-payment-select").prop("checked", checked);
	});

	dialog.show();
}

function prompt_government_payment_legacy(frm, modes) {
	const rows = modes
		.map((entry, index) => {
			const formatted = frappe.format(entry.amount, { fieldtype: "Currency", options: frm.doc.currency });
			return `<tr>
					<td class="text-center">
						<input type="checkbox" class="gov-payment-select" value="${entry.mode}" ${index === 0 ? "checked" : ""}>
					</td>
					<td>${frappe.utils.escape_html(entry.mode)}</td>
					<td class="text-right">${formatted}</td>
				</tr>`;
		})
		.join("");

	const dialog = new frappe.ui.Dialog({
		title: __("Record Government Payment"),
		fields: [
			{
				label: __("Posting Date"),
				fieldname: "posting_date",
				fieldtype: "Date",
				reqd: 1,
				default: frappe.datetime.get_today(),
			},
			{
				fieldname: "modes_html",
				fieldtype: "HTML",
			},
		],
		primary_action_label: __("Record"),
		primary_action(values) {
			const selected = [];
			dialog.$wrapper.find(".gov-payment-select:checked").each((_, el) => {
				selected.push($(el).val());
			});
			if (!selected.length) {
				frappe.msgprint(__("Please select at least one payment mode."));
				return;
			}
			create_government_payment_entry(frm, values.posting_date, selected);
			dialog.hide();
		},
	});

	const html = `<div class="mb-3">${__("Select one or more payment modes to record.")}</div>
		<table class="table table-bordered table-sm">
			<thead>
				<tr>
					<th class="text-center" style="width:50px;"><input type="checkbox" class="gov-payment-select-all"></th>
					<th>${__("Mode of Payment")}</th>
					<th class="text-right">${__("Amount")}</th>
				</tr>
			</thead>
			<tbody>${rows}</tbody>
		</table>`;

	dialog.fields_dict.modes_html.$wrapper.html(html);
	dialog.$wrapper.find(".gov-payment-select-all").on("change", function () {
		const checked = $(this).is(":checked");
		dialog.$wrapper.find(".gov-payment-select").prop("checked", checked);
	});
	dialog.show();
}

function create_government_payment_entry(frm, posting_date, modes) {
	frappe.call({
		method: "service_workorder.api.create_batch_government_charge_journal_entries",
		args: {
			service_request: frm.doc.name,
			modes,
			posting_date,
		},
		freeze: true,
		freeze_message: __("Creating Journal Entries..."),
		callback(r) {
			if (r.exc) {
				return;
			}
			const created = r.message || [];
			if (created.length) {
				frappe.show_alert({
					message: __("Created Journal Entries: {0}", [created.join(", ")]),
					indicator: "green",
				});
			}
			frm.reload_doc();
		},
	});
}

window.service_workorder_open_government_payment_dialog = function (frm) {
	if (!frm || !frm.doc || frm.doc.docstatus !== 1) {
		frappe.msgprint(__("Submit the Service Request before recording government payments."));
		return;
	}

	if (is_demo_site()) {
		const rows = get_pending_payment_rows(frm);
		if (!rows.length) {
			frappe.msgprint(__("All government payments have already been recorded."));
			return;
		}
		prompt_government_payment(frm, rows);
		return;
	}

	const modes = get_pending_payment_modes_legacy(frm);
	if (!modes.length) {
		frappe.msgprint(__("All government payments have already been recorded."));
		return;
	}
	prompt_government_payment_legacy(frm, modes);
};
