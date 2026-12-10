<#
  RoofSpan Office - READ-ONLY Windows Installer upgrade diagnostic (Windows PowerShell 5.1+).

  Needs no Python, Git, repository, D: drive or elevation. Changes nothing: it only reads Windows Installer
  registration and opens candidate MSI files read-only. Reports what the 0.5.0 upgrade coordinator checks:
  the installed RoofSpan Office product (by UpgradeCode) and which cached full MSI is valid for recovery.

  Copy this file anywhere (e.g. a USB stick) and run:
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Get-RoofSpanUpgradeDiagnostic.ps1
    ... -PreviousMsi "C:\path\RoofSpanOffice-0.4.8.msi"      (check a specific PREVIOUSMSI instead)
    ... -OutFile "$env:USERPROFILE\Desktop\roofspan-upgrade-diagnostic.json"   (the only file it ever writes)

  The compiled coordinator offers the same report:  roofspan-upgrade.exe diagnose [--previous-msi <path>]
#>
param([string]$PreviousMsi = "", [string]$OutFile = "")
$ErrorActionPreference = "Stop"
$UpgradeCode = "{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}"
$wi = New-Object -ComObject WindowsInstaller.Installer
# RelatedProducts / ProductInfo / Record.StringData are parameterized PROPERTIES: GetProperty, not InvokeMethod.
function Get-Prop($Obj, [string]$Name, [object[]]$ArgList) { $Obj.GetType().InvokeMember($Name, "GetProperty", $null, $Obj, $ArgList) }
function Call($Obj, [string]$Name, [object[]]$ArgList) { $Obj.GetType().InvokeMember($Name, "InvokeMethod", $null, $Obj, $ArgList) }

function Get-MsiRows([string]$Path, [string]$Sql) {
  $db = $null; $view = $null
  try {
    $db = Call $wi "OpenDatabase" @($Path, 0)
    $view = Call $db "OpenView" @($Sql)
    Call $view "Execute" $null | Out-Null
    $rows = @()
    while ($rec = Call $view "Fetch" $null) {
      $rows += [string](Get-Prop $rec "StringData" @(1))
      [System.Runtime.InteropServices.Marshal]::ReleaseComObject($rec) | Out-Null
    }
    Call $view "Close" $null | Out-Null
    return ,$rows
  } finally {
    if ($view) { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($view) | Out-Null }
    if ($db) { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($db) | Out-Null }
  }
}
function Join-Safe([string]$A, [string]$B) { try { return [System.IO.Path]::Combine($A, $B) } catch { return $null } }

function Test-Candidate($Prev, [string]$Path) {
  $r = [ordered]@{ path = $Path; ok = $false; reason = "" }
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { $r.reason = "file not found"; return $r }
  try {
    $p = @{}
    foreach ($n in "ProductCode", "ProductVersion", "UpgradeCode") {
      $p[$n] = (Get-MsiRows $Path "SELECT ``Value`` FROM ``Property`` WHERE ``Property``='$n'") | Select-Object -First 1
    }
    $cabs = @(Get-MsiRows $Path "SELECT ``Cabinet`` FROM ``Media``" | Where-Object { $_ })
    $streams = @(Get-MsiRows $Path "SELECT ``Name`` FROM ``_Streams``")
  } catch { $r.reason = "cannot be read as an MSI: $($_.Exception.Message)"; return $r }
  $embedded = @($cabs | Where-Object { $_.StartsWith("#") })
  $external = @($cabs | Where-Object { -not $_.StartsWith("#") })
  $r.product_code = $p.ProductCode; $r.product_version = $p.ProductVersion; $r.upgrade_code = $p.UpgradeCode
  $r.embedded_cabinets = $embedded; $r.size = (Get-Item -LiteralPath $Path).Length
  if ($p.UpgradeCode -ne $UpgradeCode) { $r.reason = "UpgradeCode $($p.UpgradeCode) is not RoofSpan Office" }
  elseif ($p.ProductVersion -ne $Prev.version) { $r.reason = "version $($p.ProductVersion) is not the installed version $($Prev.version)" }
  elseif ($p.ProductCode -ne $Prev.product_code) { $r.reason = "ProductCode $($p.ProductCode) is not the installed product" }
  elseif ($external.Count) { $r.reason = "uses external cabinets" }
  elseif (-not $embedded.Count) { $r.reason = "has no embedded cabinet (not a full MSI)" }
  elseif (@($embedded | Where-Object { $streams -cnotcontains $_.Substring(1) }).Count) { $r.reason = "embedded cabinet streams are missing (stripped copy)" }
  else { $r.ok = $true }
  return $r
}

$report = [ordered]@{ tool = "Get-RoofSpanUpgradeDiagnostic"; read_only = $true; computer_os = [Environment]::OSVersion.VersionString
  upgrade_code = $UpgradeCode; installed_products = @(); previous_msi = [ordered]@{ override = $PreviousMsi; selected = $null; candidates = @() }
  errors = @(); ready_for_upgrade = $false }
