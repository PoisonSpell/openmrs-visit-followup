"""接口层测试：正常流程、权限、状态机、隐私与知识问答。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def auth(client, username):
    res = client.post("/api/auth/login", json={"username": username})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_login_rejects_unknown_user(client):
    assert client.post("/api/auth/login", json={"username": "nobody"}).status_code == 401


def test_visits_requires_login(client):
    assert client.get("/api/visits").status_code == 401


def test_doctor_can_list_visits_without_pii(client):
    headers = auth(client, "doctor")
    res = client.get("/api/visits", headers=headers)
    assert res.status_code == 200
    text = res.text
    assert "MRN-2026-0917" in text
    assert "138" not in text and "身份证" not in text


def test_generate_handover_has_structured_fields_and_sources(client):
    headers = auth(client, "doctor")
    res = client.post("/api/visits/V-20261110-01/handover", headers=headers)
    assert res.status_code == 200
    h = res.json()["handover"]
    assert h["status"] == "draft"
    assert h["risk_level"] in {"high", "medium", "low"}
    assert h["followup_due"].startswith("2026-")
    assert h["sources"]
    assert any(m["drug"] == "氨氯地平" and "调整" in m["change"] for m in h["med_changes"])
    assert "用药建议" in h["safety_note"]


def test_generate_is_idempotent_per_visit(client):
    headers = auth(client, "doctor")
    first = client.post("/api/visits/V-20261113-04/handover", headers=headers).json()
    second = client.post("/api/visits/V-20261113-04/handover", headers=headers).json()
    assert second["reused"] is True
    assert first["handover"]["id"] == second["handover"]["id"]


def test_nurse_confirm_creates_followup_task(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261114-05/handover", headers=doctor).json()["handover"]["id"]
    res = client.post(f"/api/handovers/{hid}/confirm", headers=nurse,
                      json={"assignee": "随访员小李"})
    assert res.status_code == 200
    body = res.json()
    assert body["handover"]["status"] == "confirmed"
    assert body["task"]["status"] == "待随访"
    assert body["task"]["priority"] in {"high", "medium", "low"}


def test_confirm_twice_returns_conflict(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261116-07/handover", headers=doctor).json()["handover"]["id"]
    assert client.post(f"/api/handovers/{hid}/confirm", headers=nurse, json={}).status_code == 200
    assert client.post(f"/api/handovers/{hid}/confirm", headers=nurse, json={}).status_code == 409


def test_followup_cannot_confirm_and_denial_is_audited(client):
    doctor = auth(client, "doctor")
    followup = auth(client, "followup")
    auditor = auth(client, "auditor")
    hid = client.post("/api/visits/V-20261111-02/handover", headers=doctor).json()["handover"]["id"]
    assert client.post(f"/api/handovers/{hid}/confirm", headers=followup, json={}).status_code == 403
    logs = client.get("/api/audit", headers=auditor).json()["items"]
    assert any(x["action"] == "denied_access" for x in logs)


def test_reject_requires_reason_and_allows_regeneration(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261112-03/handover", headers=doctor).json()["handover"]["id"]
    assert client.post(f"/api/handovers/{hid}/reject", headers=nurse, json={}).status_code == 400
    res = client.post(f"/api/handovers/{hid}/reject", headers=nurse, json={"reason": "复诊日期需核对"})
    assert res.status_code == 200 and res.json()["handover"]["status"] == "rejected"
    again = client.post("/api/visits/V-20261112-03/handover", headers=doctor).json()
    assert again["reused"] is False
    assert again["handover"]["version"] == 2


def test_task_state_machine_blocks_illegal_transition(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261115-06/handover", headers=doctor).json()["handover"]["id"]
    task_id = client.post(f"/api/handovers/{hid}/confirm", headers=nurse, json={}).json()["task"]["id"]
    res = client.patch(f"/api/tasks/{task_id}", headers=nurse, json={"status": "已完成"})
    assert res.status_code == 400
    assert client.patch(f"/api/tasks/{task_id}", headers=nurse, json={"status": "已联系"}).status_code == 200


def test_followup_sees_only_own_tasks(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    followup = auth(client, "followup")
    hid = client.post("/api/visits/V-20261117-08/handover", headers=doctor).json()["handover"]["id"]
    client.post(f"/api/handovers/{hid}/confirm", headers=nurse,
                json={"assignee": "随访员小李"})
    items = client.get("/api/tasks", headers=followup).json()["items"]
    assert items and all(t["assignee"] == "随访员小李" for t in items)


def test_followup_cannot_update_others_task(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    followup = auth(client, "followup")
    hid = client.post("/api/visits/V-20261110-01/handover", headers=doctor).json()["handover"]["id"]
    task_id = client.post(f"/api/handovers/{hid}/confirm", headers=nurse,
                          json={"assignee": "其他人"}).json()["task"]["id"]
    assert client.patch(f"/api/tasks/{task_id}", headers=followup, json={"status": "已联系"}).status_code == 403


def test_audit_visible_only_to_auditor_and_admin(client):
    assert client.get("/api/audit", headers=auth(client, "doctor")).status_code == 403
    assert client.get("/api/audit", headers=auth(client, "auditor")).status_code == 200


def test_metrics_structure(client):
    client.post("/api/visits/V-20261110-01/handover", headers=auth(client, "doctor"))
    data = client.get("/api/metrics", headers=auth(client, "nurse")).json()
    assert data["simulated"] is True
    assert 0 <= data["field_completeness_rate"] <= 100
    assert data["total_visits"] == 8


def test_qa_escalates_medication_questions(client):
    res = client.post("/api/qa", headers=auth(client, "nurse"),
                      json={"question": "这个病人氨氯地平能不能加量？"})
    data = res.json()
    assert data["escalated"] is True
    assert data["sources"]


def test_qa_returns_sourced_answer(client):
    res = client.post("/api/qa", headers=auth(client, "nurse"),
                      json={"question": "高血压患者家庭血压怎么记录？"})
    data = res.json()
    assert data["escalated"] is False
    assert data["sources"][0]["doc"] == "高血压随访要点"


def test_missing_visit_returns_404(client):
    assert client.post("/api/visits/not-exist/handover", headers=auth(client, "doctor")).status_code == 404


# ---------- 真实模型调用与降级 ----------

def test_llm_status_exposes_provider(client):
    data = client.get("/api/llm/status", headers=auth(client, "doctor")).json()
    assert data["enabled"] is False  # conftest 关闭调用，保证离线可复现
    assert data["provider"] and data["model"]


def test_qa_red_line_never_calls_model(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("红线问题不应调用模型")
    monkeypatch.setattr(client.app.state.llm, "chat", boom)
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "氨氯地平剂量要不要调整？"}).json()
    assert data["escalated"] is True
    assert data["llm"]["used"] is False


def test_qa_llm_success_reports_request_id(client, monkeypatch):
    monkeypatch.setattr(client.app.state.llm, "chat", lambda *a, **k: {
        "ok": True, "request_id": "llm-test0001", "latency_ms": 3210,
        "content": "每日固定时间测量并记录家庭血压，复诊时携带记录。", "model": "test-model"})
    monkeypatch.setattr(client.app.state.llm, "enabled", True)
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "高血压患者家庭血压怎么记录？"}).json()
    assert data["llm"]["used"] is True
    assert data["llm"]["request_id"] == "llm-test0001"
    assert data["llm"]["latency_ms"] == 3210
    assert data["sources"][0]["doc"] == "高血压随访要点"


def test_qa_llm_failure_falls_back_to_kb(client, monkeypatch):
    monkeypatch.setattr(client.app.state.llm, "chat", lambda *a, **k: {
        "ok": False, "request_id": "llm-test0002", "latency_ms": 60000,
        "error": "模型调用失败，已降级到知识库原文"})
    monkeypatch.setattr(client.app.state.llm, "enabled", True)
    data = client.post("/api/qa", headers=auth(client, "nurse"),
                       json={"question": "高血压患者家庭血压怎么记录？"}).json()
    assert data["llm"]["used"] is False
    assert data["escalated"] is False
    assert "家庭血压" in data["answer"]


def test_llm_logs_only_for_auditor(client):
    assert client.get("/api/llm/logs", headers=auth(client, "doctor")).status_code == 403
    data = client.get("/api/llm/logs", headers=auth(client, "auditor")).json()
    assert "items" in data

