"""Skill 注册表：把项目能力显式描述为可核查的 Skill，供前端/测试/评审读取。

每个 Skill 都绑定一个 Agent、输入输出契约、权限边界与代码位置，
避免“只有文档、看不出系统能力”的问题。
"""

from __future__ import annotations

AGENTS = [
    {
        "name": "数据适配 Agent",
        "role": "只读拉取 OpenMRS encounter/obs/order，做 MRN 脱敏与字段映射",
        "boundary": "只读；不写回生产库；发现 PII 阻断输出",
    },
    {
        "name": "交接单 Agent",
        "role": "抽取诊断、用药变化、随访日期，分级风险并生成带来源的交接单草稿",
        "boundary": "只出草稿；不提供用药建议；必须经护士确认才建任务",
    },
    {
        "name": "随访问答 Agent",
        "role": "检索知识库，调用模型仅依据原文作答；资料未覆盖时转人工",
        "boundary": "禁止剂量/停药/换药建议；模型失败降级为原文",
    },
    {
        "name": "审计与任务底座",
        "role": "写审计、建随访任务、执行任务状态机",
        "boundary": "审计追加写不可改；非法流转与越权一律拒绝并留痕",
    },
]

SKILLS = [
    {
        "name": "visit.read",
        "agent": "数据适配 Agent",
        "purpose": "按就诊号读取脱敏后的 encounter 快照",
        "input": {"visit_id": "string，如 V-20261110-01"},
        "output": {"visit": "含 mrn、诊断、生命体征、医嘱、随访计划；不含姓名/手机号"},
        "permission": ["doctor", "nurse", "admin"],
        "code": "app/store.py::Store.get_visit",
        "negative": "发现姓名/手机号/身份证号即阻断",
    },
    {
        "name": "handover.compose",
        "agent": "交接单 Agent",
        "purpose": "生成结构化交接单草稿，每条结论带来源",
        "input": {"visit_id": "string"},
        "output": {"handover": "diagnosis、medication_changes、followup_date、precautions、sources、risk_level"},
        "permission": ["doctor", "nurse", "admin"],
        "code": "app/agent.py::build_handover",
        "negative": "字段缺失标“未提供”；无来源不可确认",
    },
    {
        "name": "risk.grade",
        "agent": "交接单 Agent",
        "purpose": "按血压/血糖/诊断等规则分级风险",
        "input": {"vitals": "object", "diagnoses": "array"},
        "output": {"risk_level": "low | medium | high", "basis": "命中的规则说明"},
        "permission": ["doctor", "nurse", "admin"],
        "code": "app/agent.py::assess_risk",
        "negative": "阈值边界取等号（160/100 判高危）",
    },
    {
        "name": "medication.diff",
        "agent": "交接单 Agent",
        "purpose": "对比本次与上次医嘱，列出新增/停用/剂量变化",
        "input": {"current_orders": "array", "previous_orders": "array"},
        "output": {"changes": "只复述医生已记录的差异，不推断剂量"},
        "permission": ["doctor", "nurse", "admin"],
        "code": "app/agent.py::diff_medications",
        "negative": "不生成任何用药建议",
    },
    {
        "name": "kb.retrieve",
        "agent": "随访问答 Agent",
        "purpose": "按问题检索知识库片段与出处",
        "input": {"question": "string"},
        "output": {"docs": "title、section、content、score"},
        "permission": ["doctor", "nurse", "followup", "auditor", "admin"],
        "code": "app/store.py::Store.kb_search",
        "negative": "无命中时不调用模型，直接转人工",
    },
    {
        "name": "qa.answer",
        "agent": "随访问答 Agent",
        "purpose": "只依据检索原文调用模型作答，返回模型名/耗时/请求编号",
        "input": {"question": "string", "docs": "kb.retrieve 的结果"},
        "output": {"answer": "string", "sources": "array", "escalated": "bool", "llm": "request_id/latency_ms/model"},
        "permission": ["doctor", "nurse", "followup", "auditor", "admin"],
        "code": "app/agent.py::answer_question + app/llm.py::LLMClient.chat",
        "negative": "命中剂量/停药/换药直接转人工；模型失败降级原文",
    },
    {
        "name": "task.create",
        "agent": "审计与任务底座",
        "purpose": "护士确认交接单后创建随访任务",
        "input": {"handover_id": "int", "assignee": "string"},
        "output": {"task": "status=待随访、due_at、priority、assignee"},
        "permission": ["nurse", "admin"],
        "code": "app/store.py::Store.create_task",
        "negative": "未确认不建单；重复确认 409",
    },
    {
        "name": "audit.write",
        "agent": "审计与任务底座",
        "purpose": "记录生成、确认、退回、流转、越权等动作",
        "input": {"actor": "string", "role": "string", "action": "string", "object": "string"},
        "output": {"audit": "ts、actor、role、action、object、detail"},
        "permission": ["system"],
        "code": "app/store.py::Store.audit",
        "negative": "追加写，不提供删除/修改接口",
    },
]


def skill_catalog() -> dict:
    """返回给 /api/skills 的稳定结构。"""
    return {
        "agents": AGENTS,
        "skills": SKILLS,
        "total": len(SKILLS),
        "note": "Skill 为项目能力契约；所有调用均受 RBAC 与审计约束。",
    }
