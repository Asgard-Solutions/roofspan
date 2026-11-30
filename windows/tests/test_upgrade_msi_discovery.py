"""P0 0.4.8 -> 0.5.0 upgrade: Windows Installer discovery without COM Automation, previous-MSI selection,
safe Burn rollback (`uninstall`) and the read-only `diagnose` command.

Linux cannot load msi.dll, so msiapi is exercised against a fake DLL that follows the documented msi.dll
contracts (return codes, ERROR_MORE_DATA two-pass buffers, handle closing). The confirmed field data from the
affected machine (UpgradeCode, ProductCode, 0.4.8 InstallSource/PackageName and the older 0.1.0 / 0.1.3 / 0.2.0
cached packages) is replayed against the REAL WinOps discovery + validation code. SIMULATED - not Windows.
"""
import ctypes
import json
import logging
import os
import sys
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
for p in (str(WINDOWS), str(WINDOWS / "winbuild")):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_identity  # noqa: E402
import upgrade_entry  # noqa: E402
from upgrade import msiapi, previous_msi  # noqa: E402
from upgrade.coordinator import Coordinator  # noqa: E402
from upgrade.pgops import UpgradeError  # noqa: E402
from upgrade.winops import UPGRADE_CODE, WinOps  # noqa: E402

PRODUCT = "{1D047E28-EC86-432A-B03C-EC5BB86BA93C}"
LOG = logging.getLogger("test")


# ---------------- fake msi.dll (documented contracts) ----------------

class FakeDll:
    """products: {code: {prop: value}}; databases: {path: {sql: [rows]}} (missing path -> 1620)."""

    def __init__(self, products=None, databases=None, enum_error=None):
        self.products, self.databases, self.enum_error = products or {}, databases or {}, enum_error
        self.handles, self.next = {}, 100
        self.closed = []

    def _h(self, obj):
        self.next += 1
        self.handles[self.next] = obj
        return self.next

    @staticmethod
    def _put(buf, n, value):
        if n._obj.value < len(value) + 1:
            n._obj.value = len(value)
            return msiapi.ERROR_MORE_DATA
        buf.value = value
        n._obj.value = len(value)
        return 0

    def MsiEnumRelatedProductsW(self, upgrade, reserved, index, buf):
        if self.enum_error:
            return self.enum_error
        codes = list(self.products) if upgrade == UPGRADE_CODE else []
        if index >= len(codes):
            return msiapi.ERROR_NO_MORE_ITEMS
        buf.value = codes[index]
        return 0

    def MsiGetProductInfoW(self, code, prop, buf, n):
        if code not in self.products:
            return msiapi.ERROR_UNKNOWN_PRODUCT
        if prop not in self.products[code]:
            return msiapi.ERROR_UNKNOWN_PROPERTY
        return self._put(buf, n, self.products[code][prop])

    def MsiOpenDatabaseW(self, path, persist, ph):
        assert persist is None  # MSIDBOPEN_READONLY
        if path not in self.databases:
            return msiapi.ERROR_INSTALL_PACKAGE_INVALID
        ph._obj.value = self._h(("db", path))
        return 0

    def MsiDatabaseOpenViewW(self, db, sql, ph):
        path = self.handles[db.value if hasattr(db, "value") else db][1]
        if sql not in self.databases[path]:
            return msiapi.ERROR_BAD_QUERY_SYNTAX
        ph._obj.value = self._h(["view", list(self.databases[path][sql])])
        return 0

    def MsiViewExecute(self, view, rec):
        return 0

    def MsiViewFetch(self, view, ph):
        rows = self.handles[view.value if hasattr(view, "value") else view][1]
        if not rows:
            return msiapi.ERROR_NO_MORE_ITEMS
        ph._obj.value = self._h(("rec", rows.pop(0)))
        return 0

    def MsiRecordGetStringW(self, rec, field, buf, n):
        return self._put(buf, n, self.handles[rec.value if hasattr(rec, "value") else rec][1])

    def MsiViewClose(self, view):
        return 0

    def MsiCloseHandle(self, h):
        self.closed.append(h.value if hasattr(h, "value") else h)
        return 0


def _msi_tables(code, version, upgrade=UPGRADE_CODE, cabs=("#cab1.cab",), streams=("cab1.cab",)):
    q = lambda p: f"SELECT `Value` FROM `Property` WHERE `Property`='{p}'"  # noqa: E731
    return {q("ProductCode"): [code], q("ProductVersion"): [version], q("UpgradeCode"): [upgrade],
            q("ProductName"): ["RoofSpan Office"], "SELECT `Cabinet` FROM `Media`": list(cabs),
            "SELECT `Name` FROM `_Streams`": list(streams) + ["\x05SummaryInformation"]}


