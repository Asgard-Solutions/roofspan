"""P0 0.4.8 -> 0.5.0 "service RoofSpanBackend did not stop": SCM-level service control (upgrade/svcctl.py).

A fake Service Control Manager reproduces the documented SCM rules the field failure depends on: a stop
control is refused with ERROR_DEPENDENT_SERVICES_RUNNING (1051) while a dependent service runs, STOP_PENDING
checkpoints/wait hints, error codes 5/1052/1053/1058/1060/1061/1062, PIDs, failure actions and a process
that lingers after STOPPED. SIMULATED on Linux - not Windows confirmation.
"""
import sys
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
if str(WINDOWS) not in sys.path:
    sys.path.insert(0, str(WINDOWS))

from upgrade import svcctl as S  # noqa: E402
from upgrade.winops import SERVICES, STOP_ORDER, WinOps  # noqa: E402

EXE = r"C:\Program Files\RoofSpan Office\services\backend\roofspan-backend.exe"


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeScm:
    """services: name -> dict(state, pid, deps=[names this service depends on], script=[...states after stop])."""

    def __init__(self, services, clock):
        self.s, self.clock = services, clock
        self.calls, self.processes, self.terminated = [], {}, []
        self.snapshot_error = self.terminate_error = None
        self.errors = {}   # (op, name) -> win32 code

    def _err(self, op, name):
        if (op, name) in self.errors:
            raise S.Win32Failure(self.errors[(op, name)])

    def open(self, name, purpose):
        self._err("open", name)
        if name not in self.s:
            raise S.Win32Failure(S.ERROR_SERVICE_DOES_NOT_EXIST)
        return name

    def close(self, h):
        pass

    def query(self, h):
        self._err("query", h)
        svc = self.s[h]
        if svc.get("script") and svc["state"] == S.STOP_PENDING:
            svc["state"], svc["checkpoint"] = svc["script"].pop(0), svc.get("checkpoint", 0) + 1
            if svc["state"] == S.STOPPED:
                svc["old_pid"], svc["pid"] = svc["pid"], 0
            elif svc["state"] == S.RUNNING and svc.get("restart_pid"):
                svc["pid"] = svc["restart_pid"]
        if svc["state"] == S.START_PENDING and svc.get("start_script"):
            svc["state"] = svc["start_script"].pop(0)
        return {"state": svc["state"], "pid": svc.get("pid", 0), "checkpoint": svc.get("checkpoint", 0),
                "wait_hint_ms": svc.get("wait_hint", 0), "win32_exit_code": svc.get("w32", 0),
                "service_exit_code": svc.get("sec", 0), "controls_accepted": 1}

    def active_dependents(self, h):
        return [n for n, v in self.s.items() if h in v.get("deps", []) and v["state"] != S.STOPPED]

    def control_stop(self, h):
        self.calls.append(("stop", h))
        if self.errors.get(("control", h)) == S.ERROR_SERVICE_REQUEST_TIMEOUT:
            self.s[h]["state"] = S.STOP_PENDING   # handler accepted late; SCM gave up waiting for its reply
        self._err("control", h)
        if self.active_dependents(h):
            raise S.Win32Failure(S.ERROR_DEPENDENT_SERVICES_RUNNING)
        svc = self.s[h]
        if svc["state"] == S.STOPPED:
            raise S.Win32Failure(S.ERROR_SERVICE_NOT_ACTIVE)
        svc["state"] = S.STOP_PENDING
        svc.setdefault("script", [S.STOPPED])

    def start(self, h):
        self.calls.append(("start", h))
        self._err("start", h)
        svc = self.s[h]
        svc["state"], svc["pid"] = S.START_PENDING, 4242
        svc.setdefault("start_script", [S.RUNNING])

    def config(self, h):
        return {"start_type": "auto", "binary_path": f'"{EXE}"', "dependencies": self.s[h].get("deps", []), "account": "NT SERVICE\\" + h}

    def failure_actions(self, h):
        return self.s[h].setdefault("fa", {"ResetPeriod": 86400, "RebootMsg": None, "Command": None,
                                           "Actions": [[1, 10000], [1, 10000], [1, 10000]]})

    def set_failure_actions(self, h, fa):
        self.calls.append(("set_fa", h))
        self.s[h]["fa"] = {**fa, "Actions": [list(a) for a in fa["Actions"]]}

    def snapshot(self):
        self.calls.append(("snapshot",))
        if self.snapshot_error:
            raise S.Win32Failure(self.snapshot_error)
        return {600: {"pid": 600, "ppid": 4, "name": "services.exe"},
                **{pid: {"pid": pid, **p} for pid, p in self.processes.items()}}

    def terminate(self, pid):
        self.calls.append(("terminate", pid))
        if self.terminate_error:
            raise S.Win32Failure(self.terminate_error)
        self.terminated.append(pid)
        self.processes.pop(pid, None)


