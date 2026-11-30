# RoofSpan Changelog

## 2026-11 — Windows update-signing configuration (Office 0.5.0, no version change)
- New `windows/release/update_key.py`: the only place that resolves, validates, stages and re-checks the Ed25519 update public key. Precedence: `-UpdatePublicKey` > `ROOFSPAN_UPDATE_PUBLIC_KEY_PEM` > environment default. Production uses the approved key in `windows/release/update-signing-trust.json`; development uses a per-developer key in `%LOCALAPPDATA%\RoofSpan\update-signing-dev`. It rejects conflicts, private keys, placeholders, invalid PEM, non-Ed25519 keys and cross-environment keys.
- `stage.ps1` / `build.ps1`: `-UpdateKeyEnvironment` (or `ROOFSPAN_UPDATE_KEY_ENVIRONMENT`) selects the key. The key is checked before staging starts and recorded in `stage-status.json`. build.ps1 re-checks it byte-for-byte, re-stages (or stops with `-NoAutoStage`) when it changed, re-checks it again before WiX, and records provenance in `build-metadata.json`. A development key always means not releasable. The old missing-key warning is gone.
- `make_manifest.py`: requires `--public-key` / `--environment`. The signing key must be the approved key for that environment and match the shipped public key. Encrypted keys are supported (passphrase prompted, or taken from an environment variable). The finished manifest is self-verified.
- `Test-InstallerArtifact.ps1`: checks the packaged key against the build record and against the approved-key file, and scans the MSI for private key material.
- CI: placeholder keys replaced by ephemeral development keys.
- Admin tooling: `provision-production` (offline, encrypted), `approve` (never replaces an approved key), `promote-next` (rotation).
- Status: no production update-signing key provisioned yet (administrator action). Windows runtime not yet verified.

