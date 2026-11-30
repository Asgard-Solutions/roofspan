"""CLI: build the signed Windows update manifest (latest.json). No AWS upload.

  python windows/release/make_manifest.py --installer path/to/RoofSpanSetup-0.5.0.exe \
      --signing-key E:\\roofspan-update-signing\\roofspan-update-signing-production.private.pem \
      --public-key _stage\\config-templates\\update_public_key.pem --environment production --out latest.json

The signing key must belong to --environment (production: the approved key in update-signing-trust.json),
must match --public-key (the key shipped in the installer), and the written manifest is verified against
--public-key before success. An encrypted key's passphrase is read from ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE
or prompted; it is never printed or logged.
"""
import argparse
import getpass
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import version as ver  # noqa: E402
from release import publish  # noqa: E402
from release import update_key  # noqa: E402
from updater.manifest import parse_manifest  # noqa: E402
from updater.signing import verify_manifest  # noqa: E402


def _fail(msg: str) -> None:
    print(f"MANIFEST REJECTED: {msg}", file=sys.stderr)
    sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=ver.ROOFSPAN_VERSION, help="defaults to windows/VERSION")
    ap.add_argument("--installer", required=True)
    ap.add_argument("--min-supported", default=ver.ROOFSPAN_VERSION)
    ap.add_argument("--signing-key", required=True, help="Ed25519 UPDATE signing private key PEM (offline)")
    ap.add_argument("--public-key", required=True, help="the update public key staged into this installer")
    ap.add_argument("--environment", required=True, choices=update_key.ENVIRONMENTS)
    ap.add_argument("--required", action="store_true")
    ap.add_argument("--notes", default=None)
    ap.add_argument("--out", default="latest.json")
    a = ap.parse_args()

    with open(a.installer, "rb") as f:
        installer_bytes = f.read()
    with open(a.signing_key, "r", encoding="ascii") as f:
        priv = f.read()
    passphrase = None
    if "ENCRYPTED PRIVATE KEY" in priv:
        passphrase = os.environ.get("ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE") or getpass.getpass("Passphrase for the update-signing key: ")
    try:
        signer_fp = update_key.check_private_key(priv, a.environment, passphrase)
        with open(a.public_key, "r", encoding="ascii") as f:
            pub_text = f.read()
        pub_fp = update_key.fingerprint(update_key.inspect_pem(pub_text, "--public-key"))
    except update_key.KeyError_ as e:
        _fail(f"[{e.code}] {e.message}")
    except (ValueError, OSError) as e:
        _fail(str(e))
    if signer_fp != pub_fp:
        _fail(f"the signing key (public fingerprint {signer_fp}) does not match the installer's update public key "
              f"({pub_fp}); installations would reject this manifest.")

    manifest = publish.build_manifest(
        version=a.version, installer_bytes=installer_bytes, minimum_supported_version=a.min_supported,
        required=a.required, signing_private_pem=priv, release_notes=a.notes, signing_passphrase=passphrase)
    text = publish.write_manifest_json(manifest)
    if not verify_manifest(parse_manifest(json.loads(text)), pub_text):
        _fail("the written manifest does not verify against --public-key.")
    with open(a.out, "w") as f:
        f.write(text)
    print(f"wrote {a.out}  sha256={manifest['sha256']}  version={manifest['version']}  "
          f"environment={a.environment}  key={pub_fp}  verified=true")


if __name__ == "__main__":
    main()
