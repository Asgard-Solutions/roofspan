# RoofSpan Windows Build - Canonical Procedure

This is the ONE canonical clean-build procedure. There is no alternate/Emergent-only workflow, and you
do NOT need to activate `.venv`, manually run `pip`/`yarn`, or change PowerShell encoding.

## Prerequisites (one-time, on the Windows build host)
- Windows 10/11 x64, Visual Studio 2022 Developer PowerShell (or plain PowerShell 5.1 / 7).
- WiX Toolset v5.0.2: `dotnet tool install --global wix --version 5.0.2`
  (build.ps1 auto-restores the required CLI extensions pinned to 5.0.2:
  `WixToolset.BootstrapperApplications.wixext`, `WixToolset.Util.wixext`, `WixToolset.Firewall.wixext`.
  Note: WiX 5 renamed `WixToolset.Bal.wixext` -> `WixToolset.BootstrapperApplications.wixext` for CLI use.)
- Node.js LTS + Yarn (`corepack enable`).
- Repo virtualenv with PyInstaller + backend deps + pywin32 (created once):
  ```powershell
  cd D:\AsgardSolutions\RoofSpan
  py -m venv .venv
  .\.venv\Scripts\pip install -r backend\requirements.txt pyinstaller pywin32
  ```
  The build scripts automatically use `.\.venv\Scripts\pyinstaller.exe` - do NOT activate `.venv`.
  build_exes.ps1 also auto-installs pywin32 into that env if missing (the three services are real
  pywin32-hosted Windows SCM services, built ONEDIR: services\<name>\<name>.exe + \_internal\).
- Prerequisite installers (not committed). Both are embedded into RoofSpanSetup.exe so the customer never
  downloads anything at install time:
  - PostgreSQL (EDB silent installer): `D:\AsgardSolutions\Prerequisites\PostgreSQL\postgresql-16.14-2-windows-x64.exe`
  - WebView2 (FULL Evergreen Standalone x64 installer, NOT the download bootstrapper):
    `D:\AsgardSolutions\Prerequisites\WebView2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe`
    Download it from https://developer.microsoft.com/microsoft-edge/webview2/ → "Evergreen Standalone
    Installer" → x64 (stable permalink: https://go.microsoft.com/fwlink/?linkid=2124701). The small
    `MicrosoftEdgeWebview2Setup.exe` download bootstrapper is NOT accepted (it needs internet at install).

## Privileges: building vs installing
- **Building needs NO administrator rights.** Use a normal (non-elevated) Windows PowerShell 5.1, PowerShell 7 or
  VS Developer PowerShell window. No UAC prompt or extra window may appear during a build; if one does, stop and
  report it (it means an executable requested elevation).
- **Installing, upgrading, repairing and uninstalling need administrator rights** (unchanged): RoofSpanSetup.exe is a
  per-machine bundle and elevates through UAC once; it runs `roofspan-upgrade.exe` elevated. The ONSTART recovery
  task and the update service run as LocalSystem.
- `roofspan-upgrade.exe` has an **asInvoker** manifest. `--build-info` and `status` run as the caller (`status` reads ProgramData state, which is Administrators-only). `run`,
  `resume` and `uninstall` check the process token and exit **4** ("must run elevated … No changes were made")
  before touching anything when not elevated. Manual recovery: Administrator PowerShell →
  `& C:\ProgramData\RoofSpan\upgrade\bin\roofspan-upgrade.exe resume` (the persistent copy the recovery task uses).

## Canonical clean build (non-elevated PowerShell)
```powershell
# 1) Prerequisites
wix --version                      # 5.0.2
node --version; yarn --version
dotnet --version                   # .NET 8 SDK
D:\AsgardSolutions\RoofSpan\.venv\Scripts\pyinstaller.exe --version
Test-Path "D:\AsgardSolutions\Prerequisites\PostgreSQL\postgresql-16.14-2-windows-x64.exe"
Test-Path "D:\AsgardSolutions\Prerequisites\WebView2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"

# 2) Source + canonical version
cd D:\AsgardSolutions\RoofSpan
git pull --ff-only
git status                         # must be clean
git rev-parse HEAD                 # the release-candidate commit
$Version = (Get-Content .\windows\VERSION -Raw).Trim(); $Version

# 3) Clean previous output
cd D:\AsgardSolutions\RoofSpan\windows\installer
Remove-Item ..\..\_stage -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item .\dist -Recurse -Force -ErrorAction SilentlyContinue

# 4) Stage (services, upgrade coordinator, frontend, shell, icon, config, update verification key).
#    The update key comes from the one-time configuration in "Windows update signing" below
#    (development machine: ROOFSPAN_UPDATE_KEY_ENVIRONMENT=Development + your development key).
.\stage.ps1 -StageDir ..\..\_stage

# 5) Confirm staging completed for THIS commit
Get-Content ..\..\_stage\stage-status.json -Raw | ConvertFrom-Json   # state=complete, git_sha=HEAD, version=$Version,
                                                                    # update_key_environment, update_public_key_sha256
Get-Content ..\..\_stage\upgrade\roofspan-upgrade.build.json -Raw | ConvertFrom-Json
& ..\..\_stage\upgrade\roofspan-upgrade.exe --build-info; "exit=$LASTEXITCODE"   # JSON, exit=0, no UAC prompt

# 6) Unsigned development/test installer (build.ps1 re-stages automatically if step 4 was skipped or failed;
#    add -NoAutoStage to require a completed stage instead)
.\build.ps1 `
  -Version $Version `
  -StageDir ..\..\_stage `
  -PostgresInstaller "D:\AsgardSolutions\Prerequisites\PostgreSQL\postgresql-16.14-2-windows-x64.exe" `
  -WebView2StandaloneInstaller "D:\AsgardSolutions\Prerequisites\WebView2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
```
`build.ps1` rejects a `-Version` that does not equal `windows\VERSION`. Production builds use the approved
production update key and Authenticode signing; see "Windows update signing" below.
`-AllowTestFaultInjection` exists only for the CI transactional-upgrade job (stage.ps1 `-TestFaultInjection`)
and is refused together with signing.

