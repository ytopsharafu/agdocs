from frappe import _


def get_data():
	return {
		"fieldname": "custom_service_request",
		"internal_links": {
			"Journal Entry": ["government_payments", "journal_entry"],
		},
		"transactions": [
			{
				"label": _("Sales"),
				"items": ["Sales Order", "Sales Invoice"],
			},
			{
				"label": _("Finance"),
				"items": ["Journal Entry"],
			},
		],
	}
