frappe.ui.form.on("Service Request Reconciliation Log", {
	refresh(frm) {
		if (frm.is_new()) {
			return;
		}
		if ((frm.doc.status || "").toLowerCase() === "reversed") {
			return;
		}

		frm.add_custom_button(__("Reverse Reconciliation"), async () => {
			await frappe.call({
				method: "service_workorder.api.reverse_bulk_government_reconciliation",
				args: {
					log_name: frm.doc.name,
				},
				freeze: true,
				freeze_message: __("Reversing linked journal entries..."),
			});
			await frm.reload_doc();
		});
	},
});
