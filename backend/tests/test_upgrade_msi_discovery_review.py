"""Independent review tests (iteration 147): previous-MSI discovery robustness, uninstall safety via main(),
diagnose via main() writes nothing. SIMULATED on Linux - fake msi.dll, no Windows Installer."""
import json
import os
import sys

import pytest

sys.path.insert(0, "/app/windows")
sys.path.insert(0, "/app/windows/winbuild")
sys.path.insert(0, "/app/windows/tests")

import build_identity  # noqa: E402
import upgrade_entry  # noqa: E402
from upgrade import previous_msi  # noqa: E402
from upgrade.winops import WinOps  # noqa: E402
from test_upgrade_msi_discovery import FakeDll, FakeWinOps, PRODUCT, _msi_tables, make_field_machine  # noqa: E402,F401

@pytest.fixture
def field_machine(tmp_path, monkeypatch):
    return make_field_machine(tmp_path, monkeypatch)



# Package Cache with an unreadable foreign folder must not abort discovery
def test_unreadable_foreign_cache_folder_does_not_abort(field_machine, monkeypatch):
    cache = field_machine["tmp"] / "ProgramData" / "Package Cache"
    (cache / "{AAAA-other-vendor}v1.0").mkdir()
    real = os.listdir

    def listdir(p):
        if "other-vendor" in str(p):
            raise PermissionError(13, "Access is denied", str(p))
        return real(p)
    monkeypatch.setattr(os, "listdir", listdir)
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    try:
        path, _ = previous_msi.select(ops, prev, None)
    except PermissionError as e:
        pytest.fail(f"one unreadable Package Cache folder aborts previous-MSI discovery: {e}")
    assert path == field_machine["files"]["0.4.8"]


# InstallSource missing: discovery falls back to the version cache folder first
def test_no_registered_source_still_prefers_installed_version(field_machine):
    products = {PRODUCT: dict(field_machine["products"][PRODUCT], InstallSource="", LastUsedSource="")}
    ops = FakeWinOps(FakeDll(products, field_machine["dbs"]))
    prev = ops.installed_product()
    cands = ops.package_cache_candidates(prev)
    assert cands[0] == field_machine["files"]["0.4.8"]
    path, report = previous_msi.select(ops, prev, None)
    assert path == field_machine["files"]["0.4.8"] and len(report) == 1


# Lower-case GUIDs in MSI vs registry still match
def test_guid_case_insensitive(field_machine):
    dbs = dict(field_machine["dbs"])
    dbs[field_machine["files"]["0.4.8"]] = _msi_tables(PRODUCT.lower(), "0.4.8")
    ops = FakeWinOps(FakeDll(field_machine["products"], dbs))
    path, _ = previous_msi.select(ops, ops.installed_product(), None)
    assert path == field_machine["files"]["0.4.8"]


# main(["uninstall"]) after a PREFLIGHT rollback never calls Windows Installer or msiexec
@pytest.mark.parametrize("state", ["ROLLED_BACK", "FAILED", "PREFLIGHT", "COMPLETE_OLD", None, "CORRUPT"])
def test_main_uninstall_never_removes(tmp_path, monkeypatch, state):
    up = tmp_path / "upgrade"
    up.mkdir()
    if state == "CORRUPT":
        (up / "state.json").write_text("{not json")
    elif state == "COMPLETE_OLD":
        (up / "state.json").write_text(json.dumps({"state": "COMPLETE", "target_version": "0.4.8"}))
    elif state:
        (up / "state.json").write_text(json.dumps({"state": state, "target_version": build_identity.VERSION}))
    calls = []
    monkeypatch.setattr(WinOps, "installed_product", lambda self: calls.append("ip") or {"product_code": PRODUCT, "version": "0.4.8"})
    monkeypatch.setattr(WinOps, "installed_products", lambda self: calls.append("ips") or [])
    monkeypatch.setattr(WinOps, "msiexec", lambda self, a, l: calls.append(("msiexec", a)) or 0)
    monkeypatch.setenv("ROOFSPAN_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("ROOFSPAN_INSTALL_ROOT", str(tmp_path / "inst"))
    import logging
    logging.getLogger("roofspan.upgrade").handlers.clear()
    assert upgrade_entry.main(["uninstall"]) == 0
    assert calls == []


# main(["diagnose"]) writes nothing to the data root and returns 1 when not ready
def test_main_diagnose_writes_nothing(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(WinOps, "installed_products", lambda self: [])
    monkeypatch.setenv("ROOFSPAN_DATA_ROOT", str(data))
    import logging
    logging.getLogger("roofspan.upgrade").handlers.clear()
    rc = upgrade_entry.main(["diagnose"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ready_for_upgrade"] is False and "not installed" in out["errors"][0]
    assert list(data.rglob("*")) == []


def test_main_diagnose_ready_exit_0(field_machine, tmp_path, monkeypatch, capsys):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    orig_ips, orig_props = WinOps.installed_products, WinOps.msi_properties
    monkeypatch.setattr(WinOps, "installed_products", lambda self: orig_ips(ops))
    monkeypatch.setattr(WinOps, "msi_properties", lambda self, p: orig_props(ops, p))
    # 0.5.0 diagnose also requires service configuration readiness (simulated SCM: all services installed/queryable)
    monkeypatch.setattr(WinOps, "service_preflight", lambda self: {"problems": [], "process_snapshot": "ok"})
    monkeypatch.setattr(WinOps, "describe_service", lambda self, n: {"service": n, "installed": True,
                                                                     "status": {"state": "running"}})
    data = tmp_path / "d2"
    data.mkdir()
    monkeypatch.setenv("ROOFSPAN_DATA_ROOT", str(data))
    rc = upgrade_entry.main(["diagnose"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["previous_msi"]["selected"].endswith("RoofSpanOffice-0.4.8.msi")
    assert list(data.rglob("*")) == []
