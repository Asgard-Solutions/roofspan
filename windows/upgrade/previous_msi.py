"""Find and validate the previous RoofSpan Office full MSI needed for transactional recovery (read-only).

Shared by the coordinator's PREFLIGHT and `roofspan-upgrade.exe diagnose`, so the diagnostic reports exactly
what an upgrade would select. A candidate is suitable only when ALL hold: it opens as an MSI; its ProductCode,
ProductVersion and UpgradeCode equal the INSTALLED product; it has at least one embedded cabinet, no external
cabinets, and every embedded cabinet stream is present (Windows' own C:\\Windows\\Installer copy is stripped).
Older cached packages (e.g. 0.1.0 / 0.1.3 / 0.2.0) fail the version/product checks and are never selected.
"""
from __future__ import annotations

import os

from .winops import UPGRADE_CODE


def _same(a, b) -> bool:
    return str(a or "").strip().upper() == str(b or "").strip().upper()


def evaluate(ops, prev: dict, path: str) -> dict:
    r = {"path": path, "ok": False, "reason": "", "properties": None}
    if not path or not os.path.isfile(path):
        r["reason"] = "file not found"
        return r
    r["size"] = os.path.getsize(path)
    try:
        p = ops.msi_properties(path)
    except Exception as e:  # noqa: BLE001 - one unreadable cached package must not stop discovery
        r["reason"] = f"cannot be read as an MSI: {e}"
        return r
    r["properties"] = {k: p.get(k) for k in ("ProductCode", "ProductVersion", "UpgradeCode", "ProductName",
                                               "embedded_cabinets", "external_cabinets", "cabinets_present")}
    if not _same(p.get("UpgradeCode"), UPGRADE_CODE):
        r["reason"] = f"UpgradeCode {p.get('UpgradeCode')} is not RoofSpan Office"
    elif p.get("ProductVersion") != prev["version"]:
        r["reason"] = f"version {p.get('ProductVersion')} is not the installed version {prev['version']}"
    elif not _same(p.get("ProductCode"), prev["product_code"]):
        r["reason"] = f"ProductCode {p.get('ProductCode')} is not the installed product {prev['product_code']}"
    elif p.get("external_cabinets"):
        r["reason"] = f"uses external cabinets {p.get('external_cabinets')}; a self-contained MSI is required"
    elif not p.get("embedded_cabinets"):
        r["reason"] = "has no embedded cabinet (not a full MSI)"
    elif not p.get("cabinets_present"):
        r["reason"] = "embedded cabinet streams are missing (stripped copy; cannot reinstall from it)"
    else:
        r["ok"] = True
    return r


def select(ops, prev: dict, override: str | None) -> tuple:
    """(selected path or None, evaluation report). An explicit override is authoritative: if it is not valid,
    nothing is selected (the operator's choice is never silently replaced by another package)."""
    candidates = [override] if override else ops.package_cache_candidates(prev)
    report = []
    for c in candidates:
        r = evaluate(ops, prev, c)
        report.append(r)
        if r["ok"]:
            return c, report
    return None, report


def failure_message(prev: dict, report: list, override: str | None) -> str:
    lines = "; ".join(f"{r['path']}: {r['reason']}" for r in report[:12]) or "no candidate packages found"
    head = ("the PREVIOUSMSI package is not usable" if override else
            "the previous RoofSpan Office installer package (full MSI) was not found automatically")
    return (f"{head} for installed {prev['version']} {prev['product_code']} ({lines}). Rerun RoofSpanSetup.exe "
            f"PREVIOUSMSI=<path to RoofSpanOffice-{prev['version']}.msi>")