## Windows update signing (update verification key)

Four separate trust boundaries, never shared:
| Key | Where it lives | Who uses it |
|---|---|---|
| Update-signing **private** key (Ed25519, `roofspan-windows-update-v1`) | Offline, passphrase-encrypted, on the release-signing medium only | `make_manifest.py` on the release-signing machine |
| Update verification **public** key | `windows\release\update-signing-trust.json` (committed, public) → installer `config-templates\update_public_key.pem` | Update service + broker on customer machines |
| Authenticode code-signing certificate | Certificate store / token on the signing machine; CI secret | `signtool` in `build.ps1` |
| Control Plane entitlement keys, installation identity keys, Field pairing credentials | Railway Control Plane / each installation / each device | Licensing and pairing only, never updates |

### How the build picks the key (every stage.ps1 / build.ps1 run)
`windows\release\update_key.py` decides, and `stage.ps1` and `build.ps1` both call it.
- **Environment:** `-UpdateKeyEnvironment`, otherwise `ROOFSPAN_UPDATE_KEY_ENVIRONMENT`, otherwise **Production**.
- **Key sources:** in order: `-UpdatePublicKey <file>`, `ROOFSPAN_UPDATE_PUBLIC_KEY_PEM` (PEM text, used by CI), then the environment default:
  - **Production:** the approved key in `windows\release\update-signing-trust.json`. That file is in the repo, so builds work offline with no Vercel/Railway access.
  - **Development:** your development key at `%LOCALAPPDATA%\RoofSpan\update-signing-dev\update_public_key.pem`.
- **Every source that is set must be valid and the same key.** Different keys stop the build with `KEY_CONFLICT` and list each source's fingerprint.
- **Rejected:** a missing or empty file, invalid PEM, non-Ed25519 keys, private keys, placeholders, an unapproved production key (`PRODUCTION_KEY_NOT_PROVISIONED`), and the production key in a development build.
- **stage.ps1** checks the key before the long build starts. It writes the canonical PEM and records the environment and fingerprint in `stage-status.json`.
- **build.ps1** re-resolves the key and compares the staged file byte-for-byte (SHA-256). It checks again right before WiX packages `config-templates`. If the key changed, build.ps1 re-stages, or with `-NoAutoStage` it stops. It records the key provenance in `build-metadata.json` (`update_public_key`).
- **Releasable** requires the approved production key. A development key is always marked `releasable: false`.

### One time per Windows development machine (development/test builds)
```powershell
cd D:\AsgardSolutions\RoofSpan
.\.venv\Scripts\python.exe windows\release\update_key.py new-dev-key        # creates your development keypair once
[Environment]::SetEnvironmentVariable("ROOFSPAN_UPDATE_KEY_ENVIRONMENT", "Development", "User")
# open a NEW PowerShell window so the variable is visible
```
The development private key stays in your profile (`DEVELOPMENT-ONLY-update-signing-private.pem`) and is never
staged or packaged. Running `new-dev-key` again reuses the existing key.

### Development build (every build, non-elevated PowerShell)
```powershell
cd D:\AsgardSolutions\RoofSpan
git pull --ff-only
cd D:\AsgardSolutions\RoofSpan\windows\installer
$Version = (Get-Content ..\VERSION -Raw).Trim()
Remove-Item ..\..\_stage, .\dist -Recurse -Force -ErrorAction SilentlyContinue
.\stage.ps1 -StageDir ..\..\_stage
.\build.ps1 -Version $Version -StageDir ..\..\_stage `
  -PostgresInstaller "D:\AsgardSolutions\Prerequisites\PostgreSQL\postgresql-16.14-2-windows-x64.exe" `
  -WebView2StandaloneInstaller "D:\AsgardSolutions\Prerequisites\WebView2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
(Get-Content .\dist\build-metadata.json -Raw | ConvertFrom-Json).update_public_key   # environment = development
```
Output shows `==> Update verification key: development key <fingerprint>` and no missing-key warning.
`Releasable: False (unsigned; development update verification key ...)` is expected.

### One-time production key provisioning (authorized administrator, offline machine)
This is not done in Emergent or CI, and never on a customer machine. Do it once.
```powershell
# On an offline Windows machine with the RoofSpan repo + venv; E: = encrypted (BitLocker To Go) release medium
cd D:\AsgardSolutions\RoofSpan
.\.venv\Scripts\python.exe windows\release\update_key.py provision-production --out-dir E:\roofspan-update-signing
# prompts twice for a passphrase (16+ characters); refuses a non-empty folder; prints public_key_sha256
```
1. **Back up the private key.** Copy `E:\roofspan-update-signing\roofspan-update-signing-production.private.pem` (passphrase-encrypted) to two more encrypted media stored in separate physical locations.
2. **Store the passphrase separately.** Keep it in the company password manager under a separate custodian.
3. **Protect the private key.** Never put it in the repo, email, chat, Vercel, Railway, GitHub, `.env` or logs.
4. **Approve the public key.** Run on the normal development machine, then commit:
```powershell
cd D:\AsgardSolutions\RoofSpan
Copy-Item E:\roofspan-update-signing\roofspan-update-signing-production.public.pem $env:TEMP\
.\.venv\Scripts\python.exe windows\release\update_key.py approve --public-key $env:TEMP\roofspan-update-signing-production.public.pem `
  --slot production --key-id roofspan-update-2026-01 --approved-by "<administrator name>"
