# Builds the four RoofSpan Office service executables with PyInstaller (list: winbuild\targets.py SERVICE_TARGETS).
# HUMAN REQUIRED: run on Windows with `pip install pyinstaller` available in the repo venv or PATH.
#   .\build_exes.ps1 -OutDir ..\..\_stage\services
param(
  [Parameter(Mandatory=$true)][string]$OutDir,
  # Onefile upgrade coordinator; staged OUTSIDE the MSI payload (it is a Burn bundle payload).
  [string]$UpgradeOutDir = "",
  # CI-only: embed FAULT_INJECTION=True so the transactional-upgrade job can force failures.
  # Production builds never pass this; artifact verification rejects fault_injection=true.
  [switch]$TestFaultInjection
)
$ErrorActionPreference = "Stop"

# Repo root is two levels up from windows\winbuild.
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$backend = Join-Path $repoRoot "backend"
$alembicDir = Join-Path $backend "alembic"
$cpAlembicDir = Join-Path $backend "control_plane\alembic"
$cpAlembicIni = Join-Path $backend "control_plane\alembic.ini"
$requirements = Join-Path $backend "requirements.txt"
$versionFile = Join-Path $repoRoot "windows\VERSION"

if (-not (Test-Path $alembicDir))                         { throw "backend\alembic directory not found at '$backend'." }
if (-not (Test-Path (Join-Path $backend "alembic.ini"))) { throw "backend\alembic.ini not found at '$backend'." }
if (-not (Test-Path $cpAlembicDir))                       { throw "backend\control_plane\alembic directory not found at '$backend'." }
if (-not (Test-Path $cpAlembicIni))                       { throw "backend\control_plane\alembic.ini not found at '$backend'." }
if (-not (Test-Path $requirements))                       { throw "backend\requirements.txt not found at '$requirements'." }
if (-not (Test-Path $versionFile))                        { throw "windows\VERSION not found at '$versionFile'." }

$releaseVersion = (Get-Content $versionFile -Raw).Trim()
if ($releaseVersion -notmatch '^\d+\.\d+\.\d+$') {
  throw "windows\VERSION must contain a three-part numeric version; found '$releaseVersion'."
}

# Remove stale migration bytecode before freezing either Alembic tree.
foreach ($migrationDir in @($alembicDir, $cpAlembicDir)) {
  Get-ChildItem -Path $migrationDir -Directory -Filter "__pycache__" -Recurse -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
  Get-ChildItem -Path $migrationDir -File -Include *.pyc,*.pyo -Recurse -ErrorAction SilentlyContinue |
    Remove-Item -Force
}
foreach ($cleanDir in @((Join-Path $PSScriptRoot "dist"), (Join-Path $PSScriptRoot "build"))) {
  if (Test-Path $cleanDir) { Remove-Item $cleanDir -Recurse -Force }
}
foreach ($migrationDir in @($alembicDir, $cpAlembicDir)) {
  $staleBytecode = Get-ChildItem -Path $migrationDir -File -Include *.pyc,*.pyo -Recurse -ErrorAction SilentlyContinue
  if ($staleBytecode) { throw "Stale Alembic bytecode remains after cleanup under '$migrationDir'; refusing to freeze service executables." }
}

$venvPyi = Join-Path $repoRoot ".venv\Scripts\pyinstaller.exe"
if (Test-Path $venvPyi) {
  $pyinstaller = $venvPyi
  $pip = Join-Path $repoRoot ".venv\Scripts\pip.exe"
  $python = Join-Path $repoRoot ".venv\Scripts\python.exe"
} elseif (Get-Command pyinstaller -ErrorAction SilentlyContinue) {
  $pyinstaller = "pyinstaller"
  $pip = "pip"
  $python = "python"
} else {
  throw "PyInstaller not found. Create the repo venv (py -m venv .venv; .\.venv\Scripts\pip install pyinstaller) or install PyInstaller on PATH."
}
Write-Host "==> Using PyInstaller: $pyinstaller"

Write-Host "==> Syncing backend Python dependencies"
& $pip install -r $requirements
if ($LASTEXITCODE -ne 0) { throw "Failed to install backend requirements; refusing to freeze stale dependencies." }

