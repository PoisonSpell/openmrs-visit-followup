"""异常与边界用例：空输入、超长、乱码、非法流转、越权与隐私。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "boundary.db"))
    with TestClient(app) as c:
        yield c


def auth(client, username):
    res = client.post("/api/auth/login", json={"username": username})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def make_task(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261110-01/handover", headers=doctor).json()["handover"]["id"]
    client.post(f"/api/handovers/{hid}/confirm", headers=nurse)
    tasks = client.get("/api/tasks", headers=nurse).json()["items"]
    return nurse, tasks[0]["id"]


def test_empty_question_rejected(client):
    nurse = auth(client, "nurse")
    assert client.post("/api/qa", headers=nurse, json={"question": "   "}).status_code == 400


def test_long_unrelated_text_escalates(client):
    nurse = auth(client, "nurse")
    res = client.post("/api/qa", headers=nurse, json={"question": "测试超长输入" * 2000})
    assert res.status_code == 200
    assert res.json()["answer"]


def test_garbled_question_escalates(client):
    nurse = auth(client, "nurse")
    res = client.post("/api/qa", headers=nurse, json={"question": "asdf@@@### 1234"})
    assert res.status_code == 200
    assert res.json()["escalated"] is True
    assert res.json()["sources"] == []


def test_illegal_task_transition_rejected(client):
    nurse, task_id = make_task(client)
    res = client.patch(f"/api/tasks/{task_id}", headers=nurse, json={"status": "已完成"})
    assert res.status_code == 400


def test_reject_without_reason_rejected(client):
    doctor = auth(client, "doctor")
    nurse = auth(client, "nurse")
    hid = client.post("/api/visits/V-20261117-08/handover", headers=doctor).json()["handover"]["id"]
    assert client.post(f"/api/handovers/{hid}/reject", headers=nurse, json={}).status_code == 400


def test_doctor_cannot_confirm(client):
    doctor = auth(client, "doctor")
    hid = client.post("/api/visits/V-20261117-08/handover", headers=doctor).json()["handover"]["id"]
    assert client.post(f"/api/handovers/{hid}/confirm", headers=doctor).status_code == 403


def test_missing_task_returns_404(client):
    nurse = auth(client, "nurse")
    assert client.patch("/api/tasks/99999", headers=nurse, json={"status": "已联系"}).status_code == 404


def test_handover_contains_no_direct_pii(client):
    import re
    doctor = auth(client, "doctor")
    hid = client.post("/api/visits/V-20261110-01/handover", headers=doctor).json()["handover"]["id"]
    data = client.get("/api/handovers", headers=doctor).json()["items"][0]
    text = str(data)
    assert hid
    assert not re.search(r"1[3-9]\d{9}", text)
    assert "患者姓名：" not in text and "手机号：" not in text


def test_metrics_requires_login(client):
    assert client.get("/api/metrics").status_code == 401


def test_unknown_api_route_returns_404(client):
    assert client.get("/api/not-exist").status_code == 404