def office(clock, **over):
    svcs = {"RoofSpanPostgreSQL": {"state": S.RUNNING, "pid": 100},
            "RoofSpanBackend": {"state": S.RUNNING, "pid": 200, "deps": ["RoofSpanPostgreSQL"]},
            "RoofSpanRelayConnector": {"state": S.RUNNING, "pid": 300, "deps": ["RoofSpanBackend"]},
            "RoofSpanUpdateService": {"state": S.RUNNING, "pid": 400}}
    for k, v in over.items():
        svcs[k].update(v)
    scm = FakeScm(svcs, clock)
    return scm, S.ServiceController(scm, clock=clock, sleep=clock.sleep)


# ---- the field failure ----

def test_reproduce_048_failure_backend_first_is_refused_by_the_scm():
    clock = Clock()
    scm, ctl = office(clock)
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanBackend")
    assert e.value.code == S.ERROR_DEPENDENT_SERVICES_RUNNING and "RoofSpanRelayConnector" in str(e.value)
    assert ("stop", "RoofSpanBackend") not in scm.calls          # refused fast, never a blind 120 s poll
    assert clock.t < 1 and e.value.record["dependents"] == ["RoofSpanRelayConnector"]


def test_dependency_aware_order_stops_everything_and_keeps_postgresql():
    clock = Clock()
    scm, ctl = office(clock)
    assert STOP_ORDER.index("RoofSpanRelayConnector") < STOP_ORDER.index("RoofSpanBackend")
    assert SERVICES.index("RoofSpanBackend") < SERVICES.index("RoofSpanRelayConnector")
    recs = [ctl.stop(n) for n in STOP_ORDER]
    assert [r["outcome"] for r in recs] == ["stopped"] * 3
    assert all(scm.s[n]["state"] == S.STOPPED for n in STOP_ORDER) and scm.s["RoofSpanPostgreSQL"]["state"] == S.RUNNING
    for n in SERVICES:
        assert ctl.start(n)["outcome"] == "started"


def test_order_matches_the_installer_service_dependencies():
    wxs = (WINDOWS / "installer" / "RoofSpan.wxs").read_text()
    relay = wxs[wxs.index('<ServiceInstall Id="RoofSpanRelay"'):]
    assert '<ServiceDependency Id="RoofSpanBackend" />' in relay[:relay.index("</ServiceInstall>")]


# ---- stop outcomes ----

def test_not_installed_is_distinct_from_query_failure():
    clock = Clock()
    scm, ctl = office(clock)
    assert ctl.status("RoofSpanUpdateBroker") is None
    assert ctl.stop("RoofSpanUpdateBroker")["outcome"] == "not_installed"
    scm.errors[("query", "RoofSpanBackend")] = S.ERROR_ACCESS_DENIED
    with pytest.raises(S.ServiceControlError) as e:
        ctl.status("RoofSpanBackend")
    assert e.value.code == 5 and "status query" in str(e.value)