# Ensure pywin32 (the Windows service runtime) is present in the build environment. `pip show` writes a
# "WARNING: Package(s) not found" line to STDERR when the package is absent, and under
# $ErrorActionPreference='Stop' that stderr trips a terminating NativeCommandError BEFORE we can inspect
# $LASTEXITCODE. Relax the preference for just this probe so "not installed" is a normal, non-fatal result.
$prevEAP = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $pip show pywin32 *> $null
$pywin32Present = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevEAP
if (-not $pywin32Present) {
  Write-Host "==> Installing pywin32 (Windows service runtime) into the build environment"
  & $pip install pywin32
  if ($LASTEXITCODE -ne 0) { throw "Failed to install pywin32; the Windows services cannot be built." }
}

Write-Host "==> Verifying backend runtime imports"
# Importing server.py requires configuration keys but must not require a live database. Supply inert,
# build-preflight-only values inside the child Python process; none are written to disk or frozen into
# the service executable. This keeps clean CI/build machines deterministic without borrowing a user's
# persisted roofspan.env.
$preflight = "import os,sys; os.environ.setdefault('DATABASE_URL','postgresql+asyncpg://roofspan:build-preflight@127.0.0.1:5432/roofspan'); os.environ.setdefault('JWT_SECRET','build-preflight-only'); os.environ.setdefault('SECRETS_ENCRYPTION_KEY','MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA='); sys.path.insert(0, r'$backend'); import server, property_dedup, location_upgrade, mapbox_geocoding, maptiler, mapbox_vector_tile, shapely; import control_plane.bootstrap, control_plane.readiness, control_plane.migrations_runner; print('backend import preflight OK')"
& $python -c $preflight
if ($LASTEXITCODE -ne 0) { throw "Backend runtime import preflight failed; refusing to build installer." }

# Freeze the exact Git revision and canonical release version into every service that consumes the
# runtime hook. This gives support deterministic identities on installed customer machines.
$gitSha = (& git -C $repoRoot rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $gitSha -notmatch '^[0-9a-fA-F]{40}$') {
  throw "Unable to resolve the source Git SHA; refusing to produce an untraceable Office build."
}
$buildWork = Join-Path $PSScriptRoot "build"
New-Item -ItemType Directory -Force -Path $buildWork | Out-Null
$buildInfoHook = Join-Path $PSScriptRoot "roofspan_build_info_hook.generated.py"
# Immutable identity constants frozen into ALL THREE executables (imported by build_identity.py). The
# runtime hook mirrors them into the environment before any service code runs.
$identityModule = Join-Path $PSScriptRoot "_roofspan_build_identity.py"
$faultFlag = if ($TestFaultInjection) { "True" } else { "False" }
$identityText = @"
VERSION = '$releaseVersion'
BUILD_SHA = '$gitSha'
FAULT_INJECTION = $faultFlag
"@
Set-Content -Path $identityModule -Value $identityText -Encoding ASCII
$hookText = @"
import os
os.environ['ROOFSPAN_BUILD_SHA'] = '$gitSha'
os.environ['ROOFSPAN_VERSION'] = '$releaseVersion'
os.environ.setdefault('CP_DEV_SIGNING_KEYS_DIR', r'C:\ProgramData\RoofSpan\identity\cp-signing-keys')
"@
Set-Content -Path $buildInfoHook -Value $hookText -Encoding ASCII
$env:ROOFSPAN_BUILD_INFO_HOOK = $buildInfoHook
Write-Host "==> Embedding source Git SHA: $gitSha"
Write-Host "==> Embedding release version: $releaseVersion"

# roofspan-upgrade.exe is built with uac_admin (requireAdministrator). From a non-elevated shell PowerShell
# would relaunch it through a UAC prompt in a separate window, so its --build-info output is never captured.
# RunAsInvoker runs the probe in this console without elevation (--build-info needs no admin rights).
function Invoke-BuildInfoProbe([string]$ExePath) {
  $prevCompat = $env:__COMPAT_LAYER
  $env:__COMPAT_LAYER = "RunAsInvoker"
  $global:LASTEXITCODE = -1
  try { $output = @(& $ExePath --build-info); $code = $LASTEXITCODE }
  finally { if ($null -eq $prevCompat) { Remove-Item Env:__COMPAT_LAYER -ErrorAction SilentlyContinue } else { $env:__COMPAT_LAYER = $prevCompat } }
  return @{ Output = $output; ExitCode = $code }
}