git add windows\release\update-signing-trust.json; git commit -m "Approve production Windows update verification key"; git push
```
5. **Configure CI (optional).** In GitHub, set **Settings → Variables → Actions → `ROOFSPAN_UPDATE_PUBLIC_KEY_PEM`** to the same public PEM. This is public, not a secret.

`approve` never replaces an approved key; replacement only happens through rotation (below).

### Production build (every release, on the build machine, non-elevated)
```powershell
cd D:\AsgardSolutions\RoofSpan
git pull --ff-only; git status; git rev-parse HEAD
cd D:\AsgardSolutions\RoofSpan\windows\installer
$Version = (Get-Content ..\VERSION -Raw).Trim()
Remove-Item ..\..\_stage, .\dist -Recurse -Force -ErrorAction SilentlyContinue
.\stage.ps1 -StageDir ..\..\_stage -UpdateKeyEnvironment Production
# Insert the release medium (E:) only now. The passphrase is prompted (or ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE).
.\build.ps1 -Version $Version -StageDir ..\..\_stage -UpdateKeyEnvironment Production `
  -PostgresInstaller "D:\AsgardSolutions\Prerequisites\PostgreSQL\postgresql-16.14-2-windows-x64.exe" `
  -WebView2StandaloneInstaller "D:\AsgardSolutions\Prerequisites\WebView2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe" `
  -SignCertThumbprint "<Authenticode certificate thumbprint>" `
  -UpdateSigningPrivateKey E:\roofspan-update-signing\roofspan-update-signing-production.private.pem
# Remove the release medium.
.\Test-InstallerArtifact.ps1 -DistDir .\dist -ExpectedVersion $Version -ExpectedGitSha (git -C ..\.. rev-parse HEAD)
(Get-Content .\dist\build-metadata.json -Raw | ConvertFrom-Json) | Select-Object releasable, not_releasable_reasons, update_public_key
```
`-UpdateKeyEnvironment Production` overrides a development machine's `ROOFSPAN_UPDATE_KEY_ENVIRONMENT`.
The order is fixed by build.ps1:
1. Build and sign the MSI.
2. Build the bundle, then sign the Burn engine and the bundle with Authenticode, and check each signature is `Valid`.
3. Compute the final installer SHA-256.
4. Run `make_manifest.py`. It checks that the signing key is the approved production (or next) key and matches the staged public key. It then signs `latest.json` with Ed25519 and re-verifies it against the staged public key before writing.

`Test-InstallerArtifact.ps1` then extracts the MSI and checks:
- the packaged `update_public_key.pem` is the recorded key;
- no private key is present;
- `releasable` requires valid signatures plus the approved production key.

Before releases, the administrator must also set `publisher_subject` and `publisher_thumbprints` in `windows\winbuild\config\update_policy.json` to the Authenticode certificate. Until then, installations only check for updates; they never download or install (see `updater\SECURITY.md`). Automatic install stays off (`auto_install_enabled: false`) until the Windows end-to-end update test passes.

### Release artifacts and distribution (every release)
Upload by hand with authorized AWS credentials to the existing private S3 bucket behind `downloads.roofspan.io` (CloudFront):
| File | Destination |
|---|---|
| `dist\RoofSpanSetup-<ver>.exe` | `/releases/` |
| `dist\RoofSpanSetup.exe` | `/latest/` |
| `dist\latest.json` (signed) | `/update/windows/latest.json` |

Never upload a build whose `build-metadata.json` says `releasable: false`. Development manifests are signed with development keys, so customer installations reject them, and they must still never go to `/update/windows/`.

**Vercel and Railway.** Neither platform needs any change, and neither ever holds a signing key.
- **Vercel** serves the static marketing site (`roofspan-website`). It only links to `downloads.roofspan.io` through the public URL variables `NEXT_PUBLIC_WINDOWS_INSTALLER_URL`, `NEXT_PUBLIC_WINDOWS_RELEASES_BASE_URL`, `NEXT_PUBLIC_WINDOWS_UPDATE_MANIFEST_URL` and `NEXT_PUBLIC_WINDOWS_INSTALLER_AVAILABLE` (all public URLs/flags).
- **Railway** runs the Control Plane (licensing, pairing, recovery). It does not serve or sign update manifests.

### Customer-side verification (automatic, on every installation)
The update service and the broker independently check, in this order:
1. The Ed25519 signature of `latest.json`, against `C:\Program Files\RoofSpan Office\config-templates\update_public_key.pem` (or `update_public_key.next.pem`). This happens before any field is read.
2. Channel, expiry and the version rules: newer only, minimum supported version, and the failed-version list.
3. The download host and path allow-list.
4. The installer's SHA-256.
5. The Authenticode signature, timestamp, subject, thumbprint pin and revocation.

Unsigned, wrongly signed or modified manifests and modified installers are rejected. The key files are MSI-owned under Program Files (Users read-only):
- **Upgrades** replace them with the new release's keys.
- **Transactional rollback** restores the previous MSI, and so the previous keys.
- **Reinstall** writes the release's keys again.

### Key rotation (planned) and recovery
- **Rotation:**
  1. Provision a new keypair with `provision-production` into a new empty folder.
  2. `approve --slot next`, then release normally. That installer ships both `update_public_key.pem` and `update_public_key.next.pem`.
  3. Once every supported installation runs that release, sign with the next key, then run `update_key.py promote-next`, commit, and release.
  4. Retire the old key's media.
- **Lost passphrase or media:** restore from a backup copy. If every copy is lost, existing installations cannot verify new manifests. Customers must then install the next release manually (a signed installer downloaded from `downloads.roofspan.io`), which carries the new key.
- **Suspected compromise:** stop publishing, remove `latest.json` from `/update/windows/`, provision a new key, and ship it through a manual reinstall as above. Treat installers signed after the compromise as untrusted.

### Once vs every release
| Once | Every release |
|---|---|
| `new-dev-key` + `ROOFSPAN_UPDATE_KEY_ENVIRONMENT=Development` on each development machine | `git pull`, `stage.ps1`, `build.ps1` |
| Production `provision-production`, backups, `approve`, commit, optional CI variable | Production build with `-UpdateKeyEnvironment Production`, signing certificate and release medium |
| Authenticode subject + thumbprint in `update_policy.json` | `Test-InstallerArtifact.ps1`, check `releasable`, manual S3 upload |

## Verify artifacts
```powershell
cd D:\AsgardSolutions\RoofSpan\windows\installer
Get-Item ".\dist\RoofSpanOffice-$Version.msi", ".\dist\RoofSpanSetup-$Version.exe", ".\dist\RoofSpanSetup.exe",
         ".\dist\build-metadata.json", ".\dist\SHA256SUMS.txt" | Select-Object Name, Length, LastWriteTime
