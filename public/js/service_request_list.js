frappe.listview_settings["Service Request"] = {
	onload(listview) {
		setup_bulk_action(listview);
	},
	refresh(listview) {
		setup_bulk_action(listview);
	},
};

function setup_bulk_action(listview) {
	const actionLabel = __("Bulk Government Reconciliation");
	const buttonLabel = __("Bulk Gov Reconciliation");
	const runBulk = async () => {
		const checked = listview.get_checked_items(true) || [];
		if (!checked.length) {
			frappe.msgprint(__("Select at least one Service Request."));
			return;
		}

		const pendingResponse = await frappe.call({
			method: "service_workorder.api.get_bulk_pending_government_payment_rows",
			args: {
				service_requests: checked,
			},
		});

		const pending = pendingResponse?.message || {};
		const rows = pending.rows || [];
		if (!rows.length) {
			frappe.msgprint(__("No unpaid eligible rows found in selected Service Requests."));
			return;
		}

		open_bulk_reconciliation_dialog(listview, rows, pending);
	};

	try {
		listview.page.remove_action_item(actionLabel);
	} catch (e) {
		// ignore
	}
	try {
		listview.page.remove_inner_button(buttonLabel);
	} catch (e) {
		// ignore
	}

	listview.page.add_action_item(actionLabel, runBulk);
	listview.page.add_inner_button(buttonLabel, runBulk);
}

function open_bulk_reconciliation_dialog(listview, rows, pending) {
	const dialog = new frappe.ui.Dialog({
		title: __("Bulk Government Reconciliation"),
		size: "extra-large",
		fields: [
			{
				fieldname: "posting_date",
				fieldtype: "Date",
				label: __("Posting Date"),
				default: frappe.datetime.get_today(),
				reqd: 1,
			},
			{
				fieldname: "summary",
				fieldtype: "HTML",
			},
			{
				fieldname: "rows_preview",
				fieldtype: "HTML",
			},
		],
		primary_action_label: __("Create Journals"),
		primary_action: async (values) => {
			const selected = get_selected_rows(dialog, rows);
			if (!selected.length) {
				frappe.msgprint(__("Select at least one row to reconcile."));
				return;
			}

			const payload = selected.map((row) => ({
				service_request: row.service_request,
				row_id: row.row_id,
				row_name: row.row_name,
				mode_of_payment: row.mode_of_payment,
			}));

			const createResponse = await frappe.call({
				method: "service_workorder.api.create_bulk_government_charge_journal_entries",
				args: {
					entries: payload,
					posting_date: values.posting_date,
				},
				freeze: true,
				freeze_message: __("Creating journal entries..."),
			});

			const result = createResponse?.message || {};
			const journals = result.journals || [];
			const logName = result.log_name || "";

			dialog.hide();
			if (!journals.length) {
				frappe.msgprint(__("No journals were created."));
				return;
			}

			const names = journals.map((row) => row.journal_entry).join(", ");
			const logNote = logName
				? __("<br>Reconciliation Log: {0}", [frappe.utils.escape_html(logName)])
				: "";
			frappe.msgprint(
				__("Created {0} Journal Entry(s): {1}{2}", [
					journals.length,
					frappe.utils.escape_html(names),
					logNote,
				])
			);
			listview.refresh();
		},
	});

	const summary = dialog.get_field("summary").$wrapper;
	const preview = dialog.get_field("rows_preview").$wrapper;

	render_summary(summary, pending, rows);
	render_preview_table(preview, rows);
	bind_preview_events(dialog, rows);
	dialog.show();
}

function render_summary(wrapper, pending, rows) {
	const modeSummary = (pending.modes || [])
		.map(
			(row) =>
				`${frappe.utils.escape_html(row.mode)}: ${frappe.format(row.amount, {
					fieldtype: "Currency",
				})}`
		)
		.join("<br>");

	wrapper.html(
		`
		<div class="text-muted small" style="margin-bottom:10px;">
			<div><strong>${__("Rows")}:</strong> ${pending.count || rows.length}</div>
			<div><strong>${__("Total")}:</strong> ${frappe.format(pending.total_amount || 0, {
				fieldtype: "Currency",
			})}</div>
			<div><strong>${__("Journals (by payment method)")}:</strong><br>${modeSummary || __("N/A")}</div>
		</div>
		<div class="text-muted small" id="bulk-selected-summary"></div>
		`
	);
}

function render_preview_table(wrapper, rows) {
	const body = rows
		.map(
			(row, idx) => `
			<tr>
				<td><input type="checkbox" class="bulk-reco-row" data-index="${idx}" checked></td>
				<td>${frappe.utils.escape_html(row.service_request || "")}</td>
				<td>${frappe.utils.escape_html(row.customer || "")}</td>
				<td>${frappe.utils.escape_html(row.item_code || row.item_name || "")}</td>
				<td>${frappe.utils.escape_html(row.mode_of_payment || "")}</td>
				<td style="text-align:right;">${frappe.format(row.amount || 0, { fieldtype: "Currency" })}</td>
			</tr>`
		)
		.join("");

	wrapper.html(
		`
		<div style="margin-bottom:8px;">
			<label style="font-weight:500;">
				<input type="checkbox" id="bulk-reco-select-all" checked> ${__("Select All")}
			</label>
		</div>
		<div style="max-height:360px; overflow:auto; border:1px solid var(--border-color);">
			<table class="table table-bordered table-sm" style="margin-bottom:0;">
				<thead>
					<tr>
						<th style="width:48px;">${__("Pick")}</th>
						<th>${__("Service Request")}</th>
						<th>${__("Customer")}</th>
						<th>${__("Item")}</th>
						<th>${__("Payment Type")}</th>
						<th style="text-align:right;">${__("Amount")}</th>
					</tr>
				</thead>
				<tbody>${body}</tbody>
			</table>
		</div>
		`
	);
}

function bind_preview_events(dialog, rows) {
	const root = dialog.$wrapper;
	const selectAll = root.find("#bulk-reco-select-all");

	const updateSelectedSummary = () => {
		const selected = get_selected_rows(dialog, rows);
		const total = selected.reduce(
			(sum, row) => sum + (parseFloat(row.amount || 0) || 0),
			0
		);
		root.find("#bulk-selected-summary").html(
			`<strong>${__("Selected")}:</strong> ${selected.length} | <strong>${__("Amount")}:</strong> ${frappe.format(
				total,
				{ fieldtype: "Currency" }
			)}`
		);
	};

	selectAll.on("change", function () {
		const checked = $(this).is(":checked");
		root.find(".bulk-reco-row").prop("checked", checked);
		updateSelectedSummary();
	});

	root.on("change", ".bulk-reco-row", () => {
		const allRows = root.find(".bulk-reco-row");
		const checkedRows = root.find(".bulk-reco-row:checked");
		selectAll.prop("checked", allRows.length && checkedRows.length === allRows.length);
		updateSelectedSummary();
	});

	updateSelectedSummary();
}

function get_selected_rows(dialog, rows) {
	const selected = [];
	dialog.$wrapper.find(".bulk-reco-row:checked").each(function () {
		const idx = parseInt($(this).attr("data-index"), 10);
		if (!isNaN(idx) && rows[idx]) {
			selected.push(rows[idx]);
		}
	});
	return selected;
}
