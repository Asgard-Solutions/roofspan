# Assembles the RoofSpan Office install staging tree consumed by installer\RoofSpan.wxs.
# HUMAN REQUIRED: run on Windows (PyInstaller + Node/yarn + .NET SDK).
#   .\stage.ps1 -StageDir ..\..\_stage
#   Update verification public key: resolved by windows\release\update_key.py (precedence -UpdatePublicKey,
#   ROOFSPAN_UPDATE_PUBLIC_KEY_PEM, then the environment default). Environment = -UpdateKeyEnvironment, else
#   ROOFSPAN_UPDATE_KEY_ENVIRONMENT, else Production. See windows\BUILD.md.
#
# Produces:
#   _stage\services\...             (four PyInstaller ONEDIR Windows services + services-build-manifest.json)
#   _stage\frontend\**             (production Office UI)
#   _stage\shell\RoofSpanOffice.exe + self-contained .NET/WebView2 host payload
#   _stage\runtime\RoofSpan.ico     (Windows shell icon)
#   _stage\config-templates\**     (config templates + update_public_key.pem)
param(
  [Parameter(Mandatory=$true)][string]$StageDir,
  [string]$FrontendDir = "..\..\frontend",
  [string]$UpdatePublicKey = "",
  [ValidateSet("", "Production", "Development")][string]$UpdateKeyEnvironment = "",
  [switch]$TestFaultInjection
)
$ErrorActionPreference = "Stop"

# _stage\stage-status.json records whether staging COMPLETED for this source, or where it failed, so build.ps1
# can report the real cause (or re-stage) instead of only "missing file".
$script:stageStatusPath = $null
$script:stageStep = "preflight"
try { $script:stageSha = (& git -C (Join-Path $PSScriptRoot "..\..") rev-parse HEAD) } catch { $script:stageSha = "" }
$script:stageVersion = (Get-Content (Join-Path $PSScriptRoot "..\VERSION") -Raw).Trim()
function Write-StageStatus([string]$State, [string]$ErrorText = "") {
  if (-not $script:stageStatusPath) { return }
  [ordered]@{ state = $State; step = $script:stageStep; git_sha = "$($script:stageSha)".Trim(); version = $script:stageVersion;
              fault_injection = [bool]$TestFaultInjection; update_key_environment = $script:updateKey.environment;
              update_public_key_sha256 = $script:updateKey.public_key_sha256; update_key_file_sha256 = $script:updateKey.file_sha256;
              error = $ErrorText; updated = (Get-Date).ToString("o") } |
    ConvertTo-Json | Set-Content -LiteralPath $script:stageStatusPath -Encoding UTF8
}
trap { Write-StageStatus "failed" $_.Exception.Message; break }

function Resolve-AbsPath([string]$p) {
  if ([System.IO.Path]::IsPathRooted($p)) { return [System.IO.Path]::GetFullPath($p) }
  return [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $p))
}

$stageRoot = Resolve-AbsPath $StageDir
Import-Module (Join-Path $PSScriptRoot "ServicesBuild.psm1") -Force
# Fail fast (before the long build) if the update verification key is missing, invalid or conflicting.
$script:updateKey = Invoke-UpdateKeyTool -Command resolve -Environment $UpdateKeyEnvironment -PublicKey $UpdatePublicKey
Write-Host "==> Update verification key: $($script:updateKey.environment) key $($script:updateKey.public_key_sha256) (from $($script:updateKey.source))"
$feDirResolved = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot $FrontendDir))
$shellProject = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\shell\RoofSpanOfficeShell.csproj"))

if (-not (Get-Command yarn.cmd -ErrorAction SilentlyContinue)) {
  throw "yarn.cmd not found on PATH. Install Node.js LTS and Yarn Classic, or run corepack enable (or npm i -g yarn)."
}
if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
  throw ".NET SDK not found. RoofSpan's native Windows shell must be built with dotnet publish."
}
if (-not (Test-Path (Join-Path $feDirResolved "package.json"))) { throw "frontend package.json not found at '$feDirResolved'." }
if (-not (Test-Path (Join-Path $feDirResolved "yarn.lock")))    { throw "frontend yarn.lock not found at '$feDirResolved'." }
if (-not (Test-Path $shellProject)) { throw "RoofSpan Windows shell project not found at '$shellProject'." }

