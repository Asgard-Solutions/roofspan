"""Independent review (iteration 149) of upgrade/svcctl.py, winops service wrappers, coordinator service flow and
diagnose service readiness. Windows SCM is SIMULATED with a fake (Linux) - not Windows confirmation."""
import sys
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
if str(WINDOWS) not in sys.path:
    sys.path.insert(0, str(WINDOWS))

from upgrade import svcctl as S  # noqa: E402
from upgrade import winops  # noqa: E402
from test_upgrade_service_control import EXE, Clock, office  # noqa: E402


# --- svcctl: safety of forced termination ---
def test_lingering_postgres_image_never_terminated_even_if_pid_matches():
    clock = Clock()
    scm, ctl = office(clock)
    for n in ("RoofSpanUpdateService", "RoofSpanRelayConnector"):
        ctl.stop(n)
    pg = r"C:\Program Files\RoofSpan Office\pgsql\bin\postgres.exe"
    scm.processes[200], scm.images[200] = True, pg   # pid reused by postgres
    with pytest.raises(S.ServiceControlError):
        ctl.stop("RoofSpanBackend", expected_exe=EXE)
    assert scm.terminated == []


def test_no_termination_when_service_never_reached_stopped():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"script": [S.STOP_PENDING] * 1000})
    scm.processes[400], scm.images[400] = True, EXE
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService", timeout=30, expected_exe=EXE)
    assert scm.terminated == [] and e.value.record["outcome"] == "timeout"


def test_case_insensitive_image_match_terminates_only_same_pid():
    clock = Clock()
    scm, ctl = office(clock)
    scm.processes[400], scm.images[400] = True, EXE.upper()
    scm.processes[999] = True
    # os.path.normcase is identity on Linux -> upper-case image is NOT matched here (Windows would match)
    with pytest.raises(S.ServiceControlError):
        ctl.stop("RoofSpanUpdateService", expected_exe=EXE)
    assert scm.terminated == []


def test_dependents_check_rejects_unknown_third_party_dependent_without_control():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanRelayConnector={"state": S.STOPPED})
    scm.s["ThirdPartyAgent"] = {"state": S.RUNNING, "pid": 777, "deps": ["RoofSpanBackend"]}
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanBackend")
    assert e.value.code == 1051 and "ThirdPartyAgent" in str(e.value)
    assert scm.calls == [] and scm.s["ThirdPartyAgent"]["state"] == S.RUNNING


def test_open_access_denied_on_stop_raises_not_treated_as_missing():
    clock = Clock()
    scm, ctl = office(clock)
    scm.errors[("open", "RoofSpanBackend")] = S.ERROR_ACCESS_DENIED
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanBackend")
    assert e.value.code == 5


def test_dependents_enum_failure_raises():
    clock = Clock()
    scm, ctl = office(clock)

    def boom(h):
        raise S.Win32Failure(5)
    scm.active_dependents = boom
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService")
    assert "list dependent services" in str(e.value) and scm.calls == []


def test_stop_start_pending_forever_is_bounded_and_rejected():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"state": S.START_PENDING, "start_script": [S.START_PENDING] * 10000})
    orig = scm.control_stop

    def cs(h):
        scm.calls.append(("stop", h))
        raise S.Win32Failure(S.ERROR_SERVICE_CANNOT_ACCEPT_CTRL)
    scm.control_stop = cs
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService", timeout=60)
    assert e.value.code == 1061 and 60 <= clock.t <= 62
    del orig


def test_start_fast_failure_without_visible_start_pending_fails_fast():
    """StartService accepted, service dies before the first poll (STOPPED, exit code set) -> detected at once."""
    clock = Clock()
    scm, ctl = office(clock, RoofSpanBackend={"state": S.STOPPED, "pid": 0, "start_script": [S.STOPPED] * 10000,
                                              "w32": 1066, "sec": 1})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanBackend", timeout=180)
    assert "stopped during start" in str(e.value) and "1066" in str(e.value)
    assert clock.t < 5


