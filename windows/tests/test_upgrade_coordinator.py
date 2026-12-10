"""Transactional upgrade coordinator against a REAL disposable PostgreSQL cluster (Linux CI / dev).

Windows-native operations (services, msiexec, ACLs, scheduled task) are faked here and exercised for real by
the `transactional-upgrade` Windows job. Requires ROOFSPAN_UPGRADE_TEST_PG="host:port:superpassword" pointing
at a DISPOSABLE cluster: databases roofspan / roofspan_control_plane are dropped and recreated.
"""
import json
import logging
import os
import shutil
import sys
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
for p in (str(WINDOWS), str(WINDOWS / "winbuild")):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_identity
from upgrade import coordinator as co
from upgrade.coordinator import Coordinator

PG = os.environ.get("ROOFSPAN_UPGRADE_TEST_PG", "")
pytestmark = pytest.mark.skipif(not PG or not shutil.which("pg_dump"), reason="needs a disposable PostgreSQL")
APP_PW = "App:Pw@ss%w0rd/9"
PREV, NEW = "0.4.8", "0.4.9"


def _host():
    h, port, pw = PG.split(":", 2)
    return h, int(port), pw


def _cx(db, user="postgres", pw=None):
    import psycopg
    h, port, spw = _host()
    return psycopg.connect(host=h, port=port, user=user, password=pw or spw, dbname=db, autocommit=True)