def test_winops_status_never_treats_a_failed_query_as_stopped():
    clock = Clock()
    scm, ctl = office(clock)
    ops = WinOps()
    ops._svc = ctl
    assert ops.service_status("RoofSpanBackend") == "running" and ops.service_status("Nope") is None
    scm.errors[("query", "RoofSpanBackend")] = 1722
    with pytest.raises(S.ServiceControlError):
        ops.service_status("RoofSpanBackend")


def test_already_stopped():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"state": S.STOPPED, "pid": 0})
    assert ctl.stop("RoofSpanUpdateService")["outcome"] == "already_stopped" and scm.calls == []


@pytest.mark.parametrize("code", [S.ERROR_ACCESS_DENIED, S.ERROR_INVALID_SERVICE_CONTROL, S.ERROR_SERVICE_CANNOT_ACCEPT_CTRL])
def test_rejected_stop_requests_are_actionable(code):
    clock = Clock()
    scm, ctl = office(clock)
    scm.errors[("control", "RoofSpanUpdateService")] = code
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService")
    assert e.value.code == code and f"Windows error {code}" in str(e.value) and S.MEANING[code] in str(e.value)
    assert e.value.record["control_result"] == f"error {code}" and clock.t < 1


def test_stop_pending_progress_is_recorded():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"script": [S.STOP_PENDING, S.STOP_PENDING, S.STOPPED], "wait_hint": 45000})
    r = ctl.stop("RoofSpanUpdateService")
    assert r["outcome"] == "stopped" and r["initial"] == "running" and r["pid"] == 400
    states = [t["state"] for t in r["transitions"]]
    assert states[0] == "running" and "stop_pending" in states and states[-1] == "stopped"
    assert any(t["checkpoint"] >= 1 and t["wait_hint_ms"] == 45000 for t in r["transitions"])
    assert r["exit_codes"] == {"win32": 0, "service": 0} and r["elapsed_s"] is not None


def test_stuck_stop_pending_is_bounded_with_diagnostics():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"script": [S.STOP_PENDING] * 10_000, "wait_hint": 45000})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService", timeout=120)
    assert 120 <= clock.t <= 122
    assert "still stop_pending after 120s" in str(e.value) and "wait hint 45000" in str(e.value)
    assert e.value.record["outcome"] == "timeout"


def test_unexpected_restart_detected():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"script": [S.STOP_PENDING, S.RUNNING], "restart_pid": 999})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService")
    assert "restarted unexpectedly" in str(e.value) and "400" in str(e.value) and "999" in str(e.value)


def test_not_active_race_and_start_pending_first():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"state": S.START_PENDING, "start_script": [S.START_PENDING, S.RUNNING]})
    assert ctl.stop("RoofSpanUpdateService")["outcome"] == "stopped"
    scm2, ctl2 = office(Clock())
    scm2.errors[("control", "RoofSpanUpdateService")] = S.ERROR_SERVICE_NOT_ACTIVE
    scm2.s["RoofSpanUpdateService"]["state"] = S.STOPPED   # stopped between query and control
    assert ctl2.stop("RoofSpanUpdateService")["outcome"] == "already_stopped"


def test_request_timeout_1053_keeps_watching_within_the_bound():
    clock = Clock()
    scm, ctl = office(clock)
    scm.errors[("control", "RoofSpanUpdateService")] = S.ERROR_SERVICE_REQUEST_TIMEOUT
    scm.s["RoofSpanUpdateService"].update(script=[S.STOP_PENDING, S.STOPPED])
    r = ctl.stop("RoofSpanUpdateService")
    assert r["outcome"] == "stopped" and r["control_result"] == "error 1053"


# ---- lingering process after STOPPED (narrow compatibility recovery) ----

def _linger(scm, pid, name="roofspan-backend.exe", ppid=600):
    scm.processes[pid] = {"name": name, "ppid": ppid}