class FakeWinOps(WinOps):
    def __init__(self, dll):
        self._msi_api = msiapi.Msi(dll)

    def service_preflight(self):
        return {"problems": [], "process_snapshot": "ok"}

    def describe_service(self, name):
        return {"service": name, "installed": name != "RoofSpanUpdateBroker", "status": {"state": "running"}}


@pytest.fixture
def field_machine(tmp_path, monkeypatch):
    return make_field_machine(tmp_path, monkeypatch)


def make_field_machine(tmp_path, monkeypatch):
    """The affected machine: Office 0.4.8 installed, its full MSI in Burn's cache plus older cached packages."""
    cache = tmp_path / "ProgramData" / "Package Cache"
    files = {}
    for v, code in (("0.1.0", "{0000AAAA-0000-0000-0000-000000000010}"), ("0.1.3", "{0000AAAA-0000-0000-0000-000000000013}"),
                    ("0.2.0", "{0000AAAA-0000-0000-0000-000000000020}"), ("0.4.8", PRODUCT)):
        d = cache / f"RoofSpanOfficeMsi-{v}"
        d.mkdir(parents=True)
        f = d / f"RoofSpanOffice-{v}.msi"
        f.write_bytes(b"MSI" + v.encode())
        files[v] = str(f)
    local = tmp_path / "Windows" / "Installer" / "7dd8aec.msi"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"stripped")
    monkeypatch.setenv("ProgramData", str(tmp_path / "ProgramData"))
    install_source = str(cache / "RoofSpanOfficeMsi-0.4.8") + os.sep
    products = {PRODUCT: {"VersionString": "0.4.8", "InstallSource": install_source, "PackageName": "RoofSpanOffice-0.4.8.msi",
                          "LastUsedSource": f"n;1;{install_source}", "LocalPackage": str(local), "ProductName": "RoofSpan Office"}}
    dbs = {files[v]: _msi_tables(c, v) for v, c in (("0.1.0", "{0000AAAA-0000-0000-0000-000000000010}"),
                                                    ("0.1.3", "{0000AAAA-0000-0000-0000-000000000013}"),
                                                    ("0.2.0", "{0000AAAA-0000-0000-0000-000000000020}"), ("0.4.8", PRODUCT))}
    dbs[str(local)] = _msi_tables(PRODUCT, "0.4.8", streams=())  # Windows' cached copy has no cabinet streams
    return {"products": products, "dbs": dbs, "files": files, "local": str(local), "tmp": tmp_path}


# ---------------- the confirmed root cause ----------------

def test_no_com_automation_left_in_the_upgrade_coordinator():
    for f in ("winops.py", "coordinator.py", "previous_msi.py", "msiapi.py"):
        src = (WINDOWS / "upgrade" / f).read_text()
        assert "import win32com" not in src and "client.Dispatch" not in src, f
    assert "import win32com" not in (WINDOWS / "winbuild" / "upgrade_entry.py").read_text()


def test_reproduce_old_failure_mode_parameterized_property_invoked_as_method():
    """pywin32 late binding turns installer.RelatedProducts(code) into IDispatch::Invoke(DISPATCH_METHOD).
    RelatedProducts / ProductInfo / StringData are parameterized PROPERTIES (DISPATCH_PROPERTYGET), so
    Windows Installer returns DISP_E_MEMBERNOTFOUND - exactly what PREFLIGHT recorded."""
    DISPATCH_METHOD, DISPATCH_PROPERTYGET, DISP_E_MEMBERNOTFOUND = 1, 2, -2147352573

    class InstallerAutomation:   # dispatch table of the WindowsInstaller.Installer object model
        kinds = {"RelatedProducts": DISPATCH_PROPERTYGET, "ProductInfo": DISPATCH_PROPERTYGET, "OpenDatabase": DISPATCH_METHOD}

        def invoke(self, name, flags):
            if not self.kinds[name] & flags:
                return DISP_E_MEMBERNOTFOUND
            return 0

    com = InstallerAutomation()
    assert com.invoke("RelatedProducts", DISPATCH_METHOD) == -2147352573       # field: "[InvokeMethod] FAILED"
    assert com.invoke("RelatedProducts", DISPATCH_PROPERTYGET) == 0            # field: "[GetProperty] SUCCESS"
    assert com.invoke("ProductInfo", DISPATCH_METHOD) == -2147352573
    assert ctypes.c_int32(0x80020003).value == -2147352573


