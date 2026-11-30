"""RoofSpan Windows UPDATE verification key: resolution, validation, staging and provisioning.

One place decides which Ed25519 update PUBLIC key goes into an installer (stage.ps1 / build.ps1 call this).
The approved production key is pinned in windows/release/update-signing-trust.json (public, committed).
Private keys are never read here except by `provision-production` (writes a NEW encrypted key to an
admin-chosen offline folder) and `new-dev-key` (development-only key under the developer's profile).

Output: one JSON line on stdout. Exit 0 = ok, 2 = configuration/validation error, 3 = staged key mismatch.
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey  # noqa: E402

from updater.signing import KEY_DOMAIN  # noqa: E402

TRUST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "update-signing-trust.json")
ENVIRONMENTS = ("production", "development")
ACTIVE_FILE = "update_public_key.pem"
NEXT_FILE = "update_public_key.next.pem"
DEV_PUBLIC = "update_public_key.pem"
DEV_PRIVATE = "DEVELOPMENT-ONLY-update-signing-private.pem"
DEV_MARKER = "development-key.json"
PROD_PRIVATE = "roofspan-update-signing-production.private.pem"
PROD_PUBLIC = "roofspan-update-signing-production.public.pem"
MIN_PASSPHRASE = 16


class KeyError_(Exception):
    def __init__(self, code: str, message: str, exit_code: int = 2, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.exit_code, self.extra = code, message, exit_code, extra or {}


def fingerprint(pub: Ed25519PublicKey) -> str:
    der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def canonical_pem(pub: Ed25519PublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def inspect_pem(text: str, source: str) -> Ed25519PublicKey:
    """Validate an update PUBLIC key PEM. Never echoes key material in errors."""
    if not text or not text.strip():
        raise KeyError_("KEY_EMPTY", f"{source}: the update public key is empty.")
    if "PRIVATE KEY" in text.upper():
        raise KeyError_("PRIVATE_KEY_SUPPLIED", f"{source}: this is a PRIVATE key. Only the update PUBLIC key may be "
                        "used for builds; keep the private key offline and never copy it into the build.")
    if "PLACEHOLDER" in text.upper():
        raise KeyError_("KEY_PLACEHOLDER", f"{source}: this is a placeholder, not a real update public key.")
    if text.count("-----BEGIN") != 1:
        raise KeyError_("KEY_INVALID_PEM", f"{source}: expected exactly one PEM block (-----BEGIN PUBLIC KEY-----).")
    try:
        pub = serialization.load_pem_public_key(text.encode("ascii"))
    except Exception:  # noqa: BLE001
        raise KeyError_("KEY_INVALID_PEM", f"{source}: not a valid PEM public key.")
    if not isinstance(pub, Ed25519PublicKey):
        raise KeyError_("KEY_WRONG_ALGORITHM", f"{source}: the key is {type(pub).__name__.replace('_', '')}, "
                        "but RoofSpan update keys must be Ed25519.")
    return pub


def _read(path: str, source: str) -> str:
    if not os.path.isfile(path):
        raise KeyError_("KEY_FILE_NOT_FOUND", f"{source}: file not found: {path}")
    try:
        with open(path, "r", encoding="ascii") as f:
            return f.read()
    except UnicodeDecodeError:
        raise KeyError_("KEY_INVALID_PEM", f"{source}: not an ASCII PEM file: {path}")


def load_trust(path: str | None = None) -> dict:
    """Returns {'production': (pub, fp, key_id) | None, 'next': (pub, fp, key_id) | None}."""
    path = path or TRUST_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        raise KeyError_("TRUST_FILE_INVALID", f"cannot read the approved key file {path}")
    if d.get("schema") != "roofspan-update-signing-trust-v1" or d.get("key_domain") != KEY_DOMAIN:
        raise KeyError_("TRUST_FILE_INVALID", f"{path}: wrong schema or key domain (expected {KEY_DOMAIN}).")
    out = {}
    for slot in ("production", "next"):
        e = d.get(slot)
        if not e or e.get("status") != "provisioned":
            if e and (e.get("public_key_pem") or e.get("public_key_sha256")):
                raise KeyError_("TRUST_FILE_INVALID", f"{path}: '{slot}' has key data but status is not 'provisioned'.")
            out[slot] = None
            continue
        try:
            pub = inspect_pem(e.get("public_key_pem") or "", f"update-signing-trust.json {slot}")
        except KeyError_ as err:
            raise KeyError_("TRUST_FILE_INVALID", f"{path}: [{err.code}] {err.message}")
        fp = fingerprint(pub)
        if fp != str(e.get("public_key_sha256", "")).lower():
            raise KeyError_("TRUST_FILE_INVALID", f"{path}: '{slot}' public_key_sha256 does not match its PEM "
                            f"(PEM fingerprint {fp}). The file was edited incorrectly.")
        out[slot] = (pub, fp, e.get("key_id"))
    if out["next"] and not out["production"]:
        raise KeyError_("TRUST_FILE_INVALID", f"{path}: a 'next' key requires a provisioned production key.")
    if out["next"] and out["next"][1] == out["production"][1]:
        raise KeyError_("TRUST_FILE_INVALID", f"{path}: 'next' must differ from the production key.")
    return out


def dev_key_dir(env=os.environ) -> str:
    if env.get("ROOFSPAN_DEV_UPDATE_SIGNING_DIR"):
        return env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"]
    base = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "RoofSpan", "update-signing-dev")


def resolve_environment(arg: str | None, env=os.environ) -> str:
    raw = (arg or env.get("ROOFSPAN_UPDATE_KEY_ENVIRONMENT") or "production").strip().lower()
    if raw not in ENVIRONMENTS:
        raise KeyError_("ENVIRONMENT_INVALID", f"update key environment '{raw}' is not one of: Production, Development.")
    return raw


def resolve(environment: str | None = None, public_key: str | None = None, env=os.environ,
            trust_path: str | None = None) -> dict:
    """Select THE update public key for this build. Precedence: -UpdatePublicKey, then
    ROOFSPAN_UPDATE_PUBLIC_KEY_PEM, then the environment default (production: the approved key in
    update-signing-trust.json; development: the developer's local development key). Every configured
    source must be valid and all must be the same key, otherwise the build stops."""
    environment = resolve_environment(environment, env)
    trust = load_trust(trust_path)
    candidates = []
    if public_key:
        candidates.append(("-UpdatePublicKey", inspect_pem(_read(public_key, "-UpdatePublicKey"), "-UpdatePublicKey")))
    if env.get("ROOFSPAN_UPDATE_PUBLIC_KEY_PEM"):
        candidates.append(("ROOFSPAN_UPDATE_PUBLIC_KEY_PEM",
                           inspect_pem(env["ROOFSPAN_UPDATE_PUBLIC_KEY_PEM"], "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM")))
    approved = {t[1] for t in (trust["production"], trust["next"]) if t}
    if environment == "production":
        if not trust["production"]:
            raise KeyError_("PRODUCTION_KEY_NOT_PROVISIONED",
                            "No approved production update key is recorded in windows/release/update-signing-trust.json. "
                            "A production build cannot be made until the administrator provisions and approves it "
                            "(see windows/BUILD.md, 'One-time production key provisioning'). For development builds use "
                            "-UpdateKeyEnvironment Development (or set ROOFSPAN_UPDATE_KEY_ENVIRONMENT=Development).")
        candidates.append(("update-signing-trust.json", trust["production"][0]))
    else:
        dev_pub = os.path.join(dev_key_dir(env), DEV_PUBLIC)
        if os.path.isfile(dev_pub):
            candidates.append((f"development key ({dev_pub})", inspect_pem(_read(dev_pub, "development key"), "development key")))
        if not candidates:
            raise KeyError_("DEVELOPMENT_KEY_MISSING",
                            f"No development update key found ({dev_pub}). Create it once with: "
                            "python windows\\release\\update_key.py new-dev-key")
    fps = {(src, fingerprint(pub)) for src, pub in candidates}
    if len({fp for _, fp in fps}) > 1:
        detail = "; ".join(f"{src} = {fp}" for src, fp in sorted(fps))
        raise KeyError_("KEY_CONFLICT", f"Configured update public keys disagree ({detail}). Remove or correct the "
                        "wrong source; the build will not guess which trust anchor to ship.")
    source, pub = candidates[0]
    fp = fingerprint(pub)
    if environment == "development" and fp in approved:
        raise KeyError_("DEVELOPMENT_USES_PRODUCTION_KEY", "The development build was given the approved production "
                        "update key. Use -UpdateKeyEnvironment Production for production builds.")
    files = {ACTIVE_FILE: canonical_pem(pub)}
    nxt = trust["next"] if environment == "production" else None
    if nxt:
        files[NEXT_FILE] = canonical_pem(nxt[0])
    return {
        "environment": environment, "source": source, "public_key_sha256": fp,
        "file_sha256": hashlib.sha256(files[ACTIVE_FILE]).hexdigest(),
        "key_id": trust["production"][2] if environment == "production" else "development",
        "production_approved": environment == "production",
        "next_public_key_sha256": nxt[1] if nxt else None,
        "next_file_sha256": hashlib.sha256(files[NEXT_FILE]).hexdigest() if nxt else None,
        "_files": files,
    }


def _staged_key_files(config_dir: str) -> list:
    if not os.path.isdir(config_dir):
        return []
    return sorted(n for n in os.listdir(config_dir) if n.lower().startswith("update_public_key") and n.lower().endswith(".pem"))


def stage(config_dir: str, **kw) -> dict:
    r = resolve(**kw)
    os.makedirs(config_dir, exist_ok=True)
    for n in _staged_key_files(config_dir):
        os.remove(os.path.join(config_dir, n))
    for name, data in r["_files"].items():
        with open(os.path.join(config_dir, name), "wb") as f:
            f.write(data)
    return r


def check_staged(config_dir: str, **kw) -> dict:
    r = resolve(**kw)
    present = _staged_key_files(config_dir)
    if present != sorted(r["_files"]):
        raise KeyError_("STAGED_KEY_MISMATCH", f"staged update key files {present or 'none'} != expected "
                        f"{sorted(r['_files'])}; re-run stage.ps1.", 3, _public(r))
    for name, data in r["_files"].items():
        with open(os.path.join(config_dir, name), "rb") as f:
            staged = f.read()
        if hashlib.sha256(staged).hexdigest() != hashlib.sha256(data).hexdigest():
            raise KeyError_("STAGED_KEY_MISMATCH", f"staged {name} (sha256 {hashlib.sha256(staged).hexdigest()}) is not "
                            f"the selected {r['environment']} key (sha256 {hashlib.sha256(data).hexdigest()}); it was "
                            "modified or staged with a different key. Re-run stage.ps1.", 3, _public(r))
    return r


def check_private_key(private_pem: str, environment: str, passphrase: str | None = None,
                      trust_path: str | None = None) -> str:
    """Used by make_manifest: the signing key must belong to the environment. Returns its public fingerprint."""
    from updater.signing import load_private_key
    priv = load_private_key(private_pem, passphrase)
    fp = fingerprint(priv.public_key())
    trust = load_trust(trust_path)
    approved = {t[1] for t in (trust["production"], trust["next"]) if t}
    if environment == "production" and fp not in approved:
        raise KeyError_("SIGNING_KEY_NOT_APPROVED", f"the signing key (public fingerprint {fp}) is not the approved "
                        "production or next key in update-signing-trust.json.")
    if environment == "development" and fp in approved:
        raise KeyError_("DEVELOPMENT_USES_PRODUCTION_KEY", "refusing to sign a development manifest with a production key.")
    return fp


def _passphrase(confirm: bool) -> str:
    p = os.environ.get("ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE")
    if p is None:
        p = getpass.getpass("Passphrase for the production update-signing key: ")
        if confirm and getpass.getpass("Repeat passphrase: ") != p:
            raise KeyError_("PASSPHRASE_MISMATCH", "the passphrases do not match.")
    if len(p) < MIN_PASSPHRASE:
        raise KeyError_("PASSPHRASE_TOO_SHORT", f"the passphrase must be at least {MIN_PASSPHRASE} characters.")
    return p


def provision_production(out_dir: str) -> dict:
    """ADMINISTRATOR, ONE TIME, OFFLINE MACHINE. Writes a NEW passphrase-encrypted production keypair."""
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise KeyError_("OUT_DIR_NOT_EMPTY", f"{out_dir} is not empty; refusing to overwrite any existing key.")
    pw = _passphrase(confirm=True)
    os.makedirs(out_dir, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    enc = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.BestAvailableEncryption(pw.encode()))
    with open(os.path.join(out_dir, PROD_PRIVATE), "wb") as f:
        f.write(enc)
    _owner_only(os.path.join(out_dir, PROD_PRIVATE))
    with open(os.path.join(out_dir, PROD_PUBLIC), "wb") as f:
        f.write(canonical_pem(priv.public_key()))
    return {"public_key": os.path.join(out_dir, PROD_PUBLIC), "private_key": os.path.join(out_dir, PROD_PRIVATE),
            "public_key_sha256": fingerprint(priv.public_key())}


def approve(public_key: str, slot: str, approved_by: str, key_id: str, trust_path: str | None = None) -> dict:
    """Record an approved PUBLIC key in update-signing-trust.json. Never replaces an existing approved key."""
    pub = inspect_pem(_read(public_key, "--public-key"), "--public-key")
    trust_path = trust_path or TRUST_PATH
    with open(trust_path, "r", encoding="utf-8") as f:
        d = json.load(f)
    trust = load_trust(trust_path)
    if trust[slot]:
        raise KeyError_("SLOT_ALREADY_PROVISIONED", f"'{slot}' already holds an approved key ({trust[slot][1]}). "
                        "Approved keys are never replaced in place; rotate with the 'next' slot (see BUILD.md).")
    if slot == "next" and not trust["production"]:
        raise KeyError_("TRUST_FILE_INVALID", "approve the production key before a next key.")
    if not approved_by.strip() or not key_id.strip():
        raise KeyError_("APPROVAL_INCOMPLETE", "--approved-by and --key-id are required.")
    d[slot] = {"status": "provisioned", "key_id": key_id.strip(), "public_key_sha256": fingerprint(pub),
               "public_key_pem": canonical_pem(pub).decode("ascii"), "approved_by": approved_by.strip(),
               "approved_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(trust_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(d, indent=2) + "\n")
    load_trust(trust_path)
    return {"slot": slot, "public_key_sha256": fingerprint(pub), "trust_file": trust_path}


def promote_next(trust_path: str | None = None) -> dict:
    """Rotation step 3 (after every supported install trusts 'next'): next becomes production."""
    trust_path = trust_path or TRUST_PATH
    with open(trust_path, "r", encoding="utf-8") as f:
        d = json.load(f)
    trust = load_trust(trust_path)
    if not trust["next"]:
        raise KeyError_("NO_NEXT_KEY", "there is no approved 'next' key to promote.")
    d["production"], d["next"] = d["next"], None
    with open(trust_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(d, indent=2) + "\n")
    load_trust(trust_path)
    return {"production_public_key_sha256": trust["next"][1]}


def new_dev_key(directory: str | None = None) -> dict:
    d = directory or dev_key_dir()
    pub_path = os.path.join(d, DEV_PUBLIC)
    if os.path.exists(pub_path) or os.path.exists(os.path.join(d, DEV_PRIVATE)):
        r = inspect_pem(_read(pub_path, "development key"), "development key")
        return {"created": False, "dir": d, "public_key_sha256": fingerprint(r)}
    os.makedirs(d, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    with open(os.path.join(d, DEV_PRIVATE), "wb") as f:
        f.write(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()))
    _owner_only(os.path.join(d, DEV_PRIVATE))
    with open(pub_path, "wb") as f:
        f.write(canonical_pem(priv.public_key()))
    fp = fingerprint(priv.public_key())
    with open(os.path.join(d, DEV_MARKER), "w", encoding="utf-8") as f:
        json.dump({"purpose": "DEVELOPMENT AND TEST ONLY - never production", "key_domain": KEY_DOMAIN,
                   "public_key_sha256": fp}, f, indent=2)
    return {"created": True, "dir": d, "public_key_sha256": fp}


def _owner_only(path: str) -> None:
    if os.name != "nt":  # Windows: %LOCALAPPDATA% / the release medium are already user-only
        os.chmod(path, 0o600)


def _public(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("resolve", "stage", "check-staged"):
        p = sub.add_parser(name)
        p.add_argument("--environment", default=None)
        p.add_argument("--public-key", default=None)
        if name != "resolve":
            p.add_argument("--config-dir", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--public-key", required=True)
    p = sub.add_parser("new-dev-key")
    p.add_argument("--dir", default=None)
    p = sub.add_parser("provision-production")
    p.add_argument("--out-dir", required=True)
    p = sub.add_parser("approve")
    p.add_argument("--public-key", required=True)
    p.add_argument("--slot", choices=("production", "next"), default="production")
    p.add_argument("--approved-by", required=True)
    p.add_argument("--key-id", required=True)
    sub.add_parser("promote-next")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "resolve":
            out = _public(resolve(a.environment, a.public_key))
        elif a.cmd == "stage":
            out = _public(stage(a.config_dir, environment=a.environment, public_key=a.public_key))
        elif a.cmd == "check-staged":
            out = _public(check_staged(a.config_dir, environment=a.environment, public_key=a.public_key))
        elif a.cmd == "inspect":
            pub = inspect_pem(_read(a.public_key, "--public-key"), "--public-key")
            out = {"public_key_sha256": fingerprint(pub), "algorithm": "Ed25519"}
        elif a.cmd == "new-dev-key":
            out = new_dev_key(a.dir)
        elif a.cmd == "provision-production":
            out = provision_production(a.out_dir)
        elif a.cmd == "approve":
            out = approve(a.public_key, a.slot, a.approved_by, a.key_id)
        else:
            out = promote_next()
    except KeyError_ as e:
        print(json.dumps({**e.extra, "ok": False, "code": e.code, "message": e.message}))
        return e.exit_code
    print(json.dumps({"ok": True, **out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
