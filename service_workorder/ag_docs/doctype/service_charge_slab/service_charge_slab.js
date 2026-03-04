// Copyright (c) 2025, Mohamed Sharafudheen and contributors
// For license information, please see license.txt

frappe.ui.form.on("Service Charge Slab", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.is_default) {
			return;
		}

		frm.add_custom_button(__("Set as Default"), async () => {
			await frappe.call({
				method: "service_workorder.ag_docs.doctype.service_charge_slab.service_charge_slab.set_default_service_charge_slab",
				args: {
					name: frm.doc.name,
				},
			});
			await frm.reload_doc();
		});
	},
});
