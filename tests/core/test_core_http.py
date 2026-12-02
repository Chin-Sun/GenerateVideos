"""HTTP fixed-identity and validation behaviour of the core router.
Responsible for: the fixed-identity and validation behaviour of the core router.
Not responsible for: chat routes (test_core_chat_api.py) or business rules.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the fixed local identity comes from trusted assembly, so a request
body must not be able to name another user; invalid input is a 422, never a 500.
"""
from core_support import request
from fastapi import FastAPI
from fastapi.testclient import TestClient

from drama_bot.config import Settings
from drama_bot.core import build_router


def test_http_fixed_identity_and_validation(env):
    s, who, _ = env
    app = FastAPI()
    app.include_router(build_router(s, Settings(local_api_token="local-test"), who))
    client = TestClient(app)
    body = request().model_dump(mode="json")
    assert client.post("/projects", json=body).status_code == 401
    headers = {"Authorization": "Bearer local-test"}
    assert client.post("/projects", json={**body, "identity": who.model_dump()}, headers=headers).status_code == 422
    p = client.post("/projects", json=body, headers=headers)
    assert p.status_code == 201
    patch = {"expected_head_version_id": "wrong", "shot_id": "s1", "patch": {"prompt": "新镜头"}}
    assert client.post(f"/projects/{p.json()['project_id']}/versions", json=patch, headers=headers).status_code == 409
    app2 = FastAPI()
    app2.include_router(build_router(s, Settings(local_api_token="local-test")))
    assert TestClient(app2).post("/projects", json=body, headers=headers).status_code == 403
