(() => {
	const alias = "service-request-payment-reconciliation-tool";
	const canonical = "service_request_payment_reconciliation_tool";
	const aliasPath = `/app/${alias}`;
	const canonicalPath = `/app/${canonical}`;
	const cacheKeys = [`_page:${alias}`, `_page:${canonical}`];

	// Bust stale localStorage page docs that can cause blank screens after route/script changes.
	try {
		cacheKeys.forEach((k) => window.localStorage && window.localStorage.removeItem(k));
	} catch (e) {
		// no-op
	}

	// Hard redirect fallback for direct URL hits and command-search jumps.
	if (window.location && window.location.pathname === aliasPath) {
		window.location.replace(canonicalPath);
		return;
	}

	const redirect_if_alias = () => {
		const route = (frappe.get_route_str && frappe.get_route_str()) || "";
		if (route === alias) {
			frappe.set_route("app", canonical);
		}
	};

	frappe.ready(() => {
		redirect_if_alias();
		if (frappe.router && frappe.router.on) {
			frappe.router.on("change", () => redirect_if_alias());
		}
	});

	frappe.pages[alias] = frappe.pages[alias] || {};
	frappe.pages[alias].on_page_load = () => redirect_if_alias();
})();
