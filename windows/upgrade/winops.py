"""Windows-native operations for the upgrade coordinator (services, msiexec, registry, ACLs, recovery task,
previous-package discovery, health). Every call is a thin wrapper so the coordinator can be unit-tested with
a fake implementation; real behavior is exercised by the `transactional-upgrade` Windows CI job.
"""
from __future__ import annotations

import ntpath
import os
import shutil
import subprocess
import urllib.request

SERVICES = ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService")  # START order
# STOP order: dependents first. RoofSpanRelayConnector has <ServiceDependency Id="RoofSpanBackend"/>; the SCM
# rejects a stop of RoofSpanBackend while it runs (ERROR_DEPENDENT_SERVICES_RUNNING 1051).
STOP_ORDER = ("RoofSpanUpdateService", "RoofSpanRelayConnector", "RoofSpanBackend")
PG_SERVICE = "RoofSpanPostgreSQL"
BROKER_SERVICE = "RoofSpanUpdateBroker"  # on demand (Manual); must exist, need not run
REG_KEY = r"SOFTWARE\RoofSpan\Office\Upgrade"
TASK_NAME = r"RoofSpan\UpgradeRecovery"
UPGRADE_CODE = "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}"  # constants.wxi RoofSpanUpgradeCode
PROTECTED_SDDL = "D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
PRODUCT_PROPS = ("InstallSource", "PackageName", "LastUsedSource", "LocalPackage", "ProductName")