function Assert-ServiceBuildInfo {
  param(
    [Parameter(Mandatory=$true)][string]$ExePath,
    [Parameter(Mandatory=$true)][string]$Service,
    [Parameter(Mandatory=$true)][string]$ExpectedSha,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion
  )
  $probe = Invoke-BuildInfoProbe $ExePath
  $output = $probe.Output
  $exitCode = $probe.ExitCode
  if ($exitCode -ne 0) { throw "$Service --build-info failed for '$ExePath' (exit $exitCode). The binary may be stale." }
  $jsonLine = $output | Where-Object { $_ -match '^\s*\{' } | Select-Object -Last 1
  if (-not $jsonLine) { throw "$Service '$ExePath' did not return build-info JSON. The binary may be stale." }
  try { $info = $jsonLine | ConvertFrom-Json } catch { throw "$Service '$ExePath' returned invalid build-info JSON: $jsonLine" }
  if ($info.service -ne $Service) { throw "Service identity mismatch in '$ExePath': expected $Service, found '$($info.service)'." }
  if ($info.build_sha -ne $ExpectedSha) { throw "$Service source mismatch in '$ExePath': expected $ExpectedSha, found $($info.build_sha)." }
  if ($info.version -ne $ExpectedVersion) { throw "$Service version mismatch in '$ExePath': expected $ExpectedVersion, found $($info.version)." }
  if ($info.build_contract -ne "roofspan-build-identity-v1") { throw "$Service build contract mismatch in '$ExePath': '$($info.build_contract)'." }
  if ($info.embedded -ne $true) { throw "$Service '$ExePath' does not carry an embedded build identity." }
  if ([bool]$info.fault_injection -ne [bool]$TestFaultInjection) { throw "$Service '$ExePath' fault_injection=$($info.fault_injection) does not match this build." }
  Write-Host "==> Verified $Service build identity: SHA=$($info.build_sha) version=$($info.version)"
}

