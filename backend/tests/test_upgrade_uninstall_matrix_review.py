"""Independent review tests (iteration 148): upgrade_entry.uninstall decision matrix incl. CoordinatedVersion,
0.5.0 -> 0.5.1 related-bundle removal, Package Cache root/vanishing folders. SIMULATED on Linux."""
import json
import re
import os
import sys

import pytest

sys.path.insert(0, "/app/windows")
sys.path.insert(0, "/app/windows/winbuild")
sys.path.insert(0, "/app/windows/tests")

import build_identity  # noqa: E402
import upgrade_entry  # noqa: E402
from upgrade import previous_msi  # noqa: E402
from test_upgrade_msi_discovery import FakeDll, FakeWinOps, PRODUCT, make_field_machine  # noqa: E402,F401

@pytest.fixture
def field_machine(tmp_path, monkeypatch):
    return make_field_machine(tmp_path, monkeypatch)


MINE = build_identity.VERSION
LOG = __import__("logging").getLogger("review148")


class Ops:
    def __init__(self, version=MINE, coordinated=None, coord_boom=False, discovery_boom=False):
        self.version, self.coordinated, self.coord_boom, self.discovery_boom = version, coordinated, coord_boom, discovery_boom
        self.calls = []

    def coordinated_version(self):
        self.calls.append("coordinated_version")
        if self.coord_boom:
            raise OSError("registry unavailable")
        return self.coordinated

    def installed_product(self):
        self.calls.append("installed_product")
        if self.discovery_boom:
            raise RuntimeError("MsiEnumRelatedProductsW 1610")
        return {"product_code": "{P}", "version": self.version} if self.version else None

    def msiexec(self, args, log):
        self.calls.append(("msiexec",) + tuple(args))
        return 0


def _root(tmp_path, state=None, raw=None):
    d = tmp_path / "upgrade"
    d.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        (d / "state.json").write_text(raw)
    elif state is not None:
        (d / "state.json").write_text(json.dumps(state))
    return str(tmp_path)


def _removed(ops):
    return any(isinstance(c, tuple) and c[0] == "msiexec" for c in ops.calls)


# Genuine uninstall after a LATER other-version attempt rolled back / completed-elsewhere is removed
@pytest.mark.parametrize("later_state", ["ROLLED_BACK", "COMPLETE"])
def test_later_other_version_attempt_still_removes_when_registry_and_installed_match(tmp_path, later_state):
    ops = Ops(coordinated=MINE)
    assert upgrade_entry.uninstall(ops, _root(tmp_path, {"state": later_state, "target_version": "0.5.1"}), LOG) == 0
    assert ("msiexec", "/x", "{P}", "ROOFSPAN_COORDINATED=1") in ops.calls


# Never removed: every unsafe combination
@pytest.mark.parametrize("state,ops_kw", [
    ({"state": "ROLLED_BACK", "target_version": MINE}, {"coordinated": MINE}),
    ({"state": "FAILED", "target_version": MINE}, {"coordinated": MINE}),
    ({"state": "PREFLIGHT", "target_version": MINE}, {"coordinated": MINE}),
    ({"state": "INSTALLING", "target_version": MINE}, {"coordinated": MINE}),
    ({"state": "FAILED", "target_version": "0.5.1"}, {"coordinated": MINE}),
    ({"state": "PREFLIGHT", "target_version": "0.5.1"}, {"coordinated": MINE}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coordinated": "0.4.8"}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coordinated": None}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coordinated": MINE, "version": "0.4.8"}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coordinated": MINE, "version": None}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coordinated": MINE, "discovery_boom": True}),
    ({"state": "ROLLED_BACK", "target_version": "0.5.1"}, {"coord_boom": True}),
    ({"state": "COMPLETE", "target_version": MINE}, {"version": "0.4.8"}),
    ({"state": "COMPLETE", "target_version": MINE}, {"discovery_boom": True}),
])
def test_never_removes(tmp_path, state, ops_kw):
    ops = Ops(**ops_kw)
    assert upgrade_entry.uninstall(ops, _root(tmp_path, state), LOG) == 0
    assert not _removed(ops)


@pytest.mark.parametrize("raw", [None, "{not json", "[]"])
def test_missing_or_corrupt_state_never_removes(tmp_path, raw):
    ops = Ops(coordinated=MINE)
    root = _root(tmp_path, raw=raw) if raw is not None else str(tmp_path)
    try:
        rc = upgrade_entry.uninstall(ops, root, LOG)
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"uninstall crashed on state {raw!r}: {e!r}")
    assert rc == 0 and not _removed(ops)


# 0.5.0 -> 0.5.1 related-bundle removal: 0.5.1 COMPLETE wrote CoordinatedVersion 0.5.1
def test_related_bundle_removal_after_newer_complete_removes_nothing(tmp_path):
    ops = Ops(version="0.5.1", coordinated="0.5.1")
    assert upgrade_entry.uninstall(ops, _root(tmp_path, {"state": "COMPLETE", "target_version": "0.5.1"}), LOG) == 0
    assert not _removed(ops) and "installed_product" not in ops.calls


# Package Cache root unreadable: registered InstallSource still selected
def test_unreadable_cache_root_still_selects_install_source(field_machine, monkeypatch):
    real = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p: (_ for _ in ()).throw(PermissionError(13, "denied"))
                        if str(p).endswith("Package Cache") else real(p))
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    assert previous_msi.select(ops, ops.installed_product(), None)[0] == field_machine["files"]["0.4.8"]


# A folder that vanishes between listdir(root) and listdir(folder) is skipped
def test_vanishing_cache_folder_is_skipped(field_machine, monkeypatch):
    cache = field_machine["tmp"] / "ProgramData" / "Package Cache"
    real = os.listdir

    def listdir(p):
        out = real(p)
        if str(p).endswith("Package Cache"):
            out = out + ["{GONE}v9"]
        return out
    monkeypatch.setattr(os, "listdir", listdir)
    monkeypatch.setattr(os.path, "isdir", lambda p, _r=os.path.isdir: True if "{GONE}" in str(p) else _r(p))
    ops = FakeWinOps(FakeDll(field_machine["products"], field_machine["dbs"]))
    assert previous_msi.select(ops, ops.installed_product(), None)[0] == field_machine["files"]["0.4.8"]
    assert cache.exists()


def test_spec_has_no_win32com():
    s = open("/app/windows/winbuild/roofspan-upgrade.spec").read()
    assert "win32com" not in s
    for f in ("/app/windows/winbuild/upgrade_entry.py", "/app/windows/upgrade/winops.py",
              "/app/windows/upgrade/msiapi.py", "/app/windows/upgrade/previous_msi.py"):
        src = open(f).read()
        assert not re.search(r"^\s*(import win32com|from win32com)", src, re.M), f
