"""Windows service control for the upgrade coordinator, built on the documented Service Control Manager API
(pywin32 win32service: OpenService / QueryServiceStatusEx / ControlService / StartService /
EnumDependentServices / QueryServiceConfig(2) / ChangeServiceConfig2).

Root cause this replaces (0.4.8 -> 0.5.0 "service RoofSpanBackend did not stop"): the coordinator stopped
RoofSpanBackend FIRST, but RoofSpanRelayConnector has <ServiceDependency Id="RoofSpanBackend"/>. The SCM
refuses SERVICE_CONTROL_STOP while a dependent service is running (ERROR_DEPENDENT_SERVICES_RUNNING 1051);
`sc.exe stop` reported that, its exit code was ignored, the backend never received a stop request, and 120 s
of polling ended in the generic error. Here every control call's native result is evaluated, services are
stopped dependents-first, and every step is recorded.

Every operation returns / attaches a sanitized record: service, initial state, requested control, native
result, state transitions (state, checkpoint, wait hint, pid), dependents, elapsed time, final state, outcome.
"""
from __future__ import annotations

import datetime as _dt
import os
import time

STOPPED, START_PENDING, STOP_PENDING, RUNNING, CONTINUE_PENDING, PAUSE_PENDING, PAUSED = 1, 2, 3, 4, 5, 6, 7
STATE_NAMES = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running", 5: "continue_pending",
               6: "pause_pending", 7: "paused"}
ERROR_ACCESS_DENIED = 5
ERROR_DEPENDENT_SERVICES_RUNNING = 1051
ERROR_INVALID_SERVICE_CONTROL = 1052
ERROR_SERVICE_REQUEST_TIMEOUT = 1053
ERROR_SERVICE_ALREADY_RUNNING = 1056
ERROR_SERVICE_DISABLED = 1058
ERROR_SERVICE_DOES_NOT_EXIST = 1060
ERROR_SERVICE_CANNOT_ACCEPT_CTRL = 1061
ERROR_SERVICE_NOT_ACTIVE = 1062
ERROR_SERVICE_DEPENDENCY_FAIL = 1068
ERROR_SERVICE_LOGON_FAILED = 1069
ERROR_SERVICE_MARKED_FOR_DELETE = 1072
MEANING = {
    ERROR_ACCESS_DENIED: "access denied", ERROR_DEPENDENT_SERVICES_RUNNING: "dependent services are running",
    ERROR_INVALID_SERVICE_CONTROL: "the service does not accept this control",
    ERROR_SERVICE_REQUEST_TIMEOUT: "the service did not respond to the control request in time",
    ERROR_SERVICE_ALREADY_RUNNING: "already running", ERROR_SERVICE_DISABLED: "the service is disabled",
    ERROR_SERVICE_DOES_NOT_EXIST: "the service does not exist",
    ERROR_SERVICE_CANNOT_ACCEPT_CTRL: "the service cannot accept the control in its current state",
    ERROR_SERVICE_NOT_ACTIVE: "the service is not running", ERROR_SERVICE_DEPENDENCY_FAIL: "a dependency failed to start",
    ERROR_SERVICE_LOGON_FAILED: "the service account could not log on",
    ERROR_SERVICE_MARKED_FOR_DELETE: "the service is marked for deletion",
}

STOP_TIMEOUT = 120          # whole stop request, from control to STOPPED
PROCESS_EXIT_TIMEOUT = 30   # after STOPPED, for the service process to leave memory
START_TIMEOUT = 180
POLL = 1.0
SC_ACTION_NONE = 0


class ServiceControlError(RuntimeError):
    def __init__(self, name: str, operation: str, code: int | None, detail: str = "", record: dict | None = None):
        self.name, self.operation, self.code, self.record = name, operation, code, record or {}
        meaning = MEANING.get(code, "") if code is not None else ""
        native = f" (Windows error {code}: {meaning or 'unexpected'})" if code is not None else ""
        super().__init__(f"service {name}: {operation} failed{native}{': ' + detail if detail else ''}")


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def _exe_of(binpath: str) -> str:
    """Executable of a service ImagePath (quoted or unquoted, with optional arguments)."""
    b = (binpath or "").strip()
    if b.startswith('"'):
        return b[1:].split('"', 1)[0]
    low = b.lower()
    i = low.find(".exe")
    return b[: i + 4] if i >= 0 else b