def _seed(legacy: bool):
    with _cx("postgres") as c:
        for d in ("roofspan", "roofspan_control_plane"):
            c.execute(f"DROP DATABASE IF EXISTS {d} WITH (FORCE)")
        for (name,) in c.execute("SELECT datname FROM pg_database WHERE datname LIKE 'roofspan_%%' "
                                 "OR datname LIKE 'rs_verify_%%'").fetchall():
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute("DROP ROLE IF EXISTS roofspan")
        c.execute(f"CREATE ROLE roofspan LOGIN PASSWORD '{APP_PW}' NOCREATEDB NOSUPERUSER")
        c.execute("CREATE DATABASE roofspan OWNER roofspan")
        if not legacy:
            c.execute("CREATE DATABASE roofspan_control_plane OWNER roofspan")
    with _cx("roofspan") as c:
        c.execute("ALTER SCHEMA public OWNER TO roofspan")
    with _cx("roofspan", "roofspan", APP_PW) as c:
        c.execute("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
        c.execute("INSERT INTO alembic_version VALUES ('rev_old')")
        c.execute("CREATE TABLE customers (id serial PRIMARY KEY, name text, note text)")
        c.execute("INSERT INTO customers (name, note) SELECT 'sentinel-' || g, E'line1\\nline2\\ttab' "
                  "FROM generate_series(1, 250) g")
        if legacy:
            c.execute("CREATE SCHEMA roofspan_control_plane")
            c.execute("CREATE TABLE roofspan_control_plane.alembic_version (version_num varchar(32) PRIMARY KEY)")
            c.execute("INSERT INTO roofspan_control_plane.alembic_version VALUES ('cp_old')")
            c.execute("CREATE TABLE roofspan_control_plane.installations (id int PRIMARY KEY)")
            c.execute("INSERT INTO roofspan_control_plane.installations VALUES (1), (2)")
    if not legacy:
        with _cx("roofspan_control_plane") as c:
            c.execute("ALTER SCHEMA public OWNER TO roofspan")
        with _cx("roofspan_control_plane", "roofspan", APP_PW) as c:
            c.execute("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
            c.execute("INSERT INTO alembic_version VALUES ('cp_old')")
            c.execute("CREATE TABLE installations (id int PRIMARY KEY)")
            c.execute("INSERT INTO installations VALUES (1)")


def _snapshot():
    with _cx("roofspan") as c:
        rev = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        rows = c.execute("SELECT id, name, note FROM customers ORDER BY id").fetchall()
        tables = sorted(r[0] for r in c.execute(
            "SELECT table_schema||'.'||table_name FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog','information_schema')"))
    return rev, rows, tables


# Installed dependencies (RoofSpan.wxs; confirmed on the 0.4.8 machine with `sc qc` / `sc enumdepend`).
DEPENDS_ON = {"RoofSpanBackend": ("RoofSpanPostgreSQL",), "RoofSpanRelayConnector": ("RoofSpanBackend",)}


def _msi_calls(ops):
    return [x for x in ops.calls if isinstance(x, list)]


class FakeOps:
    def __init__(self, root: Path, fail: dict):
        self.root, self.fail = root, fail
        self.services = {"RoofSpanPostgreSQL": "running", "RoofSpanBackend": "running",
                         "RoofSpanRelayConnector": "running", "RoofSpanUpdateService": "running"}
        self.installed = {"product_code": "{PREV}", "version": PREV}
        self.calls, self.tasks = [], set()
        self.bindir = Path(shutil.which("pg_dump")).parent   # the real tools (with their DLLs on Windows)
        self.prev_msi = root / "Package Cache" / "RoofSpanOffice-0.4.8.msi"
        self.prev_msi.parent.mkdir()
        self.prev_msi.write_bytes(b"previous msi with cab")

    def service_status(self, n):
        return self.services.get(n)

    def service_image_path(self, n):
        return f'"{self.bindir}/pg_ctl.exe" runservice -N "{n}" -D "C:\\data"'

    def stop_service(self, n):
        self.calls.append(("stop", n))
        if self.fail.get("stop") == n:
            from upgrade.svcctl import ServiceControlError
            raise ServiceControlError(n, "stop", None, "still stop_pending after 120s", {"service": n, "outcome": "timeout"})
        running_dependents = [d for d, parents in DEPENDS_ON.items() if n in parents and self.services.get(d) == "running"]
        if running_dependents:   # real SCM rule: refused, nothing stops
            from upgrade.svcctl import ERROR_DEPENDENT_SERVICES_RUNNING, ServiceControlError
            raise ServiceControlError(n, "stop", ERROR_DEPENDENT_SERVICES_RUNNING, f"stop {', '.join(running_dependents)} first")
        if n in self.services:
            self.services[n] = "stopped"
        return {"service": n, "requested": "stop", "outcome": "stopped"}

    def service_preflight(self):
        self.calls.append(("service_preflight",))
        return {"problems": [self.fail["preflight"]] if self.fail.get("preflight") else [], "process_snapshot": "ok"}

    def suspend_failure_actions(self, n):
        self.calls.append(("suspend", n))
        return {"ResetPeriod": 86400, "Actions": [[1, 10000]] * 3}

    def restore_failure_actions(self, n, saved):
        self.calls.append(("restore", n))
        return "restored"

    def start_service(self, n):
        self.calls.append(("start", n))
        for parent in DEPENDS_ON.get(n, ()):   # the SCM starts dependencies first (as installed)
            if self.services.get(parent) != "running":
                self.calls.append(("auto-start", parent))
                self.services[parent] = "running"
        self.services[n] = "running"
        if n == "RoofSpanBackend":
            log = self.root / "data" / "logs" / "backend-service.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a") as f:
                f.write(f"backend: build identity licensing_software_version={self.installed['version']}\n")

    def msiexec(self, args, log):
        self.calls.append(args[:2])
        if args[0] == "/i" and args[1].endswith("new.msi"):
            if self.fail.get("msi"):
                return 1603
            self.installed = {"product_code": "{NEW}", "version": NEW}
            if not self.fail.get("no_broker"):
                self.services["RoofSpanUpdateBroker"] = "stopped"   # on-demand service: registered, not running
        elif args[0] == "/x":
            self.installed = None
        elif args[0] == "/i":
            if self.fail.get("quiet_reinstall_fails") and str(args[1]).endswith("previous-quiet.msi"):
                return 1603
            self.installed = {"product_code": "{PREV}", "version": PREV}
        return 0

    def msi_quiet_copy(self, src, dst):
        if self.fail.get("quiet_copy_fails"):
            raise RuntimeError("MsiOpenDatabaseW failed")
        self.quiet_from = src
        shutil.copyfile(src, dst)
        return {"service_starts_removed": ["CtlBackend"], "first_run_launch_disabled": True}

    def installed_product(self):
        return dict(self.installed) if self.installed else None

    def msi_properties(self, path):
        if str(path).endswith("new.msi"):
            return {"ProductCode": "{NEW}", "ProductVersion": self.fail.get("new_msi_version", NEW),
                    "UpgradeCode": "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}"}
        return {"ProductCode": "{PREV}", "ProductVersion": PREV, "UpgradeCode": "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}",
                "embedded_cabinets": ["#cab1.cab"], "external_cabinets": [], "cabinets_present": True}

    def package_cache_candidates(self, product):
        return [str(self.prev_msi)]

    def free_bytes(self, path):
        return self.fail.get("free", 10 ** 12)

    def owner_trusted(self, path):
        return not self.fail.get("untrusted_state")

    def protect_directory(self, path):
        os.makedirs(path, exist_ok=True)

    def file_sddl(self, path):
        return "D:P(A;;FA;;;SY)"

    def apply_sddl(self, path, sddl):
        pass

    def register_recovery_task(self, exe):
        self.tasks.add(exe)

    def remove_recovery_task(self):
        self.tasks.clear()

    def set_coordinated_version(self, v):
        self.coordinated = v

    def http_get(self, url, timeout=10):
        if self.services["RoofSpanBackend"] != "running" or not self.installed:
            return 0, ""
        if url.endswith("/api/version"):
            return 200, json.dumps({"version": self.installed["version"]})
        return 200, '<html><div id="root"></div></html>' if url.endswith("/") else "{}"

    def run_exe(self, args, timeout=0):
        import subprocess
        if "--build-info" in args:
            return subprocess.CompletedProcess(args, 0, json.dumps({"version": PREV, "build_sha": "p" * 40}), "")
        if "--migrate" in args:
            with _cx("roofspan", "roofspan", APP_PW) as c:      # forward schema change on real data
                c.execute("CREATE TABLE new_feature (id int)")
                c.execute("ALTER TABLE customers ADD COLUMN migrated boolean DEFAULT true")
                c.execute("UPDATE alembic_version SET version_num='rev_new'")
            cfg = self.root / "data" / "config" / "roofspan.env"
            cfg.write_text(cfg.read_text() + "NEW_ONLY_SETTING=1\n")
            if self.fail.get("crash_after_migration"):
                raise KeyboardInterrupt("simulated power loss")
            return subprocess.CompletedProcess(args, 1 if self.fail.get("migration") else 0, "", "")
        if "--schema-status" in args:
            return subprocess.CompletedProcess(args, 0, json.dumps(
                {"business": {"current": "rev_new", "heads": ["rev_new"]},
                 "control_plane": {"current": "cp_old", "heads": ["cp_old"]}}), "")
        raise AssertionError(args)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    def make(legacy=False, **fail):
        _seed(legacy)
        h, port, spw = _host()
        data = tmp_path / "data"
        (data / "config").mkdir(parents=True)
        (data / "identity").mkdir()
        from urllib.parse import quote
        cfg = (f"DATABASE_URL=postgresql+asyncpg://roofspan:{quote(APP_PW, safe='')}@{h}:{port}/roofspan\n"
               "JWT_SECRET=jwt-sentinel-secret\nSECRETS_ENCRYPTION_KEY=enc-sentinel-key\n")
        (data / "config" / "roofspan.env").write_text(cfg)
        (data / "identity" / "installation.key").write_bytes(b"installation-identity-sentinel")
        if not legacy:
            (data / "identity" / "pg_super.bin").write_bytes(b"dpapi-blob")
        ops = FakeOps(tmp_path, fail)
        (tmp_path / "new.msi").write_bytes(b"new")
        monkeypatch.setattr(build_identity, "FAULT_INJECTION", True)
        for k, v in fail.items():
            if k in ("health", "backup_corrupt"):
                monkeypatch.setenv("ROOFSPAN_UPGRADE_FAULT", k)
        logger = logging.getLogger(f"upgrade-test-{id(ops)}")
        logger.handlers[:] = [logging.FileHandler(tmp_path / "upgrade.log")]
        logger.setLevel(logging.INFO)
        (tmp_path / "roofspan-upgrade.exe").write_bytes(b"exe")
        c = Coordinator(ops, str(data), str(tmp_path / "install"), logger, decrypt_super=lambda p: spw,
                        self_exe=str(tmp_path / "roofspan-upgrade.exe"))
        monkeypatch.setattr(co.time, "sleep", lambda s: None)
        return c, ops, data, cfg
    return make


def _secrets_absent(tmp_path, data):
    _, _, spw = _host()
    blobs = [tmp_path / "upgrade.log"] + list((data / "upgrade").glob("*"))
    for b in blobs:
        if b.is_file():
            text = b.read_text(errors="replace")
            for s in (APP_PW, spw, "jwt-sentinel-secret", "enc-sentinel-key"):
                assert s not in text, f"secret leaked into {b.name}"
    assert not list(data.rglob("pgpass.conf"))


def test_successful_upgrade_preserves_sentinel_data_and_config(env, tmp_path):
    c, ops, data, cfg = env()
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    rev, rows, tables = _snapshot()
    assert rev == "rev_new" and [r[:3] for r in rows] == [r[:3] for r in before[1]]
    assert ops.installed["version"] == NEW and not ops.tasks
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert [h["state"] for h in st["history"]] == ["PREFLIGHT", "BACKING_UP", "BACKUP_VERIFIED", "SERVICES_STOPPED",
                                                  "INSTALLING", "MIGRATING", "STARTING", "HEALTH_CHECKING", "COMPLETE"]
    manifest = json.loads((Path(st["backup_dir"]) / "manifest.json").read_text())
    assert manifest["verified"] is True and manifest["attempt_id"] == st["attempt_id"]
    assert {d["name"] for d in manifest["databases"]} == {"roofspan", "roofspan_control_plane"}
    _secrets_absent(tmp_path, data)


@pytest.mark.parametrize("legacy", [False, True])
def test_forced_migration_failure_restores_schema_data_config_and_version(env, tmp_path, legacy):
    c, ops, data, cfg = env(legacy=legacy, migration=True)
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert _snapshot() == before                                       # schema + data + revision restored
    assert (data / "config" / "roofspan.env").read_text() == cfg       # configuration restored byte-for-byte
    assert ops.installed["version"] == PREV and all(v == "running" for s, v in ops.services.items() if s != "RoofSpanUpdateBroker")
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert st["health_previous"]["api_health"] == "ok" and "RESTORING" in [h["state"] for h in st["history"]]
    with _cx("postgres") as cx:
        failed = [r[0] for r in cx.execute("SELECT datname FROM pg_database WHERE datname LIKE '%%_failed_%%'")]
    assert bool(failed) == (not legacy)                                # failed DB kept (renamed), never dropped
    _secrets_absent(tmp_path, data)


def test_unverifiable_backup_stops_before_install_or_migration(env, tmp_path):
    c, ops, data, _ = env(backup_corrupt=True)
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert _msi_calls(ops) == [] and _snapshot() == before and ops.installed["version"] == PREV
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert "not fully readable" in st["error"] or "does not contain every row" in st["error"]
    assert "INSTALLING" not in [h["state"] for h in st["history"]]


def test_insufficient_disk_space_stops_in_preflight(env, tmp_path):
    c, ops, _, _ = env(free=1)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK" and _msi_calls(ops) == []


def test_failed_health_check_triggers_recovery(env, tmp_path):
    c, ops, data, cfg = env(health=True)
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert _snapshot() == before and ops.installed["version"] == PREV


def test_interrupted_upgrade_resumes_into_recovery_idempotently(env, tmp_path):
    c, ops, data, cfg = env(crash_after_migration=True)
    before = _snapshot()
    with pytest.raises(KeyboardInterrupt):
        c.run(str(tmp_path / "new.msi"), NEW)
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert st["state"] == "MIGRATING" and ops.tasks                     # boot recovery task still registered
    first_backup = Path(st["backup_dir"])
    manifest_bytes = (first_backup / "manifest.json").read_bytes()
    assert c.resume() == "ROLLED_BACK" and _snapshot() == before
    assert c.resume() == "ROLLED_BACK"                                  # second resume is a no-op
    ops.fail.pop("crash_after_migration")
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"          # later attempt: new backup folder
    assert (first_backup / "manifest.json").read_bytes() == manifest_bytes


def test_missing_update_broker_after_install_triggers_recovery(env, tmp_path):
    c, ops, data, cfg = env(no_broker=True)
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert "RoofSpanUpdateBroker" in c.st["error"]
    assert _snapshot() == before and ops.installed["version"] == PREV


def test_successful_upgrade_checks_update_broker(env, tmp_path):
    c, ops, data, cfg = env()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    assert c.st["health_new"]["update_broker"] == "registered"



def test_services_stop_dependents_first_and_recovery_actions_restored(env, tmp_path):
    c, ops, data, cfg = env()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    stops = [x[1] for x in ops.calls if isinstance(x, tuple) and x[0] == "stop"][:3]
    assert stops == ["RoofSpanUpdateService", "RoofSpanRelayConnector", "RoofSpanBackend"]
    first_stop = ops.calls.index(("stop", "RoofSpanUpdateService"))
    assert all(ops.calls.index(("suspend", s)) < first_stop for s in ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService"))
    assert ("restore", "RoofSpanBackend") in ops.calls and len(c.st["service_control"]) >= 6
    assert ops.services["RoofSpanPostgreSQL"] == "running"


def test_backend_stop_timeout_aborts_before_any_change(env, tmp_path):
    c, ops, data, cfg = env(stop="RoofSpanBackend")
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert "RoofSpanBackend" in c.st["error"] and "stop_pending" in c.st["error"]
    assert not any(isinstance(x, list) and x[:1] == ["/i"] for x in ops.calls)        # no MSI install
    assert c.st.get("migrated") is None and _snapshot() == before
    assert c.st["service_control"][-1].get("error") or any(r.get("error") for r in c.st["service_control"])
    assert all(ops.services[s] == "running" for s in ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService"))
    assert ("restore", "RoofSpanBackend") in ops.calls


# ---- iteration 149 review: coordinator service-control failure paths ----
from upgrade.svcctl import ERROR_ACCESS_DENIED, ServiceControlError  # noqa: E402


def _installs(ops):
    return [x for x in ops.calls if isinstance(x, list) and x[:1] == ["/i"]]


# First stop (UpdateService) access denied -> nothing changed, previous services healthy, ROLLED_BACK
def test_first_stop_access_denied_rolls_back_without_install(env, tmp_path):
    c, ops, data, cfg = env()
    orig = ops.stop_service

    def stop(n):
        if n == "RoofSpanUpdateService":
            ops.calls.append(("stop", n))
            raise ServiceControlError(n, "stop request", ERROR_ACCESS_DENIED, record={"service": n, "control_result": "error 5"})
        return orig(n)
    ops.stop_service = stop
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert "Windows error 5" in c.st["error"] and _installs(ops) == [] and _snapshot() == before
    rec = c.st["service_control"][0]
    assert rec["service"] == "RoofSpanUpdateService" and rec["control_result"] == "error 5" and "error" in rec
    assert ("stop", "RoofSpanBackend") not in ops.calls          # never reached the backend
    assert not any("--migrate" in str(x) for x in ops.calls)
    assert c.st["failure_actions_restore"] == {s: "restored" for s in
                                               ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService")}
    assert ops.services["RoofSpanPostgreSQL"] == "running"


# Suspension failure is best-effort (warning) and the upgrade proceeds
def test_suspend_failure_is_warning_only(env, tmp_path):
    c, ops, data, cfg = env()

    def bad(n):
        raise ServiceControlError(n, "suspend recovery actions", ERROR_ACCESS_DENIED)
    ops.suspend_failure_actions = bad
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    assert len(c.st["warnings"]) == 3 and c.st.get("failure_actions") == {}


# Stop failed AND previous services cannot be restarted -> FAILED, recovery_error recorded, actions restored
def test_stop_failure_and_restart_failure_is_failed(env, tmp_path):
    c, ops, data, cfg = env(stop="RoofSpanBackend")
    orig = ops.start_service

    def start(n):
        if n == "RoofSpanRelayConnector":
            raise ServiceControlError(n, "start request", 1058)
        return orig(n)
    ops.start_service = start
    assert c.run(str(tmp_path / "new.msi"), NEW) == "FAILED"
    assert "RoofSpanBackend" in c.st["error"] and "1058" in c.st["recovery_error"]
    assert _installs(ops) == [] and "failure_actions_restore" in c.st


# Recovery after install uses STOP_ORDER (dependents first)
def test_recovery_after_install_stops_dependents_first(env, tmp_path):
    c, ops, data, cfg = env(migration=True)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    stops = [x[1] for x in ops.calls if isinstance(x, tuple) and x[0] == "stop"]
    assert stops[3:6] == ["RoofSpanUpdateService", "RoofSpanRelayConnector", "RoofSpanBackend"]
    assert ops.installed["version"] == PREV



def test_old_backend_first_order_is_refused_by_the_dependency_model(env, tmp_path, monkeypatch):
    """Regression for the field failure: with the 0.4.8-era order the strict fake refuses with 1051 and the
    upgrade aborts before any change (Relay Connector kept running, exactly as the field log showed)."""
    import upgrade.coordinator as co
    monkeypatch.setattr(co, "STOP_ORDER", ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService"))
    c, ops, data, cfg = env()
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert "1051" in c.st["error"] and "RoofSpanRelayConnector" in c.st["error"]
    assert _msi_calls(ops) == [] and _snapshot() == before
    assert all(ops.services[s] == "running" for s in ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService"))


def test_no_backend_start_without_postgresql_and_no_relay_without_backend(env, tmp_path):
    c, ops, data, cfg = env()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    assert not [x for x in ops.calls if isinstance(x, tuple) and x[0] == "auto-start"]   # order alone satisfied deps
    starts = [x[1] for x in ops.calls if isinstance(x, tuple) and x[0] == "start"]
    after_install = starts[starts.index("RoofSpanBackend"):]
    assert after_install.index("RoofSpanBackend") < after_install.index("RoofSpanRelayConnector")



def test_service_preflight_problem_stops_before_any_service_is_touched(env, tmp_path):
    c, ops, data, cfg = env(preflight="process snapshot failed (Windows error 5)")
    before = _snapshot()
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK", c.st.get("recovery_error")
    assert "service preflight failed" in c.st["error"]
    assert not [x for x in ops.calls if isinstance(x, tuple) and x[0] == "stop"] and _snapshot() == before


def test_very_early_preflight_failure_is_rolled_back_not_failed(env, tmp_path):
    c, ops, data, cfg = env()
    path = c.config_path
    os.rename(path, path + ".hidden")     # roofspan.env missing -> PREFLIGHT fails before DB settings are read
    try:
        assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK", c.st.get("recovery_error")
        assert "roofspan.env is missing" in c.st["error"] and _msi_calls(ops) == []
    finally:
        os.rename(path + ".hidden", path)



def test_new_msi_with_wrong_version_is_rejected_before_any_stop(env, tmp_path):
    c, ops, data, cfg = env(new_msi_version="0.4.7")
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert "not RoofSpan Office" in c.st["error"]
    assert not [x for x in ops.calls if isinstance(x, tuple) and x[0] == "stop"]


def test_resume_refuses_a_state_file_not_owned_by_system_or_administrators(env, tmp_path):
    c, ops, data, cfg = env(untrusted_state=True)
    c.store.save({"attempt_id": "planted", "state": "RESTORING", "target_version": NEW}, "planted")
    # the untrusted tree is quarantined before anything is read, so there is nothing to resume
    assert c.resume() == "UNTRUSTED" and _msi_calls(ops) == []   # the fake never trusts the re-created folder either
    assert any(n.startswith("upgrade.untrusted-") for n in os.listdir(data))


def test_1618_is_retried_and_3010_is_recorded(env, tmp_path, monkeypatch):
    import upgrade.coordinator as co
    monkeypatch.setattr(co.time, "sleep", lambda s: None)
    c, ops, data, cfg = env()
    real, seen = ops.msiexec, []
    def msiexec(args, log):
        if args[0] == "/i" and str(args[1]).endswith("new.msi"):
            seen.append(1)
            if len(seen) == 1:
                return 1618
            real(args, log)
            return 3010
        return real(args, log)
    ops.msiexec = msiexec
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    assert len(seen) == 2 and c.st["reboot_required"] is True


# ---- iteration 150 review (merged) ----
"""Iteration 150 review: recovery against a real disposable PostgreSQL (Windows ops faked).
- the previous MSI is reinstalled with ROOFSPAN_COORDINATED=1 (no MSI service starts / desktop launch)
- boot-time resume starts RoofSpanPostgreSQL through the SCM before restoring when it is not running yet."""




def _record_msi(ops):
    seen, real = [], ops.msiexec

    def msiexec(args, log):
        seen.append(list(args))
        return real(args, log)
    ops.msiexec = msiexec
    return seen


def test_previous_msi_reinstall_is_coordinated(env, tmp_path):
    c, ops, data, cfg = env(migration=True)
    seen = _record_msi(ops)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    reinstall = [a for a in seen if a[0] == "/i" and not a[1].endswith("new.msi")]
    assert len(reinstall) == 1 and reinstall[0][2:] == ["ROOFSPAN_COORDINATED=1"]
    assert all("ROOFSPAN_COORDINATED=1" in a for a in seen)


def test_boot_resume_starts_postgresql_before_restore(env, tmp_path):
    c, ops, data, cfg = env(crash_after_migration=True)
    before = _snapshot()
    with pytest.raises(KeyboardInterrupt):
        c.run(str(tmp_path / "new.msi"), NEW)
    ops.services["RoofSpanPostgreSQL"] = "pending"           # boot: auto-start still START_PENDING
    ops.calls.clear()
    assert c.resume() == "ROLLED_BACK" and _snapshot() == before
    starts = [x for x in ops.calls if x[:1] == ("start",)]
    assert starts[0] == ("start", "RoofSpanPostgreSQL")
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert any(r.get("service") == "RoofSpanPostgreSQL" and r.get("requested") != "stop"
               for r in st["service_control"]) or starts[0][1] == "RoofSpanPostgreSQL"


def test_boot_resume_postgresql_start_failure_is_failed_with_reason(env, tmp_path):
    c, ops, data, cfg = env(crash_after_migration=True)
    with pytest.raises(KeyboardInterrupt):
        c.run(str(tmp_path / "new.msi"), NEW)
    ops.services["RoofSpanPostgreSQL"] = "stopped"
    real = ops.start_service

    def start(n):
        if n == "RoofSpanPostgreSQL":
            raise RuntimeError("service RoofSpanPostgreSQL: start failed (Windows error 1069)")
        return real(n)
    ops.start_service = start
    assert c.resume() == "FAILED"
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert "RoofSpanPostgreSQL" in st["recovery_error"] and st["backup_verified"] is True


def test_missing_new_msi_is_rejected_in_preflight_before_any_service_stop(env, tmp_path):
    c, ops, data, cfg = env()
    assert c.run(str(tmp_path / "does-not-exist.msi"), NEW) == "ROLLED_BACK"
    assert not [x for x in ops.calls if x[:1] == ("stop",)] and not [x for x in ops.calls if isinstance(x, list)]
    st = json.loads((data / "upgrade" / "state.json").read_text())
    assert "new installer package is missing" in st["error"]


def test_rollback_reinstalls_from_the_original_cached_msi_when_identical(env, tmp_path, monkeypatch):
    c, ops, data, cfg = env(health=True)
    monkeypatch.setenv("ProgramData", str(ops.prev_msi.parent.parent))
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert ops.quiet_from == str(ops.prev_msi) and c.st["reinstall_source"].endswith("previous-quiet.msi")


def test_rollback_uses_the_verified_copy_when_the_cache_changed(env, tmp_path, monkeypatch):
    c, ops, data, cfg = env(health=True)
    real = c._install
    def install():
        ops.prev_msi.write_bytes(b"tampered after backup")
        real()
    monkeypatch.setattr(c, "_install", install)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert ops.quiet_from.endswith("previous.msi")


def test_rollback_never_reinstalls_from_a_source_outside_the_package_cache(env, tmp_path, monkeypatch):
    c, ops, data, cfg = env(health=True)
    monkeypatch.setenv("ProgramData", str(tmp_path / "elsewhere"))
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert ops.quiet_from == c.st["previous"]["msi"]


def test_rollback_reinstalls_previous_version_without_its_own_service_start(env, tmp_path):
    # 0.4.8 ignores ROOFSPAN_COORDINATED: its reinstall must come from the quiet copy (no service start / shell)
    c, ops, data, cfg = env(health=True)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK"
    assert c.st["reinstall_quiet"]["service_starts_removed"] and ops.installed["version"] == PREV
    reinstalls = [a for a in ops.calls if a[0] == "/i" and not str(a[1]).endswith("new.msi")]
    assert len(reinstalls) == 1 and str(reinstalls[0][1]).endswith("previous-quiet.msi")


@pytest.mark.parametrize("flag", ["quiet_copy_fails", "quiet_reinstall_fails"])
def test_rollback_falls_back_to_the_original_package_when_the_quiet_copy_fails(env, tmp_path, flag):
    c, ops, data, cfg = env(health=True, **{flag: True})
    assert c.run(str(tmp_path / "new.msi"), NEW) == "ROLLED_BACK", flag
    assert ops.installed["version"] == PREV and not c.st["reinstall_source"].endswith("previous-quiet.msi")


def test_failed_database_restore_keeps_the_new_version_installed(env, tmp_path, monkeypatch):
    c, ops, data, cfg = env(health=True)

    def boom(pg, d):
        raise co.UpgradeError("restore failed")
    monkeypatch.setattr(c, "_restore_db", boom)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "FAILED"
    assert ops.installed and ops.installed["version"] == NEW   # never left with no Office at all
    assert not any(a[0] == "/x" for a in ops.calls)


def test_service_state_is_saved_before_each_stop(env, tmp_path, monkeypatch):
    c, ops, data, cfg = env()
    seen = {}
    real = ops.stop_service

    def stop(name):
        seen[name] = dict(c.store.load().get("services_before") or {}).get(name)
        return real(name)
    monkeypatch.setattr(ops, "stop_service", stop)
    assert c.run(str(tmp_path / "new.msi"), NEW) == "COMPLETE"
    assert seen and all(v == "running" for v in seen.values()), seen
