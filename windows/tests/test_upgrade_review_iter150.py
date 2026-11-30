"""Iteration 150 review (Linux; Windows behaviour SIMULATED): kernel32 Toolhelp snapshot layout/loop, process-exit
confirmation after STOPPED (field case 20261130211930005b), terminate error reporting, loopback health checks
bypassing the WinINET/env proxy."""
import ctypes
import http.server
import sys
import threading
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
for p in (str(WINDOWS), str(WINDOWS / "winbuild")):
    if p not in sys.path:
        sys.path.insert(0, p)

from upgrade import svcctl  # noqa: E402
from upgrade.svcctl import PyWin32Scm, ServiceControlError, ServiceController, Win32Failure  # noqa: E402

PROCS = [(4, 0, "System"), (712, 4, "services.exe"), (6800, 712, "roofspan-backend.exe"), (9100, 712, "svchost.exe")]


class FakeK32:
    """Fills PROCESSENTRY32W exactly as kernel32 would (by field name) and checks dwSize like Windows does."""

    def __init__(self, procs, size_seen):
        self.procs, self.i, self.size_seen, self.closed = procs, 0, size_seen, []

    def CreateToolhelp32Snapshot(self, flags, pid):
        assert flags == 0x2 and pid == 0
        return 1234

    def _fill(self, ref):
        e = ref._obj
        self.size_seen.append((type(e), e.dwSize))
        if self.i >= len(self.procs):
            return 0
        pid, ppid, name = self.procs[self.i]
        self.i += 1
        e.th32ProcessID, e.th32ParentProcessID, e.szExeFile = pid, ppid, name
        return 1

    def Process32FirstW(self, h, ref):
        assert h == 1234
        return self._fill(ref)

    def Process32NextW(self, h, ref):
        return self._fill(ref)

    def CloseHandle(self, h):
        self.closed.append(h)
        return 1


def _scm_with(k32):
    scm = object.__new__(PyWin32Scm)   # no pywin32 on Linux
    scm._k32 = lambda: k32
    return scm


def _windows_x64_mirror(struct_type):
    """Same field list with Windows x64 C type sizes (on Linux wintypes.DWORD is 8 bytes and WCHAR 4)."""
    from ctypes import wintypes
    fields = []
    for name, t in struct_type._fields_:
        if hasattr(t, "_length_"):
            assert t._type_ is wintypes.WCHAR and t._length_ == 260
            fields.append((name, ctypes.c_uint16 * 260))
        elif name == "th32DefaultHeapID":            # ULONG_PTR: pointer sized
            assert t is ctypes.c_size_t
            fields.append((name, ctypes.c_uint64))
        elif name == "pcPriClassBase":
            assert t is wintypes.LONG
            fields.append((name, ctypes.c_int32))
        else:
            assert t is wintypes.DWORD
            fields.append((name, ctypes.c_uint32))
    return type("PE32W_x64", (ctypes.Structure,), {"_fields_": fields})


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="x64 layout")
def test_snapshot_struct_size_matches_windows_x64_and_lists_every_process():
    sizes = []
    k = FakeK32(PROCS, sizes)
    snap = _scm_with(k).snapshot()
    assert set(snap) == {4, 712, 6800, 9100}
    assert snap[6800] == {"pid": 6800, "ppid": 712, "name": "roofspan-backend.exe"}
    stype = sizes[0][0]
    assert [f[0] for f in stype._fields_] == ["dwSize", "cntUsage", "th32ProcessID", "th32DefaultHeapID", "th32ModuleID",
                                              "cntThreads", "th32ParentProcessID", "pcPriClassBase", "dwFlags", "szExeFile"]
    mirror = _windows_x64_mirror(stype)
    assert ctypes.sizeof(mirror) == 568                   # sizeof(PROCESSENTRY32W) on Windows x64
    assert mirror.th32DefaultHeapID.offset == 16 and mirror.szExeFile.offset == 44
    assert all(sz == ctypes.sizeof(stype) for _, sz in sizes)   # dwSize set to the real struct size
    assert k.closed == [1234]                             # snapshot handle always closed


