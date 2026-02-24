const SERVICE_REQUEST_OPTIONAL_COLUMNS = [
    { value: "payment_type", label: "Payment Type" },
    { value: "item_status", label: "Item Status" },
    { value: "item_date", label: "Item Date" },
    { value: "company", label: "Company" },
    { value: "tax_category", label: "Tax Category" },
    { value: "sales_taxes_and_charges_template", label: "Tax Template" }
];

const SERVICE_REQUEST_STATUS_OPTIONS = [
    { value: "Draft", label: "Draft" },
    { value: "Submitted", label: "Submitted" },
    { value: "Cancelled", label: "Cancelled" }
];

const SERVICE_REQUEST_SORT_OPTIONS = [
    { value: "", label: "Default (Date Desc)" },
    { value: "date", label: "Date" },
    { value: "customer", label: "Customer" },
    { value: "employee", label: "Employee Name" },
    { value: "dep_no", label: "Dep No" },
    { value: "employee_type", label: "Emp Type" },
    { value: "item", label: "Item" },
    { value: "item_group", label: "Item Group" },
    { value: "owner", label: "Created By" },
    { value: "gov_charge", label: "Gov Charge" },
    { value: "service_charge", label: "Service Charge" },
    { value: "amount", label: "Amount" }
];

const SERVICE_REQUEST_DUPLICATE_FIELDS = [
    "id",
    "status",
    "date",
    "customer",
    "full_name",
    "dep_no",
    "employee_type",
    "owner"
];

const toggleItemDateFilters = (report) => {
    if (!report || !report.page) {
        return;
    }
    const useItemDate = !!frappe.query_report.get_filter_value("use_item_date");
    ["item_from_date", "item_to_date"].forEach((fieldname) => {
        const control = report.page.fields_dict[fieldname];
        if (control && control.$wrapper) {
            control.$wrapper.toggle(useItemDate);
        }
    });
};

