r"""roofspan-upgrade.exe - transactional RoofSpan Office upgrade coordinator.

  roofspan-upgrade.exe --build-info
  roofspan-upgrade.exe run --msi <RoofSpanOffice-X.msi> [--previous-msi <path>]   (Burn upgrade path)
  roofspan-upgrade.exe resume                                                    (boot task / next setup)
  roofspan-upgrade.exe status

Exit codes: 0 = COMPLETE (or nothing to recover), 1 = ROLLED_BACK (previous version healthy),
2 = FAILED (manual recovery required; verified backup retained), 3 = usage error,
4 = not elevated (privileged command refused before any change).

Privilege model: the executable manifest is asInvoker, so `--build-info` (and read-only `status`) run as the
calling user with no UAC prompt. `run`, `resume` and `uninstall` change the installed product, services, the
database and ProgramData, so they verify the process token is elevated FIRST and refuse otherwise. Their callers
are all elevated already: the per-machine Burn bundle (install / upgrade / rollback), the ONSTART recovery task
(LocalSystem) and the update service (LocalSystem). Manual recovery: an Administrator PowerShell.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import build_identity

EXIT = {"COMPLETE": 0, "NONE": 0, "ROLLED_BACK": 1, "FAILED": 2}
EXIT_NOT_ELEVATED = 4
PRIVILEGED_COMMANDS = frozenset({"run", "resume", "uninstall"})


def is_elevated() -> bool:
    """True when this process runs with an elevated (full administrator / LocalSystem) Windows token."""
    if os.name != "nt":
        return True  # Windows-only product; non-Windows hosts only run the Linux coordinator test-suite
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return False
    try:
        elevation = wintypes.DWORD(0)
        size = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(token, 20, ctypes.byref(elevation), ctypes.sizeof(elevation),  # TokenElevation
                                          ctypes.byref(size))
        return bool(ok) and elevation.value != 0
    finally:
        kernel32.CloseHandle(token)


def _logger(data_root: str) -> logging.Logger:
    log = logging.getLogger("roofspan.upgrade")
    if not log.handlers:
        os.makedirs(os.path.join(data_root, "logs"), exist_ok=True)
        fh = logging.FileHandler(os.path.join(data_root, "logs", "upgrade.log"), encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(fh)
        log.addHandler(logging.StreamHandler(sys.stdout))
        log.setLevel(logging.INFO)
    return log


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--build-info" in argv:
        build_identity.print_build_info("roofspan-upgrade")
        return 0
    ap = argparse.ArgumentParser(prog="roofspan-upgrade")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--msi", required=True)
    r.add_argument("--previous-msi", default="")
    sub.add_parser("resume")
    sub.add_parser("uninstall")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    if args.cmd in PRIVILEGED_COMMANDS and not is_elevated():
        sys.stderr.write(f"roofspan-upgrade {args.cmd} must run elevated (Administrator or LocalSystem). RoofSpan Setup "
                         "and the recovery task do this automatically; for manual recovery use an Administrator "
                         "PowerShell. No changes were made.\n")
        return EXIT_NOT_ELEVATED

    data_root = os.environ.get("ROOFSPAN_DATA_ROOT", r"C:\ProgramData\RoofSpan")
    install_root = os.environ.get("ROOFSPAN_INSTALL_ROOT", r"C:\Program Files\RoofSpan Office")
    from db_bootstrap import decrypt_super_password
    from upgrade.coordinator import Coordinator, StateStore
    from upgrade.winops import WinOps

    if args.cmd == "status":
        try:
            st = StateStore(os.path.join(data_root, "upgrade")).load() or {}
        except PermissionError:
            sys.stderr.write("roofspan-upgrade status: the upgrade state is readable by Administrators only; "
                             "run it from an Administrator PowerShell.\n")
            return EXIT_NOT_ELEVATED
        print(json.dumps({k: st.get(k) for k in ("attempt_id", "state", "target_version", "previous", "error",
                                                 "recovery_error", "backup_dir")}, default=str))
        return 0
    log = _logger(data_root)
    co = Coordinator(WinOps(), data_root, install_root, log, decrypt_super=decrypt_super_password,
                     self_exe=sys.executable if getattr(sys, "frozen", False) else None)
    if args.cmd == "uninstall":
        ops = WinOps()
        product = ops.installed_product()
        st = StateStore(os.path.join(data_root, "upgrade")).load() or {}
        # Burn also executes this as the ROLLBACK of a failed coordinator run. Only remove Office when the
        # installed product is the version this coordinator COMPLETED; never remove a restored previous version.
        if not product or st.get("state") != "COMPLETE" or product["version"] != st.get("target_version"):
            return 0
        rc = ops.msiexec(["/x", product["product_code"], "ROOFSPAN_COORDINATED=1"],
                         os.path.join(data_root, "logs", "uninstall-office.log"))
        return 0 if rc in (0, 1605, 3010) else rc
    if args.cmd == "resume":
        return EXIT.get(co.resume(), 2)
    state = co.run(args.msi, build_identity.VERSION, args.previous_msi or None)
    return EXIT.get(state, 2)


if __name__ == "__main__":
    sys.exit(main())