# --- winops ---
def test_stop_service_passes_expected_exe_from_image_path(monkeypatch):
    ops = winops.WinOps()
    seen = {}

    class Ctl:
        def stop(self, name, timeout, expected_exe):
            seen.update(name=name, timeout=timeout, exe=expected_exe)
            return {"outcome": "stopped"}
    ops._svc = Ctl()
    monkeypatch.setattr(ops, "service_image_path", lambda n: f'"{EXE}" --service')
    ops.stop_service("RoofSpanBackend")
    assert seen == {"name": "RoofSpanBackend", "timeout": 120, "exe": EXE}
    monkeypatch.setattr(ops, "service_image_path", lambda n: None)
    ops.stop_service("RoofSpanBackend")
    assert seen["exe"] is None


def test_stop_order_never_contains_postgres_or_broker():
    assert winops.PG_SERVICE not in winops.STOP_ORDER and winops.BROKER_SERVICE not in winops.STOP_ORDER
    assert set(winops.STOP_ORDER) == set(winops.SERVICES)


# --- diagnose ---
def _diag(monkeypatch, tmp_path, describe):
    from winbuild import upgrade_entry  # noqa: F401
    import upgrade_entry as ue

    class Ops(winops.WinOps):
        def installed_products(self):
            return []

        def describe_service(self, name):
            return describe(name)
    return ue.diagnose(str(tmp_path), None, ops=Ops())


@pytest.fixture(autouse=True)
def _winbuild_path():
    p = str(WINDOWS / "winbuild")
    if p not in sys.path:
        sys.path.insert(0, p)


def test_diagnose_never_sends_controls_and_broker_absent_is_note(tmp_path, monkeypatch):
    import upgrade_entry as ue
    clock = Clock()
    scm, ctl = office(clock)
    ops = winops.WinOps()
    ops._svc = ctl
    ops.installed_products = lambda: []
    r = ue.diagnose(str(tmp_path), None, ops=ops)
    assert scm.calls == [] and r["service_configuration_ok"] is True and r["ready_for_upgrade"] is False
    assert any("RoofSpanUpdateBroker" in n for n in r.get("notes", []))
    assert not any("Broker" in e for e in r["errors"])
    assert list(tmp_path.rglob("*")) == []


def test_diagnose_broker_access_denied_reported_as_query_failure(tmp_path, monkeypatch):
    """Observation: a describe failure (e.g. access denied) for the broker is reported as 'not installed'."""
    import upgrade_entry as ue
    clock = Clock()
    scm, ctl = office(clock)
    scm.s["RoofSpanUpdateBroker"] = {"state": S.STOPPED, "pid": 0}
    scm.errors[("open", "RoofSpanUpdateBroker")] = S.ERROR_ACCESS_DENIED
    ops = winops.WinOps()
    ops._svc = ctl
    ops.installed_products = lambda: []
    r = ue.diagnose(str(tmp_path), None, ops=ops)
    broker = [s for s in r["services"] if s["service"] == "RoofSpanUpdateBroker"][0]
    assert "error" in broker
    assert any("could not be queried" in n for n in r.get("notes", []))
    assert not any("not installed" in n for n in r.get("notes", []))


def test_diagnose_disabled_service_fails_configuration_check(tmp_path):
    """Observation: service_configuration_ok does not look at start_type/binary path; a disabled service passes."""
    import upgrade_entry as ue
    clock = Clock()
    scm, ctl = office(clock)
    scm.config = lambda h: {"start_type": "disabled", "binary_path": "", "dependencies": [], "account": "x"}
    ops = winops.WinOps()
    ops._svc = ctl
    ops.installed_products = lambda: []
    r = ue.diagnose(str(tmp_path), None, ops=ops)
    assert r["service_configuration_ok"] is False and any("disabled" in e for e in r["errors"])


def test_diagnose_status_query_failure_is_error(tmp_path):
    import upgrade_entry as ue
    clock = Clock()
    scm, ctl = office(clock)
    scm.errors[("query", "RoofSpanBackend")] = S.ERROR_ACCESS_DENIED
    ops = winops.WinOps()
    ops._svc = ctl
    ops.installed_products = lambda: []
    r = ue.diagnose(str(tmp_path), None, ops=ops)
    assert r["service_configuration_ok"] is False and any("RoofSpanBackend" in e for e in r["errors"])
