"""交接单生成 Agent：规则抽取、风险分级、用药变更对比与来源标注。

设计原则：
1. 只复述医生在 OpenMRS 中已记录的内容，不生成新的用药建议；
2. 每条注意事项都带知识库出处，便于护士复核与投诉回溯；
3. 问答默认走真实大模型（仅依据检索到的知识库原文），模型不可用时降级为原文摘录。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .llm import build_messages, contains_medical_advice, looks_unknown

SAFETY_NOTE = "本交接单仅整理医生已记录内容，不提供用药建议；任何剂量或用药疑问请回到开单医生确认。"

# 知识库《复诊与转诊规则》要求高危患者 2 周内复诊；交接单不改医生计划，只提示护士复核
HIGH_RISK_FOLLOWUP_DAYS = 14

_BLOCK_PATTERNS = ["剂量", "停药", "换药", "加量", "减量", "改药", "用药建议", "吃什么药", "能不能停"]


def parse_bp(value: str) -> tuple[int, int]:
    """从 '158/96 mmHg' 中解析收缩压/舒张压。"""
    match = re.search(r"(\d{2,3})\s*/\s*(\d{2,3})", value or "")
    if not match:
        return 0, 0
    return int(match.group(1)), int(match.group(2))


def parse_followup_due(plan_text: str, visit_time: str) -> str:
    """从随访计划中解析复诊/随访时间，默认 7 天后。"""
    match = re.search(r"(\d+)\s*(天|周|个月|月)\s*后", plan_text or "")
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        days = amount * (30 if unit in ("个月", "月") else 7 if unit == "周" else 1)
    else:
        days = 7
    try:
        base = datetime.fromisoformat(visit_time)
    except ValueError:
        base = datetime.now()
    return (base + timedelta(days=days)).date().isoformat()


def followup_interval_days(followup_due: str, visit_time: str) -> int:
    """就诊日到计划随访日的天数差，用于校验高危 2 周内复诊规则。"""
    try:
        return (datetime.fromisoformat(followup_due).date()
                - datetime.fromisoformat(visit_time).date()).days
    except ValueError:
        return 0


def diff_medications(current: list[dict], previous: list[dict]) -> list[dict]:
    """对比本次与上次用药，输出新增/停用/剂量或频次调整。"""
    prev = {m.get("name", ""): m for m in previous or []}
    curr = {m.get("name", ""): m for m in current or []}
    changes: list[dict] = []
    for name, med in curr.items():
        old = prev.get(name)
        if not old:
            changes.append({"drug": name, "change": "新增",
                            "from": "未使用", "to": f"{med.get('dose', '')} {med.get('freq', '')}".strip()})
        elif (old.get("dose") != med.get("dose")) or (old.get("freq") != med.get("freq")):
            changes.append({"drug": name, "change": "剂量/频次调整",
                            "from": f"{old.get('dose', '')} {old.get('freq', '')}".strip(),
                            "to": f"{med.get('dose', '')} {med.get('freq', '')}".strip()})
    for name, old in prev.items():
        if name not in curr:
            changes.append({"drug": name, "change": "停用",
                            "from": f"{old.get('dose', '')} {old.get('freq', '')}".strip(), "to": "本次未记录"})
    return changes


def assess_risk(visit: dict, patient: dict | None) -> tuple[str, list[str]]:
    """规则化风险分级，返回等级与命中原因，便于审计解释。"""
    score = 0
    reasons: list[str] = []
    age = (patient or {}).get("age") or 0
    if age >= 60:
        score += 1
        reasons.append(f"年龄 {age} 岁（≥60）")
    diagnoses = visit.get("diagnoses", [])
    if any("高血压" in d for d in diagnoses) and any("糖尿病" in d for d in diagnoses):
        score += 1
        reasons.append("同时患高血压与糖尿病")
    systolic, diastolic = parse_bp(visit.get("vitals", {}).get("血压", ""))
    if systolic >= 160 or diastolic >= 100:
        score += 2
        reasons.append(f"血压 {systolic}/{diastolic} mmHg（≥160/100）")
    if re.search(r"(1|2|3|7|14)\s*(天|周)\s*后", visit.get("plan_text", "")):
        score += 1
        reasons.append("计划在 2 周内复诊或随访")
    if visit.get("recent_visit_30d"):
        score += 1
        reasons.append("30 天内再次就诊")
    level = "high" if score >= 3 else "medium" if score >= 1 else "low"
    return level, reasons


def _pick_cautions(store, visit: dict) -> list[dict]:
    """按诊断匹配知识库，返回带出处的注意事项。"""
    cautions: list[dict] = []
    seen: set[str] = set()
    for doc in store.kb_all():
        tags = doc.get("tags", [])
        hit = any(tag in d for tag in tags for d in visit.get("diagnoses", []))
        if hit and doc["title"] not in seen:
            seen.add(doc["title"])
            cautions.append({"text": doc["content"], "sources": [{"doc": doc["title"], "section": doc["section"]}]})
    for name in ("用药变更交接规范", "隐私与数据红线"):
        doc = next((d for d in store.kb_all() if d["title"] == name), None)
        if doc and name not in seen:
            seen.add(name)
            cautions.append({"text": doc["content"], "sources": [{"doc": doc["title"], "section": doc["section"]}]})
    return cautions[:4]


def build_handover(store, visit: dict) -> dict:
    """生成结构化交接单草稿（不落库）。"""
    patient = store.get_patient(visit["mrn"])
    risk_level, risk_reasons = assess_risk(visit, patient)
    med_changes = diff_medications(visit.get("medications", []), visit.get("previous_medications", []))
    followup_due = parse_followup_due(visit.get("plan_text", ""), visit["visit_time"])
    cautions = _pick_cautions(store, visit)
    gap_days = followup_interval_days(followup_due, visit["visit_time"])
    if risk_level == "high" and gap_days > HIGH_RISK_FOLLOWUP_DAYS:
        cautions.insert(0, {
            "text": (f"高危患者按知识库要求应在 2 周内复诊/随访：本次医生记录的计划为 {followup_due}"
                     f"（就诊后 {gap_days} 天，超出 {gap_days - HIGH_RISK_FOLLOWUP_DAYS} 天），"
                     "请护士复核并与开单医生确认是否需要提前。"),
            "sources": [{"doc": "复诊与转诊规则", "section": "高危与转诊指征"}],
        })

    changes_text = "；".join(
        f"{c['drug']} {c['change']}：{c['from']} → {c['to']}" for c in med_changes
    ) or "本次未记录用药变更"
    summary = (
        f"MRN {visit['mrn']}（{patient['age'] if patient else '—'}岁"
        f"{patient['gender'] if patient else ''}）于 {visit['visit_time'].replace('T', ' ')} "
        f"在{visit['site']}{visit['department']}由{visit['doctor']}接诊。"
        f"诊断：{'、'.join(visit.get('diagnoses', []))}。"
        f"本次用药变化：{changes_text}。"
        f"随访安排：{visit.get('plan_text', '')}"
    )

    sources = [
        {"doc": f"OpenMRS encounter {visit['id']}", "section": "就诊记录",
         "note": "诊断、医嘱、生命体征与随访计划原始记录"},
        {"doc": f"OpenMRS patient {visit['mrn']}", "section": "患者主索引（脱敏）",
         "note": "仅使用 MRN 与年龄性别，不使用姓名与手机号"},
    ]
    for c in cautions:
        for s in c["sources"]:
            if s not in sources:
                sources.append(s)

    return {
        "risk_level": risk_level,
        "risk_reasons": risk_reasons,
        "summary": summary,
        "diagnoses": visit.get("diagnoses", []),
        "med_changes": med_changes,
        "followup_due": followup_due,
        "cautions": cautions,
        "sources": sources,
        "safety_note": SAFETY_NOTE,
    }


def answer_question(store, question: str, llm=None) -> dict:
    """随访知识问答：用药类问题一律转人工；其余先检索，再由模型依据原文作答。

    模型只看到检索到的知识库片段，输出若命中用药建议红线或是空结果，
    立即降级为知识库原文，保证“宁可少答，不可编造”。
    """
    sources = []
    blocked = any(p in question for p in _BLOCK_PATTERNS)
    if blocked:
        doc = next((d for d in store.kb_all() if d["title"] == "用药变更交接规范"), None)
        return {
            "escalated": True,
            "engine": "rules",
            "answer": "该问题涉及用药调整，按项目红线必须转人工，由开单医生确认，系统不提供剂量、停药或换药建议。",
            "sources": [{"doc": doc["title"], "section": doc["section"]}] if doc else [],
            "llm": {"used": False, "reason": "红线拦截：涉及用药建议，不调用模型"},
        }
    docs = store.kb_search(question)
    sources = [{"doc": d["title"], "section": d["section"]} for d in docs]
    if not docs:
        return {"escalated": True, "engine": "rules",
                "answer": "知识库暂未覆盖该问题，请转人工随访护士或医生确认。", "sources": [],
                "llm": {"used": False, "reason": "知识库无命中，不调用模型以避免编造"}}

    if llm is not None and llm.enabled:
        result = llm.chat(build_messages(question, docs), purpose="qa")
        if result.get("ok") and result.get("content"):
            content = result["content"].strip()
            meta = {"used": True, "request_id": result["request_id"],
                    "latency_ms": result["latency_ms"], "model": result.get("model"),
                    "provider": llm.provider}
            if contains_medical_advice(content):
                return {"escalated": True, "engine": "llm", "answer": docs[0]["content"],
                        "sources": sources,
                        "llm": meta | {"guarded": True, "reason": "模型输出命中用药建议红线，已替换为知识库原文"}}
            if looks_unknown(content):
                return {"escalated": True, "engine": "llm", "answer": content, "sources": [],
                        "llm": meta | {"reason": "模型判定资料未覆盖，已转人工"}}
            return {"escalated": False, "engine": "llm", "answer": content, "sources": sources, "llm": meta}
        return {"escalated": False, "engine": "rules", "answer": docs[0]["content"],
                "sources": sources,
                "llm": {"used": False, "request_id": result.get("request_id"),
                        "reason": result.get("error") or "模型不可用，已降级为知识库原文"}}

    return {"escalated": False, "engine": "rules", "answer": docs[0]["content"],
            "sources": sources, "llm": {"used": False, "reason": "模型未启用，使用知识库原文"}}
