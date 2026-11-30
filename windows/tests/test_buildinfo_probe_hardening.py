"""Iteration 145: extra adversarial checks of ServicesBuild.psm1 build-info probe + upgrade provenance under pwsh.
Linux-only (POSIX shell fakes); Windows runtime behaviour (UAC/manifest/onefile) is NOT covered here."""
import hashlib
import json
import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
MODULE = WINDOWS / "installer" / "ServicesBuild.psm1"
PWSH = shutil.which("pwsh") or ("/root/pwsh/pwsh" if os.path.exists("/root/pwsh/pwsh") else None)
pytestmark = pytest.mark.skipif(PWSH is None or os.name == "nt", reason="pwsh + POSIX fakes required")
SHA = "a" * 40
VER = (WINDOWS / "VERSION").read_text().strip()


def _info(**kw):
    d = {"service": "roofspan-upgrade", "build_sha": SHA, "version": VER, "build_contract": "roofspan-build-identity-v1",
         "embedded": True, "fault_injection": False}
    d.update(kw)
    return json.dumps(d)


def _exe(path: Path, body: str, mode=0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + textwrap.dedent(body))
    path.chmod(mode)
    return path


def _ps(script: str, timeout=120):
    full = f"$ErrorActionPreference='Stop'; Import-Module '{MODULE}' -Force; " + script
    return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", full],
                          capture_output=True, text=True, timeout=timeout)


def _probe(exe, t=3):
    r = _ps(f"$r = Invoke-BuildInfoProbe -ExePath '{exe}' -TimeoutSeconds {t}; "
            "Write-Output ('RES=' + $r.Failure + '|' + $r.ExitCode + '|' + $r.Info.service + '|' + $r.Detail)")
    assert r.returncode == 0, r.stderr
    return [l for l in r.stdout.splitlines() if l.startswith("RES=")][-1][4:].split("|")


# Probe: large stdout+stderr must not deadlock (async reads)
def test_large_streams_no_deadlock(tmp_path):
    exe = _exe(tmp_path / "big.exe", f"head -c 300000 /dev/zero | tr '\\0' 'e' 1>&2\nhead -c 300000 /dev/zero | tr '\\0' 'o'\necho\necho '{_info()}'\n")
    t = time.time()
    res = _probe(exe, 20)
    assert res[0] == "" and res[2] == "roofspan-upgrade", res
    assert time.time() - t < 20


# Probe: hang must be bounded close to the timeout
def test_hang_bounded(tmp_path):
    exe = _exe(tmp_path / "hang.exe", "sleep 120\n")
    t = time.time()
    res = _probe(exe, 2)
    el = time.time() - t
    assert res[0] == "timeout" and el < 20, (res, el)


# Probe: non-executable file -> launch_failed (not a generic crash)
def test_launch_failed(tmp_path):
    exe = _exe(tmp_path / "noexec.exe", "echo hi\n", mode=0o644)
    assert _probe(exe)[0] == "launch_failed"


# Probe: path with spaces works (CreateProcess-style, no shell)
def test_path_with_spaces(tmp_path):
    exe = _exe(tmp_path / "dir with space" / "roofspan-upgrade.exe", f"echo '{_info()}'\n")
    assert _probe(exe)[0] == ""


# Probe: nonzero exit wins even if JSON printed
def test_nonzero_exit_with_json(tmp_path):
    exe = _exe(tmp_path / "e.exe", f"echo '{_info()}'\nexit 3\n")
    res = _probe(exe)
    assert res[0] == "exit_code" and res[1] == "3"


# Probe: last JSON line is used (noise after)
def test_last_json_line(tmp_path):
    exe = _exe(tmp_path / "j.exe", f"echo '{{\"service\":\"old\"}}'\necho '{_info()}'\necho trailing-noise\n")
    assert _probe(exe)[2] == "roofspan-upgrade"


