# RoofSpan Changelog

## 2026-12-10 — P0: a failed upgrade could leave no RoofSpan Office installed (reported: "update deletes the desktop icon")
- **User evidence:** after the update, Office was not in Apps or the Start menu, and its Program Files folder was gone. The logs were not supplied yet.
- **Confirmed defect:** on rollback, the coordinator removes 0.5.0, restores the data, then reinstalls 0.4.8 with `ROOFSPAN_COORDINATED=1`.
  - The 0.4.8 MSI ignores that property: it has an unconditional ServiceControl `Start="install" Wait="yes"` and a `LaunchFirstRun` step.
  - One service start that failed or was slow (error 1920), or a shell launch failure, rolled the reinstall back, leaving the machine with no product (state FAILED).
  - The code comment claiming that 0.4.8 honoured the property was wrong.
- **Fix:**
  - The previous version is reinstalled from a private quiet copy of its MSI (`msiapi.make_quiet_copy` via native msi.dll: install-start bit cleared, LaunchFirstRun disabled), with the unmodified package as fallback. The coordinator starts the services itself.
  - The diagnostic now reports the last attempt and the installer-log errors.
- **Review follow-ups:**
  - Recovery now restores the databases BEFORE it removes 0.5.0. A failed restore therefore leaves Office installed with the verified backup kept, instead of leaving no product.
  - Each service's pre-upgrade state is saved before it is stopped.
- **Open review items** (iteration_1 report): authenticity of the previous MSI; the broker/MSI wait during automatic updates; the manifest minimum version equal to the new version; no lock between run and resume; the 3010 path; the restart-policy suspend being best-effort; the coordinator not being signed; the staged key-rotation check.
- **Still unknown:** what made this attempt roll back. This needs state.json, journal.log and the logs in the backup folder, from the diagnostic.
- **Tests:** Windows suite 474 passed / 131 skipped. Coordinator tests pass 32/32 against PostgreSQL. A new fake msi.dll test covers the quiet copy. NOT verified on Windows.

## 2026-12-01 — P0 process-exit verification + end-to-end upgrade review (no version change)
- **Root cause (field build 6609eb7, attempt 20261130211930005b):**
  - All three stops succeeded; the Backend reached STOPPED in 17 s with exit codes 0.
  - The process-exit check then called `OpenProcess` on the `NT SERVICE\RoofSpanBackend` process. The service-account DACL refuses an elevated administrator with error 5.
  - The check failed instantly. No 30 s wait happened, which matches the timestamps 21:19:33 → 21:19:50. It reported "still running" with image `null`.
- **Fix:** a Toolhelp process snapshot, which needs no access to the process.
  - A missing or reused process ID counts as exited.
  - Termination happens only for a genuinely lingering process with the same ID, the same executable and `services.exe` as parent, after a bounded wait, with `SeDebugPrivilege` enabled only for that call.
  - Native errors are reported.
- **New read-only service preflight** (also in `diagnose`): snapshot, service queries, process visibility, and dependency/stop-order consistency.
- **End-to-end review fixes (iteration 150 and follow-ups):**
  - `upgrade` and `upgrade-backups` now have Administrators as owner and a protected DACL (`SetNamedSecurityInfo`) instead of `icacls /grant:r`. The planted-file `roofspan-upgrade.exe` is removed before copying.
  - A boot resume refuses an untrusted `state.json`.
  - The new MSI's identity is checked in preflight.
  - A very early preflight failure now ends `ROLLED_BACK` instead of `FAILED`.
  - Abort restarts only the services this attempt stopped; each stop is persisted right away.
  - Boot recovery starts PostgreSQL first.
  - The previous-MSI reinstall uses `ROOFSPAN_COORDINATED=1`, from the original cached MSI when it is byte-identical.
  - The recovery stop loop continues on to `msiexec /x`.
  - `msiexec` 1618 is retried and 3010 is passed to Burn.
  - Loopback health checks bypass proxies.
  - `pg_restore` stderr goes to a file, so no pipe deadlock.
- **Privilege-boundary hardening (iteration 151):**
  - A planted, linked or junctioned `upgrade`/`upgrade-backups` tree, or one not owned by an administrator, is quarantined before any state is read.
  - Resume validates every path in `state.json`.
  - A pre-existing temp file is never reused.
  - The relay is started on abort only if it was recorded as running.
  - The original MSI is used for reinstall only if it is in the Package Cache.
  - The previous SeDebugPrivilege state is restored, and ERROR_NOT_ALL_ASSIGNED is reported.