$services = Join-Path $stageRoot "services"
$frontend = Join-Path $stageRoot "frontend"
$shell    = Join-Path $stageRoot "shell"
$runtime  = Join-Path $stageRoot "runtime"
$config   = Join-Path $stageRoot "config-templates"

if (Test-Path $stageRoot) { Remove-Item $stageRoot -Recurse -Force }
$null = New-Item -ItemType Directory -Force -Path $stageRoot,$services,$frontend,$shell,$runtime,$config
$script:stageStatusPath = Join-Path $stageRoot "stage-status.json"
$script:stageStep = "services (build_exes.ps1)"
Write-StageStatus "in_progress"

# 1) Windows services.
$upgradeDir = Join-Path $stageRoot "upgrade"   # Burn bundle payload only (NOT harvested into the MSI)
$faultArgs = @{}
if ($TestFaultInjection) { $faultArgs["TestFaultInjection"] = $true }
& (Join-Path $PSScriptRoot "..\winbuild\build_exes.ps1") -OutDir $services -UpgradeOutDir $upgradeDir @faultArgs
if ($LASTEXITCODE -ne 0) { throw "RoofSpan service executable build failed." }

# 2) Office frontend production build.
$script:stageStep = "office frontend (yarn install + build-office-frontend.js)"
Push-Location $feDirResolved
try {
  # Keep the frozen lockfile contract. A temporary registry 502/503/504 must not
  # invalidate an otherwise reproducible build, but dependency/lockfile failures
  # are never retried or treated as success.
  $installed = $false
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    $yarnLog = Join-Path $stageRoot ("yarn-install-attempt-{0}.log" -f $attempt)
    # In Windows PowerShell 5.1, yarn.ps1 emitting a harmless warning to stderr
    # becomes a terminating NativeCommandError when ErrorActionPreference=Stop.
    # Use yarn.cmd through cmd.exe and merge stderr in cmd before PowerShell sees it.
    # A real install failure still returns yarn.cmd's exit code.
    & $env:ComSpec /d /s /c 'yarn.cmd install --frozen-lockfile --network-timeout 180000 --network-concurrency 4 2>&1' |
        Tee-Object -FilePath $yarnLog
    $yarnRc = $LASTEXITCODE
    if ($yarnRc -eq 0) { $installed = $true; break }
    $text = Get-Content -LiteralPath $yarnLog -Raw -ErrorAction SilentlyContinue
    $transient = $text -match '(?i)\b(502|503|504)\b|ECONNRESET|ETIMEDOUT|EAI_AGAIN|socket hang up'
    if (-not $transient -or $attempt -eq 3) {
      throw "yarn install failed (exit $yarnRc, attempt $attempt of 3). See $yarnLog"
    }
    Write-Warning "Transient Yarn registry/network error; retrying frozen install ($attempt of 3)."
    Start-Sleep -Seconds (5 * $attempt)
  }
  if (-not $installed) { throw "yarn install did not succeed." }
  # Desktop UI is served by its own local backend on the same origin (127.0.0.1:8001), so the frontend
  # must use relative /api URLs. The Node build wrapper isolates .env and REACT_APP_* values, builds,
  # stamps roofspan-build.json and rejects output that points at a preview/hosted server.
  if (Test-Path ".\build") { Remove-Item ".\build" -Recurse -Force }
  node (Join-Path $PSScriptRoot "build-office-frontend.js") $feDirResolved
  if ($LASTEXITCODE -ne 0) { throw "Office frontend build failed or was rejected (see above)." }
  if (-not (Test-Path ".\build\index.html")) { throw "frontend build did not produce build\index.html" }
  Copy-Item ".\build\*" $frontend -Recurse -Force
} finally { Pop-Location }
node (Join-Path $PSScriptRoot "build-office-frontend.js") --check $frontend
if ($LASTEXITCODE -ne 0) { throw "Staged Office frontend rejected: it points at a non-local server." }