def test_snapshot_empty_raises_native_failure_and_closes_handle(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 18, raising=False)   # Windows-only API
    k = FakeK32([], [])
    with pytest.raises(Win32Failure):
        _scm_with(k).snapshot()
    assert k.closed == [1234]


class FakeScm:
    def __init__(self, snaps, terminate_error=None):
        self.snaps, self.terminated, self.terminate_error = list(snaps), [], terminate_error

    def snapshot(self):
        return self.snaps.pop(0) if len(self.snaps) > 1 else self.snaps[0]

    def terminate(self, pid):
        if self.terminate_error:
            raise Win32Failure(self.terminate_error, "OpenProcess(PROCESS_TERMINATE)")
        self.terminated.append(pid)
        self.snaps = [{k: v for k, v in self.snaps[0].items() if k != pid}]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _base():
    return {p: {"pid": p, "ppid": pp, "name": n} for p, pp, n in PROCS}


EXE = r"C:\Program Files\RoofSpan Office\services\roofspan-backend\roofspan-backend.exe"


def test_field_case_process_already_gone_after_stopped_is_confirmed_without_any_process_access():
    gone = {k: v for k, v in _base().items() if k != 6800}
    clk = Clock()
    sc = ServiceController(FakeScm([gone]), clock=clk, sleep=clk.sleep)
    rec = {}
    sc._await_process_exit("RoofSpanBackend", 6800, 30, EXE, rec)
    assert rec["process_exit"]["result"] == "exited" and rec["process_exit"]["after_s"] == 0
    assert "lingering_process" not in rec


def test_pid_reused_by_other_exe_counts_as_exited():
    snap = _base()
    snap[6800] = {"pid": 6800, "ppid": 712, "name": "svchost.exe"}
    clk = Clock()
    rec = {}
    ServiceController(FakeScm([snap]), clock=clk, sleep=clk.sleep)._await_process_exit("RoofSpanBackend", 6800, 30, EXE, rec)
    assert rec["process_exit"]["result"] == "pid now used by svchost.exe"


def test_lingering_service_process_waits_full_bound_then_terminate_access_denied_is_reported():
    clk = Clock()
    scm = FakeScm([_base()], terminate_error=5)
    with pytest.raises(ServiceControlError) as ei:
        ServiceController(scm, clock=clk, sleep=clk.sleep)._await_process_exit("RoofSpanBackend", 6800, 30, EXE, {})
    assert clk.t >= 30                               # the bounded wait really happens (field: it did not)
    assert "Windows error 5" in str(ei.value) and "end lingering service process" in str(ei.value)


def test_lingering_process_not_child_of_services_exe_is_never_ended():
    snap = _base()
    snap[6800] = {"pid": 6800, "ppid": 9100, "name": "roofspan-backend.exe"}
    clk = Clock()
    scm = FakeScm([snap])
    with pytest.raises(ServiceControlError, match="not verifiably"):
        ServiceController(scm, clock=clk, sleep=clk.sleep)._await_process_exit("RoofSpanBackend", 6800, 30, EXE, {})
    assert scm.terminated == []


def test_lingering_verified_service_process_is_ended_and_recorded():
    clk = Clock()
    scm = FakeScm([_base()])
    rec = {}
    ServiceController(scm, clock=clk, sleep=clk.sleep)._await_process_exit("RoofSpanBackend", 6800, 30, EXE, rec)
    assert scm.terminated == [6800] and rec["outcome_detail"].startswith("stopped (lingering")


# -- health checks over loopback must ignore proxies ------------------------------------------------------
class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_http_get_loopback_ignores_configured_proxy(monkeypatch):
    srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for k in ("http_proxy", "HTTP_PROXY"):
            monkeypatch.setenv(k, "http://127.0.0.1:9")      # dead proxy (discard port)
        for k in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(k, raising=False)
        from upgrade.winops import WinOps
        code, body = WinOps().http_get(f"http://127.0.0.1:{srv.server_port}/api/health", timeout=5)
        assert code == 200 and "ok" in body
    finally:
        srv.shutdown()


def test_svcctl_module_has_no_openprocess_wait_left():
    src = Path(svcctl.__file__).read_text()
    assert "WaitForSingleObject" not in src and "process_wait" not in src
    assert "PROCESS_QUERY_LIMITED_INFORMATION" not in src
