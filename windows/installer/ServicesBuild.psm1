# Service-executable provenance shared by winbuild\build_exes.ps1 (writer) and installer\build.ps1 (verifier).
# The list below must equal winbuild\targets.py SERVICE_TARGETS (enforced by windows/tests).
$ErrorActionPreference = "Stop"

$script:RequiredServices = @("roofspan-backend", "roofspan-relay-connector", "roofspan-update-service", "roofspan-update-broker")
$script:ManifestName = "services-build-manifest.json"
$script:ManifestSchema = "roofspan-services-build-v1"

function Get-RoofSpanRequiredServices { return ,@($script:RequiredServices) }

function Get-ServicesBuildManifestPath([string]$ServicesDir) { return (Join-Path $ServicesDir $script:ManifestName) }

function Get-ServiceExeSha256([string]$Path) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

# Fails the build unless EVERY required service was built in this run and is present in $OutDir.
function Write-ServicesBuildManifest {
  param([Parameter(Mandatory=$true)][string]$OutDir, [Parameter(Mandatory=$true)][string]$Version,
        [Parameter(Mandatory=$true)][string]$GitSha, [Parameter(Mandatory=$true)][System.Collections.IDictionary]$BuiltHashes)
  $exes = [ordered]@{}
  foreach ($svc in $script:RequiredServices) {
    $exe = Join-Path $OutDir "$svc\$svc.exe"
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf) -or -not $BuiltHashes.Contains($svc)) {
      throw "Required service executable missing after build: $exe. Packaging must not start."
    }
    $sha = Get-ServiceExeSha256 $exe
    if ($sha -ne $BuiltHashes[$svc]) { throw "Staged $svc.exe ($sha) is not the executable PyInstaller just built ($($BuiltHashes[$svc]))." }
    $exes[$svc] = [ordered]@{ path = "$svc\$svc.exe"; sha256 = $sha; size = (Get-Item -LiteralPath $exe).Length }
  }
  $path = Get-ServicesBuildManifestPath $OutDir
  [ordered]@{ schema = $script:ManifestSchema; version = $Version; git_sha = $GitSha; executables = $exes } |
    ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -LiteralPath $path
  return $path
}

# Packaging gate: the staged executables must be byte-identical to what build_exes.ps1 produced for this source.
function Assert-ServicesBuildManifest {
  param([Parameter(Mandatory=$true)][string]$ServicesDir, [Parameter(Mandatory=$true)][string]$Version,
        [Parameter(Mandatory=$true)][string]$GitSha)
  $path = Get-ServicesBuildManifestPath $ServicesDir
  if (-not (Test-Path -LiteralPath $path)) { throw "Staging incomplete - missing '$path'. Run installer\stage.ps1 first." }
  $m = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
  if ($m.schema -ne $script:ManifestSchema -or $m.git_sha -ne $GitSha -or $m.version -ne $Version) {
    throw "Services build manifest is stale (SHA=$($m.git_sha) version=$($m.version); expected $GitSha $Version). Remove _stage and run stage.ps1 again."
  }
  $names = @($m.executables.PSObject.Properties.Name | Sort-Object)
  if (($names -join ",") -ne (@($script:RequiredServices | Sort-Object) -join ",")) {
    throw "Services build manifest lists [$($names -join ', ')]; expected [$($script:RequiredServices -join ', ')]."
  }
  foreach ($svc in $script:RequiredServices) {
    $exe = Join-Path $ServicesDir "$svc\$svc.exe"
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Staging incomplete - missing '$exe'. Run installer\stage.ps1 first." }
    $actual = Get-ServiceExeSha256 $exe
    $expected = $m.executables.$svc.sha256
    if ($actual -ne $expected) { throw "Staged $svc.exe ($actual) is not the executable built by build_exes.ps1 ($expected); refusing to package it." }
    Write-Host "==> Verified staged $svc.exe is the built executable (SHA-256 $actual)"
  }
  return $m
}