# 3) Native desktop shell. This is a self-contained WinForms + WebView2 host. The customer sees a normal
# RoofSpan Office application window; the local HTTP endpoint stays an internal implementation detail.
$script:stageStep = "desktop shell (dotnet publish)"
Write-Host "==> Building native RoofSpan Office desktop shell"
dotnet publish $shellProject -c Release -r win-x64 --self-contained true -o $shell `
  -p:PublishSingleFile=false -p:DebugType=None -p:DebugSymbols=false
if ($LASTEXITCODE -ne 0) { throw "RoofSpan native desktop shell build failed." }
if (-not (Test-Path (Join-Path $shell "RoofSpanOffice.exe"))) {
  throw "RoofSpan native desktop shell did not produce shell\RoofSpanOffice.exe."
}

# 4) Build the Windows icon from the canonical RoofSpan app icon.
$script:stageStep = "application icon"
$brandPng = Join-Path $feDirResolved "public\brand\roofspan-appicon.png"
$roofspanIco = Join-Path $runtime "RoofSpan.ico"
if (-not (Test-Path $brandPng)) { throw "RoofSpan app icon not found at '$brandPng'." }
Add-Type -AssemblyName System.Drawing
$srcImage = [System.Drawing.Image]::FromFile($brandPng)
try {
  $bitmap = New-Object System.Drawing.Bitmap 256,256
  try {
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    try {
      $graphics.DrawImage($srcImage, 0, 0, 256, 256)
    } finally { $graphics.Dispose() }
    $iconHandle = $bitmap.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($iconHandle)
    $stream = [System.IO.File]::Create($roofspanIco)
    try { $icon.Save($stream) } finally { $stream.Dispose(); $icon.Dispose() }
  } finally { $bitmap.Dispose() }
} finally { $srcImage.Dispose() }
if (-not (Test-Path $roofspanIco)) { throw "Failed to generate RoofSpan.ico for Windows shell integration." }

# 5) Config templates + update PUBLIC key.
$script:stageStep = "config templates"
Copy-Item (Join-Path $PSScriptRoot "..\winbuild\config\*") $config -Recurse -Force
$script:stageStep = "update verification key"
$script:updateKey = Invoke-UpdateKeyTool -Command stage -ConfigDir $config -Environment $UpdateKeyEnvironment -PublicKey $UpdatePublicKey
if ($script:updateKey.environment -ne "production") {
  Write-Host "==> DEVELOPMENT update key staged: this installer is for development/testing and is never releasable."
}

Set-Content -Path (Join-Path $runtime "README.txt") -Value "RoofSpan Office runtime assets (application icon and backup tools)."

$requiredStage = @(
  (Join-Path $services "roofspan-backend\roofspan-backend.exe"),
  (Join-Path $services "roofspan-backend\_internal\control_plane\alembic.ini"),
  (Join-Path $services "roofspan-backend\_internal\control_plane\alembic\env.py"),
  (Join-Path $services "roofspan-backend\_internal\control_plane\alembic\versions"),
  (Join-Path $services "roofspan-relay-connector\roofspan-relay-connector.exe"),
  (Join-Path $services "roofspan-update-service\roofspan-update-service.exe"),
  (Join-Path $services "roofspan-update-broker\roofspan-update-broker.exe"),
  (Join-Path $services "services-build-manifest.json"),
  (Join-Path $upgradeDir "roofspan-upgrade.exe"),
  (Join-Path $upgradeDir "roofspan-upgrade.build.json"),
  (Join-Path $frontend "index.html"),
  (Join-Path $shell "RoofSpanOffice.exe"),
  (Join-Path $runtime "RoofSpan.ico"),
  $config
)
$script:stageStep = "final stage check"
foreach ($p in $requiredStage) {
  if (-not (Test-Path $p)) { throw "Stage incomplete - missing '$p'. Staging did NOT complete." }
}
# The upgrade coordinator (separate Burn payload) must be the exact binary compiled in this run, for this source.
$script:stageStep = "upgrade coordinator verification"
Import-Module (Join-Path $PSScriptRoot "ServicesBuild.psm1") -Force
$null = Assert-StagedUpgradeCoordinator -UpgradeDir $upgradeDir -ExpectedSha "$($script:stageSha)".Trim() `
          -ExpectedVersion $script:stageVersion -AllowFaultInjection ([bool]$TestFaultInjection)

$script:stageStep = "update verification key check"
$keyCheck = Invoke-UpdateKeyTool -Command check-staged -ConfigDir $config -Environment $UpdateKeyEnvironment -PublicKey $UpdatePublicKey
if ($keyCheck.exit_code -ne 0) { throw "Staged update key check failed: $($keyCheck.message)" }

$script:stageStep = "done"
Write-StageStatus "complete"
Write-Host "==> Stage assembled at $stageRoot"
Write-Host "==> Stage source $("$($script:stageSha)".Trim()), version $($script:stageVersion)"
