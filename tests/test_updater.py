"""应用内升级 / 备份 / 回滚核心逻辑测试（不真正重启服务）。"""
import base64
import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main as main_mod
from backend import updater
from backend.api import system_api
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}

# 测试专用 RSA 密钥（与生产签名公钥无关）
TEST_PUBLIC_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAlOCXfNDsp8Yl1V1oQXUr
sMxVrmMaKIJU2QfltKU9MtKSDJvadKRjsCofMYZwIAsB2cQElzeMwrLVPRlE3Rdq
NTBFV8uQj+kJggUY/Xkei5DqtxvKKoQqK142qqOH+SL1xALxgFr/bFQ4vvFlP49/
uBepiTc6UyS+DP2mACYGXv8QuUm1RKk00t7s7PgNtlM/VhlXZwC2anDVaD/MLjiy
4IwQvH7LEKB5+LH7L77p62F86KiiNpSo6ZbiosgezoUfFaKH4D5xlLH5RT/Rekkn
tnxmadw4K03OA+CovnBvbPljFrEY+i1vzjDy1iywasUp5oq59UEg8PM/6U8wufaA
VQIDAQAB
-----END PUBLIC KEY-----"""
TEST_PRIVATE_PEM = """-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQCU4Jd80OynxiXV
XWhBdSuwzFWuYxooglTZB+W0pT0y0pIMm9p0pGOwKh8xhnAgCwHZxASXN4zCstU9
GUTdF2o1MEVXy5CP6QmCBRj9eR6LkOq3G8oqhCorXjaqo4f5IvXEAvGAWv9sVDi+
8WU/j3+4F6mJNzpTJL4M/aYAJgZe/xC5SbVEqTTS3uzs+A22Uz9WGVdnALZqcNVo
P8wuOLLgjBC8fssQoHn4sfsvvunrYXzoqKI2lKjpluKiyB7OhR8VoofgPnGUsflF
P9F6SSe2fGZp3DgrTc4D4Ki+cG9s+WMWsRj6LW/OMPLWLLBqxSnmirn1QSDw8z/p
TzC59oBVAgMBAAECggEAE8Qm8Mw3Y4YgH049yZUSNjDG/naLck3tkHwnMB8RO0Zw
XCq0LDDoSGsrRZLNH7/+YKiRGHeoYXBHdgt9FGKnuASe7Etrd+PvnnrpSLwURWD5
/NI8ev0dsTDazriUFMyit0HRySIrz/j1qMpZkEEP6sP/fyedP409C3IA4Hur9GAy
w3W1uNfL/gdMJ6JwDTTsUpY6YIneuvBSNjC+BY+tKpNIHYH9HXIszmpDND63l7R0
VJc7iRU8CoB3hX4meLc6iPOUYYqNSF1MwXB45mtVXS2EDuyrhrQbJJarJ1N3WweU
tmbC2bYn8VsaeFpho/GofvwUUEpSW4RE5QasyFVkkQKBgQDE12amW1/15wwBREIR
D51FjcryIzXqGaXjyb8wJjxU24alFCnYnTukS07699gNTJ/FlTlq1NXC/0A7Mx82
GLwVZtXeaatwN/X9+PJCd9N8B3RRbsZRpWI65HsQ6mfJwQX3M4ETDrb+MK2+IcF2
/fVTSVqDY1XcJ9KCZ9Jh8T4JxQKBgQDBnuzmzw6C8MIUNeofd3+GGTo02Di1EFoN
AKFdFVCoxWgyNjY6Ve9Tr17g3ri2WHutoV51E2s8VTIPmGNheQhDf0u4xBQh1pRG
Pb19CVod6SCCWvgsBPa8tgBewkgw+SGr7EPHgPkTfVbYEubOw54F3CtT7b7abutQ
cMvgCCtVUQKBgDD11t14CuVSI8VI4hn2RUsgmqMhqO5ilMWUz849JHKC6/mxizsK
2OPjq3B3JzEfpvnxRQfSipzm+mX/MDs3acj0/CtHI1JVSQVz32YzAdJu1DrRD9kN
BuLZI9cwRsKDFWXIVMmVtmSBXSXWpZVgU530t+PIWHnbGdw/0K913tV1AoGAX6pj
iOMTW3UTn6LH7AZCFwLN9KBE3ImYxMXj9Lb8ZHctNWn9vzMIjgOfUGIbR9VOPor1
vcj7ehLqKjR0HgwMHjV+N2uCOvnnxxDoWChPw2mVa3MBHdbSBomygx9hRflCPsz8
7Ez4RD3ws9AbBFw47tJLAiv82bZmRBeHVEkVCBECgYEAivlVtgSebb5psudxfdpN
6aavALQZJT18YvtkMm46tfDV1P7AfdRCp83BD/wra7Ma2RYUSB+kige3CVnknlKP
kfJyAKis047udufNcR1nNPzq2cTJ2jSJmZnocXOd1+C4PcQWnYrvIbFufl3yJU1t
thXZjP/c8EJ2kpw1d4mX1mU=
-----END PRIVATE KEY-----"""


@pytest.fixture(autouse=True)
def _use_test_update_key(monkeypatch):
    monkeypatch.setattr(updater, "UPDATE_PUBLIC_KEY_PEM", TEST_PUBLIC_PEM)


def _der_tlv(data: bytes, offset: int = 0):
    tag = data[offset]
    offset += 1
    first = data[offset]
    offset += 1
    if first & 0x80:
        n = first & 0x7F
        length = int.from_bytes(data[offset:offset + n], "big")
        offset += n
    else:
        length = first
    return tag, data[offset:offset + length], offset + length


def _test_key_numbers():
    pem = "".join(ln.strip() for ln in TEST_PRIVATE_PEM.splitlines() if not ln.startswith("-----"))
    der = base64.b64decode(pem)
    _, pkcs8, _ = _der_tlv(der, 0)
    _, _ver, idx = _der_tlv(pkcs8, 0)
    _, _alg, idx = _der_tlv(pkcs8, idx)
    _, octets, _ = _der_tlv(pkcs8, idx)
    _, rsa_seq, _ = _der_tlv(octets, 0)
    _, _v, i2 = _der_tlv(rsa_seq, 0)
    _, n_raw, i2 = _der_tlv(rsa_seq, i2)
    _, e_raw, i2 = _der_tlv(rsa_seq, i2)
    _, d_raw, _ = _der_tlv(rsa_seq, i2)
    return int.from_bytes(n_raw, "big"), int.from_bytes(e_raw, "big"), int.from_bytes(d_raw, "big")


def _sign_manifest(manifest: dict) -> None:
    manifest["signature_algorithm"] = updater.UPDATE_SIGNATURE_ALGORITHM
    payload = updater.canonical_manifest_payload(manifest)
    n, _e, d = _test_key_numbers()
    k = (n.bit_length() + 7) // 8
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(payload).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(digest_info) - 3) + b"\x00" + digest_info
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")
    manifest["signature"] = base64.b64encode(sig).decode("ascii")


def _make_package(dirpath: Path, files: dict[str, bytes] | None = None) -> Path:
    zip_path = dirpath / "PomeloZ_new.zip"
    files = files if files is not None else {
        "backend.exe": b"NEW-EXE",
        "dist/index.html": b"<html>new</html>",
        "dist/assets/app.js": b"console.log(1)",
    }
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return zip_path


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _write_manifest(dirpath: Path, package: Path, version="9.9.9", sha=None, **extra) -> Path:
    data = {
        "version": version,
        "notes": "测试更新说明",
        "url": package.name,
        "sha256": sha if sha is not None else _sha256(package),
    }
    data.update(extra)
    _sign_manifest(data)
    m = dirpath / "manifest.json"
    m.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return m


def test_version_compare():
    assert updater.is_newer("0.2.0", "0.1.0") is True
    assert updater.is_newer("0.10.0", "0.9.9") is True
    assert updater.is_newer("0.1.0", "0.1.0") is False
    assert updater.is_newer("0.0.9", "0.1.0") is False


def test_check_update_and_stage_local_package(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    pkg = _make_package(tmp_path)
    manifest = _write_manifest(tmp_path, pkg)

    res = updater.check_update(source=str(manifest), current_version="0.1.0")
    assert res["configured"] is True
    assert res["update_available"] is True
    assert res["latest_version"] == "9.9.9"
    assert res["notes"] == "测试更新说明"

    meta = updater.stage_package(source=str(manifest), current_version="0.1.0")
    assert meta["version"] == "9.9.9"
    stage = Path(meta["stage_dir"])
    assert (stage / "backend.exe").read_bytes() == b"NEW-EXE"
    assert (stage / "dist" / "index.html").is_file()
    assert (stage / "staged.json").is_file()


def test_stage_rejects_sha_mismatch_and_unsafe_zips(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    pkg = _make_package(tmp_path)
    bad_manifest = _write_manifest(tmp_path, pkg, sha="0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        updater.stage_package(source=str(bad_manifest), current_version="0.1.0")

    # 路径穿越
    pkg2 = tmp_path / "evil.zip"
    with zipfile.ZipFile(pkg2, "w") as zf:
        zf.writestr("../evil.txt", b"x")
        zf.writestr("backend.exe", b"x")
        zf.writestr("dist/index.html", b"x")
    m2 = _write_manifest(tmp_path, pkg2)
    with pytest.raises(ValueError, match="非法路径"):
        updater.stage_package(source=str(m2), current_version="0.1.0")

    # 多余文件
    pkg3 = tmp_path / "extra.zip"
    with zipfile.ZipFile(pkg3, "w") as zf:
        zf.writestr("backend.exe", b"x")
        zf.writestr("dist/index.html", b"x")
        zf.writestr("autorun.bat", b"x")
    m3 = _write_manifest(tmp_path, pkg3)
    with pytest.raises(ValueError, match="不允许的文件"):
        updater.stage_package(source=str(m3), current_version="0.1.0")

    # 缺少 manifest sha256
    m4 = _write_manifest(tmp_path, pkg, sha="")
    with pytest.raises(ValueError, match="sha256"):
        updater.stage_package(source=str(m4), current_version="0.1.0")


def test_stage_rejects_not_newer_and_remote_local_ref(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    pkg = _make_package(tmp_path)
    m = _write_manifest(tmp_path, pkg, version="0.1.0")
    with pytest.raises(ValueError, match="已是最新"):
        updater.stage_package(source=str(m), current_version="0.1.0")

    with pytest.raises(ValueError, match="不能指向本地文件"):
        updater._resolve_package_ref({"url": "C:/tmp/a.zip"}, "http", "https://example.com/manifest.json")


def test_backup_current_and_prune(tmp_path):
    app_home = tmp_path / "app"
    (app_home / "dist" / "assets").mkdir(parents=True)
    (app_home / "backend.exe").write_bytes(b"OLD-EXE")
    (app_home / "dist" / "index.html").write_text("<html>old</html>", encoding="utf-8")
    backups = tmp_path / "backups"
    for i in range(5):
        meta = updater.backup_current(app_home, app_home / "dist", f"0.1.{i}",
                                      label=f"云备份 {i}", backup_root=backups)
        assert meta["has_dist"] is True
    listed = updater.list_backups(backup_root=backups)
    assert len(listed) == updater.MAX_BACKUPS
    assert all(b["available"] for b in listed)
    assert all((backups / b["id"] / "dist" / "index.html").is_file() for b in listed)


def test_backup_requires_existing_exe(tmp_path):
    with pytest.raises(ValueError, match="找不到当前后端程序"):
        updater.backup_current(tmp_path, tmp_path / "dist", "0.1.0", backup_root=tmp_path / "bk")


def test_manifest_signature_required_and_tamper_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    pkg = _make_package(tmp_path)
    manifest = _write_manifest(tmp_path, pkg)
    assert updater.check_update(source=str(manifest), current_version="0.1.0")["signed"] is True
    assert updater.verify_manifest_signature(json.loads(manifest.read_text(encoding="utf-8")))

    # 篡改任意字段（未重新签名）→ 拒绝
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["notes"] = "被篡改"
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    res = updater.check_update(source=str(tampered), current_version="0.1.0")
    assert res["update_available"] is False and "签名校验失败" in res["message"]
    with pytest.raises(ValueError, match="签名校验失败"):
        updater.stage_package(source=str(tampered), current_version="0.1.0")

    # 缺少签名 → 拒绝
    unsigned = tmp_path / "unsigned.json"
    raw = {k: v for k, v in json.loads(manifest.read_text(encoding="utf-8")).items()
           if k not in ("signature", "signature_algorithm")}
    unsigned.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="签名校验失败"):
        updater._read_manifest(str(unsigned))


def test_remote_update_sources_require_https(tmp_path):
    with pytest.raises(ValueError, match="必须使用 HTTPS"):
        updater._resolve_source("http://example.com/manifest.json")
    with pytest.raises(ValueError, match="必须使用 HTTPS"):
        updater._read_manifest("http://example.com/manifest.json")
    with pytest.raises(ValueError, match="必须使用 HTTPS"):
        updater._resolve_package_ref({"url": "http://example.com/a.zip"}, "http", "https://example.com/manifest.json")
    kind, target = updater._resolve_package_ref({"url": "PomeloZ_1.0.0.zip"}, "http", "https://example.com/updates/manifest.json")
    assert kind == "http" and target.startswith("https://example.com/updates/")
    kind2, target2 = updater._resolve_package_ref({"url": "https://cdn.example.com/a.zip"}, "http", "https://example.com/m.json")
    assert kind2 == "http" and target2 == "https://cdn.example.com/a.zip"


def test_write_scripts_contain_waits_and_retries(tmp_path):
    app_home = tmp_path / "app"
    stage = tmp_path / "stage"
    backup = tmp_path / "backup"
    ap = updater.write_apply_script(4321, app_home, stage, backup, tmp_path / "apply.sh")
    rp = updater.write_rollback_script(4321, app_home, backup, tmp_path / "rollback.sh")
    a_text, r_text = ap.read_text(encoding="utf-8"), rp.read_text(encoding="utf-8")
    assert "4321" in a_text and "4321" in r_text
    assert "POMELOZ_DIST_DIR" in a_text and "POMELOZ_DIST_DIR" in r_text
    assert "backend.exe" in a_text and "backend.exe" in r_text
    if __import__("sys").platform == "win32":
        assert "Copy-WithRetry" in a_text and "Rollback-CopyWithRetry" in r_text
        assert "Get-Process -Id $targetPid" in a_text and "Get-Process -Id $targetPid" in r_text
        assert "DETACHED_PROCESS" not in a_text
        # 新 backend.exe 不能继承 PyInstaller 的子进程标记，否则会卡在启动器阶段
        assert "'_PYI_*'" in a_text and "'_PYI_*'" in r_text
        assert "RedirectStandardError" in a_text and "RedirectStandardError" in r_text
    else:
        assert "kill -0 4321" in a_text and "kill -0 4321" in r_text
        assert "unset _PYI_ARCHIVE_FILE" in a_text and "unset _PYI_ARCHIVE_FILE" in r_text


def test_clean_child_env_strips_pyinstaller_flags(monkeypatch):
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "1")
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "C:/tmp/_MEIold")
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "C:/tmp/backend.exe")
    monkeypatch.setenv("_MEIPASS2", "C:/tmp/_MEIold")
    monkeypatch.setenv("POMELOZ_DIST_DIR", "C:/app/dist")
    env = system_api._clean_child_env()
    assert not any(k.upper().startswith("_PYI_") for k in env)
    assert "_MEIPASS2" not in env
    assert env["POMELOZ_DIST_DIR"] == "C:/app/dist"


def test_spawn_helper_uses_flags_that_actually_run_powershell(monkeypatch):
    """Windows 上 DETACHED_PROCESS 会让 powershell.exe 直接退出，必须只用 CREATE_NO_WINDOW|GROUP。"""
    captured = {}

    class FakePopen:
        def __init__(self, *args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs

    import subprocess as _sp
    monkeypatch.setattr(system_api.subprocess, "Popen", FakePopen)
    if __import__("sys").platform != "win32":
        return
    system_api._spawn_helper(Path("C:/tmp/script.ps1"))
    flags = captured["kwargs"]["creationflags"]
    assert flags & getattr(_sp, "DETACHED_PROCESS", 0) == 0
    assert flags & getattr(_sp, "CREATE_NO_WINDOW", 0) != 0
    assert flags & getattr(_sp, "CREATE_NEW_PROCESS_GROUP", 0) != 0


def test_system_version_and_config_api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "update_manifest_url", "")
    monkeypatch.setattr(system_api, "_frozen", lambda: False)

    r = client.get("/api/system/version", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "source" and body["can_self_update"] is False
    assert "version" in body and isinstance(body["backups"], list)

    def fake_save(data):
        settings.update_manifest_url = data["update_manifest_url"]
        return ["update_manifest_url"]

    monkeypatch.setattr(system_api, "save_settings_overrides", fake_save)
    r = client.post("/api/system/update/config", headers=H, json={"manifest_url": "ftp://bad/x"})
    assert r.status_code == 400
    pkg = _make_package(tmp_path)
    manifest = _write_manifest(tmp_path, pkg)
    r = client.post("/api/system/update/config", headers=H, json={"manifest_url": str(manifest)})
    assert r.status_code == 200 and r.json()["update_manifest_url"] == str(manifest)

    r = client.get("/api/system/update/check", headers=H)
    assert r.status_code == 200
    assert r.json()["update_available"] is True


def test_source_mode_refuses_self_update_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(system_api, "_frozen", lambda: False)
    r = client.post("/api/system/update/apply", headers=H)
    assert r.status_code == 400 and "开发模式" in r.json()["detail"]
    # 开发模式即使有备份也拒绝执行
    (tmp_path / "data" / "updater" / "backups" / "b1").mkdir(parents=True)
    (tmp_path / "data" / "updater" / "backups" / "b1" / "meta.json").write_text(
        json.dumps({"version": "0.1.0", "created_at": 1}), encoding="utf-8")
    r = client.post("/api/system/update/rollback", headers=H, json={"backup_id": "b1"})
    assert r.status_code == 400 and "开发模式" in r.json()["detail"]