# ---------------- msiapi (native) ----------------

def test_related_products_and_product_info(field_machine):
    msi = msiapi.Msi(FakeDll(field_machine["products"]))
    assert msi.related_products(UPGRADE_CODE) == [PRODUCT]
    assert msi.related_products("{00000000-0000-0000-0000-000000000000}") == []
    assert msi.product_info(PRODUCT, "VersionString") == "0.4.8"
    assert msi.product_info(PRODUCT, "Nope") is None


def test_long_values_use_the_two_pass_buffer():
    long_path = "C:\\" + "x" * 900 + "\\"
    msi = msiapi.Msi(FakeDll({PRODUCT: {"InstallSource": long_path}}))
    assert msi.product_info(PRODUCT, "InstallSource") == long_path


def test_errors_name_function_operation_and_return_code():
    with pytest.raises(msiapi.MsiError) as e:
        msiapi.Msi(FakeDll(enum_error=1610)).related_products(UPGRADE_CODE)
    assert e.value.function == "MsiEnumRelatedProductsW" and e.value.code == 1610
    assert "return code 1610" in str(e.value) and UPGRADE_CODE in str(e.value)
    with pytest.raises(msiapi.MsiError) as e:
        msiapi.Msi(FakeDll()).product_info(PRODUCT, "VersionString")
    assert e.value.code == 1605 and "MsiGetProductInfoW" in str(e.value)
    with pytest.raises(msiapi.MsiError) as e:
        msiapi.Msi(FakeDll()).query("C:\\missing.msi", "SELECT `Cabinet` FROM `Media`")
    assert e.value.function == "MsiOpenDatabaseW" and e.value.code == 1620


def test_query_closes_every_handle(field_machine):
    dll = FakeDll(databases=field_machine["dbs"])
    rows = msiapi.Msi(dll).query(field_machine["files"]["0.4.8"], "SELECT `Name` FROM `_Streams`")
    assert "cab1.cab" in rows
    assert sorted(dll.closed) == sorted(dll.handles)


# ---------------- discovery on the affected machine ----------------

def test_discovers_installed_048_and_selects_its_full_msi(field_machine):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    assert prev["product_code"] == PRODUCT and prev["version"] == "0.4.8"
    assert prev["LocalPackage"] == field_machine["local"]
    path, report = previous_msi.select(ops, prev, None)
    assert path == field_machine["files"]["0.4.8"] and report[0]["ok"]


def test_older_cached_packages_are_never_selected(field_machine):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    prev = {**prev, "InstallSource": "", "LastUsedSource": ""}   # force the cache scan
    cands = ops.package_cache_candidates(prev)
    assert cands[0] == field_machine["files"]["0.4.8"]           # the version's own cache folder first
    os.remove(field_machine["files"]["0.4.8"])
    path, report = previous_msi.select(ops, prev, None)
    assert path is None
    assert {r["path"]: r["reason"] for r in report}[field_machine["files"]["0.2.0"]].startswith("version 0.2.0 is not")
    msg = previous_msi.failure_message(prev, report, None)
    assert "PREVIOUSMSI=" in msg and "0.1.0" in msg and "0.4.8" in msg


def test_stripped_external_foreign_and_corrupt_packages_rejected(field_machine):
    dbs = dict(field_machine["dbs"])
    f = field_machine["files"]["0.4.8"]
    ops = lambda d: FakeWinOps(FakeDll(field_machine["products"], d))  # noqa: E731
    prev = ops(dbs).installed_product()
    for tables, reason in ((_msi_tables(PRODUCT, "0.4.8", streams=()), "embedded cabinet streams are missing"),
                           (_msi_tables(PRODUCT, "0.4.8", cabs=("cab1.cab",)), "uses external cabinets"),
                           (_msi_tables(PRODUCT, "0.4.8", cabs=()), "has no embedded cabinet"),
                           (_msi_tables(PRODUCT, "0.4.8", upgrade="{11111111-1111-1111-1111-111111111111}"), "UpgradeCode"),
                           (_msi_tables("{22222222-2222-2222-2222-222222222222}", "0.4.8"), "ProductCode")):
        r = previous_msi.evaluate(ops({**dbs, f: tables}), prev, f)
        assert not r["ok"] and reason in r["reason"], (reason, r)
    del dbs[f]   # not an MSI at all
    r = previous_msi.evaluate(ops(dbs), prev, f)
    assert not r["ok"] and "MsiOpenDatabaseW" in r["reason"] and "1620" in r["reason"]