# Runs `<exe> --build-info` directly (no shell, no elevation) and returns a structured result. Never throws for
# process outcomes; the caller turns Failure into a specific build error. Failure is one of:
#   not_found | launch_failed | elevation_required | timeout | exit_code | no_json | invalid_json
# stdout and stderr are read asynchronously, so a child that keeps a stream open can't block the timeout; on timeout
# the whole process tree (PyInstaller onefile parent + child) is terminated.
function Invoke-BuildInfoProbe {
  param([Parameter(Mandatory=$true)][string]$ExePath, [int]$TimeoutSeconds = 120)
  $r = @{ ExePath = $ExePath; Failure = $null; Detail = ""; ExitCode = $null; Output = @(); StdErr = ""; Info = $null; JsonLine = $null }
  if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { $r.Failure = "not_found"; $r.Detail = "file does not exist"; return $r }
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = (Resolve-Path -LiteralPath $ExePath).ProviderPath
  $psi.Arguments = "--build-info"
  $psi.UseShellExecute = $false          # CreateProcess only: never ShellExecute/UAC relaunch, never a new window
  $psi.CreateNoWindow = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.WorkingDirectory = [System.IO.Path]::GetTempPath()
  $p = $null
  try {
    try { $p = [System.Diagnostics.Process]::Start($psi) }
    catch {
      $w = $_.Exception.InnerException
      if (-not $w) { $w = $_.Exception }
      $code = if ($w -is [System.ComponentModel.Win32Exception]) { $w.NativeErrorCode } else { 0 }
      if ($code -eq 740) { $r.Failure = "elevation_required"; $r.Detail = "the executable's manifest requests administrator rights (ERROR_ELEVATION_REQUIRED 740); build-info must run asInvoker" }
      else { $r.Failure = "launch_failed"; $r.Detail = "$($w.Message) (Win32 $code)" }
      return $r
    }
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit($TimeoutSeconds * 1000)) {
      try { & taskkill.exe /PID $p.Id /T /F 2>&1 | Out-Null } catch {}
      try {
        if (-not $p.HasExited) {
          # pwsh 7 / .NET Core: kill the whole tree; Windows PowerShell 5.1 (.NET Framework) has only Kill()
          if ($p.GetType().GetMethod("Kill", [type[]]@([bool]))) { $p.Kill($true) } else { $p.Kill() }
        }
      } catch {}
      $null = $p.WaitForExit(10000)
      $r.Failure = "timeout"; $r.Detail = "no exit within $TimeoutSeconds s; process tree terminated"
      return $r
    }
    $p.WaitForExit()   # flush redirected streams
    $streamsDone = [System.Threading.Tasks.Task]::WaitAll(@($outTask, $errTask), 10000)
    $r.ExitCode = $p.ExitCode
    if ($streamsDone) {
      $r.Output = @($outTask.Result -split "`r?`n" | Where-Object { $_ -ne "" })
      $r.StdErr = "$($errTask.Result)".Trim()
    }
    if ($r.ExitCode -ne 0) { $r.Failure = "exit_code"; $r.Detail = "exit code $($r.ExitCode)"; return $r }
    if (-not $streamsDone) { $r.Failure = "timeout"; $r.Detail = "process exited but its output streams stayed open"; return $r }
    $r.JsonLine = $r.Output | Where-Object { $_ -match '^\s*\{' } | Select-Object -Last 1
    if (-not $r.JsonLine) { $r.Failure = "no_json"; $r.Detail = "exit 0 but no JSON line on stdout"; return $r }
    try { $r.Info = $r.JsonLine | ConvertFrom-Json } catch { $r.Failure = "invalid_json"; $r.Detail = "could not parse: $($r.JsonLine)"; return $r }
    return $r
  } finally {
    if ($p) { $p.Dispose() }
  }
}

