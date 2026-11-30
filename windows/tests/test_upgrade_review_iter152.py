"""Iteration 152 review: remaining gaps of the state-directory privilege boundary (no PostgreSQL needed).

Tests marked xfail(strict=True) document open defects: they flip to XPASS (= failure) once fixed, so the mark
must then be removed. Windows ACL behavior is simulated (owner_trusted / protect_directory are faked).
"""
import json
import os
import sys
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
for p in (str(WINDOWS), str(WINDOWS / "winbuild")):
    if p not in sys.path:
        sys.path.insert(0, p)

from upgrade import coordinator as co  # noqa: E402
from test_upgrade_review_iter151 import MiniOps, _coord  # noqa: E402


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(co.time, "sleep", lambda s: None)


# --- _health(new=False): relay the owner keeps stopped ----------------------------------------------------------
def test_abort_with_owner_stopped_relay_rolls_back_not_failed(tmp_path):
    ops = MiniOps()
    ops.services["RoofSpanRelayConnector"] = "stopped"
    (tmp_path / "new.msi").write_bytes(b"x")
    c = _coord(tmp_path, ops)
    c.st = {"attempt_id": "a1", "state": "BACKING_UP", "services_before": {
        "RoofSpanBackend": "running", "RoofSpanRelayConnector": "stopped", "RoofSpanUpdateService": "running"}}
    os.makedirs(c.store.root, exist_ok=True)
    c._abort_before_change(co.UpgradeError("x"))
    assert ("start", "RoofSpanRelayConnector") not in ops.calls
    assert c.st["state"] == "ROLLED_BACK", c.st.get("recovery_error")


# --- _untrusted_tree: os.walk swallows errors ---------------------------------------------------------------------
def test_unlistable_planted_folder_is_not_trusted(tmp_path, monkeypatch):
    ops = MiniOps()
    ops.owner_trusted = lambda p: False      # planted by a standard user
    c = _coord(tmp_path, ops)
    up = tmp_path / "data" / "upgrade"
    up.mkdir(parents=True)
    real = os.scandir

    def scandir(p="."):
        if os.path.abspath(p) == str(up):
            raise PermissionError(13, "Access is denied", str(p))
        return real(p)
    monkeypatch.setattr(os, "scandir", scandir)
    assert c._untrusted_tree(str(up)) is not None


def test_planted_regular_file_named_upgrade_fails_closed(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "upgrade").write_text("x")
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert (tmp_path / "data" / "upgrade").is_dir()
    assert any(n.startswith("upgrade.untrusted-") for n in os.listdir(tmp_path / "data"))


# --- legitimate pre-existing state tree is kept -------------------------------------------------------------------
def test_trusted_preexisting_state_tree_is_not_quarantined(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    data = tmp_path / "data"
    (data / "upgrade" / "bin").mkdir(parents=True)
    (data / "upgrade" / "journal.log").write_text('{"old": 1}\n')
    (data / "upgrade" / "state.json").write_text(json.dumps({"attempt_id": "old", "state": "COMPLETE"}))
    (data / "upgrade-backups" / "old").mkdir(parents=True)
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert not [n for n in os.listdir(data) if ".untrusted-" in n]
    lines = (data / "upgrade" / "journal.log").read_text().splitlines()
    assert lines[0] == '{"old": 1}' and len(lines) > 1, "journal.log must be appended, not replaced"


def test_hardlinked_file_in_state_tree_is_quarantined(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    data = tmp_path / "data"
    (data / "upgrade").mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("v")
    os.link(victim, data / "upgrade" / "journal.log")
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert victim.read_text() == "v"
    assert [n for n in os.listdir(data) if n.startswith("upgrade.untrusted-")]


def test_symlink_inside_backups_tree_is_quarantined_without_following(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    data = tmp_path / "data"
    (data / "upgrade-backups").mkdir(parents=True)
    target = tmp_path / "sys"
    target.mkdir()
    (target / "keep.txt").write_text("k")
    os.symlink(target, data / "upgrade-backups" / "a1")
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert [n for n in os.listdir(data) if n.startswith("upgrade-backups.untrusted-")]
    assert os.listdir(target) == ["keep.txt"]


# --- run() after a failed/refused recovery -------------------------------------------------------------------------
def test_run_stops_when_interrupted_attempt_cannot_be_recovered(tmp_path):
    ops = MiniOps(new_version="9.9.9")
    data = tmp_path / "data"
    (data / "upgrade").mkdir(parents=True)
    (data / "upgrade" / "state.json").write_text(json.dumps(
        {"attempt_id": "old", "state": "MIGRATING", "backup_dir": "/elsewhere"}))   # -> UNTRUSTED
    c = _coord(tmp_path, ops)
    c.run(str(tmp_path / "new.msi"), "0.5.0")
    assert json.load(open(data / "upgrade" / "state.json"))["attempt_id"] == "old"


# --- _state_paths_ok coverage --------------------------------------------------------------------------------------
def test_state_paths_ok_rejects_database_file_and_bin_dir_outside(tmp_path):
    c = _coord(tmp_path, MiniOps())
    bdir = os.path.join(c.data_root, "upgrade-backups", "a1")
    st = {"attempt_id": "a1", "backup_dir": bdir, "files": [],
          "databases": [{"name": "roofspan", "file": str(tmp_path / "attacker.dump")}],
          "pg": {"bin_dir": str(tmp_path / "attacker-bin")}}
    assert c._state_paths_ok(st) is not None


# --- check-then-create race ------------------------------------------------------------------------------------------
def test_folder_planted_between_check_and_create_is_not_adopted(tmp_path, monkeypatch):
    ops = MiniOps()
    owners = {}
    ops.owner_trusted = lambda p: owners.get(os.path.abspath(p), True)
    c = _coord(tmp_path, ops)
    (tmp_path / "data").mkdir()
    up = tmp_path / "data" / "upgrade"
    target = tmp_path / "elsewhere"
    target.mkdir()
    real = os.makedirs

    def makedirs(p, *a, **k):
        if os.path.abspath(p) == str(up) and not up.exists():   # the standard user wins the race
            up.mkdir()
            os.symlink(target, up / "bin")
            owners[str(up)] = owners[str(up / "bin")] = False
        return real(p, *a, **k)
    monkeypatch.setattr(os, "makedirs", makedirs)
    refused = False
    try:
        c._secure_state_dirs()
    except co.UpgradeError:
        refused = True   # a racer that keeps winning is refused (fail closed), never adopted
    assert refused or not os.path.islink(up / "bin"), "planted link adopted inside the protected state folder"
