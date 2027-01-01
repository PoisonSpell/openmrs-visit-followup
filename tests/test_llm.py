"""模型调用专项：红线拦截、成功元信息、失败降级与日志权限。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "llm.db"))
    with TestClient(app) as c:
        yield c


def auth(client, username):
    res = client.post("/api/auth/login", json={"username": username})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_llm_status_shape(client):
    data = client.get("/api/llm/status", headers=auth(client, "doctor")).json()
    assert data["enabled"] is False  # conftest 关闭外部调用
    assert data["provider"] and data["model"]


def test_red_line_question_never_calls_model(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("红线问题不应调用模型")
    monkeypatch.setattr(client.app.state.llm, "chat", boom)
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "这个药剂量要不要加？"}).json()
    assert data["escalated"] is True
    assert data["llm"]["used"] is False


def test_model_success_exposes_request_id_and_latency(client, monkeypatch):
    monkeypatch.setattr(client.app.state.llm, "enabled", True)
    monkeypatch.setattr(client.app.state.llm, "chat", lambda *a, **k: {
        "ok": True, "request_id": "llm-boundary-1", "latency_ms": 1234,
        "content": "每日固定时间测量并记录家庭血压。", "model": "test-model"})
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "高血压患者家庭血压怎么记录？"}).json()
    assert data["llm"]["used"] is True
    assert data["llm"]["request_id"] == "llm-boundary-1"
    assert data["llm"]["latency_ms"] == 1234


def test_model_failure_falls_back_to_kb(client, monkeypatch):
    monkeypatch.setattr(client.app.state.llm, "enabled", True)
    monkeypatch.setattr(client.app.state.llm, "chat", lambda *a, **k: {
        "ok": False, "request_id": "llm-boundary-2", "latency_ms": 60000,
        "error": "模型调用失败，已降级到知识库原文"})
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "高血压患者家庭血压怎么记录？"}).json()
    assert data["llm"]["used"] is False
    assert data["escalated"] is False
    assert "家庭血压" in data["answer"]


def test_model_logs_forbidden_for_doctor_allowed_for_auditor(client):
    assert client.get("/api/llm/logs", headers=auth(client, "doctor")).status_code == 403
    assert client.get("/api/llm/logs", headers=auth(client, "auditor")).status_code == 200