def _run(args: list, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


class WinOps:
    @property
    def svc(self):
        from .svcctl import ServiceController
        if getattr(self, "_svc", None) is None:
            self._svc = ServiceController()
        return self._svc

    def service_status(self, name: str) -> str | None:
        """'running' / 'stopped' / 'pending'; None ONLY if the service does not exist. A failed query raises."""
        from .svcctl import RUNNING, STOPPED
        s = self.svc.status(name)
        if s is None:
            return None
        return {RUNNING: "running", STOPPED: "stopped"}.get(s["state"], "pending")

    def service_image_path(self, name: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}") as k:
                return winreg.QueryValueEx(k, "ImagePath")[0]
        except OSError:
            return None

    def stop_service(self, name: str, timeout: int = 120) -> dict:
        """Documented SCM stop with native error evaluation; returns the diagnostic record (raises on failure)."""
        from .svcctl import _exe_of
        return self.svc.stop(name, timeout=timeout, expected_exe=_exe_of(self.service_image_path(name) or "") or None)

    def start_service(self, name: str, timeout: int = 180) -> dict:
        return self.svc.start(name, timeout=timeout)

    def service_preflight(self) -> dict:
        """Read-only: SCM query/config access for every application service, the stop order matches the
        installed dependencies, and the process snapshot used to confirm process exit works and sees each
        running service's process. Problems are returned, never raised mid-way."""
        from .svcctl import _exe_of
        out, problems = {"services": {}, "problems": []}, []
        try:
            snap = self.svc.scm.snapshot()
            out["process_snapshot"] = f"ok ({len(snap)} processes)"
        except Exception as e:  # noqa: BLE001
            snap, out["process_snapshot"] = None, f"failed: {e}"
            problems.append(f"process snapshot failed ({e})")
        position = {n: i for i, n in enumerate(STOP_ORDER)}
        for name in SERVICES:
            try:
                d = self.svc.describe(name)
            except Exception as e:  # noqa: BLE001
                problems.append(f"{name}: cannot be queried ({e})")
                continue
            if not d.get("installed"):
                problems.append(f"{name}: not installed")
                continue
            errs = [f"{k}: {v['error']}" for k, v in d.items() if isinstance(v, dict) and "error" in v]
            problems += [f"{name}: {e}" for e in errs]
            st, cfg = d.get("status") or {}, d.get("config") or {}
            out["services"][name] = {"state": st.get("state"), "pid": st.get("pid"), "start_type": cfg.get("start_type")}
            deps = d.get("active_dependents") if isinstance(d.get("active_dependents"), list) else []
            for dep in deps:
                if position.get(dep, -1) > position.get(name, -1):
                    problems.append(f"{name}: running dependent {dep} would be stopped after it (stop order is wrong)")
                elif dep not in position:
                    problems.append(f"{name}: non-RoofSpan service {dep} depends on it and is running")
            exe = ntpath.basename(_exe_of(cfg.get("binary_path") or "")).lower()
            if snap is not None and st.get("state") == "running" and st.get("pid"):
                p = snap.get(st["pid"])
                if not p or (exe and p["name"].lower() != exe):
                    problems.append(f"{name}: running process {st['pid']} not visible as {exe or 'its executable'} "
                                    "in the process snapshot")
        out["problems"] = problems
        return out

    def describe_service(self, name: str) -> dict:
        return self.svc.describe(name)

    def suspend_failure_actions(self, name: str) -> dict | None:
        return self.svc.suspend_failure_actions(name)

    def restore_failure_actions(self, name: str, saved: dict) -> str:
        return self.svc.restore_failure_actions(name, saved)

    def msiexec(self, args: list, log_path: str) -> int:
        p = _run(["msiexec.exe"] + args + ["/qn", "/norestart", "/l*v", log_path], timeout=3600)
        return p.returncode

    def msi_quiet_copy(self, src: str, dst: str) -> dict:
        shutil.copyfile(src, dst)
        return self._msi().make_quiet_copy(dst)

    def _msi(self):
        from .msiapi import Msi
        if not hasattr(self, "_msi_api"):
            self._msi_api = Msi()
        return self._msi_api

    def installed_products(self) -> list:
        """Every installed product with the RoofSpan Office UpgradeCode (native msi.dll; no COM)."""
        msi, out = self._msi(), []
        for code in msi.related_products(UPGRADE_CODE):
            info = {"product_code": code, "version": msi.product_info(code, "VersionString")}
            for prop in PRODUCT_PROPS:
                try:
                    info[prop] = msi.product_info(code, prop) or ""
                except Exception:  # noqa: BLE001 - optional source information
                    info[prop] = ""
            out.append(info)
        return out

    def installed_product(self) -> dict | None:
        """The single installed RoofSpan Office MSI: product code, version and source information."""
        products = self.installed_products()
        if len(products) > 1:
            listed = ", ".join(f"{p['product_code']} {p['version']}" for p in products)
            raise RuntimeError(f"more than one RoofSpan Office product is registered ({listed}); refusing to guess")
        return products[0] if products else None

    def msi_properties(self, msi_path: str) -> dict:
        """Read-only identity + cabinet inspection of an MSI file (native msi.dll; no COM)."""
        msi = self._msi()
        out = {}
        for prop in ("ProductCode", "ProductVersion", "UpgradeCode", "ProductName"):
            rows = msi.query(msi_path, f"SELECT `Value` FROM `Property` WHERE `Property`='{prop}'")
            out[prop] = rows[0] if rows else None
        cabs = [c for c in msi.query(msi_path, "SELECT `Cabinet` FROM `Media`") if c]
        names = set(msi.query(msi_path, "SELECT `Name` FROM `_Streams`"))
        out["embedded_cabinets"] = [c for c in cabs if c.startswith("#")]
        out["external_cabinets"] = [c for c in cabs if not c.startswith("#")]
        out["cabinets_present"] = bool(out["embedded_cabinets"]) and all(c[1:] in names for c in out["embedded_cabinets"])
        return out

    def package_cache_candidates(self, product: dict) -> list:
        """Full MSIs Burn cached for the installed product, most likely first: the registered InstallSource +
        PackageName, the registered LastUsedSource, the version's own cache folder, then any other cached
        RoofSpanOffice-*.msi (validated later; older versions are rejected, never selected)."""
        out = []
        name = product.get("PackageName") or ""
        for src in [product.get("InstallSource") or ""] + [(product.get("LastUsedSource") or "").split(";")[-1]]:
            if src and name:
                out.append(os.path.join(src, name))
        root = os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "Package Cache")
        if os.path.isdir(root):
            version = product.get("version") or ""
            try:
                entries = os.listdir(root)
            except OSError:
                entries = []
            dirs = sorted(entries, key=lambda d: (not d.endswith("-" + version), d))
            for d in dirs:
                p = os.path.join(root, d)
                try:  # another vendor's unreadable or vanishing folder must not hide the valid candidates
                    names = sorted(os.listdir(p)) if os.path.isdir(p) else []
                except OSError:
                    continue
                out += [os.path.join(p, f) for f in names if f.lower().startswith("roofspanoffice-")
                        and f.lower().endswith(".msi")]
        return [p for p in dict.fromkeys(out) if os.path.isfile(p)]

    def free_bytes(self, path: str) -> int:
        import shutil
        return shutil.disk_usage(path).free

    def protect_directory(self, path: str) -> None:
        """Owner Administrators + protected DACL SYSTEM/Administrators full control, propagated to existing
        children. Replaces the old `icacls /grant:r`, which kept a planted owner and its explicit ACEs
        (C:\ProgramData\RoofSpan inherits ProgramData's 'Users may create, CREATOR OWNER full control')."""
        import win32security
        os.makedirs(path, exist_ok=True)
        sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            PROTECTED_SDDL, win32security.SDDL_REVISION_1)
        info = (win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION
                | win32security.PROTECTED_DACL_SECURITY_INFORMATION)
        win32security.SetNamedSecurityInfo(path, win32security.SE_FILE_OBJECT, info,
                                           win32security.ConvertStringSidToSid("S-1-5-32-544"), None,
                                           sd.GetSecurityDescriptorDacl(), None)

    def owner_trusted(self, path: str) -> bool:
        """True when SYSTEM or Administrators own `path` (anything a standard user created is refused)."""
        import win32security
        sd = win32security.GetNamedSecurityInfo(path, win32security.SE_FILE_OBJECT, win32security.OWNER_SECURITY_INFORMATION)
        return win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) in ("S-1-5-18", "S-1-5-32-544")

    def file_sddl(self, path: str) -> str:
        import win32security
        sd = win32security.GetFileSecurity(path, win32security.DACL_SECURITY_INFORMATION)
        return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(
            sd, win32security.SDDL_REVISION_1, win32security.DACL_SECURITY_INFORMATION)

    def apply_sddl(self, path: str, sddl: str) -> None:
        import win32security
        sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, win32security.SDDL_REVISION_1)
        win32security.SetFileSecurity(path, win32security.DACL_SECURITY_INFORMATION, sd)

    def register_recovery_task(self, exe: str) -> None:
        p = _run(["schtasks.exe", "/Create", "/F", "/TN", TASK_NAME, "/SC", "ONSTART", "/RU", "SYSTEM",
                  "/RL", "HIGHEST", "/TR", f'"{exe}" resume'])
        if p.returncode != 0:
            raise RuntimeError(f"could not register the boot recovery task (schtasks exit {p.returncode})")

    def remove_recovery_task(self) -> None:
        _run(["schtasks.exe", "/Delete", "/F", "/TN", TASK_NAME])

    def coordinated_version(self) -> str | None:
        """Version last COMPLETED by the coordinator (written only on COMPLETE)."""
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return winreg.QueryValueEx(k, "CoordinatedVersion")[0]
        except OSError:
            return None

    def set_coordinated_version(self, version: str) -> None:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, "CoordinatedVersion", 0, winreg.REG_SZ, version)

    def http_get(self, url: str, timeout: int = 10) -> tuple[int, str]:
        # Loopback health checks must never go through the user's/WinINET proxy (urllib reads it from the
        # registry on Windows and does not bypass 127.0.0.1 unless ProxyOverride lists it).
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=timeout) as r:
                return r.status, r.read(200000).decode("utf-8", "replace")
        except Exception as e:
            return getattr(e, "code", 0) or 0, ""

    def run_exe(self, args: list, timeout: int = 3600) -> subprocess.CompletedProcess:
        return _run(args, timeout=timeout)
