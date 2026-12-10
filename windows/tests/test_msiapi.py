"""make_quiet_copy against a fake msi.dll: the install-start bit is cleared and LaunchFirstRun is disabled."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from upgrade.msiapi import ERROR_MORE_DATA, ERROR_NO_MORE_ITEMS, ERROR_SUCCESS, Msi, MsiError  # noqa: E402
import pytest  # noqa: E402


class FakeDll:
    def __init__(self, commit_rc=ERROR_SUCCESS):
        self.service_control = {"CtlBackend": 163, "CtlRelay": 163, "CtlBroker": 162}
        self.sequence = {"LaunchFirstRun": "NOT Installed"}
        self.handles, self.next, self.committed, self.commit_rc, self.mode = {}, 1, False, commit_rc, None

    def _new(self, obj):
        self.next += 1
        self.handles[self.next] = obj
        return self.next

    def MsiOpenDatabaseW(self, path, persist, out):
        self.mode = persist.value
        out._obj.value = self._new({"db": path})
        return ERROR_SUCCESS

    def MsiDatabaseOpenViewW(self, db, sql, out):
        out._obj.value = self._new({"sql": sql, "rows": None})
        return ERROR_SUCCESS

    def MsiCreateRecord(self, n):
        return self._new({"fields": [None] * (n + 1)})

    def MsiRecordSetInteger(self, h, i, v):
        self.handles[h.value]["fields"][i] = v
        return ERROR_SUCCESS

    def MsiRecordSetStringW(self, h, i, v):
        self.handles[h.value]["fields"][i] = v
        return ERROR_SUCCESS

    def MsiViewExecute(self, view, arg):
        v = self.handles[view.value]
        sql = v["sql"]
        params = self.handles[arg.value]["fields"] if getattr(arg, "value", 0) else None
        if sql.startswith("SELECT `ServiceControl`"):
            v["rows"] = list(self.service_control.items())
        elif sql.startswith("SELECT `Action`"):
            v["rows"] = [(a, 6000) for a in self.sequence if a == "LaunchFirstRun"]
        elif sql.startswith("UPDATE `ServiceControl`"):
            self.service_control[params[2]] = params[1]
        elif sql.startswith("UPDATE `InstallExecuteSequence`"):
            self.sequence["LaunchFirstRun"] = "0"
        return ERROR_SUCCESS

    def MsiViewFetch(self, view, out):
        rows = self.handles[view.value]["rows"]
        if not rows:
            return ERROR_NO_MORE_ITEMS
        out._obj.value = self._new({"row": rows.pop(0)})
        return ERROR_SUCCESS

    def MsiRecordGetStringW(self, rec, i, buf, n):
        val = self.handles[rec.value]["row"][0]
        if n._obj.value <= len(val):
            n._obj.value = len(val)
            return ERROR_MORE_DATA
        buf.value = val
        return ERROR_SUCCESS

    def MsiRecordGetInteger(self, rec, i):
        return self.handles[rec.value]["row"][1]

    def MsiViewClose(self, view):
        return ERROR_SUCCESS

    def MsiDatabaseCommit(self, db):
        self.committed = self.commit_rc == ERROR_SUCCESS
        return self.commit_rc

    def MsiCloseHandle(self, h):
        self.handles.pop(h.value if hasattr(h, "value") else h, None)
        return ERROR_SUCCESS


def test_quiet_copy_clears_only_the_install_start_bit_and_disables_first_run():
    dll = FakeDll()
    out = Msi(dll).make_quiet_copy("C:/backup/previous-quiet.msi")
    assert dll.mode == 1 and dll.committed   # MSIDBOPEN_TRANSACT, then committed
    assert dll.service_control == {"CtlBackend": 162, "CtlRelay": 162, "CtlBroker": 162}  # stop/remove bits kept
    assert dll.sequence["LaunchFirstRun"] == "0"
    assert sorted(out["service_starts_removed"]) == ["CtlBackend", "CtlRelay"] and out["first_run_launch_disabled"]
    assert dll.handles == {}   # every handle closed


def test_quiet_copy_reports_a_failed_commit():
    with pytest.raises(MsiError, match="MsiDatabaseCommit"):
        Msi(FakeDll(commit_rc=1627)).make_quiet_copy("C:/backup/previous-quiet.msi")