- **Iteration 152 follow-ups:**
  - An owner-stopped relay no longer turns a rollback into FAILED.
  - An unlistable or uninspectable tree is untrusted.
  - The tree is checked again after protection, which closes the check-then-create race; a persistent racer is refused.
  - Quarantine names are unique, and a planted file named `upgrade` is quarantined.
  - `run()` does not start a new attempt when the interrupted one is UNTRUSTED or FAILED.
  - The state file is also validated for: database dump paths and names, the PostgreSQL tools folder, and `previous.msi` being the exact backup copy.
- **Tests (Linux; Windows simulated):** Windows suite 472 passed / 128 skipped. Coordinator tests pass 29/29 against real PostgreSQL. Backend review suites pass 47/47. ruff F is clean. Coordinator tests pass 28/28 against real PostgreSQL. Review suites pass 47/47. NOT verified on Windows.
- **Known open item:** an automatic update launched by the broker (0.5.x and later) may block on the broker stop inside the coordinated MSI. This does not affect the manual 0.4.8 → 0.5.0 run and needs a Windows check.

## 2026-12-01 — P0 service dependency conflict: field evidence confirms the fix already in place (no version change)
- **Field evidence:** `sc enumdepend RoofSpanBackend` lists RoofSpanRelayConnector as RUNNING. `sc qc RoofSpanBackend` shows it depends on RoofSpanPostgreSQL. The Relay `outbox/lease` calls kept succeeding during the whole 120 s window, so the Relay Connector was never stopped. This matches the root cause found on 2026-11-30.
- **The field build 01a496a predates that fix.** The current source already stops UpdateService → RelayConnector → Backend, keeps PostgreSQL running, starts Backend → RelayConnector → UpdateService, checks every control, and raises 1051 at once.
- **Added:**
  - The coordinator test model now enforces the installed dependency graph both ways: stopping a parent while a dependent runs → 1051, and starting a service auto-starts its dependencies.
  - A regression test runs the old Backend-first order and confirms 1051, `ROLLED_BACK`, no MSI install, and unchanged data.
  - A real uninstall now stops services dependents-first before `msiexec /x`.
- **Tests (Linux; Windows simulated):** Windows suite 438 passed / 116 skipped. Coordinator tests pass 17/17 against real PostgreSQL. Review suites pass 47/47. Real Windows upgrade still required.

## 2026-11-30 — P0 0.4.8 → 0.5.0: "service RoofSpanBackend did not stop" (no version change)
- **Root cause (coordinator, not the 0.4.8 backend):**
  - `RoofSpanRelayConnector` declares `<ServiceDependency Id="RoofSpanBackend"/>`, the same in 0.4.8 and 0.5.0.
  - The coordinator stopped `RoofSpanBackend` first, so the SCM refused with `ERROR_DEPENDENT_SERVICES_RUNNING` (1051).
  - `sc.exe stop`'s exit code was ignored, the backend never got a stop request, and 120 s of polling ended in the generic error.
  - The backend service host code is identical in 0.4.8 and 0.5.0.
- **New `windows/upgrade/svcctl.py`:**
  - Uses the SCM API through pywin32: OpenService, QueryServiceStatusEx, ControlService, StartService, EnumDependentServices, QueryServiceConfig(2) and ChangeServiceConfig2.
  - Distinguishes: not installed, already stopped, accepted, rejected (5/1052/1061), dependents running (1051), request timeout (1053), not active (1062), stopping, restarted unexpectedly (process ID changed), query failure and timeout.
  - Bounded waits with checkpoint, wait hint and process ID transitions.
  - Narrow handling of a process that lingers after STOPPED: same process ID and the service's own executable only.