function Assert-RelayConnectorBuildInfo {
  param(
    [Parameter(Mandatory=$true)][string]$ExePath,
    [Parameter(Mandatory=$true)][string]$ExpectedSha,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion
  )

  $output = @(& $ExePath --build-info)
  $exitCode = $LASTEXITCODE
  if ($exitCode -ne 0) {
    throw "Relay connector build-info probe failed for '$ExePath' (exit $exitCode). The binary may be stale."
  }
  $jsonLine = $output | Where-Object { $_ -match '^\s*\{' } | Select-Object -Last 1
  if (-not $jsonLine) {
    throw "Relay connector '$ExePath' did not return build-info JSON. The binary may be stale."
  }
  try {
    $info = $jsonLine | ConvertFrom-Json
  } catch {
    throw "Relay connector '$ExePath' returned invalid build-info JSON: $jsonLine"
  }

  if ($info.service -ne "roofspan-relay-connector") {
    throw "Relay connector service identity mismatch in '$ExePath': '$($info.service)'."
  }
  if ($info.build_sha -ne $ExpectedSha) {
    throw "Relay connector source mismatch in '$ExePath': expected $ExpectedSha, found $($info.build_sha)."
  }
  if ($info.version -ne $ExpectedVersion) {
    throw "Relay connector version mismatch in '$ExePath': expected $ExpectedVersion, found $($info.version)."
  }
  if ($info.contract -ne "hosted-installation-identity-v2") {
    throw "Relay connector contract mismatch in '$ExePath': '$($info.contract)'."
  }
  if ($info.identity_endpoint -ne "/api/relay/connector/identity") {
    throw "Relay connector identity endpoint mismatch in '$ExePath': '$($info.identity_endpoint)'."
  }
  if ($info.installation_relay_path -ne "/api/relay/installation") {
    throw "Relay connector route mismatch in '$ExePath': '$($info.installation_relay_path)'."
  }
  Write-Host "==> Verified Relay connector: SHA=$($info.build_sha) version=$($info.version) contract=$($info.contract)"
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Import-Module (Join-Path $PSScriptRoot "..\installer\ServicesBuild.psm1") -Force
$requiredServices = Get-RoofSpanRequiredServices
$builtExes = [ordered]@{}
Remove-Item (Get-ServicesBuildManifestPath $OutDir) -Force -ErrorAction SilentlyContinue

try {
  $specs = @($requiredServices | ForEach-Object { "$_.spec" })
  foreach ($spec in $specs) {
    $specPath = Join-Path $PSScriptRoot $spec
    if (-not (Test-Path $specPath)) { throw "Missing spec: $specPath" }
    Write-Host "==> PyInstaller $spec"
    & $pyinstaller --clean --noconfirm --distpath (Join-Path $PSScriptRoot "dist") `
                --workpath (Join-Path $PSScriptRoot "build") $specPath
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for $spec (exit $LASTEXITCODE)." }
    $name = [System.IO.Path]::GetFileNameWithoutExtension($spec)
    $distDir = Join-Path $PSScriptRoot "dist\$name"
    $exe = Join-Path $distDir "$name.exe"
    if (-not (Test-Path $exe)) { throw "PyInstaller did not produce $exe" }

    if ($name -eq "roofspan-backend") {
      $internalDir = Join-Path $distDir "_internal"
      $requiredBackendAssets = @(
        "alembic.ini",
        "alembic\env.py",
        "control_plane\alembic.ini",
        "control_plane\alembic\env.py"
      )
      foreach ($relativeAsset in $requiredBackendAssets) {
        $assetPath = Join-Path $internalDir $relativeAsset
        if (-not (Test-Path $assetPath)) {
          throw "PyInstaller backend payload is missing required migration asset '$relativeAsset' at '$assetPath'."
        }
      }
      $cpVersions = Join-Path $internalDir "control_plane\alembic\versions"
      if (-not (Test-Path $cpVersions)) {
        throw "PyInstaller backend payload is missing Control Plane Alembic versions at '$cpVersions'."
      }
      if (-not (Get-ChildItem -Path $cpVersions -File -Filter "*.py" -ErrorAction SilentlyContinue | Select-Object -First 1)) {
        throw "PyInstaller backend payload contains no Control Plane Alembic version files at '$cpVersions'."
      }
      Write-Host "==> Verified business + Control Plane Alembic assets in frozen backend"
    }

    Assert-ServiceBuildInfo -ExePath $exe -Service $name -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
    if ($name -eq "roofspan-relay-connector") {
      Assert-RelayConnectorBuildInfo -ExePath $exe -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
    }

    $destDir = Join-Path $OutDir $name
    if (Test-Path $destDir) { Remove-Item $destDir -Recurse -Force }
    Copy-Item $distDir $destDir -Recurse -Force
    $stagedExe = Join-Path $destDir "$name.exe"
    if (-not (Test-Path $stagedExe)) { throw "Staging did not place $name.exe under $destDir" }
    Assert-ServiceBuildInfo -ExePath $stagedExe -Service $name -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
    $builtExes[$name] = Get-ServiceExeSha256 $exe  # hash of the PyInstaller output, re-checked on the staged copy
    if ($name -eq "roofspan-relay-connector") {
      Assert-RelayConnectorBuildInfo -ExePath $stagedExe -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
    }
  }

  # Every required service executable must exist (built from source in THIS run) before packaging may begin.
  $manifestPath = Write-ServicesBuildManifest -OutDir $OutDir -Version $releaseVersion -GitSha $gitSha -BuiltHashes $builtExes
  Write-Host "==> Wrote $manifestPath ($($builtExes.Count) service executables)"

  if ($UpgradeOutDir) {
    Write-Host "==> PyInstaller roofspan-upgrade.spec (onefile coordinator)"
    & $pyinstaller --clean --noconfirm --distpath (Join-Path $PSScriptRoot "dist") `
                --workpath (Join-Path $PSScriptRoot "build") (Join-Path $PSScriptRoot "roofspan-upgrade.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for roofspan-upgrade.spec (exit $LASTEXITCODE)." }
    $upgradeExe = Join-Path $PSScriptRoot "dist\roofspan-upgrade.exe"
    Assert-ServiceBuildInfo -ExePath $upgradeExe -Service "roofspan-upgrade" -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
    New-Item -ItemType Directory -Force -Path $UpgradeOutDir | Out-Null
    Copy-Item $upgradeExe (Join-Path $UpgradeOutDir "roofspan-upgrade.exe") -Force
    Assert-ServiceBuildInfo -ExePath (Join-Path $UpgradeOutDir "roofspan-upgrade.exe") -Service "roofspan-upgrade" -ExpectedSha $gitSha -ExpectedVersion $releaseVersion
  }
} finally {
  Remove-Item Env:\ROOFSPAN_BUILD_INFO_HOOK -ErrorAction SilentlyContinue
  Remove-Item $buildInfoHook -Force -ErrorAction SilentlyContinue
  Remove-Item $identityModule -Force -ErrorAction SilentlyContinue
}

Write-Host "==> Service executables (onedir) staged in $OutDir"
