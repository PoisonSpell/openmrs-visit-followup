"""随访规则用例：知识库要求高危患者 2 周内复诊，交接单需提示超期。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agent import build_handover, followup_interval_days
from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "rules.db"))
    with TestClient(app) as c:
        yield c


def high_risk_visit(store, plan_text: str) -> dict:
    """取一条高危就诊并替换随访计划，构造“计划超出 2 周”的场景。"""
    visit = dict(store.get_visit("V-20261110-01"))
    visit["plan_text"] = plan_text
    visit["vitals"] = {"血压": "170/105 mmHg"}
    return visit


def test_high_risk_followup_beyond_two_weeks_is_flagged(client):
    store = client.app.state.store
    handover = build_handover(store, high_risk_visit(store, "1个月后复诊"))

    assert handover["risk_level"] == "high"
    assert handover["followup_due"] == "2026-12-10"  # 医生计划 30 天后，系统不改计划
    top = handover["cautions"][0]
    assert "2 周内复诊" in top["text"] and "超出 16 天" in top["text"]
    assert {"doc": "复诊与转诊规则", "section": "高危与转诊指征"} in handover["sources"]


def test_high_risk_followup_within_two_weeks_is_not_flagged(client):
    store = client.app.state.store
    handover = build_handover(store, high_risk_visit(store, "2周后复诊"))

    assert handover["risk_level"] == "high"
    assert followup_interval_days(handover["followup_due"], "2026-11-10T10:40:00") == 14
    assert all("2 周内复诊" not in c["text"] for c in handover["cautions"])