def test_field_6609eb7_process_already_gone_after_stopped_is_success():
    """Field: Backend STOPPED at 17 s with exit codes 0; process 6800 had exited. The old check opened the
    process (access denied for an NT SERVICE account's process), failed at once and reported 'still running'.
    The snapshot check needs no process access: no lingering process -> clean stop, no termination."""
    clock = Clock()
    scm, ctl = office(clock, RoofSpanBackend={"pid": 6800})
    for n in ("RoofSpanUpdateService", "RoofSpanRelayConnector"):
        ctl.stop(n)
    r = ctl.stop("RoofSpanBackend", expected_exe=EXE)
    assert r["outcome"] == "stopped" and r["process_exit"]["result"] == "exited" and scm.terminated == []
    assert "lingering_process" not in r and clock.t < 5


def test_process_that_exits_during_the_wait_is_success():
    clock = Clock()
    scm, ctl = office(clock)
    _linger(scm, 400, "roofspan-update-service.exe")
    real = scm.snapshot
    def snap():
        if clock.t >= 3:
            scm.processes.pop(400, None)
        return real()
    scm.snapshot = snap
    r = ctl.stop("RoofSpanUpdateService", expected_exe=r"C:\x\roofspan-update-service.exe")
    assert r["outcome"] == "stopped" and r["process_exit"]["after_s"] >= 3 and scm.terminated == []


def test_pid_reused_by_another_program_is_not_ours():
    clock = Clock()
    scm, ctl = office(clock)
    _linger(scm, 400, "postgres.exe", ppid=100)
    r = ctl.stop("RoofSpanUpdateService", expected_exe=r"C:\x\roofspan-update-service.exe")
    assert r["outcome"] == "stopped" and "postgres.exe" in r["process_exit"]["result"] and scm.terminated == []


def test_lingering_verified_service_process_is_ended_only_after_stopped():
    clock = Clock()
    scm, ctl = office(clock)
    for n in ("RoofSpanUpdateService", "RoofSpanRelayConnector"):
        ctl.stop(n)
    _linger(scm, 200)
    r = ctl.stop("RoofSpanBackend", expected_exe=EXE)
    assert scm.terminated == [200] and r["outcome"].startswith("stopped (lingering process ended")
    assert r["lingering_process"]["parent"] == "services.exe" and 30 <= r["lingering_process"]["after_s"] <= 31
    assert 100 not in scm.terminated


def test_lingering_unverified_process_is_never_terminated():
    for ppid, exe in ((999, EXE), (600, None)):   # parent not services.exe / executable unknown
        clock = Clock()
        scm, ctl = office(clock)
        _linger(scm, 400, "roofspan-backend.exe" if exe else "whatever.exe", ppid)
        with pytest.raises(S.ServiceControlError) as e:
            ctl.stop("RoofSpanUpdateService", expected_exe=exe and EXE.replace("roofspan-backend", "roofspan-backend"))
        assert scm.terminated == [] and "still running" in str(e.value)


def test_native_errors_are_reported_not_guessed():
    clock = Clock()
    scm, ctl = office(clock)
    scm.snapshot_error = 8
    with pytest.raises(S.ServiceControlError) as e:
        ctl.stop("RoofSpanUpdateService", expected_exe=EXE)
    assert e.value.code == 8 and "process snapshot" in str(e.value) and clock.t < 5
    scm2, ctl2 = office(Clock())
    for n in ("RoofSpanUpdateService", "RoofSpanRelayConnector"):
        ctl2.stop(n)
    _linger(scm2, 200)
    scm2.terminate_error = 5
    with pytest.raises(S.ServiceControlError) as e:
        ctl2.stop("RoofSpanBackend", expected_exe=EXE)
    assert e.value.code == 5 and "end lingering service process" in str(e.value) and "access denied" in str(e.value)


def test_process_checks_never_open_the_service_process():
    src = (WINDOWS / "upgrade" / "svcctl.py").read_text()
    body = src[src.index("def _await_process_exit"):src.index("def _snapshot")]
    assert "OpenProcess" not in body and "process_wait" not in src and "QueryFullProcessImageName" not in src
    assert "CreateToolhelp32Snapshot" in src