# Assert-BuildInfo error message classes are distinct
@pytest.mark.parametrize("body,needle", [
    ("exit 9\n", "--build-info failed (exit code 9)"),
    ("echo nope\n", "did not return build-info JSON"),
    ("echo '{bad'\n", "invalid build-info JSON"),
    ("sleep 200\n", None),
])
def test_assert_buildinfo_messages(tmp_path, body, needle):
    exe = _exe(tmp_path / "roofspan-upgrade.exe", body)
    if needle is None:
        pytest.skip("default 120s timeout not exercised here (covered by probe timeout test)")
    r = _ps(f"Assert-BuildInfo -ExePath '{exe}' -Service roofspan-upgrade -ExpectedSha {SHA} -ExpectedVersion {VER}")
    assert r.returncode != 0 and needle in (r.stdout + r.stderr), r.stderr


def test_assert_buildinfo_missing(tmp_path):
    r = _ps(f"Assert-BuildInfo -ExePath '{tmp_path / 'nope.exe'}' -Service roofspan-upgrade -ExpectedSha {SHA} -ExpectedVersion {VER}")
    assert r.returncode != 0 and "executable not found" in r.stderr


def _stage(d: Path, exe_fault=False, prov_fault=False):
    _exe(d / "roofspan-upgrade.exe", f"echo '{_info(fault_injection=exe_fault)}'\n")
    fl = "$true" if prov_fault else "$false"
    r = _ps(f"Write-UpgradeProvenance -UpgradeDir '{d}' -Version {VER} -GitSha {SHA} -FaultInjection {fl} | Out-Null")
    return r


def _verify(d, extra=""):
    return _ps(f"Assert-StagedUpgradeCoordinator -UpgradeDir '{d}' -ExpectedSha {SHA} -ExpectedVersion {VER} {extra} | Out-Null; 'VERIFIED'")


# Provenance missing
def test_missing_provenance(tmp_path):
    d = tmp_path / "u"
    _stage(d)
    (d / "roofspan-upgrade.build.json").unlink()
    r = _verify(d)
    assert r.returncode != 0 and "provenance missing" in r.stderr


# Provenance says production, exe is fault build -> rejected even with allow
def test_prov_prod_exe_fault(tmp_path):
    d = tmp_path / "u"
    assert _stage(d, exe_fault=True, prov_fault=False).returncode == 0
    assert _verify(d).returncode != 0
    r = _verify(d, "-AllowFaultInjection $true")
    assert r.returncode != 0 and "fault_injection" in r.stderr


# Provenance says fault, exe is production -> rejected
def test_prov_fault_exe_prod(tmp_path):
    d = tmp_path / "u"
    _stage(d, exe_fault=False, prov_fault=True)
    r = _verify(d, "-AllowFaultInjection $true")
    assert r.returncode != 0


# Provenance version mismatch
def test_prov_wrong_version(tmp_path):
    d = tmp_path / "u"
    _stage(d)
    r = _ps(f"Assert-StagedUpgradeCoordinator -UpgradeDir '{d}' -ExpectedSha {SHA} -ExpectedVersion 0.0.1")
    assert r.returncode != 0 and "Run stage.ps1" in r.stderr


# Provenance tampered to match a tampered exe but exe identity still wrong SHA -> rejected by build-info
def test_consistent_tamper_wrong_sha(tmp_path):
    d = tmp_path / "u"
    _exe(d / "roofspan-upgrade.exe", f"echo '{_info(build_sha='b' * 40)}'\n")
    _ps(f"Write-UpgradeProvenance -UpgradeDir '{d}' -Version {VER} -GitSha {SHA} -FaultInjection $false | Out-Null")
    r = _verify(d)
    assert r.returncode != 0 and "source mismatch" in r.stderr


# Stage dir path with spaces and [brackets] (Windows user paths)
def test_provenance_special_path(tmp_path):
    d = tmp_path / "Asgard Solutions [x]" / "upgrade"
    r = _stage(d)
    assert r.returncode == 0, r.stderr
    v = _verify(d)
    assert v.returncode == 0 and "VERIFIED" in v.stdout, v.stderr


# Provenance file contents match exe hash
def test_provenance_content(tmp_path):
    d = tmp_path / "u"
    _stage(d)
    p = json.loads((d / "roofspan-upgrade.build.json").read_text(encoding="utf-8-sig"))
    assert p["component"] == "roofspan-upgrade" and p["fault_injection"] is False and p["version"] == VER
    assert p["sha256"] == hashlib.sha256((d / "roofspan-upgrade.exe").read_bytes()).hexdigest()