# Hashes in SHA256SUMS.txt match the files
Get-Content .\dist\SHA256SUMS.txt | ForEach-Object {
  $h, $n = $_ -split '\s+', 2
  $a = (Get-FileHash ".\dist\$n" -Algorithm SHA256).Hash.ToLower()
  "{0,-34} {1}" -f $n, $(if ($a -eq $h) { "OK" } else { "MISMATCH" })
}
# Metadata: version, source, upgrade coordinator provenance (fault_injection must be False)
$m = Get-Content .\dist\build-metadata.json -Raw | ConvertFrom-Json
$m.version; $m.git_sha; $m.upgrade_coordinator_build; $m.signed
# Full artifact check (extracts the bundle, re-checks every embedded binary's identity)
.\Test-InstallerArtifact.ps1 -DistDir .\dist -ExpectedVersion $Version -ExpectedGitSha (git rev-parse HEAD)
```

## Install / upgrade acceptance (Administrator on the TEST machine)
```powershell
# Clean install or upgrade: double-click RoofSpanSetup-$Version.exe (one UAC prompt), or silently:
Start-Process ".\RoofSpanSetup-$Version.exe" -ArgumentList "/quiet /log C:\Temp\roofspan-setup.log" -Verb RunAs -Wait
# Five services: PostgreSQL + Backend + Relay connector + Update service (auto) and Update broker (on demand)
Get-Service RoofSpanPostgreSQL, RoofSpanBackend, RoofSpanRelayConnector, RoofSpanUpdateService, RoofSpanUpdateBroker |
  Select-Object Name, Status, StartType          # broker: Manual / Stopped until an update runs
Invoke-RestMethod http://127.0.0.1:8001/api/version   # version = $Version
& C:\ProgramData\RoofSpan\upgrade\bin\roofspan-upgrade.exe status   # state COMPLETE after an upgrade
Get-Content C:\ProgramData\RoofSpan\logs\upgrade.log -Tail 40
```
Then: confirm existing companies, leads, jobs, photos and settings after an upgrade; uninstall via Settings → Apps
(data under `C:\ProgramData\RoofSpan` is kept). Rollback and scheduled recovery are exercised by the CI
transactional-upgrade job and `tests\Invoke-TransactionalUpgradeAcceptance.ps1`.

## What the scripts do for you (deterministic)
- `stage.ps1`
  - Fails fast if `yarn`, `frontend/package.json`, or `frontend/yarn.lock` are missing.
  - Builds the three service EXEs via `build_exes.ps1`.
  - ALWAYS runs `yarn install --frozen-lockfile` (syncs deps after any `git pull`) then `yarn build`.
- `build_exes.ps1`
  - Uses repo-local `.\.venv\Scripts\pyinstaller.exe` if present, else falls back to PATH `pyinstaller`,
    else fails with an actionable message. No `.venv` activation required.
  - Fails fast if `backend\alembic` or `backend\alembic.ini` are missing (packaged by the spec).
  - Embeds the exact Git SHA and `windows\VERSION` into the backend and Relay connector.
  - Executes the frozen Relay connector with `--build-info` before and after staging. The build stops if
    the binary does not contain the hosted installation-id v2 contract, canonical identity endpoint, and
    canonical `/api/relay/installation` route.
- `build.ps1`
  - Requires `-StageDir`, `-PostgresInstaller`, `-WebView2StandaloneInstaller`; validates WiX, the full
    staged payload, and both prerequisite installers before building.
  - Re-runs the Relay connector build-info probe and refuses an old `_stage`, a mismatched source SHA, or
    a version that differs from `windows\VERSION`.
  - Builds into a clean isolated folder and checks native exit codes after MSI + bundle compile and after
    signing, so a failed rebuild can never publish or copy an older installer as the new output. The
    stable `RoofSpanSetup.exe` is refreshed only on full success, and the build prints the release
    version, artifact size, and SHA-256 so the exact file under test is identifiable.
  - Produces the MSI, the versioned `RoofSpanSetup-<ver>.exe` Burn bundle, and `RoofSpanSetup.exe`.
- Installer chain (`bundle.wxs`): every package is PerMachine (double-click elevates via UAC). WebView2
  Evergreen Standalone (skipped if already installed) -> PostgreSQL prep + validation -> EDB PostgreSQL
  (skipped whenever the RoofSpanPostgreSQL service exists) -> option-file cleanup -> mandatory database
  authentication/version check -> Office MSI. Service detection only schedules EDB; it does not bypass
  the health check. Both prerequisites are `Permanent` and retained on RoofSpan uninstall.

## Upgrading an existing database without pg_super.bin
Starting with 0.4.7, the installer can validate an older installation using its existing application
credential in `C:\ProgramData\RoofSpan\config\roofspan.env`. It requires the backend's provisioned
`DATABASE_URL=postgresql+asyncpg://roofspan:<password>@127.0.0.1:<local-port>/roofspan` format, successful TCP
authentication, read access to the existing `users` and `leads` tables, and a supported server version.
The verifier uses the saved local port, including legacy non-default ports such as 5442. The check does
not change the password, generate a replacement `pg_super.bin`, or reinstall PostgreSQL.
The backend already supports these legacy installations without a stored superuser credential.

If neither credential is available or authentication fails, setup stops before Office installs. Restore
the matching configuration/identity backup or contact support; do not delete the data directory, remove
the PostgreSQL service, or replace the existing password as an installation workaround. Keep a current
database backup before upgrading. Do not upload `roofspan.env`, `pg_super.bin`, or option files as logs.
Read `C:\ProgramData\RoofSpan\prereq-diag.log` for the sanitized failure reason.

