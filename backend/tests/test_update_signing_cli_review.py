"""Black-box review tests for RoofSpan Windows update-signing (update_key.py / make_manifest.py CLIs).
Uses an ISOLATED copy of windows/release + updater in tmp (so the CLI's TRUST_PATH is a tmp copy) and
isolated test keys only. Never touches the real windows/release/update-signing-trust.json."""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa, ed25519

WIN = "/app/windows"
REAL_TRUST = os.path.join(WIN, "release", "update-signing-trust.json")
PASS = "isolated-test-passphrase-XYZ"


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


REAL_TRUST_SHA = _sha(REAL_TRUST)


@pytest.fixture
def ws(tmp_path):
    """Isolated copy of the windows tooling (trust file is a COPY)."""
    w = tmp_path / "windows"
    w.mkdir()
    for d in ("release", "updater"):
        shutil.copytree(os.path.join(WIN, d), w / d, ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("version.py", "VERSION"):
        shutil.copy(os.path.join(WIN, f), w / f)
    yield w
    assert _sha(REAL_TRUST) == REAL_TRUST_SHA, "REAL trust file was modified!"


def run(ws, *args, env_extra=None, cwd=None, tool="update_key.py"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROOFSPAN_")}
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, str(ws / "release" / tool), *args], capture_output=True, text=True,
                       env=env, cwd=cwd or str(ws))
    out = None
    for line in p.stdout.splitlines():
        if line.strip().startswith("{"):
            out = json.loads(line)
    return p.returncode, out, p


def _pem_pub(key):
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _w(p, s):
    p.write_text(s)
    return str(p)


# --- default environment: production not provisioned (real repo tool) ---
def test_default_production_not_provisioned():
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROOFSPAN_")}
    p = subprocess.run([sys.executable, os.path.join(WIN, "release", "update_key.py"), "resolve"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 2
    assert json.loads(p.stdout)["code"] == "PRODUCTION_KEY_NOT_PROVISIONED"


# --- development stage / check-staged / tamper ---
def test_dev_stage_check_and_tamper(ws, tmp_path):
    dev = {"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "devkeys"), "ROOFSPAN_UPDATE_KEY_ENVIRONMENT": "Development"}
    c, o, _ = run(ws, "new-dev-key", env_extra=dev)
    assert c == 0 and o["created"] is True
    c2, o2, _ = run(ws, "new-dev-key", env_extra=dev)
    assert c2 == 0 and o2["created"] is False and o2["public_key_sha256"] == o["public_key_sha256"]
    cfg = tmp_path / "stage" / "config-templates"
    c, s, _ = run(ws, "stage", "--config-dir", str(cfg), env_extra=dev)
    assert c == 0 and s["environment"] == "development" and s["production_approved"] is False
    assert sorted(os.listdir(cfg)) == ["update_public_key.pem"]
    assert _sha(cfg / "update_public_key.pem") == s["file_sha256"]
    assert "PRIVATE" not in (cfg / "update_public_key.pem").read_text()
    c, k, _ = run(ws, "check-staged", "--config-dir", str(cfg), env_extra=dev)
    assert c == 0 and k["public_key_sha256"] == o["public_key_sha256"]
    # --environment flag instead of env var
    c, _, _ = run(ws, "check-staged", "--environment", "development", "--config-dir", str(cfg),
                  env_extra={"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": dev["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"]})
    assert c == 0
    with open(cfg / "update_public_key.pem", "a") as f:
        f.write("\n")
    c, k, _ = run(ws, "check-staged", "--config-dir", str(cfg), env_extra=dev)
    assert c == 3 and k["code"] == "STAGED_KEY_MISMATCH"
    # extra stray key file -> mismatch
    run(ws, "stage", "--config-dir", str(cfg), env_extra=dev)
    _w(cfg / "update_public_key.next.pem", (cfg / "update_public_key.pem").read_text())
    c, k, _ = run(ws, "check-staged", "--config-dir", str(cfg), env_extra=dev)
    assert c == 3 and k["code"] == "STAGED_KEY_MISMATCH"
    # missing stage dir
    c, k, _ = run(ws, "check-staged", "--config-dir", str(tmp_path / "nope"), env_extra=dev)
    assert c == 3


def test_dev_key_missing(ws, tmp_path):
    c, o, _ = run(ws, "resolve", "--environment", "development",
                  env_extra={"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "empty")})
    assert c == 2 and o["code"] == "DEVELOPMENT_KEY_MISSING"


def test_invalid_environment(ws):
    c, o, _ = run(ws, "resolve", "--environment", "staging")
    assert c == 2 and o["code"] == "ENVIRONMENT_INVALID"


# --- rejections ---
def test_rejections(ws, tmp_path):
    dev = {"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "nodev")}
    ed = ed25519.Ed25519PrivateKey.generate()
    priv_pem = ed.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    cases = {
        "PRIVATE_KEY_SUPPLIED": priv_pem,
        "KEY_WRONG_ALGORITHM": _pem_pub(rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()),
        "KEY_PLACEHOLDER": "-----BEGIN PUBLIC KEY-----\nPLACEHOLDER_CI_ONLY\n-----END PUBLIC KEY-----\n",
        "KEY_INVALID_PEM": "-----BEGIN PUBLIC KEY-----\nnotbase64!!\n-----END PUBLIC KEY-----\n",
        "KEY_EMPTY": "   \n",
    }
    for code, text in cases.items():
        f = _w(tmp_path / f"{code}.pem", text)
        c, o, p = run(ws, "resolve", "--environment", "development", "--public-key", f, env_extra=dev)
        assert c == 2 and o["code"] == code, (code, o)
        if code == "PRIVATE_KEY_SUPPLIED":
            body = priv_pem.splitlines()[1]
            assert body not in p.stdout and body not in p.stderr
    ecpub = _pem_pub(ec.generate_private_key(ec.SECP256R1()).public_key())
    c, o, _ = run(ws, "resolve", "--environment", "development", "--public-key", _w(tmp_path / "ec.pem", ecpub), env_extra=dev)
    assert c == 2 and o["code"] == "KEY_WRONG_ALGORITHM"
    two = _pem_pub(ed25519.Ed25519PrivateKey.generate().public_key()) * 2
    c, o, _ = run(ws, "resolve", "--environment", "development", "--public-key", _w(tmp_path / "two.pem", two), env_extra=dev)
    assert c == 2 and o["code"] == "KEY_INVALID_PEM"
    c, o, _ = run(ws, "resolve", "--environment", "development", "--public-key", str(tmp_path / "missing.pem"), env_extra=dev)
    assert c == 2 and o["code"] == "KEY_FILE_NOT_FOUND"
    # env var with private key
    c, o, p = run(ws, "resolve", "--environment", "development", env_extra={**dev, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": priv_pem})
    assert c == 2 and o["code"] == "PRIVATE_KEY_SUPPLIED"


def test_env_var_non_ascii_handled(ws, tmp_path):
    """Non-ASCII in ROOFSPAN_UPDATE_PUBLIC_KEY_PEM should be a clean exit-2 diagnostic, not a traceback."""
    c, o, p = run(ws, "resolve", "--environment", "development",
                  env_extra={"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "x"),
                             "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": "-----BEGIN PUBLIC KEY-----\n\u00e9\n-----END PUBLIC KEY-----\n"})
    assert c == 2 and o and o["code"] == "KEY_INVALID_PEM", p.stderr[-300:]


def test_conflict_and_precedence(ws, tmp_path):
    dev = {"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "devkeys"), "ROOFSPAN_UPDATE_KEY_ENVIRONMENT": "development"}
    run(ws, "new-dev-key", env_extra=dev)
    devpub = (tmp_path / "devkeys" / "update_public_key.pem").read_text()
    other = _w(tmp_path / "other.pem", _pem_pub(ed25519.Ed25519PrivateKey.generate().public_key()))
    c, o, _ = run(ws, "resolve", "--public-key", other, env_extra=dev)
    assert c == 2 and o["code"] == "KEY_CONFLICT"
    assert "-UpdatePublicKey" in o["message"] and "development key" in o["message"]
    # same key via param + env + dev dir -> source = -UpdatePublicKey (precedence)
    same = _w(tmp_path / "same.pem", devpub)
    c, o, _ = run(ws, "resolve", "--public-key", same, env_extra={**dev, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": devpub})
    assert c == 0 and o["source"] == "-UpdatePublicKey"
    c, o, _ = run(ws, "resolve", env_extra={**dev, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": devpub})
    assert c == 0 and o["source"] == "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM"
    c, o, _ = run(ws, "resolve", env_extra={**dev, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": (tmp_path / "other.pem").read_text()})
    assert c == 2 and o["code"] == "KEY_CONFLICT" and "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM" in o["message"]
    # relative --public-key path from cwd
    c, o, _ = run(ws, "resolve", "--public-key", "same.pem", env_extra=dev, cwd=str(tmp_path))
    assert c == 0


# --- production flow on isolated trust COPY ---
@pytest.fixture
def prod(ws, tmp_path):
    out = tmp_path / "offline"
    c, o, _ = run(ws, "provision-production", "--out-dir", str(out), env_extra={"ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE": PASS})
    assert c == 0, o
    privtxt = (out / "roofspan-update-signing-production.private.pem").read_text()
    assert "ENCRYPTED PRIVATE KEY" in privtxt
    c, a, _ = run(ws, "approve", "--public-key", o["public_key"], "--approved-by", "TEST_admin", "--key-id", "TEST-prod-1")
    assert c == 0 and a["public_key_sha256"] == o["public_key_sha256"]
    return o


def test_provision_refusals(ws, tmp_path):
    c, o, _ = run(ws, "provision-production", "--out-dir", str(tmp_path / "a"), env_extra={"ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE": "short"})
    assert c == 2 and o["code"] == "PASSPHRASE_TOO_SHORT"
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "f").write_text("x")
    c, o, _ = run(ws, "provision-production", "--out-dir", str(tmp_path / "b"), env_extra={"ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE": PASS})
    assert c == 2 and o["code"] == "OUT_DIR_NOT_EMPTY"


def test_production_resolve_and_guards(ws, tmp_path, prod):
    c, o, _ = run(ws, "resolve")
    assert c == 0 and o["environment"] == "production" and o["source"] == "update-signing-trust.json"
    assert o["key_id"] == "TEST-prod-1" and o["production_approved"] is True
    cfg = tmp_path / "pstage"
    assert run(ws, "stage", "--config-dir", str(cfg))[0] == 0
    assert run(ws, "check-staged", "--config-dir", str(cfg))[0] == 0
    # approve refuses replacement
    newpub = _w(tmp_path / "n.pem", _pem_pub(ed25519.Ed25519PrivateKey.generate().public_key()))
    c, o2, _ = run(ws, "approve", "--public-key", newpub, "--approved-by", "x", "--key-id", "y")
    assert c == 2 and o2["code"] == "SLOT_ALREADY_PROVISIONED"
    # dev build given production key
    c, o3, _ = run(ws, "resolve", "--environment", "development", "--public-key", prod["public_key"],
                   env_extra={"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "none")})
    assert c == 2 and o3["code"] == "DEVELOPMENT_USES_PRODUCTION_KEY"
    # production given test key -> conflict
    c, o4, _ = run(ws, "resolve", "--public-key", newpub)
    assert c == 2 and o4["code"] == "KEY_CONFLICT"
    # next slot + promote
    c, _, _ = run(ws, "approve", "--slot", "next", "--public-key", newpub, "--approved-by", "x", "--key-id", "next-1")
    assert c == 0
    c, o5, _ = run(ws, "stage", "--config-dir", str(cfg))
    assert c == 0 and sorted(os.listdir(cfg)) == ["update_public_key.next.pem", "update_public_key.pem"]
    assert run(ws, "check-staged", "--config-dir", str(cfg))[0] == 0
    # tampered fingerprint
    tp = ws / "release" / "update-signing-trust.json"
    d = json.loads(tp.read_text())
    d["production"]["public_key_sha256"] = "0" * 64
    tp.write_text(json.dumps(d))
    c, o6, _ = run(ws, "resolve")
    assert c == 2 and o6["code"] == "TRUST_FILE_INVALID"


def _mm(ws, tmp_path, signing, pub, envname, passphrase=None, extra=None):
    inst = tmp_path / "RoofSpanSetup-0.5.0.exe"
    inst.write_bytes(b"TEST_INSTALLER_BYTES")
    out = tmp_path / "latest.json"
    if out.exists():
        out.unlink()
    env = dict(extra or {})
    if passphrase:
        env["ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE"] = passphrase
    c, _, p = run(ws, "--installer", str(inst), "--signing-key", signing, "--public-key", pub,
                  "--environment", envname, "--out", str(out), env_extra=env, tool="make_manifest.py")
    return c, p, out


def test_make_manifest(ws, tmp_path, prod):
    sys.path.insert(0, str(ws))
    priv = prod["private_key"]
    c, p, out = _mm(ws, tmp_path, priv, prod["public_key"], "production", PASS)
    assert c == 0, p.stderr
    assert "verified=true" in p.stdout and PASS not in p.stdout + p.stderr
    manifest = json.loads(out.read_text())
    # wrong passphrase
    c, p, _ = _mm(ws, tmp_path, priv, prod["public_key"], "production", "wrong-passphrase-123456")
    assert c == 2 and "MANIFEST REJECTED" in p.stderr
    # prod key for development
    c, p, _ = _mm(ws, tmp_path, priv, prod["public_key"], "development", PASS)
    assert c == 2 and "DEVELOPMENT_USES_PRODUCTION_KEY" in p.stderr
    # dev key for production
    devd = tmp_path / "dk"
    run(ws, "new-dev-key", "--dir", str(devd))
    c, p, _ = _mm(ws, tmp_path, str(devd / "DEVELOPMENT-ONLY-update-signing-private.pem"),
                  str(devd / "update_public_key.pem"), "production")
    assert c == 2 and "SIGNING_KEY_NOT_APPROVED" in p.stderr
    # dev key for development, but --public-key is a different key
    c, p, _ = _mm(ws, tmp_path, str(devd / "DEVELOPMENT-ONLY-update-signing-private.pem"), prod["public_key"], "development")
    assert c == 2 and "does not match" in p.stderr
    # dev ok
    c, p, _ = _mm(ws, tmp_path, str(devd / "DEVELOPMENT-ONLY-update-signing-private.pem"),
                  str(devd / "update_public_key.pem"), "development")
    assert c == 0, p.stderr
    # missing required args
    c, _, p = run(ws, "--installer", "x", "--signing-key", priv, tool="make_manifest.py")
    assert c == 2 and "--public-key" in p.stderr
    # policy verification of produced manifest (in-process using isolated copy)
    code = f"""
import json,sys
sys.path.insert(0, {str(ws)!r})
from updater.policy import TrustPolicy, verify_signed_manifest, Rejected
from updater.signing import generate_keypair
from updater.manifest import parse_manifest
from updater.orchestrator import UpdateOrchestrator
m=json.load(open({str(out)!r}))
pub=open({str(devd / 'update_public_key.pem')!r}).read()
pol=lambda k: TrustPolicy(public_keys=[k], channel='stable', publisher_subject='CN=R', publisher_thumbprints=('A'*40,))
assert verify_signed_manifest(m, pol(pub)).version
res=[]
for bad,k in (({{x:y for x,y in m.items() if x!='signature'}},pub),({{**m,'sha256':'0'*64}},pub),(m,generate_keypair()[1])):
    try: verify_signed_manifest(bad,pol(k)); res.append('ACCEPTED')
    except Rejected as e: res.append(e.code)
print(res)
assert res==['MANIFEST_SIGNATURE_INVALID']*3
o=UpdateOrchestrator(public_pem=pub, download=lambda u: b'MODIFIED', backup=lambda:'t', migrate=lambda:True, health=lambda:{{}}, restore=lambda t:True, install_package=lambda b:True)
r=o.run(parse_manifest(m),'0.4.9')
print(r.final_state, r.error)
assert r.final_state=='BLOCKED'
o2=UpdateOrchestrator(public_pem=pub, download=lambda u: b'TEST_INSTALLER_BYTES', backup=lambda:'t', migrate=lambda:True, health=lambda:{{}}, restore=lambda t:True, install_package=lambda b:True)
print('GOOD', o2.run(parse_manifest(m),'0.4.9').final_state)
"""
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    print(p.stdout, p.stderr[-1500:])
    assert p.returncode == 0