class PyWin32Scm:
    """Thin adapter over pywin32 + kernel32. Raises ServiceControlError-compatible (code, message) tuples via
    `Win32Failure`. Only this class touches Windows; ServiceController is fully unit-testable."""

    def __init__(self):
        import win32service
        self.ws = win32service
        self._scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)

    def _call(self, fn, *args):
        import pywintypes
        try:
            return fn(*args)
        except pywintypes.error as e:
            raise Win32Failure(e.winerror, e.strerror) from None

    ACCESS = {"query": 0x0004 | 0x0001 | 0x0008, "stop": 0x0020 | 0x0004 | 0x0008, "start": 0x0010 | 0x0004,
              "config": 0x0001 | 0x0002 | 0x0010}  # QUERY_STATUS|QUERY_CONFIG|ENUM_DEPENDENTS, STOP, START, CHANGE_CONFIG

    def open(self, name: str, purpose: str):
        return self._call(self.ws.OpenService, self._scm, name, self.ACCESS[purpose])

    def close(self, h) -> None:
        try:
            self.ws.CloseServiceHandle(h)
        except Exception:  # noqa: BLE001
            pass

    def query(self, h) -> dict:
        s = self._call(self.ws.QueryServiceStatusEx, h)
        return {"state": s["CurrentState"], "pid": s.get("ProcessId", 0), "checkpoint": s.get("CheckPoint", 0),
                "wait_hint_ms": s.get("WaitHint", 0), "win32_exit_code": s.get("Win32ExitCode", 0),
                "service_exit_code": s.get("ServiceSpecificExitCode", 0), "controls_accepted": s.get("ControlsAccepted", 0)}

    def control_stop(self, h) -> None:
        self._call(self.ws.ControlService, h, self.ws.SERVICE_CONTROL_STOP)

    def start(self, h) -> None:
        self._call(self.ws.StartService, h, None)

    def active_dependents(self, h) -> list:
        return [d[0] for d in self._call(self.ws.EnumDependentServices, h, self.ws.SERVICE_ACTIVE)]

    def config(self, h) -> dict:
        c = self._call(self.ws.QueryServiceConfig, h)
        start = {2: "auto", 3: "demand", 4: "disabled", 0: "boot", 1: "system"}.get(c[1], str(c[1]))
        return {"start_type": start, "binary_path": c[3], "dependencies": list(c[6] or []), "account": c[7]}

    def failure_actions(self, h) -> dict:
        fa = self._call(self.ws.QueryServiceConfig2, h, self.ws.SERVICE_CONFIG_FAILURE_ACTIONS) or {}
        return {"ResetPeriod": fa.get("ResetPeriod", 0), "RebootMsg": fa.get("RebootMsg"),
                "Command": fa.get("Command"), "Actions": [list(a) for a in (fa.get("Actions") or ())]}

    def set_failure_actions(self, h, fa: dict) -> None:
        self._call(self.ws.ChangeServiceConfig2, h, self.ws.SERVICE_CONFIG_FAILURE_ACTIONS,
                   {"ResetPeriod": min(int(fa["ResetPeriod"] or 0), 0x7FFFFFFF), "RebootMsg": fa.get("RebootMsg"), "Command": fa.get("Command"),
                    "Actions": tuple(tuple(a) for a in fa["Actions"])})

    # -- the service's process (kernel32 via ctypes; no extra pywin32 modules) --
    def _k32(self):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes, k.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
        k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.TerminateProcess.argtypes, k.TerminateProcess.restype = [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL
        k.CloseHandle.argtypes, k.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
        return k

    def process_wait(self, pid: int, seconds: float) -> bool:
        """True only when the process has exited / no longer exists (OpenProcess error 87). Any other failure
        to open it (e.g. access denied) counts as STILL RUNNING, so it can never be assumed gone."""
        import ctypes
        k = self._k32()
        h = k.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 87
        try:
            return k.WaitForSingleObject(h, int(seconds * 1000)) == 0
        finally:
            k.CloseHandle(h)

    def terminate_if_image(self, pid: int, expected_exe: str) -> str | None:
        """One handle for check AND terminate (no pid-reuse window). Returns the image seen; terminates only
        when it equals expected_exe."""
        import ctypes
        from ctypes import wintypes
        k = self._k32()
        h = k.OpenProcess(0x0001 | 0x00100000 | 0x1000, False, pid)  # TERMINATE | SYNCHRONIZE | QUERY_LIMITED
        if not h:
            return None
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            image = buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
            if image and _same_path(image, expected_exe):
                k.TerminateProcess(h, 1)
            return image
        finally:
            k.CloseHandle(h)


def _same_path(a: str, b: str) -> bool:
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class Win32Failure(Exception):
    def __init__(self, code: int, message: str = ""):
        super().__init__(code, message)
        self.code, self.message = code, message


class ServiceController:
    def __init__(self, scm=None, clock=time.monotonic, sleep=time.sleep):
        self._scm, self.clock, self.sleep = scm, clock, sleep

    @property
    def scm(self):
        if self._scm is None:
            self._scm = PyWin32Scm()
        return self._scm

    def _open(self, name, purpose, rec=None):
        try:
            return self.scm.open(name, purpose)
        except Win32Failure as e:
            if e.code == ERROR_SERVICE_DOES_NOT_EXIST:
                return None
            raise ServiceControlError(name, f"open ({purpose})", e.code, record=rec) from None

    def _query(self, name, h, rec=None) -> dict:
        try:
            return self.scm.query(h)
        except Win32Failure as e:
            raise ServiceControlError(name, "status query", e.code, record=rec) from None

    def status(self, name: str) -> dict | None:
        """None ONLY when the service does not exist. Any other failure raises (never 'assumed stopped')."""
        h = self._open(name, "query")
        if h is None:
            return None
        try:
            return self._query(name, h)
        finally:
            self.scm.close(h)

    def _note(self, rec, s, t0):
        last = rec["transitions"][-1] if rec["transitions"] else None
        cur = {"state": STATE_NAMES.get(s["state"], str(s["state"])), "pid": s["pid"], "checkpoint": s["checkpoint"],
               "wait_hint_ms": s["wait_hint_ms"]}
        if not last or {k: last[k] for k in cur} != cur:
            rec["transitions"].append({**cur, "t": round(self.clock() - t0, 1)})

    def stop(self, name: str, timeout: float = STOP_TIMEOUT, process_exit_timeout: float = PROCESS_EXIT_TIMEOUT,
             expected_exe: str | None = None) -> dict:
        t0 = self.clock()
        rec = {"service": name, "requested": "stop", "started_utc": _now(), "initial": None, "control_result": None,
               "dependents": [], "transitions": [], "pid": None, "final": None, "outcome": None, "elapsed_s": None}

        def done(outcome, final=None):
            rec.update(outcome=outcome, final=final, elapsed_s=round(self.clock() - t0, 1))
            return rec

        h = self._open(name, "stop", rec)
        if h is None:
            return done("not_installed")
        try:
            s = self._query(name, h, rec)
            rec["initial"], rec["pid"] = STATE_NAMES.get(s["state"]), s["pid"]
            self._note(rec, s, t0)
            if s["state"] == STOPPED:
                return done("already_stopped", "stopped")
            deadline = t0 + timeout
            while s["state"] == START_PENDING and self.clock() < deadline:   # cannot stop until started
                self.sleep(POLL)
                s = self._query(name, h, rec)
                self._note(rec, s, t0)
            pid = rec["pid"] = s["pid"] or rec["pid"]
            if s["state"] not in (STOPPED, STOP_PENDING):
                try:
                    rec["dependents"] = self.scm.active_dependents(h)
                except Win32Failure as e:
                    raise ServiceControlError(name, "list dependent services", e.code, record=rec) from None
                if rec["dependents"]:
                    raise ServiceControlError(name, "stop", ERROR_DEPENDENT_SERVICES_RUNNING,
                                              f"stop {', '.join(rec['dependents'])} first", rec)
                deadline = self.clock() + timeout   # the stop budget starts when the control is sent
                try:
                    self.scm.control_stop(h)
                    rec["control_result"] = "accepted"
                except Win32Failure as e:
                    rec["control_result"] = f"error {e.code}"
                    if e.code == ERROR_SERVICE_REQUEST_TIMEOUT:
                        pass   # handler did not answer within the SCM's limit; keep watching, bounded below
                    elif e.code != ERROR_SERVICE_NOT_ACTIVE:
                        raise ServiceControlError(name, "stop request", e.code, record=rec) from None
            else:
                rec["control_result"] = "not sent (already stopping)"
            while True:
                s = self._query(name, h, rec)
                self._note(rec, s, t0)
                if s["state"] == STOPPED:
                    rec["exit_codes"] = {"win32": s["win32_exit_code"], "service": s["service_exit_code"]}
                    break
                if s["state"] in (RUNNING, START_PENDING) and s["pid"] and pid and s["pid"] != pid:
                    raise ServiceControlError(name, "stop", None, f"the service restarted unexpectedly "
                                              f"(process {pid} replaced by {s['pid']})", done("restarted", STATE_NAMES[s["state"]]))
                if self.clock() >= deadline:
                    last = rec["transitions"][-1]
                    raise ServiceControlError(name, "stop", None, f"still {last['state']} after {timeout:.0f}s "
                                              f"(checkpoint {last['checkpoint']}, wait hint {last['wait_hint_ms']} ms)",
                                              done("timeout", last["state"]))
                self.sleep(POLL)
            self._await_process_exit(name, pid, process_exit_timeout, expected_exe, rec)
            return done(rec.get("outcome_detail") or "stopped", "stopped")
        finally:
            self.scm.close(h)

    def _await_process_exit(self, name, pid, seconds, expected_exe, rec) -> None:
        """The SCM reports STOPPED when the stop handler returns; the process can linger (interpreter exit).
        Files of a lingering process block the MSI. Compatibility recovery, narrowly scoped: only the SAME pid
        the SCM reported for THIS service, only after the service reported STOPPED (its own shutdown ran), and
        only when the process image is this service's registered executable. PostgreSQL is never touched;
        the database is transactional and the backup is taken after this point."""
        if not pid or self.scm.process_wait(pid, seconds):
            return
        image = self.scm.terminate_if_image(pid, expected_exe) if expected_exe else None
        rec["lingering_process"] = {"pid": pid, "image": image}
        if not _same_path(image, expected_exe):
            raise ServiceControlError(name, "stop", None, f"service reported STOPPED but process {pid} is still running "
                                      f"after {seconds:.0f}s and is not verifiably this service's executable", rec)
        if not self.scm.process_wait(pid, 10):
            raise ServiceControlError(name, "stop", None, f"lingering service process {pid} could not be ended", rec)
        rec["outcome_detail"] = "stopped (lingering process ended after STOPPED)"

    def start(self, name: str, timeout: float = START_TIMEOUT) -> dict:
        t0 = self.clock()
        rec = {"service": name, "requested": "start", "started_utc": _now(), "initial": None, "control_result": None,
               "transitions": [], "final": None, "outcome": None, "elapsed_s": None}
        h = self._open(name, "start", rec)
        if h is None:
            raise ServiceControlError(name, "start", ERROR_SERVICE_DOES_NOT_EXIST, record=rec)
        try:
            deadline = t0 + timeout
            s = self._query(name, h, rec)
            rec["initial"] = STATE_NAMES.get(s["state"])
            self._note(rec, s, t0)
            while s["state"] == STOP_PENDING and self.clock() < deadline:
                self.sleep(POLL)
                s = self._query(name, h, rec)
                self._note(rec, s, t0)
            if s["state"] == RUNNING:
                rec.update(outcome="already_running", final="running", elapsed_s=round(self.clock() - t0, 1))
                return rec
            if s["state"] == STOPPED:
                try:
                    self.scm.start(h)
                    rec["control_result"] = "accepted"
                except Win32Failure as e:
                    rec["control_result"] = f"error {e.code}"
                    if e.code != ERROR_SERVICE_ALREADY_RUNNING:
                        raise ServiceControlError(name, "start request", e.code, record=rec) from None
            seen_pending, polls = False, 0
            while True:
                s = self._query(name, h, rec)
                self._note(rec, s, t0)
                polls += 1
                if s["state"] == RUNNING:
                    break
                seen_pending = seen_pending or s["state"] == START_PENDING
                quick_fail = s["win32_exit_code"] or s["service_exit_code"] or polls >= 5
                if s["state"] == STOPPED and (seen_pending or quick_fail):
                    raise ServiceControlError(name, "start", s["win32_exit_code"] or None,
                                              f"the service stopped during start (service exit code "
                                              f"{s['service_exit_code']}); see its service log", rec)
                if self.clock() >= deadline:
                    raise ServiceControlError(name, "start", None, f"not running after {timeout:.0f}s", rec)
                self.sleep(POLL)
            rec.update(outcome="started", final="running", elapsed_s=round(self.clock() - t0, 1))
            return rec
        finally:
            self.scm.close(h)

    def describe(self, name: str) -> dict:
        """Read-only configuration + state (diagnose). Never sends a control."""
        h = self._open(name, "query")
        if h is None:
            return {"service": name, "installed": False}
        try:
            out = {"service": name, "installed": True}
            for key, fn in (("status", self.scm.query), ("config", self.scm.config),
                            ("active_dependents", self.scm.active_dependents), ("failure_actions", self.scm.failure_actions)):
                try:
                    v = fn(h)
                    out[key] = {**v, "state": STATE_NAMES.get(v["state"], v["state"])} if key == "status" else v
                except Win32Failure as e:
                    out[key] = {"error": f"Windows error {e.code}: {MEANING.get(e.code, e.message)}"}
            return out
        finally:
            self.scm.close(h)

    def suspend_failure_actions(self, name: str) -> dict | None:
        """Replace automatic restart-on-failure with no-op actions for the duration of the upgrade, so a crash
        during shutdown cannot bring the old service back mid-transaction. Returns the saved configuration."""
        h = self._open(name, "config")
        if h is None:
            return None
        try:
            saved = self.scm.failure_actions(h)
            if any(a[0] != SC_ACTION_NONE for a in saved["Actions"]):
                self.scm.set_failure_actions(h, {**saved, "Actions": [[SC_ACTION_NONE, 0]] * len(saved["Actions"])})
            return saved
        except Win32Failure as e:
            raise ServiceControlError(name, "suspend recovery actions", e.code) from None
        finally:
            self.scm.close(h)

    def restore_failure_actions(self, name: str, saved: dict) -> str:
        """Restore what suspend saved, only while the actions are still the suspended no-ops (a newly installed
        MSI applies its own ServiceConfig, which is left untouched)."""
        h = self._open(name, "config")
        if h is None:
            return "not_installed"
        try:
            cur = self.scm.failure_actions(h)
            if cur["Actions"] and all(a[0] == SC_ACTION_NONE for a in cur["Actions"]) and saved["Actions"] != cur["Actions"]:
                self.scm.set_failure_actions(h, saved)
                return "restored"
            return "unchanged"
        except Win32Failure as e:
            raise ServiceControlError(name, "restore recovery actions", e.code) from None
        finally:
            self.scm.close(h)