The full-install CI job also builds a test-only higher-version bundle from the production authoring,
removes the disposable runner's superuser secret, rejects an incorrect application password, and checks
that a successful major upgrade preserves a database sentinel, the configuration bytes, and PostgreSQL
start time. This fixture is not a release artifact; consult the CI result for the tested commit.

## Transactional upgrade (roofspan-upgrade.exe)
- **New install:** the bundle installs the MSI as before, and its services start during the install.
- **Upgrade (an older version is installed):** the Burn chain skips the MSI and runs the onefile
  coordinator `roofspan-upgrade.exe`, which runs `msiexec` itself with `ROOFSPAN_COORDINATED=1`. With that
  property the MSI installs files but starts no services and does not launch the shell.
- **States:** `C:\ProgramData\RoofSpan\upgrade\state.json` is replaced atomically and fsynced on every
  change; `journal.log` beside it is append-only.
  - `PREFLIGHT`: checks the PostgreSQL service; takes the `bin` folder from the service image path and
    host/port from `DATABASE_URL` (so 5442 works); logs in with `pg_super.bin` or the app login; detects
    whether the Control Plane is a separate database or the legacy schema; checks free disk space; finds
    and checks the previous full MSI; registers the boot recovery task.
  - `BACKING_UP`: stops the services first, then copies the previous MSI, `roofspan.env` and the identity
    files (with their permissions) and runs `pg_dump -Fc` for each database.
  - `BACKUP_VERIFIED`: checks hashes; replays every archive through `pg_restore` and compares per-table
    row counts; with superuser rights also restores into a scratch database and compares.
  - Then `SERVICES_STOPPED`, `INSTALLING`, `MIGRATING` (`roofspan-backend.exe --migrate --log`, its own exit
    code), `STARTING`, `HEALTH_CHECKING` (PostgreSQL; both migration heads; backend running;
    `/api/health`; `/api/version`; Office UI; licensing log; relay stays running) and `COMPLETE`.
- **Failure:**
  - Before `INSTALLING`: restart the previous services, check they are healthy, end in `ROLLED_BACK`.
  - At or after `INSTALLING`: `RESTORING` removes the new MSI, then restores the databases. With
    superuser rights it restores into a new database, verifies it and swaps names, keeping
    `<db>_failed_<attempt>` (never dropped). Legacy installs (owner only) drop and replay the dumped
    schemas in a single transaction. It then restores the configuration and identity bytes, reinstalls
    the previous MSI, checks the previous version is healthy, and ends in `ROLLED_BACK`. If any of that
    fails, the state is `FAILED` and the verified backup is kept.
- **Interruption:** the boot task and the next setup run call `resume`, which only ever recovers (never
  continues forward). Each attempt has its own backup folder in `upgrade-backups\<attempt>`
  (SYSTEM and Administrators only), and verified backups are never overwritten or auto-deleted. A
  database is restored only from the verified backup of the same attempt.
- **Schema guard:** the Windows backend never migrates an existing database at service start. An
  out-of-date or newer schema refuses to start and points to `RoofSpanSetup.exe`.
- **Windows Installer access:** the coordinator uses the documented native `msi.dll` API. It calls
  `MsiEnumRelatedProducts` and `MsiGetProductInfo` to find the installed product, and `MsiOpenDatabase` with
  read-only `Property`/`Media`/`_Streams` queries to inspect MSI files. It does not use COM Automation.
  - The 0.4.8 to 0.5.0 PREFLIGHT failure was `DISP_E_MEMBERNOTFOUND` `0x80020003`.
  - Cause: pywin32 late binding called the parameterized properties `RelatedProducts`/`ProductInfo` as methods.
  - Every Windows Installer error now names the `msi.dll` function, the operation and the return code.
- **Previous MSI discovery (automatic):** the coordinator tries these locations, in this order:
  1. the registered `InstallSource` + `PackageName`;
  2. `LastUsedSource`;
  3. `Package Cache\RoofSpanOfficeMsi-<installed version>`;
  4. any other cached `RoofSpanOffice-*.msi`.

  A candidate is accepted only if all of these hold:
  - its ProductCode, ProductVersion and UpgradeCode equal the installed product;
  - it has at least one embedded cabinet and no external cabinets;
  - every embedded cabinet stream is present.

  Older cached packages (for example 0.1.0, 0.1.3 and 0.2.0) and Windows' stripped `C:\Windows\Installer\*.msi` copy are therefore rejected. Each candidate and the reason it was rejected is logged and kept in `state.json` (`previous_msi_discovery`).
- **Missing previous MSI:** if no valid package is found, run
  `RoofSpanSetup.exe PREVIOUSMSI=<path to RoofSpanOffice-<previous>.msi>`. An explicit `PREVIOUSMSI` is
  authoritative: if it is invalid, the upgrade stops before any change and does not silently use another package.
- **Burn rollback (`uninstall`):** Burn also runs `roofspan-upgrade.exe uninstall` as the rollback of a failed
  `run`. Office is removed only when `state.json` says this coordinator version reached `COMPLETE` and
  exactly that version is installed. After a PREFLIGHT failure, a rolled-back attempt or a stale state from an
  older coordinator, nothing is removed, and Windows Installer is not even queried.
