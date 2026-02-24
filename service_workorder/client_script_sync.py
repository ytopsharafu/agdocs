import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

import frappe

TARGET_SCRIPTS: Set[str] = {
    "service_chrg_auto",
    "sales_invoice_service_charge",
    "naming_filter",
    "naming_filter_ord",
}


def _fixture_path() -> Path:
    return (
        Path(__file__)
        .resolve()
        .parent
        / "fixtures"
        / "client_script"
        / "client_script.json"
    )


def _load_fixture_entries() -> List[Dict]:
    with _fixture_path().open(encoding="utf-8") as handle:
        return json.load(handle)


def _normalize_names(names: Optional[Sequence[str]]) -> Set[str]:
    if not names:
        return set(TARGET_SCRIPTS)
    if isinstance(names, str):
        return {names}
    return {name for name in names if name}


def _extract_entries(names: Set[str]) -> dict[str, dict]:
    entries = {}
    for entry in _load_fixture_entries():
        name = entry.get("name")
        if not name or name not in names:
            continue
        entries[name] = entry
    return entries


def sync_client_scripts(names: Optional[Sequence[str]] = None) -> List[str]:
    """Update selected Client Script records from the bundled fixture."""

    target_names = _normalize_names(names)
    entries = _extract_entries(target_names)
    updated: List[str] = []

    for name in target_names:
        entry = entries.get(name)
        if not entry or not frappe.db.exists("Client Script", name):
            continue

        doc = frappe.get_doc("Client Script", name)
        doc.script = entry.get("script", "") or ""
        doc.enabled = 1 if entry.get("enabled", 1) else 0
        if entry.get("view"):
            doc.view = entry["view"]
        if entry.get("dt"):
            doc.dt = entry["dt"]
        doc.save(ignore_permissions=True)
        updated.append(name)

    frappe.db.commit()
    return updated


def sync_default_client_scripts() -> List[str]:
    """Convenience hook used via `bench execute`."""

    return sync_client_scripts(TARGET_SCRIPTS)
