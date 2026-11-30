"""P0 Windows build: asInvoker upgrade coordinator, command-level privilege checks, build-info probe failure
classes and upgrade-coordinator provenance checks.

The PowerShell tests run the real ServicesBuild.psm1 functions under pwsh (skipped when pwsh is missing). On Linux
the "executables" are shell scripts; Windows-runtime behaviour (manifest, UAC, PyInstaller onefile) is covered by
the Windows acceptance commands in windows/BUILD.md, not here.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

WINDOWS = Path(__file__).resolve().parents[1]
WINBUILD = WINDOWS / "winbuild"
MODULE = WINDOWS / "installer" / "ServicesBuild.psm1"
for p in (str(WINDOWS), str(WINBUILD)):
    if p not in sys.path:
        sys.path.insert(0, p)

import upgrade_entry  # noqa: E402

PWSH = shutil.which("pwsh") or ("/root/pwsh/pwsh" if os.path.exists("/root/pwsh/pwsh") else None)
needs_pwsh = pytest.mark.skipif(PWSH is None or os.name == "nt", reason="pwsh + POSIX script fakes required")
SHA = "a" * 40
VER = (WINDOWS / "VERSION").read_text().strip()


# ---------- executable privilege architecture ----------

def test_spec_is_asinvoker():
    spec = (WINBUILD / "roofspan-upgrade.spec").read_text()
    assert "uac_admin=False" in spec and "uac_admin=True" not in spec


def test_build_info_needs_no_privilege_and_touches_nothing(monkeypatch, capsys):
    monkeypatch.setattr(upgrade_entry, "is_elevated", lambda: pytest.fail("build-info must not check privileges"))
    assert upgrade_entry.main(["--build-info"]) == 0
    info = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert info["service"] == "roofspan-upgrade" and info["build_contract"] == "roofspan-build-identity-v1"


@pytest.mark.parametrize("argv", [["resume"], ["uninstall"], ["run", "--msi", "x.msi"]])
def test_privileged_commands_refuse_unelevated_before_any_change(monkeypatch, tmp_path, capsys, argv):
    monkeypatch.setattr(upgrade_entry, "is_elevated", lambda: False)
    monkeypatch.setenv("ROOFSPAN_DATA_ROOT", str(tmp_path / "data"))
    for mod in ("upgrade.coordinator", "upgrade.winops", "db_bootstrap"):
        monkeypatch.setitem(sys.modules, mod, None)  # importing them would raise -> proves nothing ran
    assert upgrade_entry.main(argv) == upgrade_entry.EXIT_NOT_ELEVATED == 4
    assert "must run elevated" in capsys.readouterr().err
    assert not (tmp_path / "data").exists(), "no log/state written"


def test_status_is_read_only_and_unprivileged(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(upgrade_entry, "is_elevated", lambda: False)
    monkeypatch.setenv("ROOFSPAN_DATA_ROOT", str(tmp_path))
    assert upgrade_entry.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] is None


def test_every_coordinator_caller_is_elevated():
    bundle = (WINDOWS / "installer" / "bundle.wxs").read_text()
    i = bundle.index("roofspan-upgrade.exe") if "roofspan-upgrade.exe" in bundle else bundle.index("UpgradeExe")
    assert 'PerMachine="yes"' in bundle[i - 1500:i + 1500]
    assert '"/RU", "SYSTEM"' in (WINDOWS / "upgrade" / "winops.py").read_text()
    assert upgrade_entry.PRIVILEGED_COMMANDS == {"run", "resume", "uninstall"}


# ---------- PowerShell: probe + identity + provenance ----------

def _fake_exe(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + textwrap.dedent(body))
    path.chmod(0o755)
    return path


def _info(**kw):
    d = {"service": "roofspan-upgrade", "build_sha": SHA, "version": VER, "build_contract": "roofspan-build-identity-v1",
         "embedded": True, "fault_injection": False}
    d.update(kw)
    return json.dumps(d)


def _ps(script: str):
    full = f"$ErrorActionPreference='Stop'; Import-Module '{MODULE}' -Force; " + script
    return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", full], capture_output=True, text=True, timeout=120)


@needs_pwsh
def test_probe_success_and_failure_classes(tmp_path):
    ok = _fake_exe(tmp_path / "ok.exe", f"echo 'bootloader noise' 1>&2\necho '{_info()}'\n")
    cases = {
        str(tmp_path / "missing.exe"): "not_found",
        str(_fake_exe(tmp_path / "fail.exe", "echo boom 1>&2\nexit 7\n")): "exit_code",
        str(_fake_exe(tmp_path / "nojson.exe", "echo hello\n")): "no_json",
        str(_fake_exe(tmp_path / "badjson.exe", "echo '{not json'\n")): "invalid_json",
        str(_fake_exe(tmp_path / "hang.exe", "sleep 30\n")): "timeout",
    }
    script = f"$r = Invoke-BuildInfoProbe -ExePath '{ok}'; Write-Output ('OK ' + $r.Failure + '|' + $r.ExitCode + '|' + $r.Info.service + '|' + $r.StdErr); "
    for exe in cases:
        script += f"$r = Invoke-BuildInfoProbe -ExePath '{exe}' -TimeoutSeconds 3; Write-Output ('CASE {exe}=' + $r.Failure); "
    r = _ps(script)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert "OK |0|roofspan-upgrade|bootloader noise" in lines
    for exe, failure in cases.items():
        assert f"CASE {exe}={failure}" in lines, (exe, r.stdout)


@needs_pwsh
def test_probe_does_not_hang_when_child_keeps_stdout_open(tmp_path):
    exe = _fake_exe(tmp_path / "leak.exe", f"(sleep 60) &\necho '{_info()}'\nexit 0\n")
    r = _ps(f"$t=[Diagnostics.Stopwatch]::StartNew(); $p = Invoke-BuildInfoProbe -ExePath '{exe}' -TimeoutSeconds 3; "
            "Write-Output ($p.Failure + '|' + [int]$t.Elapsed.TotalSeconds)")
    assert r.returncode == 0, r.stderr
    failure, secs = r.stdout.strip().splitlines()[-1].split("|")
    assert failure == "timeout" and int(secs) < 30


@needs_pwsh
@pytest.mark.parametrize("override,needle", [
    ({"build_sha": "b" * 40}, "source mismatch"),
    ({"version": "9.9.9"}, "version mismatch"),
    ({"service": "roofspan-backend"}, "identity mismatch"),
    ({"embedded": False}, "embedded build identity"),
    ({"build_contract": "x"}, "build contract mismatch"),
    ({"fault_injection": True}, "fault_injection=True"),
])
def test_assert_build_info_rejects_wrong_identity(tmp_path, override, needle):
    exe = _fake_exe(tmp_path / "roofspan-upgrade.exe", f"echo '{_info(**override)}'\n")
    r = _ps(f"Assert-BuildInfo -ExePath '{exe}' -Service roofspan-upgrade -ExpectedSha {SHA} -ExpectedVersion {VER}")
    assert r.returncode != 0 and needle in (r.stderr + r.stdout)


def _stage_upgrade(tmp_path, fault=False):
    d = tmp_path / "upgrade"
    d.mkdir()
    exe = _fake_exe(d / "roofspan-upgrade.exe", f"echo '{_info(fault_injection=fault)}'\n")
    fl = "$true" if fault else "$false"
    r = _ps(f"Write-UpgradeProvenance -UpgradeDir '{d}' -Version {VER} -GitSha {SHA} -FaultInjection {fl} | Out-Null")
    assert r.returncode == 0, r.stderr
    return d, exe


def _verify(d, extra=""):
    return _ps(f"Assert-StagedUpgradeCoordinator -UpgradeDir '{d}' -ExpectedSha {SHA} -ExpectedVersion {VER} {extra} | Out-Null; 'VERIFIED'")


@needs_pwsh
def test_staged_coordinator_provenance_accepts_exact_binary(tmp_path):
    d, exe = _stage_upgrade(tmp_path)
    prov = json.loads((d / "roofspan-upgrade.build.json").read_text(encoding="utf-8-sig"))
    assert prov["sha256"] == hashlib.sha256(exe.read_bytes()).hexdigest() and prov["git_sha"] == SHA
    r = _verify(d)
    assert r.returncode == 0 and "VERIFIED" in r.stdout, r.stderr


@needs_pwsh
def test_staged_coordinator_rejects_missing_modified_stale_and_fault(tmp_path):
    d, exe = _stage_upgrade(tmp_path)
    exe.write_text(exe.read_text() + "# tampered\n")
    r = _verify(d)
    assert r.returncode != 0 and "modified after staging" in r.stderr
    r = _ps(f"Assert-StagedUpgradeCoordinator -UpgradeDir '{d}' -ExpectedSha {'c' * 40} -ExpectedVersion {VER}")
    assert r.returncode != 0 and "Run stage.ps1" in r.stderr
    exe.unlink()
    r = _verify(d)
    assert r.returncode != 0 and "coordinator missing" in r.stderr
    (tmp_path / "f").mkdir()
    fd, _ = _stage_upgrade(tmp_path / "f", fault=True)
    r = _verify(fd)
    assert r.returncode != 0 and "FAULT-INJECTION" in r.stderr
    assert _verify(fd, "-AllowFaultInjection $true").returncode == 0


def test_stage_and_build_wire_the_coordinator_checks():
    stage = (WINDOWS / "installer" / "stage.ps1").read_text()
    assert '(Join-Path $upgradeDir "roofspan-upgrade.exe")' in stage and "roofspan-upgrade.build.json" in stage
    assert stage.index("Assert-StagedUpgradeCoordinator") < stage.index('Write-StageStatus "complete"')
    build = (WINDOWS / "installer" / "build.ps1").read_text()
    assert build.index("Assert-StagedUpgradeCoordinator") < build.index("wix build .\\bundle.wxs")
    assert "[switch]$AllowTestFaultInjection" in build and "cannot be combined with signing" in build
    exes = (WINBUILD / "build_exes.ps1").read_text()
    assert "Write-UpgradeProvenance" in exes and "differs from the compiled one" in exes
    mod = MODULE.read_text()
    assert "RunAsInvoker" not in mod and "UseShellExecute = $false" in mod and "ReadToEndAsync" in mod
    wf = (WINDOWS.parent / ".github" / "workflows" / "windows-build-scripts.yml").read_text()
    assert "-AllowTestFaultInjection" in wf