def test_windows_cached_local_package_is_rejected(field_machine):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    r = previous_msi.evaluate(ops, prev, field_machine["local"])
    assert not r["ok"] and "stripped" in r["reason"]


def test_previousmsi_override_is_used_and_never_silently_replaced(field_machine, tmp_path):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    assert previous_msi.select(ops, prev, field_machine["files"]["0.4.8"])[0] == field_machine["files"]["0.4.8"]
    path, report = previous_msi.select(ops, prev, field_machine["files"]["0.2.0"])
    assert path is None and len(report) == 1
    assert "PREVIOUSMSI package is not usable" in previous_msi.failure_message(prev, report, "x")


def test_two_registered_products_refused(field_machine):
    products = {**field_machine["products"], "{33333333-3333-3333-3333-333333333333}": {"VersionString": "0.2.0"}}
    with pytest.raises(RuntimeError) as e:
        FakeWinOps(FakeDll(products, field_machine["dbs"])).installed_product()
    assert "more than one" in str(e.value)


def test_coordinator_records_discovery_and_raises_actionable_error(field_machine, tmp_path):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    co = Coordinator(ops, str(tmp_path / "data"), str(tmp_path / "pf"), LOG)
    co.st = {"attempt_id": "t"}
    prev = ops.installed_product()
    assert co._previous_msi(prev, None) == field_machine["files"]["0.4.8"]
    assert co.st["previous_msi_discovery"][0]["ok"] is True
    with pytest.raises(UpgradeError) as e:
        co._previous_msi(prev, field_machine["files"]["0.1.0"])
    assert "PREVIOUSMSI" in str(e.value) and "0.1.0" in str(e.value)


# ---------------- Burn rollback: `uninstall` ----------------

class RecordingOps:
    def __init__(self, product=None, boom=False, coordinated=None):
        self.product, self.boom, self.calls, self.coordinated = product, boom, [], coordinated

    def coordinated_version(self):
        return self.coordinated

    def installed_product(self):
        self.calls.append("installed_product")
        if self.boom:
            raise msiapi.MsiError("MsiEnumRelatedProductsW", "listing", 1610)
        return self.product

    def msiexec(self, args, log):
        self.calls.append(("msiexec", args[0]))
        return 0

    def stop_service(self, name):
        self.calls.append(("stop", name))
        return {"outcome": "stopped"}


def _state(tmp_path, **st):
    d = tmp_path / "upgrade"
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(st))
    return str(tmp_path)


@pytest.mark.parametrize("state", ["ROLLED_BACK", "FAILED", "PREFLIGHT", None])
def test_rollback_after_failed_run_never_removes_office(tmp_path, state):
    root = _state(tmp_path, state=state, target_version=build_identity.VERSION) if state else str(tmp_path)
    ops = RecordingOps({"product_code": PRODUCT, "version": "0.4.8"})
    assert upgrade_entry.uninstall(ops, root, LOG) == 0
    assert ops.calls == []     # decided from the state file; Windows Installer is not even queried


def test_stale_complete_state_from_an_older_coordinator_never_removes_office(tmp_path):
    root = _state(tmp_path, state="COMPLETE", target_version="0.4.8")
    ops = RecordingOps({"product_code": PRODUCT, "version": "0.4.8"})
    assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ops.calls == []


def test_completed_upgrade_is_removed_on_real_uninstall(tmp_path):
    root = _state(tmp_path, state="COMPLETE", target_version=build_identity.VERSION)
    ops = RecordingOps({"product_code": "{NEW}", "version": build_identity.VERSION})
    assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ("msiexec", "/x") in ops.calls


def test_uninstall_discovery_failure_removes_nothing(tmp_path):
    root = _state(tmp_path, state="COMPLETE", target_version=build_identity.VERSION)
    ops = RecordingOps(boom=True)
    assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ("msiexec", "/x") not in ops.calls


# ---------------- read-only diagnose ----------------

def _snapshot(root):
    return sorted((str(p), p.stat().st_mtime_ns) for p in Path(root).rglob("*"))


def test_diagnose_reports_selection_and_writes_nothing(field_machine, tmp_path):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    data = tmp_path / "data"
    data.mkdir()
    before = _snapshot(field_machine["tmp"])
    r = upgrade_entry.diagnose(str(data), None, ops=ops)
    assert _snapshot(field_machine["tmp"]) == before
    assert r["read_only"] and r["ready_for_upgrade"] and r["installed_product"]["version"] == "0.4.8"
    assert r["previous_msi"]["selected"] == field_machine["files"]["0.4.8"] and r["upgrade_state"] == "none"
    json.dumps(r, default=str)