def test_exe_of_image_path():
    assert S._exe_of(f'"{EXE}"') == EXE
    assert S._exe_of(f'"{EXE}" --service') == EXE
    assert S._exe_of(r"C:\RoofSpan\svc.exe -k x") == r"C:\RoofSpan\svc.exe"


# ---- start ----

def test_start_outcomes():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"state": S.STOPPED, "pid": 0})
    assert ctl.start("RoofSpanUpdateService")["outcome"] == "started"
    assert ctl.start("RoofSpanUpdateService")["outcome"] == "already_running"
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanUpdateBroker")
    assert e.value.code == S.ERROR_SERVICE_DOES_NOT_EXIST
    scm.s["RoofSpanRelayConnector"]["state"] = S.STOPPED
    scm.errors[("start", "RoofSpanRelayConnector")] = S.ERROR_SERVICE_DISABLED
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanRelayConnector")
    assert e.value.code == 1058 and "disabled" in str(e.value)


def test_service_that_stops_during_start_reports_its_exit_code():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanBackend={"state": S.STOPPED, "pid": 0, "start_script": [S.START_PENDING, S.STOPPED], "sec": 1, "w32": 1066})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanBackend")
    assert "stopped during start" in str(e.value) and "service exit code 1" in str(e.value)


def test_start_timeout_is_bounded():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanBackend={"state": S.STOPPED, "pid": 0, "start_script": [S.START_PENDING] * 10_000})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanBackend", timeout=180)
    assert 180 <= clock.t <= 182 and "not running after 180s" in str(e.value)


# ---- failure actions (no unintended restart during the upgrade) ----

def test_failure_actions_suspended_and_restored():
    clock = Clock()
    scm, ctl = office(clock)
    saved = ctl.suspend_failure_actions("RoofSpanBackend")
    assert saved["Actions"] == [[1, 10000]] * 3
    assert scm.s["RoofSpanBackend"]["fa"]["Actions"] == [[S.SC_ACTION_NONE, 0]] * 3
    assert ctl.restore_failure_actions("RoofSpanBackend", saved) == "restored"
    assert scm.s["RoofSpanBackend"]["fa"]["Actions"] == [[1, 10000]] * 3
    assert ctl.suspend_failure_actions("RoofSpanUpdateBroker") is None


def test_restore_leaves_a_newly_installed_configuration_alone():
    clock = Clock()
    scm, ctl = office(clock)
    saved = ctl.suspend_failure_actions("RoofSpanBackend")
    scm.s["RoofSpanBackend"]["fa"] = {**saved, "Actions": [[1, 5000]]}   # new MSI applied its ServiceConfig
    assert ctl.restore_failure_actions("RoofSpanBackend", saved) == "unchanged"
    assert scm.s["RoofSpanBackend"]["fa"]["Actions"] == [[1, 5000]]


# ---- read-only describe (diagnose) ----

def test_describe_is_read_only_and_reports_dependents():
    clock = Clock()
    scm, ctl = office(clock)
    d = ctl.describe("RoofSpanBackend")
    assert d["installed"] and d["status"]["state"] == "running" and d["status"]["pid"] == 200
    assert d["active_dependents"] == ["RoofSpanRelayConnector"] and d["config"]["dependencies"] == ["RoofSpanPostgreSQL"]
    assert d["failure_actions"]["Actions"] and scm.calls == []
    assert ctl.describe("RoofSpanUpdateBroker") == {"service": "RoofSpanUpdateBroker", "installed": False}


def test_new_backend_bounds_its_own_graceful_shutdown():
    src = (WINDOWS / "winbuild" / "backend_entry.py").read_text()
    assert "timeout_graceful_shutdown=10" in src
    host = (WINDOWS / "winbuild" / "roofspan_service.py").read_text()
    assert "SERVICE_STOP_PENDING, waitHint=45000" in host


