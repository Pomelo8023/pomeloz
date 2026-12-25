"""SPA HTML 文档 CSP 响应头测试：确认纵深防御生效且不影响静态资源与 API。"""

import pytest
from fastapi.testclient import TestClient

import backend.main as main_mod


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text(
        "<!doctype html><html><head></head><body><div id=\"app\"></div>"
        "<script type=\"module\" src=\"/assets/app.js\"></script></body></html>",
        encoding="utf-8",
    )
    (tmp_path / "favicon.ico").write_bytes(b"\x00\x01")
    (tmp_path / "page.html").write_text("<html><body>sub</body></html>", encoding="utf-8")
    monkeypatch.setattr(main_mod, "DIST_DIR", tmp_path)
    return TestClient(main_mod.app)


def _assert_strict_csp(header: str) -> None:
    assert header
    directives = {}
    for part in header.split(";"):
        bits = part.strip().split()
        if bits:
            directives[bits[0]] = bits[1:]
    assert directives.get("default-src") == ["'self'"]
    script_src = directives.get("script-src", [])
    assert "'self'" in script_src
    assert "'unsafe-inline'" not in script_src
    assert "'unsafe-eval'" not in script_src
    assert directives.get("object-src") == ["'none'"]
    assert directives.get("base-uri") == ["'self'"]
    assert "upgrade-insecure-requests" not in header


@pytest.mark.parametrize("url", ["/", "/index.html", "/chat/some-chat-id", "/page.html"])
def test_html_responses_carry_csp(client, url):
    r = client.get(url)
    assert r.status_code == 200
    assert "text/html" in r.headers.get("content-type", "")
    _assert_strict_csp(r.headers.get("content-security-policy", ""))


def test_non_html_static_and_api_do_not_get_csp(client):
    fav = client.get("/favicon.ico")
    assert fav.status_code == 200
    assert "content-security-policy" not in fav.headers

    health = client.get("/api/health")
    assert health.status_code == 200
    assert "content-security-policy" not in health.headers
