"""Iteration 151 review: privilege boundary of the upgrade coordinator's state directory (no PostgreSQL needed).

Tests marked xfail(strict=True) document open defects: they flip to XPASS (= failure) once fixed, so the mark
must then be removed. Windows ACL behavior itself is simulated (owner_trusted / protect_directory are faked).
"""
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

from upgrade import coordinator as co  # noqa: E402
from upgrade.coordinator import Coordinator, StateStore  # noqa: E402

UPGRADE_CODE = "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}"


class MiniOps:
    """Just enough of WinOps for PREFLIGHT-abort and resume paths (records call order)."""

    def __init__(self, services=None, new_version="0.5.0"):
        self.calls = []
        self.services = services or {"RoofSpanPostgreSQL": "running", "RoofSpanBackend": "running",
                                     "RoofSpanRelayConnector": "running", "RoofSpanUpdateService": "running"}
        self.new_version = new_version
        self.installed = {"product_code": "{NEW}", "version": "0.5.0"}

    def owner_trusted(self, path):
        self.calls.append(("owner_trusted", os.path.basename(path)))
        return True   # e.g. a hard link to an Administrators-owned, Users-writable file elsewhere in ProgramData

    def protect_directory(self, path):
        self.calls.append(("protect", os.path.basename(path)))
        os.makedirs(path, exist_ok=True)

    def msi_properties(self, path):
        return {"ProductVersion": self.new_version, "UpgradeCode": UPGRADE_CODE}

    def service_status(self, n):
        return self.services.get(n)

    def start_service(self, n):
        self.calls.append(("start", n))
        self.services[n] = "running"
        return {"service": n, "requested": "start", "outcome": "started"}

    def stop_service(self, n):
        self.calls.append(("stop", n))
        self.services[n] = "stopped"
        return {"service": n, "requested": "stop", "outcome": "stopped", "initial": "running"}

    def http_get(self, url, timeout=10):
        if url.endswith("/api/version"):
            return 200, json.dumps({"version": "0.4.8"})
        return 200, '<div id="root"></div>'

    def installed_product(self):
        return dict(self.installed) if self.installed else None

    def msiexec(self, args, log):
        self.calls.append(tuple(args[:2]))
        self.installed = {"product_code": "{PREV}", "version": "0.4.8"} if args[0] == "/i" else None
        return 0

    def apply_sddl(self, path, sddl):
        pass

    def remove_recovery_task(self):
        self.calls.append(("remove_task",))

    def restore_failure_actions(self, n, saved):
        return "restored"


def _coord(tmp_path, ops):
    log = logging.getLogger(f"iter151-{id(ops)}")
    return Coordinator(ops, str(tmp_path / "data"), str(tmp_path / "install"), log)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(co.time, "sleep", lambda s: None)


# --- state directory protection order -----------------------------------------------------------------------
def test_state_dir_is_protected_before_first_state_write(tmp_path):
    ops = MiniOps(new_version="9.9.9")   # PREFLIGHT fails on the MSI identity -> abort
    (tmp_path / "new.msi").write_bytes(b"x")
    c = _coord(tmp_path, ops)
    seen = []
    real_save = c.store.save

    def save(st, note=""):
        seen.append(("save", ("protect", "upgrade") in ops.calls))
        real_save(st, note)
    c.store.save = save
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert seen and seen[0] == ("save", True), "first state.json write happened in an unprotected directory"


def test_state_save_never_reuses_a_planted_tmp_file(tmp_path):
    store = StateStore(str(tmp_path / "upgrade"))
    os.makedirs(store.root)
    planted = Path(store.path + ".tmp")
    planted.write_text("planted")
    with open(planted, encoding="utf-8") as user_handle:   # a handle the planting user kept open
        store.save({"attempt_id": "a", "state": "PREFLIGHT"})
        assert user_handle.read() == "planted"
    assert json.load(open(store.path))["attempt_id"] == "a"


