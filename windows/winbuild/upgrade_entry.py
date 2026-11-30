r"""roofspan-upgrade.exe - transactional RoofSpan Office upgrade coordinator.

  roofspan-upgrade.exe --build-info
  roofspan-upgrade.exe run --msi <RoofSpanOffice-X.msi> [--previous-msi <path>]   (Burn upgrade path)
  roofspan-upgrade.exe resume                                                    (boot task / next setup)
  roofspan-upgrade.exe status
  roofspan-upgrade.exe diagnose [--previous-msi <path>]                          (read-only Windows Installer report)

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


def uninstall(ops, data_root: str, log) -> int:
    """Burn runs this both for a real bundle uninstall AND as the ROLLBACK of a failed `run` (e.g. a PREFLIGHT
    failure that left the previous version untouched or restored). Office is removed ONLY when this coordinator
    version COMPLETED the upgrade and exactly that version is installed. The decision is made from the state
    file first, so a rollback never needs (or fails on) Windows Installer access."""
    st = _load_state(data_root)
    mine = build_identity.VERSION
    completed_here = st.get("state") == "COMPLETE" and st.get("target_version") == mine
    # A LATER attempt (another version) may have replaced state.json; the registry still records that this
    # coordinator's version was completed. Never when the latest attempt is our own unfinished/failed run.
    try:
        completed_earlier = (st.get("target_version") != mine and st.get("state") in ("COMPLETE", "ROLLED_BACK")
                             and ops.coordinated_version() == mine)
    except Exception:  # noqa: BLE001
        completed_earlier = False
    if not (completed_here or completed_earlier):
        log.info("uninstall: nothing to remove (last upgrade state %s for %s; this coordinator is %s); "
                 "the installed RoofSpan Office is left in place", st.get("state"), st.get("target_version"), mine)
        return 0
    st = {**st, "target_version": mine}
    try:
        product = ops.installed_product()
    except Exception as e:  # noqa: BLE001
        log.error("uninstall: could not read the installed product (%s); nothing was removed", e)
        return 0
    if not product or product["version"] != st.get("target_version"):
        log.info("uninstall: installed product %s is not %s; nothing removed", product and product["version"],
                 st.get("target_version"))
        return 0
    from upgrade.winops import STOP_ORDER
    for name in STOP_ORDER:   # dependents first, so msiexec never meets a running dependent (error 1051)
        try:
            rec = ops.stop_service(name)
            log.info("uninstall: stop %s: %s", name, (rec or {}).get("outcome"))
        except Exception as e:  # noqa: BLE001 - Windows Installer's own StopServices still runs
            log.warning("uninstall: stop %s failed (%s); continuing with Windows Installer removal", name, e)
    rc = ops.msiexec(["/x", product["product_code"], "ROOFSPAN_COORDINATED=1"],
                     os.path.join(data_root, "logs", "uninstall-office.log"))
    return 0 if rc in (0, 1605, 3010) else rc


def _load_state(data_root: str) -> dict:
    try:
        with open(os.path.join(data_root, "upgrade", "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _service_problem(d: dict) -> str | None:
    if d.get("error"):
        return d["error"]
    if not d.get("installed"):
        return "not installed"
    for key in ("status", "config", "active_dependents"):
        if isinstance(d.get(key), dict) and "error" in d[key]:
            return f"{key} query failed: {d[key]['error']}"
    cfg = d.get("config") or {}
    if cfg.get("start_type") == "disabled":
        return "is disabled (an upgrade could not restart it)"
    if os.name == "nt" and cfg.get("binary_path"):
        from upgrade.svcctl import _exe_of
        exe = _exe_of(cfg["binary_path"])
        if exe and not os.path.isfile(exe):
            return f"registered executable is missing: {exe}"
    return None


def diagnose(data_root: str, previous_msi_override: str | None = None, ops=None) -> dict:
    """READ-ONLY: what an upgrade would discover. Writes nothing, needs no elevation, Python or repository."""
    from upgrade import previous_msi
    from upgrade.winops import BROKER_SERVICE, PG_SERVICE, SERVICES, STOP_ORDER, UPGRADE_CODE, WinOps
    ops = ops or WinOps()
    r = {"tool": "roofspan-upgrade diagnose", "coordinator_version": build_identity.VERSION,
         "coordinator_build_sha": build_identity.BUILD_SHA, "read_only": True, "elevated": is_elevated(),
         "upgrade_code": UPGRADE_CODE, "installed_products": [], "installed_product": None,
         "previous_msi": {"override": previous_msi_override, "selected": None, "candidates": []},
         "upgrade_state": None, "services": [], "errors": [], "previous_msi_ready": False,
         "service_configuration_ok": False, "ready_for_upgrade": False,
         "readiness_note": ("read-only: confirms Windows Installer discovery and service configuration only; it "
                            "cannot prove that a future service shutdown or the upgrade itself will succeed")}
    try:
        r["installed_products"] = ops.installed_products()
    except Exception as e:  # noqa: BLE001
        r["errors"].append(f"installed product discovery: {e}")
    if len(r["installed_products"]) == 1:
        prev = r["installed_product"] = r["installed_products"][0]
        try:
            path, report = previous_msi.select(ops, prev, previous_msi_override)
            r["previous_msi"].update({"selected": path, "candidates": report})
            if not path:
                r["errors"].append(previous_msi.failure_message(prev, report, previous_msi_override))
        except Exception as e:  # noqa: BLE001
            r["errors"].append(f"previous MSI discovery: {e}")
    elif len(r["installed_products"]) > 1:
        r["errors"].append("more than one RoofSpan Office product is registered")
    elif not r["errors"]:
        r["errors"].append("RoofSpan Office is not installed")
    path = os.path.join(data_root, "upgrade", "state.json")
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict):
            raise ValueError("state.json is not an object")
        r["upgrade_state"] = {k: st.get(k) for k in ("attempt_id", "state", "target_version", "error",
                                                     "recovery_error", "updated_utc")}
    except FileNotFoundError:
        r["upgrade_state"] = "none"
    except (OSError, ValueError) as e:
        r["upgrade_state"] = f"not readable ({type(e).__name__}; run from an Administrator PowerShell to include it)"
    r["previous_msi_ready"] = bool(r["installed_product"] and r["previous_msi"]["selected"])
    r["service_stop_order"], r["service_start_order"] = list(STOP_ORDER), list(SERVICES)
    for name in (PG_SERVICE,) + tuple(SERVICES) + (BROKER_SERVICE,):
        try:
            r["services"].append(ops.describe_service(name))
        except Exception as e:  # noqa: BLE001
            r["services"].append({"service": name, "error": str(e)[:300]})
    by = {d["service"]: d for d in r["services"]}
    svc_ok = True
    for name in (PG_SERVICE,) + tuple(SERVICES):
        problem = _service_problem(by[name])
        if problem:
            svc_ok = False
            r["errors"].append(f"service {name}: {problem}")
    broker = by[BROKER_SERVICE]
    if broker.get("error") or "error" in (broker.get("status") or {}):
        r["notes"] = [f"{BROKER_SERVICE} could not be queried: {broker.get('error') or broker['status']['error']}"]
    elif not broker.get("installed"):
        r["notes"] = [f"{BROKER_SERVICE} is not installed (expected before 0.5.0); the upgrade installs it"]
    try:
        r["service_preflight"] = pre = ops.service_preflight()   # the exact read-only check PREFLIGHT runs
        for problem in pre.get("problems", []):
            svc_ok = False
            r["errors"].append(f"service preflight: {problem}")
    except Exception as e:  # noqa: BLE001
        svc_ok = False
        r["errors"].append(f"service preflight: {e}")
    r["service_configuration_ok"] = svc_ok
    r["ready_for_upgrade"] = r["previous_msi_ready"] and svc_ok
    return r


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
    d = sub.add_parser("diagnose")
    d.add_argument("--previous-msi", default="")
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

    if args.cmd == "diagnose":
        report = diagnose(data_root, args.previous_msi or None)
        print(json.dumps(report, indent=2, default=str))
        return 0 if report["ready_for_upgrade"] else 1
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
        return uninstall(WinOps(), data_root, log)
    if args.cmd == "resume":
        return EXIT.get(co.resume(), 2)
    state = co.run(args.msi, build_identity.VERSION, args.previous_msi or None)
    if state == "COMPLETE" and co.st.get("reboot_required"):
        return 3010   # Burn's default ExePackage handling: success, schedule a reboot (files were in use)
    return EXIT.get(state, 2)


if __name__ == "__main__":
    sys.exit(main())
