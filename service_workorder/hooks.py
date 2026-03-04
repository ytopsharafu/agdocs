app_name = "service_workorder"
app_title = "Ag Docs"
app_publisher = "Mohamed Sharafudheen"
app_description = "Using for tracking workorder"
app_email = "ytopsharafu@gmail.com"
app_license = "mit"

# Export client scripts automatically
fixtures = [
    {
        "doctype": "Client Script",
        "filters": [
            ["module", "=", "Ag Docs"]
        ]
    },
    {
        "doctype": "Custom Field",
        "filters": [
            [
                "name",
                "in",
                [
                    "Sales Order-workflow_state",
                    "Sales Invoice-custom_service_request",
                    "Customer-custom_emp_dep_id",
                    "Customer-custom_service_charge_slab",
                    "Sales Order-custom_employee",
                    "Sales Order-custom_employee_type",
                    "Sales Order-custom_dep_no",
                    "Sales Order-custom_uid_no",
                    "Sales Order-custom_eid_no",
                    "Sales Order-custom_service_request",
                    "Sales Order-custom_service_charge_slab",
                    "Sales Order-custom_total_with_service_charge",
                    "Sales Order-custom_job",
                    "Sales Order Item-custom_service_charge",
                    "Sales Order Item-custom_total_with_service_charge",
                    "Sales Invoice-custom_employee",
                    "Sales Invoice-custom_employee_type",
                    "Sales Invoice-custom_dep_no",
                    "Sales Invoice-custom_uid_no",
                    "Sales Invoice-custom_service_charge_slab",
                    "Sales Invoice-custom_total_with_service_charge",
                    "Sales Invoice Item-custom_service_charge",
                    "Sales Invoice Item-custom_total_with_service_charge",
                    "Purchase Invoice-custom_total_with_service_charge",
                    "Purchase Invoice Item-custom_service_charge",
                    "Purchase Invoice Item-custom_total_with_service_charge",
                    "Service Request Item-paid_status",
                    "Service Request Item-paid_amount",
                    "Service Request Item-payment_reference",
                ],
            ]
        ],
    },
    {
        "doctype": "Custom HTML Block",
    },
    {
        "doctype": "Number Card",
        "filters": [
            [
                "name",
                "in",
                [
                    "Pending Requests",
                    "Service Request Drafts",
                    "Completed Requests",
                    "Total Request",
                ],
            ]
        ],
    },
    {
        "doctype": "Property Setter",
        "filters": [
            [
                "name",
                "in",
                [
                    "Sales Order Item-delivery_date-reqd",
                    "Sales Order-custom_total_with_service_charge-read_only",
                    "Sales Invoice-custom_total_with_service_charge-read_only",
                    "Purchase Invoice-custom_total_with_service_charge-read_only",
                    "Sales Order Item-custom_total_with_service_charge-read_only",
                    "Sales Invoice Item-custom_total_with_service_charge-read_only",
                    "Purchase Invoice Item-custom_total_with_service_charge-read_only",
                    "Service Request-work_details-allow_on_submit",
                    "Service Request Item-item_code-allow_on_submit",
                    "Service Request Item-item_name-allow_on_submit",
                    "Service Request Item-qty-allow_on_submit",
                    "Service Request Item-item_date-allow_on_submit",
                    "Service Request Item-gov_charge-allow_on_submit",
                    "Service Request Item-service_charge-allow_on_submit",
                    "Service Request Item-status-allow_on_submit",
                    "Service Request Item-payment_type-allow_on_submit",
                    "Service Request Item-item_group-allow_on_submit",
                    "Service Request Item-remarks-allow_on_submit",
                    "Service Request-naming_series-options",
                ],
            ]
        ]
    }
]

doctype_js = {
    "Journal Entry": "public/js/journal_entry_sr_unlink_warning.js",
    "Sales Order": "public/js/sales_uid_hint.js",
    "Sales Invoice": "public/js/sales_uid_hint.js",
    "Service Request": "ag_docs/doctype/service_request/service_request.js",
}

