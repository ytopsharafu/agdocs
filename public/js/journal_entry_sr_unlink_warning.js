frappe.ui.form.on("Journal Entry", {
	before_cancel(frm) {
		if (!frm.doc || !frm.doc.name) {
			return;
		}

		return new Promise((resolve, reject) => {
			frappe.call({
				method: "service_workorder.api.get_service_requests_linked_to_journal",
				args: { journal_entry: frm.doc.name },
			})
				.then((r) => {
					const data = r.message || {};
					const serviceRequests = data.service_requests || [];
					if (!serviceRequests.length) {
						resolve();
						return;
					}

					const list = serviceRequests.map((sr) => `<li>${frappe.utils.escape_html(sr)}</li>`).join("");
					const message = __(
						"Canceling Journal Entry <b>{0}</b> will unlink government payment from these Service Request(s):<br><ul>{1}</ul><br>Do you want to continue?",
						[frappe.utils.escape_html(frm.doc.name), list]
					);

					frappe.confirm(
						message,
						() => resolve(),
						() => reject()
					);
				})
				.catch(() => reject());
		});
	},
});