# --- resume trusts every path inside state.json -------------------------------------------------------------
def _hostile_state(tmp_path, outside):
    """A non-terminal state whose paths all point OUTSIDE data_root (what a planted file would contain)."""
    bdir = outside / "bk"
    bdir.mkdir(parents=True)
    (bdir / "manifest.json").write_text(json.dumps({"attempt_id": "x1", "verified": True}))
    payload = outside / "payload.bin"
    payload.write_bytes(b"attacker")
    from upgrade.pgops import sha256_file
    target = outside / "victim" / "System32-file.dll"
    evil_msi = outside / "evil.msi"
    evil_msi.write_bytes(b"msi")
    st = {"attempt_id": "x1", "state": "MIGRATING", "backup_verified": True, "backup_dir": str(bdir),
          "databases": [], "files": [{"path": str(target), "backup": str(payload), "sha256": sha256_file(str(payload))}],
          "previous": {"version": "0.4.8", "build_sha": "unknown", "msi": str(evil_msi),
                       "msi_sha256": sha256_file(str(evil_msi)), "msi_source": str(evil_msi)},
          "pg": {"bin_dir": "x", "superuser": False, "business_db": "roofspan"}}
    up = tmp_path / "data" / "upgrade"
    up.mkdir(parents=True, exist_ok=True)
    (up / "state.json").write_text(json.dumps(st))
    return target, evil_msi


def test_resume_refuses_state_paths_outside_data_root(tmp_path, monkeypatch):
    outside = tmp_path / "attacker"
    target, evil_msi = _hostile_state(tmp_path, outside)
    ops = MiniOps()
    c = _coord(tmp_path, ops)

    class _NoPg:   # a real machine has PostgreSQL running; the hostile state lists no databases
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(Coordinator, "_pg", lambda self: _NoPg())
    c.resume()
    assert not target.exists(), "SYSTEM wrote attacker bytes to a path chosen by state.json"
    assert ("/i", str(evil_msi)) not in ops.calls, "SYSTEM ran msiexec /i on a package chosen by state.json"


# --- iteration_150 item: abort must not start a relay this attempt never stopped -----------------------------
def test_early_preflight_abort_leaves_owner_stopped_relay_alone(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    ops.services["RoofSpanRelayConnector"] = "stopped"   # owner keeps the relay off (or Disabled -> 1058 -> FAILED)
    (tmp_path / "new.msi").write_bytes(b"x")
    c = _coord(tmp_path, ops)
    state = c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert ("start", "RoofSpanRelayConnector") not in ops.calls, f"relay started by an attempt that never stopped it ({state})"


def test_early_preflight_abort_on_msi_identity_mismatch_rolls_back_without_any_stop(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    (tmp_path / "new.msi").write_bytes(b"x")
    c = _coord(tmp_path, ops)
    assert c.run(str(tmp_path / "new.msi"), "0.5.0") == "ROLLED_BACK"
    assert not [x for x in ops.calls if x[0] == "stop"]
    assert "ProductVersion 9.9.9" in c.st["error"]


def test_planted_upgrade_folder_is_moved_aside_and_never_read(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    data = tmp_path / "data"
    data.mkdir()
    up = data / "upgrade"
    up.mkdir()
    (up / "state.json").write_text('{"attempt_id": "x", "state": "INSTALLING"}')
    (up / "PLANTED").write_text("")
    ops.owner_trusted = lambda p: not (os.path.basename(p) == "PLANTED" or os.path.exists(os.path.join(p, "PLANTED")))
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert any(n.startswith("upgrade.untrusted-") for n in os.listdir(data))
    assert json.load(open(up / "state.json"))["attempt_id"] != "x"


def test_symlinked_upgrade_folder_is_not_followed(tmp_path):
    target = tmp_path / "system"
    target.mkdir()
    (tmp_path / "data").mkdir()
    os.symlink(target, tmp_path / "data" / "upgrade")
    c = _coord(tmp_path, MiniOps(new_version="9.9.9"))
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert os.listdir(target) == [] and not os.path.islink(tmp_path / "data" / "upgrade")
