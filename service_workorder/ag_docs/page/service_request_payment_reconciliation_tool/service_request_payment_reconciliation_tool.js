const srpr_on_load = function (wrapper) {
	try {
		new ServiceRequestPaymentReconciliationTool(wrapper);
	} catch (e) {
		console.error("Failed to load Service Request Payment Reconciliation page", e);
		const page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Service Request Payment Reconciliation"),
			single_column: true,
		});
		$(
			`<div class="text-muted">${__(
				"Unable to load reconciliation page UI. Please hard refresh and try again."
			)}</div>`
		).appendTo(page.body);
		frappe.show_alert({ message: __("Failed to initialize page UI"), indicator: "red" });
	}
};
frappe.pages["service_request_payment_reconciliation_tool"].on_page_load = srpr_on_load;
frappe.pages["service-request-payment-reconciliation-tool"] =
	frappe.pages["service-request-payment-reconciliation-tool"] || {};
frappe.pages["service-request-payment-reconciliation-tool"].on_page_load = srpr_on_load;

class ServiceRequestPaymentReconciliationTool {
	constructor(wrapper) {
		this.wrapper = wrapper;
		this.rows = [];
		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Service Request Payment Reconciliation"),
			single_column: true,
		});

		this.make_filters();
		this.make_actions();
		this.make_results();
	}

	make_filters() {
		this.controls = {};
		const fields = [
			{
				fieldname: "posting_date",
				label: __("Posting Date"),
				fieldtype: "Date",
				reqd: 1,
				default: frappe.datetime.get_today(),
			},
			{
				fieldname: "company",
				label: __("Company"),
				fieldtype: "Link",
				options: "Company",
				reqd: 1,
				default: frappe.defaults.get_user_default("Company"),
			},
			{
				fieldname: "customer",
				label: __("Customer"),
				fieldtype: "Link",
				options: "Customer",
			},
			{
				fieldname: "mode_of_payment",
				label: __("Mode of Payment"),
				fieldtype: "Link",
				options: "Mode of Payment",
			},
		];
		fields.forEach((df) => {
			const control = this.page.add_field(df);
			if (df.default) {
				control.set_value(df.default);
			}
			this.controls[df.fieldname] = control;
		});
	}

	make_actions() {
		this.page.add_inner_button(__("Fetch Unpaid Entries"), () => this.fetch_unpaid_entries());
		this.page.add_inner_button(__("Reconcile and Create Journals"), () => this.reconcile_selected());
	}

	make_results() {
		this.result_area = $('<div class="margin-top"></div>').appendTo(this.page.body);
		this.summary_area = $('<div class="text-muted margin-bottom"></div>').appendTo(this.result_area);
		this.summary_area.html(__("Click 'Fetch Unpaid Entries' to load rows."));
		this.table_area = $('<div class="table-responsive"></div>').appendTo(this.result_area);

		this.table_area.on("change", 'input[data-role="select-all"]', (e) => {
			const checked = !!e.currentTarget.checked;
			this.rows.forEach((row) => {
				if (!row.journal_entry) row.select_row = checked ? 1 : 0;
			});
			this.render_table();
		});

		this.table_area.on("change", 'input[data-role="select-row"]', (e) => {
			const idx = Number(e.currentTarget.getAttribute("data-idx"));
			if (Number.isInteger(idx) && this.rows[idx]) {
				this.rows[idx].select_row = e.currentTarget.checked ? 1 : 0;
				this.render_table();
			}
		});
	}

	get_filters() {
		const data = {};
		for (const key of Object.keys(this.controls || {})) {
			data[key] = this.controls[key].get_value();
		}
		if (!data.posting_date || !data.company) {
			frappe.msgprint(__("Posting Date and Company are required."));
			return null;
		}
		return data;
	}

	async fetch_unpaid_entries() {
		const filters = this.get_filters();
		if (!filters) return;
		this.summary_area.html(__("Fetching unpaid entries..."));
		try {
			const r = await frappe.call({
				method:
					"service_workorder.ag_docs.page.service_request_payment_reconciliation_tool.service_request_payment_reconciliation_tool.fetch_unpaid_entries",
				args: {
					company: filters.company,
					customer: filters.customer,
					mode_of_payment: (filters.mode_of_payment || "").trim() || undefined,
					limit: 5000,
				},
				freeze: true,
				freeze_message: __("Loading unpaid entries..."),
			});
			const message = r.message || {};
			const cutoff = filters.posting_date || null;
			const filtered_rows = (message.rows || []).filter((row) => {
				if (!cutoff) return true;
				const row_date = (row.service_request_date || "").trim();
				if (!row_date) return true;
				return row_date <= cutoff;
			});

			this.rows = filtered_rows.map((row) => ({
				select_row: 1,
				service_request: row.service_request,
				service_request_date: row.service_request_date,
				customer: row.customer,
				mode_of_payment: row.mode_of_payment,
				item_code: row.item_code || row.item_name,
				amount: row.amount,
				row_id: row.row_id,
				service_request_item: row.row_name,
			}));
			this.render_table();
			frappe.show_alert({
				message: __("Fetched {0} unpaid row(s).", [this.rows.length]),
				indicator: "blue",
			});
			if (!this.rows.length) {
				frappe.msgprint(
					__("No unpaid entries found for current filters (Company/Customer/Mode) up to Posting Date {0}.", [
						filters.posting_date || "-",
					])
				);
			}
		} catch (err) {
			this.summary_area.html(__("Fetch failed. See error message."));
			const serverMsg =
				err?.message ||
				err?.exc_type ||
				__("Unable to fetch unpaid entries. Please contact Administrator.");
			frappe.msgprint(String(serverMsg));
		}
	}

	get_selected_rows() {
		return this.rows.filter((row) => this.to_int(row.select_row) && !row.journal_entry);
	}

	to_int(value) {
		if (typeof cint === "function") return cint(value);
		const n = parseInt(value, 10);
		return Number.isNaN(n) ? 0 : n;
	}

	to_float(value) {
		if (typeof flt === "function") return flt(value);
		const n = parseFloat(value);
		return Number.isNaN(n) ? 0 : n;
	}

	format_currency_value(value, currency) {
		const amount = this.to_float(value);
		if (typeof format_currency === "function") {
			return format_currency(amount, currency);
		}
		return frappe.format(amount, { fieldtype: "Currency", options: currency });
	}

	async reconcile_selected() {
		const filters = this.get_filters();
		if (!filters) return;
		const today = frappe.datetime.get_today();
		if (filters.posting_date && filters.posting_date > today) {
			frappe.msgprint(__("Posting Date cannot be in the future."));
			return;
		}

		const selected = this.get_selected_rows();
		if (!selected.length) {
			frappe.msgprint(__("Please select at least one unpaid row."));
			return;
		}

		const total = selected.reduce((sum, row) => sum + this.to_float(row.amount), 0);
		const currency = frappe.defaults.get_default("currency");

		frappe.confirm(
			__("Reconcile {0} selected row(s) with total amount {1}?", [
				selected.length,
				this.format_currency_value(total, currency),
			]),
			async () => {
				await frappe.call({
					method:
						"service_workorder.ag_docs.page.service_request_payment_reconciliation_tool.service_request_payment_reconciliation_tool.reconcile_unpaid_entries",
					args: {
						posting_date: filters.posting_date,
						entries: this.rows,
					},
					freeze: true,
					freeze_message: __("Reconciling entries..."),
					callback: async (r) => {
						const message = r.message || {};
						const log_name = message.log_name || "";
						if (log_name) {
							frappe.show_alert({
								message: __("Reconciliation done. Log: {0}", [log_name]),
								indicator: "green",
							});
						}
						await this.fetch_unpaid_entries();
					},
				});
			}
		);
	}

	render_table() {
		const selected = this.get_selected_rows();
		const total = selected.reduce((sum, row) => sum + this.to_float(row.amount), 0);
		const currency = frappe.defaults.get_default("currency");
		this.summary_area.html(
			__("Rows: {0} | Selected: {1} | Selected Amount: {2}", [
				this.rows.length,
				selected.length,
				this.format_currency_value(total, currency),
			])
		);

		if (!this.rows.length) {
			this.table_area.html(`<p class="text-muted">${__("No unpaid entries found.")}</p>`);
			return;
		}

		const all_selected = this.rows.every((row) => row.journal_entry || this.to_int(row.select_row));
		const rows_html = this.rows
			.map((row, idx) => {
				const checked = this.to_int(row.select_row) ? "checked" : "";
				const disabled = row.journal_entry ? "disabled" : "";
				const sr = frappe.utils.escape_html(row.service_request || "");
				const customer = frappe.utils.escape_html(row.customer || "");
				const mop = frappe.utils.escape_html(row.mode_of_payment || "");
				const item = frappe.utils.escape_html(row.item_code || "");
				const date = frappe.datetime.str_to_user(row.service_request_date || "") || "";
				const amount = this.format_currency_value(row.amount, currency);
				const sr_link = `/app/service-request/${encodeURIComponent(row.service_request || "")}`;

				return `<tr>
					<td><input type="checkbox" data-role="select-row" data-idx="${idx}" ${checked} ${disabled}></td>
					<td><a href="${sr_link}" target="_blank">${sr}</a></td>
					<td>${date}</td>
					<td>${customer}</td>
					<td>${mop}</td>
					<td>${item}</td>
					<td class="text-right">${amount}</td>
				</tr>`;
			})
			.join("");

		this.table_area.html(`
			<table class="table table-bordered">
				<thead>
					<tr>
						<th style="width: 40px;"><input type="checkbox" data-role="select-all" ${all_selected ? "checked" : ""}></th>
						<th>${__("Service Request")}</th>
						<th>${__("Date")}</th>
						<th>${__("Customer")}</th>
						<th>${__("Mode of Payment")}</th>
						<th>${__("Item")}</th>
						<th class="text-right">${__("Amount")}</th>
					</tr>
				</thead>
				<tbody>${rows_html}</tbody>
			</table>
		`);
	}
}
