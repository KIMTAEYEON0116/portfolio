"""방명록 API·정적 파일 서빙의 동작 확인 (pytest).

실행:  python -m pytest -q
- 실제 portfolio.db 를 건드리지 않도록 임시 DB 를 쓰고, 알림 메일은 끈다.
"""
import os
import sys
import tempfile

# main.py 를 불러오기 전에 설정: 임시 DB, 메일 비활성, 관리자 토큰 없음
_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""
os.environ["ADMIN_TOKEN"] = ""
os.environ["TRUST_PROXY"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:   # with 문으로 lifespan(테이블 생성)까지 실행
        yield c


@pytest.fixture(autouse=True)
def reset_rate_limit():
    main._post_history.clear()
    main._global_posts.clear()


# ── 방명록 조회·등록
def test_guestbook_list_is_json_array(client):
    r = client.get("/api/guestbook")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_guestbook_post_then_listed(client):
    r = client.post("/api/guestbook", json={"title": "테스트", "content": "안녕하세요", "lang": "ko"})
    assert r.status_code == 201
    body = r.json()
    assert body["title"] == "테스트" and body["author"] == "匿名" and body["lang"] == "ko"
    assert any(x["id"] == body["id"] for x in client.get("/api/guestbook").json())


def test_guestbook_trims_and_defaults_author(client):
    r = client.post("/api/guestbook", json={"title": "  t  ", "author": "   ", "content": " c "})
    assert r.status_code == 201
    assert r.json()["title"] == "t" and r.json()["author"] == "匿名" and r.json()["lang"] == "ja"


@pytest.mark.parametrize("payload", [
    {},                                              # 필수 값 없음
    {"title": "", "content": "x"},                   # 빈 제목
    {"title": "   ", "content": "   "},              # 공백만
    {"title": "a" * 101, "content": "x"},            # 제목 길이 초과
    {"title": "t", "content": "b" * 2001},           # 내용 길이 초과
    {"title": "t", "content": "c", "lang": "zz"},    # 허용되지 않은 언어
])
def test_guestbook_rejects_bad_input(client, payload):
    assert client.post("/api/guestbook", json=payload).status_code == 422


def test_guestbook_honeypot_is_not_saved(client):
    before = len(client.get("/api/guestbook").json())
    r = client.post("/api/guestbook", json={"title": "spam", "content": "bot", "website": "http://x"})
    assert r.status_code == 201 and r.json()["id"] == 0      # 봇에게는 성공처럼 보이지만
    assert len(client.get("/api/guestbook").json()) == before  # 저장되지 않는다


def test_guestbook_rate_limit_per_ip(client):
    codes = [client.post("/api/guestbook", json={"title": f"r{i}", "content": "x"}).status_code for i in range(6)]
    assert codes[:5] == [201] * 5 and codes[5] == 429


# ── 관리자 기능은 토큰이 없으면 닫혀 있다
@pytest.mark.parametrize("method,path", [
    ("PATCH", "/api/guestbook/1"), ("DELETE", "/api/guestbook/1"),
    ("GET", "/api/logs"), ("GET", "/api/logs/stats"), ("POST", "/api/logs/sync"),
])
def test_admin_endpoints_closed_without_token(client, method, path):
    r = client.request(method, path, json={"title": "x"} if method == "PATCH" else None,
                       headers={"X-Admin-Token": "wrong"})
    assert r.status_code == 403


# ── 정적 파일·경로 보호
def test_index_and_health(client):
    assert client.get("/").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/.env", "/portfolio.db", "/main.py", "/.git/HEAD", "/deploy/setup.sh",
                                  "/projects/../.env", "/xmlrpc.php", "/nothing.png"])
def test_sensitive_or_missing_paths_are_404(client, path):
    assert client.get(path).status_code == 404


def test_404_does_not_echo_path(client):
    r = client.get("/<script>alert(1)</script>.png")
    assert r.status_code == 404 and "<script>" not in r.text


def test_robots_and_sitemap(client):
    assert client.get("/robots.txt").text.startswith("User-agent: *")
    assert "<urlset" in client.get("/sitemap.xml").text


def test_security_headers(client):
    h = client.get("/").headers
    assert h["x-content-type-options"] == "nosniff"
    assert "script-src 'self'" in h["content-security-policy"] and "'unsafe-inline'" not in h["content-security-policy"].split(";")[1]
    assert h["x-frame-options"] == "SAMEORIGIN"
