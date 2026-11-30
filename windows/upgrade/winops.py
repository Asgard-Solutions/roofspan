"""Windows-native operations for the upgrade coordinator (services, msiexec, registry, ACLs, recovery task,
previous-package discovery, health). Every call is a thin wrapper so the coordinator can be unit-tested with
a fake implementation; real behavior is exercised by the `transactional-upgrade` Windows CI job.
"""
from __future__ import annotations

import os
import subprocess
import time
import urllib.request

SERVICES = ("RoofSpanBackend", "RoofSpanRelayConnector", "RoofSpanUpdateService")
PG_SERVICE = "RoofSpanPostgreSQL"
BROKER_SERVICE = "RoofSpanUpdateBroker"  # on demand (Manual); must exist, need not run
REG_KEY = r"SOFTWARE\RoofSpan\Office\Upgrade"
TASK_NAME = r"RoofSpan\UpgradeRecovery"
UPGRADE_CODE = "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}"  # constants.wxi RoofSpanUpgradeCode
PRODUCT_PROPS = ("InstallSource", "PackageName", "LastUsedSource", "LocalPackage", "ProductName")


def _run(args: list, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


class WinOps:
    def service_status(self, name: str) -> str | None:
        import win32service
        import win32serviceutil
        try:
            state = win32serviceutil.QueryServiceStatus(name)[1]
        except Exception:
            return None
        return {win32service.SERVICE_RUNNING: "running", win32service.SERVICE_STOPPED: "stopped"}.get(state, "pending")

    def service_image_path(self, name: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}") as k:
                return winreg.QueryValueEx(k, "ImagePath")[0]
        except OSError:
            return None

    def stop_service(self, name: str, timeout: int = 120) -> None:
        if self.service_status(name) in (None, "stopped"):
            return
        _run(["sc.exe", "stop", name])
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.service_status(name) in (None, "stopped"):
                return
            time.sleep(2)
        raise RuntimeError(f"service {name} did not stop")

    def start_service(self, name: str, timeout: int = 180) -> None:
        if self.service_status(name) == "running":
            return
        _run(["sc.exe", "start", name])
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.service_status(name) == "running":
                return
            time.sleep(2)
        raise RuntimeError(f"service {name} did not start")

    def msiexec(self, args: list, log_path: str) -> int:
        p = _run(["msiexec.exe"] + args + ["/qn", "/norestart", "/l*v", log_path], timeout=3600)
        return p.returncode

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
        """SYSTEM + Administrators only; inheritance removed (ordinary local users excluded)."""
        os.makedirs(path, exist_ok=True)
        p = _run(["icacls", path, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"])
        if p.returncode != 0:
            raise RuntimeError(f"could not protect {path} (icacls exit {p.returncode})")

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
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.status, r.read(200000).decode("utf-8", "replace")
        except Exception as e:
            return getattr(e, "code", 0) or 0, ""

    def run_exe(self, args: list, timeout: int = 3600) -> subprocess.CompletedProcess:
        return _run(args, timeout=timeout)