# Throws a specific error unless <exe> --build-info proves it is $Service built from $ExpectedSha / $ExpectedVersion
# with the expected fault-injection flag. Returns the parsed build-info.
function Assert-BuildInfo {
  param(
    [Parameter(Mandatory=$true)][string]$ExePath,
    [Parameter(Mandatory=$true)][string]$Service,
    [Parameter(Mandatory=$true)][string]$ExpectedSha,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion,
    [bool]$ExpectedFaultInjection = $false
  )
  $probe = Invoke-BuildInfoProbe -ExePath $ExePath
  if ($probe.StdErr) { Write-Host "    ($Service --build-info stderr: $($probe.StdErr))" }
  switch ($probe.Failure) {
    "not_found"          { throw "$Service executable not found: '$ExePath'." }
    "launch_failed"      { throw "$Service '$ExePath' could not be started for --build-info: $($probe.Detail)." }
    "elevation_required" { throw "$Service '$ExePath' --build-info requires elevation: $($probe.Detail). Rebuild it from this source (asInvoker manifest)." }
    "timeout"            { throw "$Service '$ExePath' --build-info timed out: $($probe.Detail)." }
    "exit_code"          { throw "$Service '$ExePath' --build-info failed ($($probe.Detail)). stderr: $($probe.StdErr)" }
    "no_json"            { throw "$Service '$ExePath' did not return build-info JSON ($($probe.Detail)). stdout: $($probe.Output -join ' | ')" }
    "invalid_json"       { throw "$Service '$ExePath' returned invalid build-info JSON: $($probe.Detail)" }
  }
  $info = $probe.Info
  if ($info.service -ne $Service) { throw "Service identity mismatch in '$ExePath': expected $Service, found '$($info.service)'." }
  if ($info.build_contract -ne "roofspan-build-identity-v1") { throw "$Service build contract mismatch in '$ExePath': '$($info.build_contract)'." }
  if ($info.embedded -ne $true) { throw "$Service '$ExePath' does not carry an embedded build identity (stale or unstamped binary)." }
  if ($info.build_sha -ne $ExpectedSha) { throw "$Service source mismatch in '$ExePath': expected $ExpectedSha, found $($info.build_sha) (stale binary)." }
  if ($info.version -ne $ExpectedVersion) { throw "$Service version mismatch in '$ExePath': expected $ExpectedVersion, found $($info.version)." }
  if ([bool]$info.fault_injection -ne $ExpectedFaultInjection) { throw "$Service '$ExePath' fault_injection=$($info.fault_injection), expected $ExpectedFaultInjection for this build." }
  return $info
}

# Upgrade coordinator provenance (separate Burn payload, NOT a service): written next to the staged exe by
# build_exes.ps1 and re-verified by stage.ps1 and build.ps1 against the actual binary.
$script:UpgradeProvenanceName = "roofspan-upgrade.build.json"
function Write-UpgradeProvenance([string]$UpgradeDir, [string]$Version, [string]$GitSha, [bool]$FaultInjection) {
  $exe = Join-Path $UpgradeDir "roofspan-upgrade.exe"
  $path = Join-Path $UpgradeDir $script:UpgradeProvenanceName
  [ordered]@{ component = "roofspan-upgrade"; version = $Version; git_sha = $GitSha; fault_injection = $FaultInjection;
              sha256 = (Get-ServiceExeSha256 $exe) } | ConvertTo-Json | Set-Content -LiteralPath $path -Encoding UTF8
  return $path
}

