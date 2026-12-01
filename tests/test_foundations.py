import pytest
from fastapi.testclient import TestClient

from app.auth import require_api_key
from app.config import get_settings
from app.main import app

KEYS = {"n8n": "fake-n8n-key", "make": "fake-make-key", "zapier": "fake-zapier-key"}
CLIENT = TestClient(app)


@pytest.fixture(autouse=True)
def platform_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for platform, key in KEYS.items():
        monkeypatch.setenv(f"API_KEY_{platform.upper()}", key)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_health_is_public():
    response = CLIENT.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_http_errors_are_json_and_keep_allow_header():
    response = CLIENT.get("/not-a-route")
    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": "Not Found"}

    response = CLIENT.post("/health")
    assert response.status_code == 405
    assert response.json() == {"code": "method_not_allowed", "message": "Method Not Allowed"}
    assert response.headers["Allow"] == "GET"


def test_validation_and_unexpected_errors_are_json(monkeypatch):
    monkeypatch.setattr(app.router, "routes", app.router.routes.copy())

    @app.get("/test-error")
    def test_error(count: int):
        raise RuntimeError("fake private detail")

    client = TestClient(app, raise_server_exceptions=False)
    invalid = client.get("/test-error", params={"count": "private input"})
    assert invalid.status_code == 422
    assert invalid.json() == {"code": "validation_error", "message": "Request validation failed."}

    unexpected = client.get("/test-error", params={"count": 1})
    assert unexpected.status_code == 500
    assert unexpected.json() == {"code": "internal_error", "message": "Internal server error."}


@pytest.mark.parametrize(("platform", "key"), KEYS.items())
def test_each_key_identifies_its_platform_and_authorizes_the_schema(platform, key):
    assert require_api_key(key, get_settings()) == platform
    response = CLIENT.get("/openapi.json", headers={"X-API-Key": key})
    assert response.status_code == 200
    assert "/health" in response.json()["paths"]


@pytest.mark.parametrize(
    "headers",
    [None, {"X-API-Key": "wrong"}, [(b"X-API-Key", b"\xe9")]],
    ids=["missing", "wrong", "non-ascii"],
)
def test_invalid_keys_return_401_json(headers):
    response = CLIENT.get("/openapi.json", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"code": "unauthorized", "message": "Missing or invalid API key."}


@pytest.mark.parametrize("disabled_platform", KEYS)
def test_removing_one_key_only_disables_that_platform(monkeypatch, disabled_platform):
    monkeypatch.delenv(f"API_KEY_{disabled_platform.upper()}")
    for platform, key in KEYS.items():
        response = CLIENT.get("/openapi.json", headers={"X-API-Key": key})
        assert response.status_code == (401 if platform == disabled_platform else 200)


def test_supabase_settings_read_environment(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://sniff.example.com")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "fake-supabase-key")
    settings = get_settings()
    assert str(settings.supabase_url) == "https://sniff.example.com/"
    assert settings.supabase_secret_key.get_secret_value() == "fake-supabase-key"
