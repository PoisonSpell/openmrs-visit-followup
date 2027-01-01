# Skill 清单与 Agent 划分

> 本文件对应代码 `app/skills.py`，并可通过 `GET /api/skills` 在线读取；所有 Skill 均受 RBAC 与审计约束。

## 1. Agent 划分（4 个）

| Agent | 职责 | 权限边界 |
| --- | --- | --- |
| 数据适配 Agent | 只读拉取 OpenMRS encounter/obs/order，做 MRN 脱敏与字段映射 | 只读；不写回生产库；发现 PII 阻断输出 |
| 交接单 Agent | 抽取诊断、用药变化、随访日期，分级风险并生成带来源的交接单草稿 | 只出草稿；不提供用药建议；必须经护士确认才建任务 |
| 随访问答 Agent | 检索知识库，调用模型仅依据原文作答；资料未覆盖时转人工 | 禁止剂量/停药/换药建议；模型失败降级为原文 |
| 审计与任务底座 | 写审计、建随访任务、执行任务状态机 | 审计追加写不可改；非法流转与越权一律拒绝并留痕 |

## 2. Skill 清单（8 个）

| Skill | 被哪个 Agent 调用 | 输入 | 输出 | 权限 | 代码位置 |
| --- | --- | --- | --- | --- | --- |
| `visit.read` | 数据适配 Agent | `visit_id` | 脱敏就诊快照（诊断/生命体征/医嘱/随访计划） | doctor、nurse、admin | `app/store.py::Store.get_visit` |
| `handover.compose` | 交接单 Agent | `visit_id` | 交接单草稿：诊断、用药变化、随访日期、注意事项、来源、风险 | doctor、nurse、admin | `app/agent.py::build_handover` |
| `risk.grade` | 交接单 Agent | 生命体征、诊断 | `risk_level`（low/medium/high）+ 依据 | doctor、nurse、admin | `app/agent.py::assess_risk` |
| `medication.diff` | 交接单 Agent | 本次医嘱、上次医嘱 | 新增/停用/剂量变化（只复述，不推断） | doctor、nurse、admin | `app/agent.py::diff_medications` |
| `kb.retrieve` | 随访问答 Agent | 问题文本 | 知识库片段 + 出处 + 相似度 | 全部登录角色 | `app/store.py::Store.kb_search` |
| `qa.answer` | 随访问答 Agent | 问题 + 检索片段 | 回答、出处、是否转人工、模型名/耗时/请求编号 | 全部登录角色 | `app/agent.py::answer_question` + `app/llm.py` |
| `task.create` | 审计与任务底座 | `handover_id`、负责人 | 随访任务（待随访、到期时间、优先级） | nurse、admin | `app/store.py::Store.create_task` |
| `audit.write` | 审计与任务底座 | 操作人、角色、动作、对象 | 审计记录（时间、对象、结果） | system | `app/store.py::Store.audit` |

## 3. 调用链示例

```text
医生：POST /api/visits/V-20261110-01/handover
  → visit.read（脱敏快照）
  → medication.diff（对比上次医嘱）
  → risk.grade（分级）
  → handover.compose（生成带来源的草稿）

护士：POST /api/handovers/1/confirm
  → task.create（创建随访任务）
  → audit.write（记录确认人与时间）

审计员：POST /api/qa {"question": "..."}
  → kb.retrieve（检索）
  → qa.answer（模型只依据原文作答）
  → 无命中/命中用药红线 → 转人工，不调用模型
```

## 4. 负例与边界

| 场景 | 行为 |
| --- | --- |
| 空问题 | `400 问题不能为空` |
| 资料未覆盖 | `escalated=true`，`sources=[]`，明确转人工 |
| 乱码/无意义输入 | 转人工，不编造 |
| 命中剂量/停药/换药 | 直接转人工，不调用模型 |
| 模型超时/HTTP 错误 | 降级为知识库原文，`llm.used=false` |
| 未确认交接单 | 不能创建任务（409/400） |
| 越权确认/更新他人任务 | 403，并写 `denied_access` 审计 |
| 非法状态流转 | 400，记录 `from → to` |
| 高危患者随访计划超出 2 周 | 交接单置顶《复诊与转诊规则》提示（含超出天数），医生计划本身不改，交护士复核 |