function Assert-StagedUpgradeCoordinator {
  param(
    [Parameter(Mandatory=$true)][string]$UpgradeDir,
    [Parameter(Mandatory=$true)][string]$ExpectedSha,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion,
    [bool]$AllowFaultInjection = $false
  )
  $exe = Join-Path $UpgradeDir "roofspan-upgrade.exe"
  $path = Join-Path $UpgradeDir $script:UpgradeProvenanceName
  if (-not (Test-Path -LiteralPath $exe)) { throw "Staged upgrade coordinator missing: '$exe'. Run stage.ps1." }
  if (-not (Test-Path -LiteralPath $path)) { throw "Upgrade coordinator provenance missing: '$path'. Run stage.ps1." }
  $prov = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
  if ($prov.component -ne "roofspan-upgrade") { throw "Upgrade provenance '$path' is not for roofspan-upgrade." }
  if ($prov.git_sha -ne $ExpectedSha -or $prov.version -ne $ExpectedVersion) {
    throw "Staged upgrade coordinator is from $($prov.git_sha) / $($prov.version); expected $ExpectedSha / $ExpectedVersion. Run stage.ps1."
  }
  $actual = Get-ServiceExeSha256 $exe
  if ($actual -ne $prov.sha256) { throw "Staged upgrade coordinator '$exe' was modified after staging (SHA-256 $actual, staged $($prov.sha256))." }
  if ([bool]$prov.fault_injection -and -not $AllowFaultInjection) {
    throw "Staged upgrade coordinator is a FAULT-INJECTION test build; refusing to package it without -AllowTestFaultInjection (never for production)."
  }
  $info = Assert-BuildInfo -ExePath $exe -Service "roofspan-upgrade" -ExpectedSha $ExpectedSha -ExpectedVersion $ExpectedVersion -ExpectedFaultInjection ([bool]$prov.fault_injection)
  Write-Host "==> Verified staged upgrade coordinator: SHA-256=$actual source=$($info.build_sha) version=$($info.version) fault_injection=$($info.fault_injection)"
  return $prov
}

# Python for build tooling: ROOFSPAN_BUILD_PYTHON, else the repo .venv (has 'cryptography'), else PATH.
function Get-BuildPython {
  $venvPy = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path ".venv\Scripts\python.exe"
  if ($env:ROOFSPAN_BUILD_PYTHON) { return $env:ROOFSPAN_BUILD_PYTHON }
  if (Test-Path $venvPy) { return $venvPy }
  return "python"
}

# Update verification PUBLIC key: windows\release\update_key.py is the single resolver/validator (see BUILD.md).
# Returns the tool's JSON result; throws on configuration errors (exit 2); exit 3 (staged mismatch) is returned.
function Invoke-UpdateKeyTool {
  param(
    [Parameter(Mandatory=$true)][ValidateSet("stage", "check-staged", "resolve")][string]$Command,
    [string]$ConfigDir = "", [string]$Environment = "", [string]$PublicKey = ""
  )
  $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
  $py = Get-BuildPython
  $toolArgs = @((Join-Path $repoRoot "windows\release\update_key.py"), $Command)
  if ($ConfigDir) { $toolArgs += @("--config-dir", $ConfigDir) }
  if ($Environment) { $toolArgs += @("--environment", $Environment) }
  if ($PublicKey) {
    $pk = if ([System.IO.Path]::IsPathRooted($PublicKey)) { $PublicKey } else { Join-Path (Get-Location).Path $PublicKey }
    $toolArgs += @("--public-key", [System.IO.Path]::GetFullPath($pk))
  }
  $out = @(& $py @toolArgs)
  $code = $LASTEXITCODE
  $line = $out | Where-Object { "$_" -match '^\s*\{' } | Select-Object -Last 1
  if (-not $line) { throw "Update key check could not run ('$py' exit $code). Python with the 'cryptography' package is required (the repo .venv used for the service build has it)." }
  $r = $line | ConvertFrom-Json
  $r | Add-Member -NotePropertyName exit_code -NotePropertyValue $code -Force
  if ($code -eq 0 -or $code -eq 3) { return $r }
  throw "UPDATE KEY ERROR [$($r.code)]: $($r.message)"
}

Export-ModuleMember -Function Get-RoofSpanRequiredServices, Get-ServicesBuildManifestPath, Get-ServiceExeSha256,
  Write-ServicesBuildManifest, Assert-ServicesBuildManifest, Invoke-BuildInfoProbe, Assert-BuildInfo,
  Write-UpgradeProvenance, Assert-StagedUpgradeCoordinator, Invoke-UpdateKeyTool, Get-BuildPython