def test_no_sc_exe_left_in_service_control():
    src = (WINDOWS / "upgrade" / "winops.py").read_text()
    assert '"sc.exe"' not in src


def test_start_that_fails_before_start_pending_is_seen_fails_fast():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanBackend={"state": S.STOPPED, "pid": 0, "start_script": [S.STOPPED], "w32": 1064})
    with pytest.raises(S.ServiceControlError) as e:
        ctl.start("RoofSpanBackend")
    assert clock.t < 5 and "stopped during start" in str(e.value)


def test_stop_budget_starts_when_the_control_is_sent():
    clock = Clock()
    scm, ctl = office(clock, RoofSpanUpdateService={"state": S.START_PENDING, "start_script": [S.START_PENDING] * 100 + [S.RUNNING],
                                                    "script": [S.STOP_PENDING] * 50 + [S.STOPPED]})
    r = ctl.stop("RoofSpanUpdateService", timeout=120)
    assert r["outcome"] == "stopped" and clock.t > 120


def _preflight_ops(clock, **over):
    scm, ctl = office(clock, **over)
    for pid in (200, 300, 400):
        _linger(scm, pid, "roofspan-backend.exe")   # FakeScm.config reports EXE for every service
    ops = WinOps()
    ops._svc = ctl
    return scm, ops


def test_service_preflight_passes_on_a_healthy_048_install_and_sends_no_control():
    scm, ops = _preflight_ops(Clock())
    r = ops.service_preflight()
    assert r["problems"] == [] and r["process_snapshot"].startswith("ok")
    assert r["services"]["RoofSpanBackend"] == {"state": "running", "pid": 200, "start_type": "auto"}
    assert not [c for c in scm.calls if c[0] in ("stop", "start", "set_fa", "terminate")]


def test_service_preflight_reports_broken_primitives():
    scm, ops = _preflight_ops(Clock())
    scm.snapshot_error = 5
    assert any("process snapshot failed" in p for p in ops.service_preflight()["problems"])
    scm, ops = _preflight_ops(Clock())
    scm.processes.pop(200)
    assert any("RoofSpanBackend: running process 200 not visible" in p for p in ops.service_preflight()["problems"])
    scm, ops = _preflight_ops(Clock())
    scm.s["ThirdParty"] = {"state": S.RUNNING, "pid": 9, "deps": ["RoofSpanBackend"]}
    assert any("non-RoofSpan service ThirdParty" in p for p in ops.service_preflight()["problems"])
    scm, ops = _preflight_ops(Clock())
    del scm.s["RoofSpanUpdateService"]
    assert "RoofSpanUpdateService: not installed" in ops.service_preflight()["problems"]


def test_upgrade_folders_get_admin_owner_and_protected_dacl_not_icacls_grant():
    src = (WINDOWS / "upgrade" / "winops.py").read_text()
    body = src[src.index("def protect_directory"):src.index("def owner_trusted")]
    assert "SetNamedSecurityInfo" in body and "PROTECTED_DACL_SECURITY_INFORMATION" in body and "S-1-5-32-544" in body
    assert '_run(["icacls"' not in body
    assert 'PROTECTED_SDDL = "D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"' in src
    co = (WINDOWS / "upgrade" / "coordinator.py").read_text()
    assert "def _secure_state_dirs" in co and "self.ops.protect_directory(path)" in co and "os.remove(persistent)" in co
    assert "owner_trusted(self.store.path)" in co


def test_terminate_enables_sedebug_only_around_the_call():
    src = (WINDOWS / "upgrade" / "svcctl.py").read_text()
    body = src[src.index("    def terminate(self, pid: int)"):src.index("    def _terminate(self, pid: int)")]
    assert "SE_DEBUG_NAME" in body and "finally:" in body and "AdjustTokenPrivileges(tok, False, prev)" in body and "1300" in body