try {
  foreach ($code in (Get-Prop $wi "RelatedProducts" @($UpgradeCode))) {
    $info = [ordered]@{ product_code = $code; version = (Get-Prop $wi "ProductInfo" @($code, "VersionString")) }
    foreach ($n in "InstallSource", "PackageName", "LastUsedSource", "LocalPackage") {
      try { $info[$n] = Get-Prop $wi "ProductInfo" @($code, $n) } catch { $info[$n] = "" }
    }
    $report.installed_products += $info
  }
} catch { $report.errors += "installed product discovery: $($_.Exception.Message)" }

if ($report.installed_products.Count -eq 1) {
  $prev = $report.installed_products[0]
  $cands = @()
  try {
    if ($PreviousMsi) { $cands = @($PreviousMsi) } else {
      # Path.Combine never touches the drive (a registered source on a missing D:/USB/DVD must not abort the report).
      if ($prev.InstallSource -and $prev.PackageName) { $cands += Join-Safe $prev.InstallSource $prev.PackageName }
      $last = ($prev.LastUsedSource -split ";")[-1]
      if ($last -and $prev.PackageName) { $cands += Join-Safe $last $prev.PackageName }
      $root = [System.IO.Path]::Combine($env:ProgramData, "Package Cache")
      if (Test-Path -LiteralPath $root) {
        $dirs = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue | Sort-Object { -not $_.Name.EndsWith("-" + $prev.version) }, Name
        foreach ($d in $dirs) {
          $cands += @(Get-ChildItem -LiteralPath $d.FullName -File -Filter "RoofSpanOffice-*.msi" -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object FullName)
        }
      }
      $seen = @{}; $ordered = @()   # keep priority order; drop case-insensitive duplicates
      foreach ($c in $cands) {
        if ($c -and -not $seen.ContainsKey($c.ToLowerInvariant()) -and (Test-Path -LiteralPath $c -PathType Leaf -ErrorAction SilentlyContinue)) {
          $seen[$c.ToLowerInvariant()] = $true; $ordered += $c
        }
      }
      $cands = $ordered
    }
  } catch { $report.errors += "candidate search: $($_.Exception.Message)" }
  foreach ($c in $cands) {
    $r = Test-Candidate $prev $c
    $report.previous_msi.candidates += $r
    if ($r.ok) { $report.previous_msi.selected = $c; break }
  }
  if (-not $report.previous_msi.selected) { $report.errors += "no valid previous full MSI; rerun RoofSpanSetup.exe PREVIOUSMSI=<path to RoofSpanOffice-$($prev.version).msi>" }
} elseif ($report.installed_products.Count -gt 1) { $report.errors += "more than one RoofSpan Office product is registered" }
elseif (-not $report.errors.Count) { $report.errors += "RoofSpan Office is not installed" }
$report.ready_for_upgrade = [bool]($report.installed_products.Count -eq 1 -and $report.previous_msi.selected)

# Last transactional upgrade attempt (read-only; the folder is Administrators-only, so run this elevated).
$upgradeDir = Join-Path $env:ProgramData "RoofSpan\upgrade"
$report.last_upgrade = $null
try {
  $stateFile = Join-Path $upgradeDir "state.json"
  if (Test-Path -LiteralPath $stateFile) {
    $st = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
    $last = [ordered]@{ attempt_id = $st.attempt_id; state = $st.state; target_version = $st.target_version
      error = $st.error; recovery_error = $st.recovery_error; warnings = $st.warnings
      reinstall_source = $st.reinstall_source; backup_dir = $st.backup_dir; installer_log_errors = @(); journal_tail = @() }
    $journal = Join-Path $upgradeDir "journal.log"
    if (Test-Path -LiteralPath $journal) { $last.journal_tail = @(Get-Content -LiteralPath $journal -Tail 40) }
    if ($st.backup_dir -and (Test-Path -LiteralPath $st.backup_dir)) {
      foreach ($log in Get-ChildItem -LiteralPath $st.backup_dir -Filter *.log -File) {
        $hits = @(Select-String -LiteralPath $log.FullName -Pattern 'Error 1\d{3}\.|Return value 3|Product: .* -- ' |
                  Select-Object -First 15 | ForEach-Object { $_.Line.Trim() })
        $last.installer_log_errors += [ordered]@{ log = $log.Name; lines = $hits }
      }
    }
    $report.last_upgrade = $last
    if ($st.state -eq "FAILED" -and $report.installed_products.Count -eq 0) {
      $report.errors += "the last upgrade ($($st.attempt_id)) FAILED and RoofSpan Office is not installed; the verified backup is kept at $($st.backup_dir). Do not reinstall or delete anything yet: send this report to RoofSpan support."
    }
  }
} catch { $report.errors += "last upgrade state: $($_.Exception.Message)" }


$json = $report | ConvertTo-Json -Depth 6
$json
if ($OutFile) {
  try { [System.IO.File]::WriteAllText($OutFile, $json); Write-Host "Report written to $OutFile" }
  catch { Write-Warning "Could not write ${OutFile}: $($_.Exception.Message)" }
}