def test_diagnose_explains_failures(field_machine, tmp_path):
    r = upgrade_entry.diagnose(str(tmp_path), None, ops=FakeWinOps(FakeDll(enum_error=1610)))
    assert not r["ready_for_upgrade"] and "MsiEnumRelatedProductsW" in r["errors"][0] and "1610" in r["errors"][0]
    r = upgrade_entry.diagnose(str(tmp_path), field_machine["files"]["0.2.0"],
                               ops=FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"])))
    assert not r["ready_for_upgrade"] and "PREVIOUSMSI" in r["errors"][0]


def test_diagnose_needs_no_elevation_and_is_wired():
    assert "diagnose" not in upgrade_entry.PRIVILEGED_COMMANDS
    src = (WINDOWS / "winbuild" / "upgrade_entry.py").read_text()
    assert src.index('if args.cmd == "diagnose"') < src.index("log = _logger(data_root)")
    spec = (WINDOWS / "winbuild" / "roofspan-upgrade.spec").read_text()
    assert '"upgrade.msiapi"' in spec and '"upgrade.previous_msi"' in spec


def test_standalone_powershell_diagnostic_uses_property_access_and_parses():
    import shutil
    import subprocess
    p = WINDOWS / "installer" / "scripts" / "Get-RoofSpanUpgradeDiagnostic.ps1"
    s = p.read_text()
    assert 'Get-Prop $wi "RelatedProducts"' in s and 'Get-Prop $wi "ProductInfo"' in s and 'Get-Prop $rec "StringData"' in s
    assert 'Call $wi "RelatedProducts"' not in s and 'Call $wi "ProductInfo"' not in s
    for verb in ("Remove-Item", "Set-ItemProperty", "msiexec", "Stop-Service", "New-Item"):
        assert verb not in s
    pwsh = shutil.which("pwsh") or ("/root/pwsh/pwsh" if os.path.exists("/root/pwsh/pwsh") else None)
    if pwsh:
        out = subprocess.run([pwsh, "-NoProfile", "-Command",
                              f"$e=$null; [System.Management.Automation.Language.Parser]::ParseFile('{p}',[ref]$null,[ref]$e) | Out-Null; $e.Count"],
                             capture_output=True, text=True, timeout=60)
        assert out.stdout.strip() == "0", out.stdout + out.stderr


def test_later_rolled_back_attempt_does_not_block_real_uninstall_of_completed_version(tmp_path):
    root = _state(tmp_path, state="ROLLED_BACK", target_version="9.9.9")
    ops = RecordingOps({"product_code": "{NEW}", "version": build_identity.VERSION}, coordinated=build_identity.VERSION)
    assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ("msiexec", "/x") in ops.calls


def test_own_failed_run_never_removed_even_if_registry_says_completed(tmp_path):
    for state in ("ROLLED_BACK", "FAILED"):
        root = _state(tmp_path, state=state, target_version=build_identity.VERSION)
        ops = RecordingOps({"product_code": PRODUCT, "version": build_identity.VERSION}, coordinated=build_identity.VERSION)
        assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ("msiexec", "/x") not in ops.calls
    root = _state(tmp_path, state="FAILED", target_version="9.9.9")
    ops = RecordingOps({"product_code": PRODUCT, "version": build_identity.VERSION}, coordinated=build_identity.VERSION)
    assert upgrade_entry.uninstall(ops, root, LOG) == 0 and ("msiexec", "/x") not in ops.calls


def test_unreadable_cache_folder_does_not_hide_valid_candidate(field_machine, monkeypatch):
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    prev = ops.installed_product()
    real = os.listdir
    def listdir(p):
        if str(p).endswith("RoofSpanOfficeMsi-0.1.0"):
            raise PermissionError(13, "denied")
        return real(p)
    monkeypatch.setattr(os, "listdir", listdir)
    assert previous_msi.select(ops, prev, None)[0] == field_machine["files"]["0.4.8"]


def test_real_uninstall_stops_dependents_first_before_msiexec(tmp_path):
    root = _state(tmp_path, state="COMPLETE", target_version=build_identity.VERSION)
    ops = RecordingOps({"product_code": "{NEW}", "version": build_identity.VERSION})
    assert upgrade_entry.uninstall(ops, root, LOG) == 0
    stops = [c[1] for c in ops.calls if c[0] == "stop"]
    assert stops == ["RoofSpanUpdateService", "RoofSpanRelayConnector", "RoofSpanBackend"]
    assert ops.calls.index(("msiexec", "/x")) > ops.calls.index(("stop", "RoofSpanBackend"))