- **Service control (Service Control Manager API, no `sc.exe`):**
  - **Stop order:** UpdateService, then RelayConnector, then Backend. RelayConnector depends on Backend, and Windows refuses to stop Backend while it runs (error 1051). That refusal, ignored by the old `sc.exe stop`, was the 0.4.8 to 0.5.0 failure "service RoofSpanBackend did not stop".
  - **Start order:** Backend, then RelayConnector, then UpdateService. PostgreSQL keeps running for the backup. The update broker (on demand) is not stopped, and it can be absent on 0.4.x.
  - **Each control is checked.** The stop or start request's Windows result is evaluated, the wait is bounded (stop 120 s, start 180 s), and the state, checkpoint, wait hint and process ID are recorded. Each record goes into `state.json` → `service_control`. A failed status query is never treated as "stopped".
  - **No automatic restarts mid-upgrade.** Restart-on-failure is turned off while the upgrade runs and restored afterwards; the newly installed MSI configuration is not overwritten. A service that comes back with a new process ID is reported as restarted unexpectedly.
  - **Process exit check:** after STOPPED, the coordinator confirms the service's process has exited by taking a Toolhelp process snapshot (`CreateToolhelp32Snapshot`), which needs no access to the process.
    - The old check opened the `NT SERVICE\RoofSpanBackend` process directly. Windows denies an elevated administrator that access, the check failed instantly, and it reported "still running". That was the field error with build `6609eb7`.
    - The process counts as exited if its ID is gone or now belongs to another executable.
  - **Lingering process:** if, after a bounded 30 s wait, the same process ID still runs the service's own executable as a child of `services.exe`, it is ended. `SeDebugPrivilege` is enabled only for that single call. PostgreSQL is never touched, and the backup is taken after this point.
  - **Service preflight (read-only, before anything is stopped):**
    - the process snapshot works;
    - every application service can be queried;
    - each running service's process is visible in the snapshot;
    - running dependents match the stop order, and no other running service depends on a RoofSpan service.

    The same check is part of `diagnose`.
  - **Protected folders:** `C:\ProgramData\RoofSpan\upgrade` (state and the boot-recovery executable) and `upgrade-backups` are owned by Administrators, with a protected DACL that only SYSTEM and Administrators can access. Before any state is read or written, in both an upgrade run and a boot resume, anything under those folders is checked. A folder is moved aside to `<name>.untrusted-<UTC>` and never used, and fresh protected folders are created, if it:
    - is a link or junction;
    - contains a hard-linked file;
    - is not owned by SYSTEM or Administrators.

    A resume also refuses a state file that points outside its own folders. Allowed paths are: the backup folder (`upgrade-backups\<attempt>`), the configuration file, `identity\*`, and the previous MSI inside the backup. `state.json` is written through a temp file, and any existing temp file is removed first.
  - **Installer checks:**
    - The new MSI's ProductVersion and UpgradeCode are checked in preflight.
    - `msiexec` exit 1618 (another installation in progress) is retried.
    - Exit 3010 is passed back to Burn as "reboot required".
    - Rollback reinstalls 0.4.8 from a private "quiet" copy of the previous MSI. Releases before 0.5.0 ignore `ROOFSPAN_COORDINATED`: their MSI starts the services with `Wait="yes"` and launches the shell, and one slow start (error 1920) undid the whole reinstall, leaving no RoofSpan Office.
      - The copy is made from the original Package Cache MSI when it is byte-identical to the backup, otherwise from the verified backup copy. In it, the ServiceControl install-start bit is cleared and `LaunchFirstRun` is disabled.
      - If that copy cannot be made or fails to install, the unmodified package is tried next.
      - Logs: `reinstall-previous-1.log` and `reinstall-previous-2.log` in the attempt's backup folder.
  - **Diagnostic:** `Get-RoofSpanUpgradeDiagnostic.ps1`, run as Administrator, now also reports:
    - the last attempt's state and errors;
    - the end of the journal;
    - the error lines from each installer log;
    - a clear warning when the upgrade FAILED and Office is no longer installed.
  - **If any stop fails:** the MSI is not installed, migrations do not run, the previous services are started again and checked, and the state is `ROLLED_BACK`, with the native error kept.
- **Read-only diagnostic (customer machines; no Python, Git, repository or D: drive):**
  ```powershell
  # Option 1: the compiled coordinator (from _stage\upgrade\ or C:\ProgramData\RoofSpan\upgrade\bin\)
  & .\roofspan-upgrade.exe diagnose                       # JSON; exit 0 = ready for upgrade, 1 = not ready
  & .\roofspan-upgrade.exe diagnose --previous-msi "C:\path\RoofSpanOffice-0.4.8.msi"
  # Option 2: the standalone script (windows\installer\scripts\Get-RoofSpanUpgradeDiagnostic.ps1, copy anywhere)
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Get-RoofSpanUpgradeDiagnostic.ps1 -OutFile "$env:USERPROFILE\Desktop\roofspan-diag.json"
  ```
  Both only read Windows Installer registration and open MSI files read-only, and both report the installed
  product, every candidate with its accept/reject reason, and the selected previous MSI. The coordinator's
  `diagnose` also reports each service's state, process ID, start type, account, dependencies, running
  dependents and recovery actions, plus the stop/start order. It never sends a control.
  - `previous_msi_ready`: the previous MSI was found and is valid.
  - `service_configuration_ok`: the required services are present and queryable.
  - `ready_for_upgrade`: both of the above. It cannot prove that a future shutdown will succeed. The coordinator also
  adds the last upgrade state when it is readable (Administrator).
- **Fault injection:** exists only in CI test builds (`stage.ps1 -TestFaultInjection`); release
  artifacts must report `fault_injection: false`.

## Build identity and configuration ownership
Each service executable (`roofspan-backend`, `roofspan-relay-connector`, `roofspan-update-service`) embeds
the release version and full Git SHA. Check any of them with `<exe> --build-info`; the output is JSON with
`service`, `version`, `build_sha`, `build_contract` (`roofspan-build-identity-v1`) and `embedded`.
`build_exes.ps1`, `build.ps1` and `Test-InstallerArtifact.ps1` stop when any executable reports a different
version or SHA. Before reusing a saved `roofspan.env`, the backend reconciles it atomically and
idempotently:
- build identity is removed (the executable is authoritative);
- generated secrets, database credentials, customer settings, data paths and unknown keys are preserved
  byte-for-byte;
- missing supported defaults are appended;
- `ROOFSPAN_STATIC_DIR` and `ROOFSPAN_UPDATE_PUBLIC_KEY` are refreshed only when the saved path no
  longer exists and the installed one does.

Only key names are logged.

## Relay connector verification
After installation, this command must report the build SHA used for the installer, the current version,
and contract `hosted-installation-identity-v2`:

```powershell
& "C:\Program Files\RoofSpan Office\services\roofspan-relay-connector\roofspan-relay-connector.exe" --build-info
```

The current connector log starts with `relay: outbound connector loop started` and includes its build SHA.
A log that says only `relay: outbound tunnel loop started -> .../api/relay/tunnel` identifies a pre-v2
connector and must not be accepted as a current customer build.

## CI release gate (build once, test, promote the same bytes)
- **Triggers:** every pull request into `main` runs all seven Windows jobs (there is no path filter, so
  required checks never stay "Expected - waiting"). Pushes run when any packaged input changes:
  `windows/**`, `backend/**`, `frontend/**`, `packages/roof-sketch-core/**`, root `package.json` /
  `package-lock.json`, and the workflow files. `windows/tests/test_release_gate.py` enforces this.
- **Single build:** `clean-machine-full-install` is the ONLY place the release installer is built
  (`stage.ps1` + `build.ps1`). It then runs `installer/Test-InstallerArtifact.ps1`, which checks:
  - SHA256SUMS and `build-metadata.json` against the actual bytes;
  - that `RoofSpanSetup.exe` and `RoofSpanSetup-<ver>.exe` are identical;
  - that the embedded MSI, EDB and WebView2 payloads are byte-identical to the recorded ones;
  - the bundle and MSI versions and the MSI UpgradeCode;
  - that the packaged Relay connector reports the expected Git SHA and version.

  Next it installs that exact file offline and re-hashes it. Only then does it upload one artifact,
  `roofspan-office-installer`, containing:
  - the exe, the versioned exe, the MSI, `SHA256SUMS.txt`, `build-metadata.json`,
    `artifact-verification.json`, `ci-provenance.json` and the build logs.

  The tested SHA-256 is shown in the job summary.
- **Prerequisite payloads:** EDB 16.4-1 is pinned by SHA-256. WebView2 (Evergreen permalink, always the
  latest) must carry a valid Microsoft signature, and its exact version and hash are recorded.
- **Signing (in CI, before the install test):** configure these in the repository settings:
  - `secrets.ROOFSPAN_WINDOWS_SIGNING_PFX_BASE64`: the code-signing certificate as a base64-encoded .pfx;
  - `secrets.ROOFSPAN_WINDOWS_SIGNING_PFX_PASSWORD`: the .pfx password;
  - `vars.ROOFSPAN_UPDATE_PUBLIC_KEY_PEM`: the approved Ed25519 update PUBLIC key PEM (public; a variable is
    fine). It must equal the key approved in `windows/release/update-signing-trust.json`, otherwise the build
    stops with `KEY_CONFLICT`. Without it, CI uses an ephemeral development key and the artifact is not releasable.

  `build.ps1` signs the MSI, then the Burn engine (detach/sign/reattach), then the bundle. Without
  these, CI still builds and tests, but the artifact is marked `releasable: false` and promotion refuses it.
- **Promotion (no rebuild):** run the `release-promote` workflow by hand. Its inputs are the
  `windows-build-scripts` **push-to-main** run ID, the SHA-256 from that run's summary, and a tag. It
  checks that all seven jobs succeeded, downloads the artifact, re-verifies the hashes, provenance and
  release eligibility, and attaches the identical files to a **draft** GitHub Release. Uploading to
  S3/CloudFront remains manual.

### Required branch protection (manual GitHub setting)
In GitHub, open **Settings -> Rules -> Rulesets -> New branch ruleset**. A classic rule under
**Settings -> Branches -> Add rule** works the same way. Set the target to `main`, then enable:
1. **Require a pull request before merging**.
2. **Require status checks to pass**, with **Require branches to be up to date before merging**. Add
   these checks, with source **GitHub Actions**. They are the job IDs of `windows-build-scripts`; the
   jobs deliberately have no display `name:`:
   `bundle-compile`, `validate`, `burn-prep-runtime`, `clean-machine-full-install`,
   `services-install-smoke`, `db-bootstrap-integration`, `transactional-upgrade`.
3. **Block force pushes** and **Restrict deletions**. Leave the bypass list empty, including
   administrators.

A cancelled, skipped or failed required check then blocks the merge. This prevents what happened with
PR #122, which was merged while `clean-machine-full-install` was still running.


## Outstanding acceptance test (manual, clean VM)
CI proves: the bundle compiles; the real Burn prep/cleanup path runs (supplied + generated password) with
the production BA theme; a genuine EDB PostgreSQL + Office install offline (network blocked, source
prerequisites deleted) with the real self-contained WebView2 desktop shell + production frontend; and the
real WebView2 Evergreen Standalone installer + `/silent /install` args succeed.

STILL REQUIRES a manual clean-VM sign-off (hosted GitHub runners ship WebView2 preinstalled and it cannot
be cleanly removed): on a fresh Windows VM with BOTH PostgreSQL AND WebView2 ABSENT and networking blocked,
double-click `RoofSpanSetup.exe` and confirm the UAC prompt appears, WebView2 + PostgreSQL both install
from the embedded payloads with no internet, `RoofSpanPostgreSQL` starts, and the Office window loads.

## Local Office build and CI prerequisite parity

Both Windows CI pipelines call the same production staging/build scripts as the documented developer workflow: `windows/installer/stage.ps1` and `build.ps1`. The production stage includes FOUR PyInstaller executables (backend, relay connector, update service and update broker), plus frontend, native WebView2 shell, icon, templates and upgrade coordinator.

**The PostgreSQL prerequisite must match the one shipped to customers.** CI previously used EDB 16.4-1; the current default is now **EDB 16.14-2**, SHA-256 `6d3919bc23cfb45e79c6e391de8b689c32101f2c1b73377aa26e4ce593c0ef28`, computed from the uploaded local build installer. The CI downloader retrieves the expected official versioned EDB URL and **fails** if the URL cannot be downloaded, the SHA-256 differs, or Windows Authenticode rejects the publisher. An actual CI installation using these bytes is still required before claiming parity.