frappe.query_reports["Service Request Group"] = {
    "filters": [
         {
            "fieldname": "from_date",
            "label": "From Date",
            "fieldtype": "Date"
        },
        {
            "fieldname": "to_date",
            "label": "To Date",
            "fieldtype": "Date"
        },
        {
            "fieldname": "use_item_date",
            "label": "Use Item Date",
            "fieldtype": "Check",
            "default": 0,
            "on_change": function(report) {
                toggleItemDateFilters(report);
                report.refresh();
            }
        },
        {
            "fieldname": "item_from_date",
            "label": "Item From Date",
            "fieldtype": "Date"
        },
        {
            "fieldname": "item_to_date",
            "label": "Item To Date",
            "fieldtype": "Date"
        },
        {
            "fieldname": "status",
            "label": "Status",
            "fieldtype": "MultiSelectList",
            "get_data": function(txt) {
                const search = (txt || "").toLowerCase();
                return SERVICE_REQUEST_STATUS_OPTIONS
                    .filter(option => !search || option.label.toLowerCase().includes(search))
                    .map(option => ({ value: option.value, description: option.label }));
            },
            "on_change": function(report) {
                report.refresh();
            }
        },
        {
            "fieldname": "service_request_id",
            "label": "Service Request",
            "fieldtype": "Link",
            "options": "Service Request"
        },
        {
            "fieldname": "customer",
            "label": "Customer",
            "fieldtype": "Link",
            "options": "Customer",
            "on_change": function(report) {
                const previousEmployee = frappe.query_report.get_filter_value("employee");
                if (previousEmployee) {
                    // Setting a new value triggers the employee filter's own refresh
                    frappe.query_report.set_filter_value("employee", "");
                } else {
                    // When nothing changes on employee we still need to refresh for the customer filter
                    report.refresh();
                }
            }
        },
        {
            "fieldname": "employee",
            "label": "Employee / Dependent",
            "fieldtype": "Link",
            "options": "Customer Employee Registration",
            get_query: function() {
                let customer = frappe.query_report.get_filter_value("customer");
                if (customer) {
                    return {
                        filters: {
                            customer_name: customer
                        }
                    };
                }
                return {};
            }
        },
        {
            "fieldname": "item",
            "label": "Item",
            "fieldtype": "Link",
            "options": "Item"
        },
        {
            "fieldname": "item_group",
            "label": "Item Group",
            "fieldtype": "Link",
            "options": "Item Group"
        },
        {
            "fieldname": "owner",
            "label": "Created By",
            "fieldtype": "Link",
            "options": "User"
        },
        {
            "fieldname": "additional_columns",
            "label": "Additional Columns",
            "fieldtype": "MultiSelectList",
            "get_data": function(txt) {
                const search = (txt || "").toLowerCase();
                return SERVICE_REQUEST_OPTIONAL_COLUMNS
                    .filter(col => !search || col.label.toLowerCase().includes(search))
                    .map(col => ({ value: col.value, description: col.label }));
            },
            "on_change": function(report) {
                report.refresh();
            }
        },
        {
            "fieldname": "sort_by",
            "label": "Sort Column",
            "fieldtype": "Select",
            "options": SERVICE_REQUEST_SORT_OPTIONS,
            "default": "",
            "on_change": function(report) {
                report.refresh();
            }
        },
        {
            "fieldname": "sort_order",
            "label": "Sort Order",
            "fieldtype": "Select",
            "options": [
                { label: "Descending", value: "DESC" },
                { label: "Ascending", value: "ASC" }
            ],
            "default": "DESC",
            "on_change": function(report) {
                report.refresh();
            }
        },
        {
            "fieldname": "limit_page",
            "label": "Show Entries",
            "fieldtype": "Select",
            "options": "20\n100\n500\n1500\n5000",
            "default": "500",
            "on_change": function(report) {
                const currentPage = frappe.query_report.get_filter_value("page");
                if (currentPage !== 1) {
                    frappe.query_report.set_filter_value("page", 1);
                } else {
                    report.refresh();
                }
            }
        },
        {
            "fieldname": "page",
            "label": "Page",
            "fieldtype": "Int",
            "default": 1,
            "hidden": 1
        },
        {
            "fieldname": "page_len",
            "label": "Page Length",
            "fieldtype": "Int",
            "default": 20,
            "hidden": 1
        }
    ],

    formatter(value, row, column, data, default_formatter) {
        const is_duplicate = row && row._is_duplicate;
        const should_hide = is_duplicate && SERVICE_REQUEST_DUPLICATE_FIELDS.includes(column.fieldname);
        if (should_hide) {
            return "";
        }

        let formatted_value = default_formatter(value, row, column, data);

        if (column.fieldname === "id" && formatted_value && !(data && data.is_total_row)) {
            formatted_value = `<span class="font-weight-bold">${formatted_value}</span>`;
        }

        if (data && data.is_total_row) {
            return `<span class="service-request-total">${formatted_value || ""}</span>`;
        }

        return formatted_value;
    },

    onload: function(report) {

    // Clear Filters
    report.page.add_inner_button("Clear Filters", function() {
        frappe.query_report.set_filter_value({
            customer: "",
            employee: "",
            status: [],
            service_request_id: "",
            item: "",
            item_group: "",
            owner: "",
            additional_columns: [],
            sort_by: "",
            sort_order: "DESC",
            from_date: "",
            to_date: "",
            use_item_date: 0,
            item_from_date: "",
            item_to_date: "",
            limit_page: "500",
            page: 1,
            page_len: 20
        });
        toggleItemDateFilters(report);
        frappe.query_report.refresh();
    });

    // Pagination
    report.page.add_inner_button("Previous", function() {
        let page = frappe.query_report.get_filter_value("page");
        if (page > 1) {
            frappe.query_report.set_filter_value("page", page - 1);
            frappe.query_report.refresh();
        }
    });

    report.page.add_inner_button("Next", function() {
        let page = frappe.query_report.get_filter_value("page");
        frappe.query_report.set_filter_value("page", page + 1);
        frappe.query_report.refresh();
    });

    // Filter widths need to be applied on the field wrappers themselves since
    // the query report filter row is a flex layout in v15.
    const filterWidths = {
        from_date: 150,
        to_date: 150,
        item_from_date: 150,
        item_to_date: 150,
        use_item_date: 140,
        status: 200,
        service_request_id: 250,
        customer: 350,
        employee: 300,
        item: 350,
        item_group: 200,
        owner: 200,
        additional_columns: 280,
        sort_by: 200,
        sort_order: 150,
        limit_page: 140
    };

    const applyFilterWidths = () => {
        Object.entries(filterWidths).forEach(([fieldname, width]) => {
            const control = report.page.fields_dict[fieldname];
            if (!control || !control.$wrapper) return;
            control.$wrapper.css({
                flex: `0 0 ${width}px`,
                maxWidth: `${width}px`,
                minWidth: `${width}px`
            });
        });
    };

    applyFilterWidths();
    toggleItemDateFilters(report);

    if (!document.getElementById("service-request-group-style")) {
        const style = document.createElement("style");
        style.id = "service-request-group-style";
        style.textContent = `
            .service-request-total {
                font-weight: 600;
            }
        `;
        document.head.appendChild(style);
    }
},

};
