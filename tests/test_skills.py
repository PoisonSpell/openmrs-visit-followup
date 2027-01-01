"""Skill / Agent 契约测试：接口可读、字段完整、权限与边界声明齐全。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "skills.db"))
    with TestClient(app) as c:
        yield c


def auth(client, username):
    res = client.post("/api/auth/login", json={"username": username})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_skills_requires_login(client):
    assert client.get("/api/skills").status_code == 401


def test_skill_catalog_has_agents_and_skills(client):
    data = client.get("/api/skills", headers=auth(client, "doctor")).json()
    assert data["total"] >= 8
    assert len(data["agents"]) >= 4
    assert data["skills"][0]["name"]


def test_every_skill_declares_contract_and_boundary(client):
    data = client.get("/api/skills", headers=auth(client, "doctor")).json()
    for skill in data["skills"]:
        for key in ("name", "agent", "purpose", "input", "output", "permission", "code", "negative"):
            assert skill.get(key), f"{skill.get('name')} 缺少 {key}"
        assert isinstance(skill["permission"], list) and skill["permission"]


def test_skill_agents_cover_three_core_agents(client):
    data = client.get("/api/skills", headers=auth(client, "doctor")).json()
    names = {s["name"] for s in data["skills"]}
    assert {"handover.compose", "qa.answer", "audit.write"} <= names
    agents = {a["name"] for a in data["agents"]}
    assert "数据适配 Agent" in agents
    assert "交接单 Agent" in agents
    assert "随访问答 Agent" in agents