- **`winops`:** `STOP_ORDER` is UpdateService → RelayConnector → Backend, and the start order is the reverse. `service_status` raises on query failure; `None` now means only "does not exist". Added `describe_service` and suspend/restore of failure actions.
- **Coordinator:** every control is recorded in `state.json` `service_control`. Restart-on-failure is suspended during the upgrade and restored afterwards (a new MSI's configuration is left alone). A stop failure aborts before any change and brings the previous services back.
- **0.5.0 backend:** uvicorn `timeout_graceful_shutdown=10`; the service host reports STOP_PENDING with a 45 s wait hint.
- **`diagnose`:** adds a services section, `previous_msi_ready`, `service_configuration_ok` and a readiness note.
- **Review follow-ups (iteration 149):**
  - A process that cannot be opened counts as still running; only error 87 counts as exited.
  - kernel32 functions have typed ctypes signatures, and one handle is used for both the image check and termination.
  - A failed start is detected immediately.
  - The stop time budget starts when the stop control is sent.
  - `diagnose` flags disabled services, missing executables and query errors, and no longer labels a broker it could not query as "not installed".
  - Recovery restarts only the services that were running before the upgrade.
  - The failure-action reset period is clamped to a signed 32-bit value.
- **Tests (Linux; Windows simulated):** Windows suite 437 passed / 114 skipped. Coordinator tests pass 15/15 against real PostgreSQL. Backend review suites pass 47/47. NOT verified on Windows.

## 2026-11 — P0 0.4.8 → 0.5.0 transactional upgrade: Windows Installer discovery (no version change)
- **Root cause (confirmed by field COM diagnostic + coordinator PREFLIGHT HRESULT -2147352573):** `winops.installed_product()` called `installer.RelatedProducts(UPGRADE_CODE)` and `installer.ProductInfo(code, prop)` through pywin32 late-bound `Dispatch("WindowsInstaller.Installer")`. Those members are parameterized properties, and they were invoked as methods, which returns `DISP_E_MEMBERNOTFOUND`. `Record.StringData` in `msi_properties()` had the same flaw.
- **Fix:** new `windows/upgrade/msiapi.py` uses the native msi.dll API through ctypes, with two-pass buffers and handles always closed. It raises `MsiError` naming the function, the operation and the return code. `winops` no longer uses COM; the change covers product discovery, MSI database/record reads and rollback product discovery.
- **Previous MSI selection:** new `windows/upgrade/previous_msi.py`.
  - Ordered candidates: the installed product's InstallSource/PackageName, then LastUsedSource, then the version's cache folder, then other cached MSIs.
  - Each candidate is validated for ProductCode, version, UpgradeCode, embedded cabinets, no external cabinets and cabinet streams present.
  - Older cached packages and the stripped Windows copy are rejected, with reasons logged and stored in `state.json`.
  - An invalid `PREVIOUSMSI` override is never silently replaced.
- **Burn rollback:** `uninstall` decides from `state.json` first. It removes Office only after this coordinator version reached COMPLETE; a PREFLIGHT failure, rollback or stale state removes nothing.
- **Read-only diagnostic:** new `roofspan-upgrade.exe diagnose`, plus the standalone `installer/scripts/Get-RoofSpanUpgradeDiagnostic.ps1` (PowerShell 5.1, uses property access). Neither needs Python or the repository.
- **Follow-ups from review:**
  - An unreadable Package Cache folder no longer stops discovery.
  - `uninstall` also honours the `CoordinatedVersion` registry value when a later attempt of another version rolled back, and treats a malformed `state.json` as nothing to remove.
  - The PowerShell diagnostic always prints its JSON report.
  - `win32com` was removed from the spec.
- **Health check:** the coordinator now requires `RoofSpanUpdateBroker` to be registered after the new install; if it is missing, the upgrade rolls back.
- **Tests (all on Linux; Windows behaviour simulated):** Windows suite 396 passed / 108 skipped. With a disposable PostgreSQL, the coordinator tests pass 9/9. Reviewer suites, including a C shim that loads the real ctypes signatures, pass 37/37. Testing agent: iterations 147 and 148. The upgrade has NOT yet been verified on a real Windows machine.

## 2026-11 — Windows update-signing configuration (Office 0.5.0, no version change)
- New `windows/release/update_key.py`: the only place that resolves, validates, stages and re-checks the Ed25519 update public key. Precedence: `-UpdatePublicKey` > `ROOFSPAN_UPDATE_PUBLIC_KEY_PEM` > environment default. Production uses the approved key in `windows/release/update-signing-trust.json`; development uses a per-developer key in `%LOCALAPPDATA%\RoofSpan\update-signing-dev`. It rejects conflicts, private keys, placeholders, invalid PEM, non-Ed25519 keys and cross-environment keys.
- `stage.ps1` / `build.ps1`: `-UpdateKeyEnvironment` (or `ROOFSPAN_UPDATE_KEY_ENVIRONMENT`) selects the key. The key is checked before staging starts and recorded in `stage-status.json`. build.ps1 re-checks it byte-for-byte, re-stages (or stops with `-NoAutoStage`) when it changed, re-checks it again before WiX, and records provenance in `build-metadata.json`. A development key always means not releasable. The old missing-key warning is gone.
- `make_manifest.py`: requires `--public-key` / `--environment`. The signing key must be the approved key for that environment and match the shipped public key. Encrypted keys are supported (passphrase prompted, or taken from an environment variable). The finished manifest is self-verified.
- `Test-InstallerArtifact.ps1`: checks the packaged key against the build record and against the approved-key file, and scans the MSI for private key material.
- CI: placeholder keys replaced by ephemeral development keys.
- Admin tooling: `provision-production` (offline, encrypted), `approve` (never replaces an approved key), `promote-next` (rotation).
- Status: no production update-signing key provisioned yet (administrator action). Windows runtime not yet verified.

