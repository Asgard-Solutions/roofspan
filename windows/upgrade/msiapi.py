"""Windows Installer access through the documented native msi.dll API (ctypes), used by the upgrade coordinator.

Replaces late-bound COM Automation (win32com Dispatch("WindowsInstaller.Installer")). In that object model
RelatedProducts, ProductInfo and Record.StringData are PARAMETERIZED PROPERTIES; pywin32's dynamic dispatch
invokes `installer.RelatedProducts(code)` as a METHOD (DISPATCH_METHOD), which Windows Installer answers with
DISP_E_MEMBERNOTFOUND 0x80020003 (-2147352573 'Member not found.') - the confirmed PREFLIGHT failure on
0.4.8 -> 0.5.0. The native API has no dispatch layer, so that failure class cannot occur.

Every failure raises MsiError naming the msi.dll function, the operation and the Windows return code.
"""
from __future__ import annotations

import ctypes

ERROR_SUCCESS = 0
ERROR_MORE_DATA = 234
ERROR_NO_MORE_ITEMS = 259
ERROR_UNKNOWN_PRODUCT = 1605
ERROR_UNKNOWN_PROPERTY = 1608
ERROR_BAD_CONFIGURATION = 1610
ERROR_INVALID_PARAMETER = 87
ERROR_FILE_NOT_FOUND = 2
ERROR_OPEN_FAILED = 110
ERROR_INSTALL_PACKAGE_INVALID = 1620
ERROR_BAD_QUERY_SYNTAX = 1615

_MEANING = {
    ERROR_MORE_DATA: "buffer too small", ERROR_NO_MORE_ITEMS: "no more items",
    ERROR_UNKNOWN_PRODUCT: "product is not installed", ERROR_UNKNOWN_PROPERTY: "unknown product property",
    ERROR_BAD_CONFIGURATION: "Windows Installer configuration data is corrupt", ERROR_INVALID_PARAMETER: "invalid parameter",
    ERROR_FILE_NOT_FOUND: "file not found", ERROR_OPEN_FAILED: "the file could not be opened",
    ERROR_INSTALL_PACKAGE_INVALID: "not a valid Windows Installer package", ERROR_BAD_QUERY_SYNTAX: "bad query",
    5: "access denied", 32: "the file is in use by another process", 1612: "installation source unavailable",
}


class MsiError(RuntimeError):
    def __init__(self, function: str, operation: str, code: int):
        self.function, self.operation, self.code = function, operation, code
        super().__init__(f"Windows Installer {function} failed while {operation}: return code {code} "
                         f"({_MEANING.get(code, 'unexpected')})")


def _load():
    from ctypes import wintypes
    dll = ctypes.WinDLL("msi")
    H, P = ctypes.c_ulong, ctypes.POINTER
    sig = {
        "MsiEnumRelatedProductsW": [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPWSTR],
        "MsiGetProductInfoW": [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR, P(wintypes.DWORD)],
        "MsiOpenDatabaseW": [wintypes.LPCWSTR, ctypes.c_void_p, P(H)],
        "MsiDatabaseOpenViewW": [H, wintypes.LPCWSTR, P(H)],
        "MsiViewExecute": [H, H],
        "MsiViewFetch": [H, P(H)],
        "MsiRecordGetStringW": [H, wintypes.UINT, wintypes.LPWSTR, P(wintypes.DWORD)],
        "MsiViewClose": [H],
        "MsiCloseHandle": [H],
        "MsiRecordGetInteger": [H, wintypes.UINT],
        "MsiCreateRecord": [wintypes.UINT],
        "MsiRecordSetInteger": [H, wintypes.UINT, ctypes.c_int],
        "MsiRecordSetStringW": [H, wintypes.UINT, wintypes.LPCWSTR],
        "MsiDatabaseCommit": [H],
    }
    for name, args in sig.items():
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, wintypes.UINT
    dll.MsiRecordGetInteger.restype = ctypes.c_int
    dll.MsiCreateRecord.restype = H
    return dll


