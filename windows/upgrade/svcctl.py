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
import ntpath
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

    # -- processes (kernel32 via ctypes) --
    # Field defect (0.4.8 -> 0.5.0, build 6609eb7): process-exit checks opened the service process with
    # OpenProcess. The service runs as NT SERVICE\RoofSpanBackend; its process DACL does not grant the
    # (elevated, non-SYSTEM) coordinator access, so OpenProcess failed AT ONCE (not after 30 s) and the failure
    # was read as "still running". A Toolhelp process snapshot needs no access to the target process.
    def _k32(self):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.argtypes, k.CreateToolhelp32Snapshot.restype = [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k.Process32FirstW.restype = k.Process32NextW.restype = wintypes.BOOL
        k.OpenProcess.argtypes, k.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
        k.TerminateProcess.argtypes, k.TerminateProcess.restype = [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL
        k.CloseHandle.argtypes, k.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
        return k

    def snapshot(self) -> dict:
        """{pid: {"pid", "ppid", "name"}} for every process (name = executable file name)."""
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

        k = self._k32()
        h = k.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not h or h == wintypes.HANDLE(-1).value:
            raise Win32Failure(ctypes.get_last_error(), "CreateToolhelp32Snapshot")
        try:
            e = PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            out, ok = {}, k.Process32FirstW(h, ctypes.byref(e))
            while ok:
                out[e.th32ProcessID] = {"pid": e.th32ProcessID, "ppid": e.th32ParentProcessID, "name": e.szExeFile}
                ok = k.Process32NextW(h, ctypes.byref(e))
            if not out:
                raise Win32Failure(ctypes.get_last_error(), "Process32FirstW")
            return out
        finally:
            k.CloseHandle(h)

    def terminate(self, pid: int) -> None:
        """A NT SERVICE\* process's DACL does not grant Administrators PROCESS_TERMINATE; SeDebugPrivilege
        (held, disabled, by elevated admins) is enabled only for this one call and disabled again."""
        import win32api
        import win32security
        tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(),
                                             win32security.TOKEN_ADJUST_PRIVILEGES | win32security.TOKEN_QUERY)
        luid = win32security.LookupPrivilegeValue(None, win32security.SE_DEBUG_NAME)
        prev = win32security.AdjustTokenPrivileges(tok, False, [(luid, win32security.SE_PRIVILEGE_ENABLED)])
        if win32api.GetLastError() == 1300:   # ERROR_NOT_ALL_ASSIGNED
            win32api.CloseHandle(tok)
            raise Win32Failure(1300, "AdjustTokenPrivileges(SeDebugPrivilege)")
        try:
            self._terminate(pid)
        finally:
            win32security.AdjustTokenPrivileges(tok, False, prev)   # restore the previous state exactly
            win32api.CloseHandle(tok)

    def _terminate(self, pid: int) -> None:
        import ctypes
        k = self._k32()
        h = k.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if not h:
            raise Win32Failure(ctypes.get_last_error(), "OpenProcess(PROCESS_TERMINATE)")
        try:
            if not k.TerminateProcess(h, 1):
                raise Win32Failure(ctypes.get_last_error(), "TerminateProcess")
        finally:
            k.CloseHandle(h)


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
        """After STOPPED, confirm the service's process left memory, from a process snapshot (needs no access
        to the process). Gone, or the pid now belongs to another executable -> exited. Compatibility recovery,
        narrowly scoped: if the SAME pid still runs THIS service's executable as a child of services.exe after
        the bounded wait, it is ended (the service already ran its own shutdown and reported STOPPED;
        PostgreSQL is never touched; the backup is taken after this point)."""
        if not pid:
            return
        exe_name = ntpath.basename(expected_exe or "").lower()
        t0, deadline = self.clock(), self.clock() + seconds
        while True:
            snap = self._snapshot(name, rec)
            p = snap.get(pid)
            if p is None or (exe_name and p["name"].lower() != exe_name):
                rec["process_exit"] = {"pid": pid, "result": "exited" if p is None else f"pid now used by {p['name']}",
                                       "after_s": round(self.clock() - t0, 1)}
                return
            if self.clock() >= deadline:
                break
            self.sleep(0.5)
        parent = snap.get(p["ppid"]) or {}
        rec["lingering_process"] = {"pid": pid, "name": p["name"], "ppid": p["ppid"], "parent": parent.get("name"),
                                    "after_s": round(self.clock() - t0, 1)}
        if not exe_name or str(parent.get("name", "")).lower() != "services.exe":
            raise ServiceControlError(name, "stop", None, f"service reported STOPPED but process {pid} ({p['name']}) is "
                                      f"still running after {seconds:.0f}s and is not verifiably this service's process", rec)
        try:
            self.scm.terminate(pid)
        except Win32Failure as e:
            raise ServiceControlError(name, "end lingering service process", e.code, f"process {pid}", rec) from None
        end = self.clock() + 10
        while pid in self._snapshot(name, rec) and self.clock() < end:
            self.sleep(0.5)
        if pid in self._snapshot(name, rec):
            raise ServiceControlError(name, "stop", None, f"lingering service process {pid} could not be ended", rec)
        rec["outcome_detail"] = "stopped (lingering process ended after STOPPED)"

    def _snapshot(self, name, rec) -> dict:
        try:
            return self.scm.snapshot()
        except Win32Failure as e:
            raise ServiceControlError(name, "process snapshot", e.code, record=rec) from None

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