doctype_list_js = {
    "Service Request": "public/js/service_request_list.js",
}


doc_events = {
    "Journal Entry": {
        "before_cancel": "service_workorder.api.hook_unlink_sr_on_journal_entry_cancel",
    },
    "Service Request": {
        # Use HOOK FUNCTION (NOT the whitelisted API)
        "before_cancel": "service_workorder.api.hook_validate_sr_cancel_or_delete",
        "before_trash": "service_workorder.api.hook_validate_sr_cancel_or_delete",
    },
    "Sales Order": {
        "before_validate": [
            "service_workorder.api.ensure_sales_order_delivery_date",
            "service_workorder.api.sync_service_document_totals",
        ],
        "on_trash": "service_workorder.api.clear_sr_links",
        "on_cancel": "service_workorder.api.clear_sr_links",
        "on_update_after_submit": "service_workorder.api.update_amended_link",
    },
    "Sales Invoice": {
        "before_validate": "service_workorder.api.sync_service_document_totals",
        "on_trash": "service_workorder.api.clear_sr_links",
        "on_cancel": "service_workorder.api.clear_sr_links",
        "on_update_after_submit": "service_workorder.api.update_amended_link",
    },
    "Purchase Invoice": {
        "before_validate": "service_workorder.api.sync_service_document_totals",
        "on_trash": "service_workorder.api.clear_sr_links",
        "on_cancel": "service_workorder.api.clear_sr_links",
        "on_update_after_submit": "service_workorder.api.update_amended_link",
    },
    "Workspace": {
        "before_validate": "service_workorder.workspace_hooks.remove_broken_custom_blocks",
    },
    "Customer": {
        "after_save": "service_workorder.ag_docs.customer_contact_sync.update_document_registration_contacts_from_customer",
    },
    "Contact": {
        "after_save": "service_workorder.ag_docs.customer_contact_sync.update_document_registration_contacts_from_contact",
    },
}
override_doctype_class = {
    "Service Request": "service_workorder.overrides.service_request_override.ServiceRequestOverride"
}


app_include_css = [
    "/assets/service_workorder/css/icomoon/style.css"
]

app_include_js = [
    "/assets/service_workorder/js/route_aliases.js"
]

scheduler_events = {
    "daily": [
        "service_workorder.document_expiry.send_expiry_notifications"
    ]
}





# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "service_workorder",
# 		"logo": "/assets/service_workorder/logo.png",
# 		"title": "Ag Docs",
# 		"route": "/service_workorder",
# 		"has_permission": "service_workorder.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/service_workorder/css/service_workorder.css"
# app_include_js = "/assets/service_workorder/js/service_workorder.js"

# include js, css files in header of web template
# web_include_css = "/assets/service_workorder/css/service_workorder.css"
# web_include_js = "/assets/service_workorder/js/service_workorder.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "service_workorder/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "service_workorder/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "service_workorder.utils.jinja_methods",
# 	"filters": "service_workorder.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "service_workorder.install.before_install"
# after_install = "service_workorder.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "service_workorder.uninstall.before_uninstall"
# after_uninstall = "service_workorder.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "service_workorder.utils.before_app_install"
# after_app_install = "service_workorder.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "service_workorder.utils.before_app_uninstall"
# after_app_uninstall = "service_workorder.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "service_workorder.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"service_workorder.tasks.all"
# 	],
# 	"daily": [
# 		"service_workorder.tasks.daily"
# 	],
# 	"hourly": [
# 		"service_workorder.tasks.hourly"
# 	],
# 	"weekly": [
# 		"service_workorder.tasks.weekly"
# 	],
# 	"monthly": [
# 		"service_workorder.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "service_workorder.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "service_workorder.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "service_workorder.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["service_workorder.utils.before_request"]
# after_request = ["service_workorder.utils.after_request"]

# Job Events
# ----------
# before_job = ["service_workorder.utils.before_job"]
# after_job = ["service_workorder.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"service_workorder.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }
