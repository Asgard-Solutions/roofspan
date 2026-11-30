"""Windows update-signing configuration: key resolution, validation, staging, packaging gates and the signed
update workflow. Uses ISOLATED test keys only (tmp dirs and a tmp trust file); never the real trust file."""
import base64
import datetime
import json
import re
import os
import shutil
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from release import publish
from release import update_key as K
from updater import signing as S
from updater.manifest import parse_manifest
from updater.orchestrator import UpdateOrchestrator
from updater.policy import Rejected, TrustPolicy, verify_signed_manifest

WIN = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO = os.path.dirname(WIN)
TOOL = os.path.join(WIN, "release", "update_key.py")
PWSH = shutil.which("pwsh") or ("/root/pwsh/pwsh" if os.path.exists("/root/pwsh/pwsh") else None)


def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def _write(p, text):
    with open(p, "w", encoding="ascii") as f:
        f.write(text)
    return str(p)


@pytest.fixture
def env(tmp_path):
    return {"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "dev")}


@pytest.fixture
def unprovisioned_trust(tmp_path):
    p = tmp_path / "trust.json"
    shutil.copy(K.TRUST_PATH, p)
    return str(p)


@pytest.fixture
def prod(tmp_path, unprovisioned_trust):
    """An isolated TEST 'production' keypair approved in a tmp trust file (never the real one)."""
    os.environ["ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE"] = "isolated-test-passphrase-123"
    try:
        r = K.provision_production(str(tmp_path / "offline"))
    finally:
        del os.environ["ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE"]
    K.approve(r["public_key"], "production", "Test Admin", "test-prod-1", trust_path=unprovisioned_trust)
    return {**r, "trust": unprovisioned_trust, "passphrase": "isolated-test-passphrase-123"}


# ---- the real repository trust file ----

def test_repo_trust_file_records_no_production_key_yet():
    d = json.loads(_read(K.TRUST_PATH))
    assert d["key_domain"] == S.KEY_DOMAIN == "roofspan-windows-update-v1"
    assert d["production"]["status"] == "not_provisioned" and d["production"]["public_key_pem"] is None
    assert K.load_trust() == {"production": None, "next": None}


def test_no_private_key_or_placeholder_key_committed():
    for root, _, files in os.walk(WIN):
        if "__pycache__" in root or os.sep + "tests" in root:
            continue
        for n in files:
            if n.endswith((".json", ".pem", ".wxs", ".wxi", ".template", ".ps1", ".psm1")):
                text = _read(os.path.join(root, n))
                assert not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{20,}", text), n
                assert "PLACEHOLDER_CI_ONLY" not in text, n


# ---- validation ----

def test_valid_ed25519_key_accepted(tmp_path):
    _, pub = S.generate_keypair()
    assert len(K.fingerprint(K.inspect_pem(pub, "t"))) == 64


@pytest.mark.parametrize("text,code", [
    ("", "KEY_EMPTY"),
    ("-----BEGIN PUBLIC KEY-----\nPLACEHOLDER_CI_ONLY\n-----END PUBLIC KEY-----\n", "KEY_PLACEHOLDER"),
    ("-----BEGIN PUBLIC KEY-----\nnot-base64!!\n-----END PUBLIC KEY-----\n", "KEY_INVALID_PEM"),
    ("hello", "KEY_INVALID_PEM"),
])
def test_invalid_keys_rejected(text, code):
    with pytest.raises(K.KeyError_) as e:
        K.inspect_pem(text, "t")
    assert e.value.code == code


def test_private_key_supplied_as_public_rejected_without_echo():
    priv, _ = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.inspect_pem(priv, "t")
    assert e.value.code == "PRIVATE_KEY_SUPPLIED"
    assert priv.splitlines()[1] not in e.value.message


@pytest.mark.parametrize("make", [lambda: rsa.generate_private_key(65537, 2048), lambda: ec.generate_private_key(ec.SECP256R1())])
def test_wrong_algorithm_rejected(make):
    pem = make().public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    with pytest.raises(K.KeyError_) as e:
        K.inspect_pem(pem, "t")
    assert e.value.code == "KEY_WRONG_ALGORITHM"


def test_two_pem_blocks_rejected():
    _, a = S.generate_keypair()
    _, b = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.inspect_pem(a + b, "t")
    assert e.value.code == "KEY_INVALID_PEM"


# ---- resolution / precedence ----

def test_default_environment_is_production_and_unprovisioned_production_is_rejected(env, unprovisioned_trust):
    with pytest.raises(K.KeyError_) as e:
        K.resolve(env=env, trust_path=unprovisioned_trust)
    assert e.value.code == "PRODUCTION_KEY_NOT_PROVISIONED"


def test_production_rejects_a_supplied_key_when_nothing_is_approved(tmp_path, env, unprovisioned_trust):
    _, pub = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.resolve("production", _write(tmp_path / "p.pem", pub), env=env, trust_path=unprovisioned_trust)
    assert e.value.code == "PRODUCTION_KEY_NOT_PROVISIONED"


def test_development_needs_a_dev_key_then_uses_it_persistently(env, unprovisioned_trust):
    with pytest.raises(K.KeyError_) as e:
        K.resolve("Development", env=env, trust_path=unprovisioned_trust)
    assert e.value.code == "DEVELOPMENT_KEY_MISSING"
    made = K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])
    assert made["created"] and K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])["created"] is False
    marker = json.loads(_read(os.path.join(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"], K.DEV_MARKER)))
    assert "DEVELOPMENT" in marker["purpose"]
    for _ in range(2):
        r = K.resolve(env={**env, "ROOFSPAN_UPDATE_KEY_ENVIRONMENT": "Development"}, trust_path=unprovisioned_trust)
        assert r["environment"] == "development" and r["public_key_sha256"] == made["public_key_sha256"]
        assert r["production_approved"] is False


def test_invalid_environment_rejected(env):
    with pytest.raises(K.KeyError_) as e:
        K.resolve("staging", env=env)
    assert e.value.code == "ENVIRONMENT_INVALID"


def test_production_resolves_offline_from_the_trust_file(env, prod):
    r = K.resolve("production", env=env, trust_path=prod["trust"])
    assert r["source"] == "update-signing-trust.json" and r["production_approved"]
    assert r["public_key_sha256"] == prod["public_key_sha256"] and r["key_id"] == "test-prod-1"


def test_matching_sources_agree_and_parameter_wins_reporting(env, prod):
    pem = _read(prod["public_key"])
    r = K.resolve("production", prod["public_key"], env={**env, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": pem}, trust_path=prod["trust"])
    assert r["source"] == "-UpdatePublicKey" and r["public_key_sha256"] == prod["public_key_sha256"]


def test_conflicting_sources_rejected_with_diagnostic(tmp_path, env, prod):
    _, other = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.resolve("production", _write(tmp_path / "o.pem", other), env=env, trust_path=prod["trust"])
    assert e.value.code == "KEY_CONFLICT"
    assert "-UpdatePublicKey" in e.value.message and "update-signing-trust.json" in e.value.message
    with pytest.raises(K.KeyError_) as e:
        K.resolve("production", env={**env, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": other}, trust_path=prod["trust"])
    assert e.value.code == "KEY_CONFLICT"


def test_dev_conflict_between_env_and_dev_key(env, unprovisioned_trust):
    K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])
    _, other = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.resolve("development", env={**env, "ROOFSPAN_UPDATE_PUBLIC_KEY_PEM": other}, trust_path=unprovisioned_trust)
    assert e.value.code == "KEY_CONFLICT"


def test_test_key_cannot_be_used_for_production_and_prod_key_not_for_dev(env, prod):
    dev = K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])
    dev_pub = os.path.join(dev["dir"], K.DEV_PUBLIC)
    with pytest.raises(K.KeyError_) as e:
        K.resolve("production", dev_pub, env=env, trust_path=prod["trust"])
    assert e.value.code == "KEY_CONFLICT"
    with pytest.raises(K.KeyError_) as e:
        K.resolve("development", prod["public_key"], env={"ROOFSPAN_DEV_UPDATE_SIGNING_DIR": "/nonexistent"}, trust_path=prod["trust"])
    assert e.value.code == "DEVELOPMENT_USES_PRODUCTION_KEY"


def test_trust_file_tampering_detected(tmp_path, prod):
    d = json.loads(_read(prod["trust"]))
    d["production"]["public_key_sha256"] = "0" * 64
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(d))
    with pytest.raises(K.KeyError_) as e:
        K.load_trust(str(bad))
    assert e.value.code == "TRUST_FILE_INVALID"


def test_approved_key_is_never_replaced_in_place(tmp_path, prod):
    _, other = S.generate_keypair()
    with pytest.raises(K.KeyError_) as e:
        K.approve(_write(tmp_path / "o.pem", other), "production", "x", "y", trust_path=prod["trust"])
    assert e.value.code == "SLOT_ALREADY_PROVISIONED"


def test_provisioning_refuses_nonempty_dir_and_short_passphrase(tmp_path, monkeypatch):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "existing.pem").write_text("x")
    monkeypatch.setenv("ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE", "long-enough-passphrase")
    with pytest.raises(K.KeyError_) as e:
        K.provision_production(str(tmp_path / "d"))
    assert e.value.code == "OUT_DIR_NOT_EMPTY"
    monkeypatch.setenv("ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE", "short")
    with pytest.raises(K.KeyError_) as e:
        K.provision_production(str(tmp_path / "e"))
    assert e.value.code == "PASSPHRASE_TOO_SHORT"


def test_provisioned_private_key_is_encrypted(prod):
    text = _read(prod["private_key"])
    assert "BEGIN ENCRYPTED PRIVATE KEY" in text
    with pytest.raises(ValueError):
        S.load_private_key(text, None)
    assert S.load_private_key(text, prod["passphrase"])


# ---- staging ----

def test_stage_and_check_staged_round_trip_and_tamper_detection(tmp_path, env, prod):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "update_public_key.next.pem").write_text("stale")
    r = K.stage(str(cfg), environment="production", env=env, trust_path=prod["trust"])
    assert sorted(os.listdir(cfg)) == ["update_public_key.pem"]
    assert K.check_staged(str(cfg), environment="production", env=env, trust_path=prod["trust"])["file_sha256"] == r["file_sha256"]
    with open(cfg / "update_public_key.pem", "ab") as f:
        f.write(b"\n")
    with pytest.raises(K.KeyError_) as e:
        K.check_staged(str(cfg), environment="production", env=env, trust_path=prod["trust"])
    assert e.value.code == "STAGED_KEY_MISMATCH" and e.value.exit_code == 3


def test_staged_dev_key_mismatches_a_production_build(tmp_path, env, prod):
    K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])
    cfg = str(tmp_path / "cfg")
    K.stage(cfg, environment="development", env=env, trust_path=prod["trust"])
    with pytest.raises(K.KeyError_) as e:
        K.check_staged(cfg, environment="production", env=env, trust_path=prod["trust"])
    assert e.value.code == "STAGED_KEY_MISMATCH"


def test_missing_staged_key_is_a_mismatch(tmp_path, env, prod):
    with pytest.raises(K.KeyError_) as e:
        K.check_staged(str(tmp_path / "none"), environment="production", env=env, trust_path=prod["trust"])
    assert e.value.exit_code == 3


def test_rotation_next_key_is_staged_and_promotable(tmp_path, env, prod):
    _, nxt = S.generate_keypair()
    K.approve(_write(tmp_path / "n.pem", nxt), "next", "Test Admin", "test-prod-2", trust_path=prod["trust"])
    cfg = tmp_path / "cfg"
    r = K.stage(str(cfg), environment="production", env=env, trust_path=prod["trust"])
    assert sorted(os.listdir(cfg)) == ["update_public_key.next.pem", "update_public_key.pem"] and r["next_public_key_sha256"]
    K.promote_next(trust_path=prod["trust"])
    assert K.load_trust(prod["trust"])["production"][2] == "test-prod-2" and K.load_trust(prod["trust"])["next"] is None


def test_cli_exit_codes(tmp_path):
    e = {**os.environ, "ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "dev")}
    e.pop("ROOFSPAN_UPDATE_KEY_ENVIRONMENT", None)
    e.pop("ROOFSPAN_UPDATE_PUBLIC_KEY_PEM", None)
    run = lambda *a: subprocess.run([sys.executable, TOOL, *a], capture_output=True, text=True, env=e)
    p = run("resolve")
    assert p.returncode == 2 and json.loads(p.stdout)["code"] == "PRODUCTION_KEY_NOT_PROVISIONED"
    assert run("new-dev-key").returncode == 0
    p = run("stage", "--environment", "Development", "--config-dir", str(tmp_path / "cfg"))
    assert p.returncode == 0 and json.loads(p.stdout)["environment"] == "development"
    (tmp_path / "cfg" / "update_public_key.pem").write_text("-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n-----END PUBLIC KEY-----\n")
    assert run("check-staged", "--environment", "Development", "--config-dir", str(tmp_path / "cfg")).returncode == 3


# ---- signed update manifest workflow ----

def _manifest(priv, passphrase=None, installer=b"INSTALLER-BYTES", version="0.5.1"):
    return publish.build_manifest(version=version, installer_bytes=installer, minimum_supported_version="0.4.0",
                                  required=False, signing_private_pem=priv, signing_passphrase=passphrase)


def _policy(pub):
    return TrustPolicy(public_keys=[pub], channel="stable", publisher_subject="CN=RoofSpan", publisher_thumbprints=("A" * 40,))


def test_correctly_signed_manifest_accepted(prod):
    m = _manifest(_read(prod["private_key"]), prod["passphrase"])
    assert verify_signed_manifest(m, _policy(_read(prod["public_key"]))).version == "0.5.1"


def test_unsigned_wrong_key_and_modified_manifests_rejected(prod):
    pub = _read(prod["public_key"])
    m = _manifest(_read(prod["private_key"]), prod["passphrase"])
    for bad in ({k: v for k, v in m.items() if k != "signature"},
                {**m, "sha256": "0" * 64}, {**m, "version": "9.9.9"},
                _manifest(S.generate_keypair()[0])):
        with pytest.raises(Rejected) as e:
            verify_signed_manifest(bad, _policy(pub))
        assert e.value.code == "MANIFEST_SIGNATURE_INVALID"


def test_modified_installer_rejected_by_hash(prod):
    m = parse_manifest(_manifest(_read(prod["private_key"]), prod["passphrase"]))
    o = UpdateOrchestrator(public_pem=_read(prod["public_key"]), download=lambda u: b"TAMPERED", backup=lambda: "t",
                           migrate=lambda: True, health=lambda: {}, restore=lambda t: True, install_package=lambda b: True)
    r = o.run(m, "0.5.0")
    assert r.final_state == "BLOCKED" and r.error == "package hash mismatch"


def _make_manifest(tmp_path, monkeypatch, trust, priv_path, pub_path, environment, passphrase=None):
    import release.make_manifest as MM
    inst = tmp_path / "RoofSpanSetup-0.5.0.exe"
    inst.write_bytes(b"INSTALLER")
    out = tmp_path / "latest.json"
    monkeypatch.setattr(K, "TRUST_PATH", trust)
    if passphrase:
        monkeypatch.setenv("ROOFSPAN_UPDATE_SIGNING_KEY_PASSPHRASE", passphrase)
    monkeypatch.setattr(sys, "argv", ["make_manifest", "--installer", str(inst), "--signing-key", priv_path,
                                      "--public-key", pub_path, "--environment", environment, "--out", str(out)])
    MM.main()
    return json.loads(out.read_text())


def test_make_manifest_production_signs_and_self_verifies(tmp_path, monkeypatch, prod):
    m = _make_manifest(tmp_path, monkeypatch, prod["trust"], prod["private_key"], prod["public_key"], "production", prod["passphrase"])
    assert S.verify_manifest(parse_manifest(m), _read(prod["public_key"]))


def test_make_manifest_refuses_unapproved_or_mismatched_keys(tmp_path, monkeypatch, env, prod):
    dev = K.new_dev_key(env["ROOFSPAN_DEV_UPDATE_SIGNING_DIR"])
    dev_priv = os.path.join(dev["dir"], K.DEV_PRIVATE)
    dev_pub = os.path.join(dev["dir"], K.DEV_PUBLIC)
    with pytest.raises(SystemExit):   # development key presented as production
        _make_manifest(tmp_path, monkeypatch, prod["trust"], dev_priv, dev_pub, "production")
    with pytest.raises(SystemExit):   # production key used for a development manifest
        _make_manifest(tmp_path, monkeypatch, prod["trust"], prod["private_key"], prod["public_key"], "development", prod["passphrase"])
    with pytest.raises(SystemExit):   # signing key does not match the installer's public key
        _make_manifest(tmp_path, monkeypatch, prod["trust"], dev_priv, prod["public_key"], "development")
    assert _make_manifest(tmp_path, monkeypatch, prod["trust"], dev_priv, dev_pub, "development")["signature"]


def test_wrong_passphrase_rejected(tmp_path, monkeypatch, prod):
    with pytest.raises(SystemExit):
        _make_manifest(tmp_path, monkeypatch, prod["trust"], prod["private_key"], prod["public_key"], "production", "wrong-passphrase-xyz-123")


def test_rotation_manifest_signed_by_next_key_accepted_by_installs_with_both_keys(tmp_path, prod):
    nxt_priv, nxt_pub = S.generate_keypair()
    m = _manifest(nxt_priv)
    policy = TrustPolicy(public_keys=[_read(prod["public_key"]), nxt_pub], channel="stable",
                         publisher_subject="CN=RoofSpan", publisher_thumbprints=("A" * 40,))
    assert verify_signed_manifest(m, policy)
    with pytest.raises(Rejected):
        verify_signed_manifest(m, _policy(_read(prod["public_key"])))


# ---- build scripts (static contract; real execution is Windows-only) ----

def test_stage_resolves_validates_and_records_the_key():
    s = _read(os.path.join(WIN, "installer", "stage.ps1"))
    assert "No -UpdatePublicKey supplied" not in s and "Write-Warning" not in s.split("update verification key")[1].split("Set-Content")[0]
    assert '[ValidateSet("", "Production", "Development")][string]$UpdateKeyEnvironment' in s
    assert s.index("Invoke-UpdateKeyTool -Command resolve") < s.index("Remove-Item $stageRoot")
    assert "Invoke-UpdateKeyTool -Command stage" in s and "Invoke-UpdateKeyTool -Command check-staged" in s
    assert s.index("-Command check-staged") < s.index('Write-StageStatus "complete"')
    assert "update_public_key_sha256 = $script:updateKey.public_key_sha256" in s
    assert "Copy-Item $UpdatePublicKey" not in s


def test_build_rechecks_key_restages_and_gates_release():
    b = _read(os.path.join(WIN, "installer", "build.ps1"))
    assert "function Test-StagedUpdateKey" in b and '$stageArgs["UpdateKeyEnvironment"]' in b
    assert "-and $keyState.ok" in b
    assert b.index("$lastKeyCheck = Test-StagedUpdateKey") < b.index("wix build .\\RoofSpan.wxs")
    assert "development update verification key (not the approved production key)" in b
    assert "--public-key (Join-Path $stageConfig" in b and "--environment $updateKeyInfo.environment" in b
    assert "update_public_key = [ordered]@{" in b and "production_approved" in b


def test_artifact_verifier_checks_packaged_key_and_private_material():
    t = _read(os.path.join(WIN, "installer", "Test-InstallerArtifact.ps1"))
    assert "packaged update public key" in t and "PRIVATE KEY-----" in t
    assert "update public key is not the approved production key" in t


def test_ci_no_longer_stages_placeholder_keys():
    for wf in ("windows-build-scripts.yml", "windows-installer-matrix.yml"):
        y = _read(os.path.join(REPO, ".github", "workflows", wf))
        assert "PLACEHOLDER_CI_ONLY" not in y and "update_key.py new-dev-key" in y


@pytest.mark.skipif(PWSH is None, reason="pwsh required")
def test_powershell_wrapper_returns_results_and_throws_clear_errors(tmp_path):
    e = {**os.environ, "ROOFSPAN_BUILD_PYTHON": sys.executable, "ROOFSPAN_DEV_UPDATE_SIGNING_DIR": str(tmp_path / "dev")}
    e.pop("ROOFSPAN_UPDATE_KEY_ENVIRONMENT", None)
    e.pop("ROOFSPAN_UPDATE_PUBLIC_KEY_PEM", None)
    mod = os.path.join(WIN, "installer", "ServicesBuild.psm1")
    def ps(body):
        return subprocess.run([PWSH, "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; Import-Module '{mod}' -Force; {body}"],
                              capture_output=True, text=True, env=e, timeout=120)
    p = ps("Invoke-UpdateKeyTool -Command resolve")
    assert p.returncode != 0 and "UPDATE KEY ERROR [PRODUCTION_KEY_NOT_PROVISIONED]" in (p.stdout + p.stderr)
    subprocess.run([sys.executable, TOOL, "new-dev-key"], env=e, check=True, capture_output=True)
    cfg = tmp_path / "cfg"
    p = ps(f"$r = Invoke-UpdateKeyTool -Command stage -ConfigDir '{cfg}' -Environment Development; $r.environment; $r.exit_code")
    assert p.returncode == 0 and p.stdout.split() == ["development", "0"], p.stdout + p.stderr
    (cfg / "update_public_key.pem").write_text("modified")
    p = ps(f"(Invoke-UpdateKeyTool -Command check-staged -ConfigDir '{cfg}' -Environment Development).exit_code")
    assert p.returncode == 0 and p.stdout.strip() == "3"
    priv = os.path.join(tmp_path, "dev", K.DEV_PRIVATE)
    p = ps(f"Invoke-UpdateKeyTool -Command resolve -Environment Development -PublicKey '{priv}'")
    assert p.returncode != 0 and "PRIVATE_KEY_SUPPLIED" in (p.stdout + p.stderr)