To intentionally select a different approved prerequisite version in future, configure BOTH GitHub repository variables:

- `ROOFSPAN_CI_EDB_URL` = exact official versioned EnterpriseDB HTTPS installer URL
- `ROOFSPAN_CI_EDB_SHA256` = SHA-256 of that SAME trusted local installer, from `Get-FileHash -Algorithm SHA256`

Either configure both or neither. The shared `windows/installer/Get-CIPostgreSQLInstaller.ps1` checks the versioned official HTTPS URL, SHA-256 and EnterpriseDB Authenticode signature and rejects partial overrides. Both Windows workflows use it. GitHub CI cannot read the local `D:\AsgardSolutions\Prerequisites` folder.


**Source files are NOT checked into Git.** See `windows/installer/local-prerequisites-reference.json` for the exact sizes and SHA-256 hashes calculated from the supplied EDB 16.14-2 installer, full WebView2 standalone installer and WebView2 online bootstrapper. Git tracks code and verification metadata only; keep the 350 MB / 203 MB EXEs in an approved restricted artifact repository or download official, hash-verified copies. To reproduce the *exact* WebView2 Evergreen bits, use an immutable approved artifact in your release pipeline rather than assuming Microsoft's Evergreen download permalink remains byte-identical.

**Critical production command correction:** `build.ps1` has **no** `-WebView2Bootstrapper` parameter. Always pass `-WebView2StandaloneInstaller "D:\\AsgardSolutions\\Prerequisites\\WebView2\\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"`. The 1.6 MB `MicrosoftEdgeWebview2Setup.exe` requires network access and is **not** an acceptable offline prerequisite. The production build also needs `-SignCertThumbprint` and optionally `-UpdateSigningPrivateKey`, while the update verification **public** key is passed to `stage.ps1`. Never commit private keys, signing certificates, or passwords.

Use the FULL x64 WebView2 Evergreen Standalone installer, **not** the web bootstrapper. CI verifies its size and publisher and records the embedded version/hash. Evergreen bits may change between builds.

Unsigned builds without a real update public key are for development/test only, not release. Release promotion additionally requires Authenticode signatures, update signing configuration, completed acceptance checks and the exactly tested artifact. Automated backend/service readiness does NOT cover interactive Office desktop login, dashboard, maps, settings, or mobile/relay UI behavior; record separate UI acceptance evidence.

## Installer failure-injection matrix (`.github/workflows/windows-installer-matrix.yml`)
One production `RoofSpanSetup.exe` is built (no fault injection), verified, hashed and uploaded once. Every
scenario job downloads those bytes and refuses to run if the SHA-256 differs. Hosted scenarios each get a fresh
`windows-latest` runner. Failures are injected from OUTSIDE the product (ACL-denied PostgreSQL tools, a 64 MB
VHDX backup volume, port holders, PostgreSQL triggers armed after the verified backup, killed processes), so
the tested binary is the customer binary. Catalog: `windows/tests/matrix/scenarios.json`; controller:
`matrix.py`; harness: `MatrixLib.psm1` + `Invoke-MatrixScenario.ps1`.

- **Safety guard**: `matrix.py guard` refuses unless `ROOFSPAN_MATRIX_DESTRUCTIVE=I-UNDERSTAND-THIS-DESTROYS-ROOFSPAN-DATA`
  AND either a GitHub-hosted Windows runner OR an approved single-use VM (see below). Nothing is touched before it passes.
- **Baselines** (upgrade + upgrade-failure scenarios): set repository variables `ROOFSPAN_BASELINE_N1_URL`,
  `ROOFSPAN_BASELINE_N1_SHA256`, `ROOFSPAN_BASELINE_N1_VERSION` (and `_N2_`), or pass them as
  `workflow_dispatch` inputs. Missing => `BLOCKED_MISSING_BASELINE`. A partial/invalid configuration fails the plan.
- **Disposable VM** (`webview2-absent-offline`, `uac-different-admin`, `low-resource-large-db`): set
  `vars.ROOFSPAN_DISPOSABLE_VM_ENABLED=true` and register an `--ephemeral` self-hosted runner with labels
  `self-hosted, Windows, roofspan-disposable-vm, <scenario-id>` (use exactly one of the three scenario IDs).
  The job requires that exact scenario label; a runner prepared for another scenario must not receive it.
  Run in an interactive desktop session, and revert to a clean snapshot after every job.
  The image must contain `C:\ProgramData\RoofSpanDisposableVM\approved.json`
  = `{"purpose":"roofspan-installer-matrix","disposable":true,"machine_guid":"<HKLM\SOFTWARE\Microsoft\Cryptography MachineGuid>"}`.
  Every VM baseline needs no PostgreSQL, Python 3.11 and pwsh. The `webview2-absent-offline` baseline additionally
  must have no WebView2 runtime. `uac-different-admin` also needs secrets
  `ROOFSPAN_VM_APPROVER_USER`/`_PASSWORD` (a second local administrator) and `ConsentPromptBehaviorAdmin=0`
  so the approval can be automated. `low-resource-large-db` needs <= 4.5 GB RAM, <= 2 vCPU
  (`vars.ROOFSPAN_MATRIX_DB_GB`, default 2). Otherwise these scenarios are `PENDING_VM`.
- **Results**: each job uploads `matrix-result-<scenario>` (assertions, sanitized before/after manifests,
  Burn/MSI/service/migration/backup logs, Event Log extract, versions, scrub report) with `if: always()`.
  The `summary` job writes the matrix table to the run summary and fails on any FAIL; on a release build
  (`release_build` input or a `v*` tag) it also fails on PENDING/BLOCKED/SKIP.


## Guardrails
All Windows `.ps1` build scripts are ASCII-only and validated by the PowerShell parser in CI
(`.github/workflows/windows-build-scripts.yml`), plus Python regression checks in
`windows/tests/test_build_scripts.py`. Do not force-push or rewrite `main`.