class Msi:
    """Thin, read-only wrapper. `dll` is injectable so the buffer/return-code handling is unit-testable."""

    def __init__(self, dll=None):
        self.dll = dll or _load()

    def _string(self, fn_name: str, operation: str, call) -> str | None:
        """Two-pass string read (ERROR_MORE_DATA -> exact buffer). Returns None for unknown property."""
        from ctypes import wintypes
        size = wintypes.DWORD(256)
        for _ in range(3):
            buf = ctypes.create_unicode_buffer(size.value + 1)
            n = wintypes.DWORD(size.value + 1)
            rc = call(buf, ctypes.byref(n))
            if rc == ERROR_SUCCESS:
                return buf.value
            if rc == ERROR_MORE_DATA:
                size = wintypes.DWORD(n.value + 1)
                continue
            if rc == ERROR_UNKNOWN_PROPERTY:
                return None
            raise MsiError(fn_name, operation, rc)
        raise MsiError(fn_name, operation, ERROR_MORE_DATA)

    def related_products(self, upgrade_code: str) -> list:
        out, i = [], 0
        while True:
            buf = ctypes.create_unicode_buffer(39)
            rc = self.dll.MsiEnumRelatedProductsW(upgrade_code, 0, i, buf)
            if rc == ERROR_NO_MORE_ITEMS:
                return out
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiEnumRelatedProductsW", f"listing products for UpgradeCode {upgrade_code} (index {i})", rc)
            out.append(buf.value)
            i += 1
            if i > 64:
                raise MsiError("MsiEnumRelatedProductsW", "listing products (more than 64 results)", ERROR_BAD_CONFIGURATION)

    def product_info(self, product_code: str, prop: str) -> str | None:
        return self._string("MsiGetProductInfoW", f"reading {prop} of installed product {product_code}",
                            lambda b, n: self.dll.MsiGetProductInfoW(product_code, prop, b, n))

    def _close(self, h) -> None:
        if h and h.value:
            self.dll.MsiCloseHandle(h)

    def query(self, db_path: str, sql: str) -> list:
        """Read-only: rows of field 1 (string) for `sql` against the MSI database at db_path."""
        H = ctypes.c_ulong
        db, view, rec = H(0), H(0), H(0)
        try:
            rc = self.dll.MsiOpenDatabaseW(db_path, None, ctypes.byref(db))  # NULL persist = MSIDBOPEN_READONLY
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiOpenDatabaseW", f"opening {db_path} read-only", rc)
            rc = self.dll.MsiDatabaseOpenViewW(db, sql, ctypes.byref(view))
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiDatabaseOpenViewW", f"preparing '{sql}' on {db_path}", rc)
            rc = self.dll.MsiViewExecute(view, 0)
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiViewExecute", f"running '{sql}' on {db_path}", rc)
            rows = []
            while True:
                rc = self.dll.MsiViewFetch(view, ctypes.byref(rec))
                if rc == ERROR_NO_MORE_ITEMS:
                    break
                if rc != ERROR_SUCCESS:
                    raise MsiError("MsiViewFetch", f"reading '{sql}' on {db_path}", rc)
                try:
                    rows.append(self._string("MsiRecordGetStringW", f"reading a '{sql}' row on {db_path}",
                                             lambda b, n: self.dll.MsiRecordGetStringW(rec, 1, b, n)))
                finally:
                    self._close(rec)
                    rec = H(0)
            self.dll.MsiViewClose(view)
            return rows
        finally:
            self._close(rec)
            self._close(view)
            self._close(db)

    def _exec(self, db, sql: str, params: list | None = None, rows: bool = False) -> list:
        H = ctypes.c_ulong
        view, rec, arg = H(0), H(0), H(0)
        try:
            rc = self.dll.MsiDatabaseOpenViewW(db, sql, ctypes.byref(view))
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiDatabaseOpenViewW", f"preparing '{sql}'", rc)
            if params:
                arg = H(self.dll.MsiCreateRecord(len(params)))
                for i, v in enumerate(params, 1):
                    rc = (self.dll.MsiRecordSetInteger(arg, i, v) if isinstance(v, int)
                          else self.dll.MsiRecordSetStringW(arg, i, v))
                    if rc != ERROR_SUCCESS:
                        raise MsiError("MsiRecordSet", f"binding parameter {i} of '{sql}'", rc)
            rc = self.dll.MsiViewExecute(view, arg)
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiViewExecute", f"running '{sql}'", rc)
            out = []
            while rows:
                rc = self.dll.MsiViewFetch(view, ctypes.byref(rec))
                if rc == ERROR_NO_MORE_ITEMS:
                    break
                if rc != ERROR_SUCCESS:
                    raise MsiError("MsiViewFetch", f"reading '{sql}'", rc)
                try:
                    out.append((self._string("MsiRecordGetStringW", f"reading a '{sql}' row",
                                             lambda b, n: self.dll.MsiRecordGetStringW(rec, 1, b, n)),
                                self.dll.MsiRecordGetInteger(rec, 2)))
                finally:
                    self._close(rec)
                    rec = H(0)
            self.dll.MsiViewClose(view)
            return out
        finally:
            self._close(rec)
            self._close(arg)
            self._close(view)

    def make_quiet_copy(self, db_path: str) -> dict:
        """Edit (in place) a private COPY of a previous-version MSI so that installing it neither starts the
        RoofSpan services (ServiceControl install-start bit, msidbServiceControlEventStart = 1) nor launches the
        desktop shell (LaunchFirstRun). Releases before 0.5.0 ignore ROOFSPAN_COORDINATED; their reinstall would
        otherwise start services with Wait="yes", and one slow start (error 1920) rolls the whole reinstall
        back, leaving NO RoofSpan Office installed. The coordinator starts the services itself afterwards."""
        H = ctypes.c_ulong
        db = H(0)
        try:
            rc = self.dll.MsiOpenDatabaseW(db_path, ctypes.c_void_p(1), ctypes.byref(db))   # MSIDBOPEN_TRANSACT
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiOpenDatabaseW", f"opening {db_path} for update", rc)
            changed = []
            for name, event in self._exec(db, "SELECT `ServiceControl`, `Event` FROM `ServiceControl`", rows=True):
                if event & 1:
                    self._exec(db, "UPDATE `ServiceControl` SET `Event` = ? WHERE `ServiceControl` = ?",
                               [event & ~1, name])
                    changed.append(name)
            launch = [a for a, _ in self._exec(db, "SELECT `Action`, `Sequence` FROM `InstallExecuteSequence` "
                                                   "WHERE `Action` = 'LaunchFirstRun'", rows=True)]
            if launch:
                self._exec(db, "UPDATE `InstallExecuteSequence` SET `Condition` = '0' WHERE `Action` = 'LaunchFirstRun'")
            rc = self.dll.MsiDatabaseCommit(db)
            if rc != ERROR_SUCCESS:
                raise MsiError("MsiDatabaseCommit", f"saving {db_path}", rc)
            return {"service_starts_removed": changed, "first_run_launch_disabled": bool(launch)}
        finally:
            self._close(db)
