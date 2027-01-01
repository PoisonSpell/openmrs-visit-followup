# OpenMRS 就诊记录与随访交接

> AI 开源课程 · FDE 九阶段实训项目 · 余鹏飞（f25011143 / f250117）
> 仓库：`PoisonSpell/openmrs-visit-followup`

这是一个面向基层社区卫生服务中心的 **FDE 仿真项目**：在 OpenMRS 只读数据之上，把医生已经写在 encounter 里的诊断、用药变化和随访计划，整理成一份**结构化、可追溯、必须经护士复核**的随访交接单，再自动生成随访任务并全程留痕。

**课程模拟数据声明**：本项目中的机构、人物、患者、指标均为虚构，仅用于课程训练与演示，不含任何真实患者信息；所有“通过/达标”结论均为接口层模拟验证，不代表真实客户验收或生产上线。

---

## 一、为什么做这件事

触发事件 EV-01：2026-11-10，中心站全科医生周岚把一位高血压合并糖尿病患者的氨氯地平从 5mg 调整为 10mg，但打印给随访组的交接单仍是旧方案；3 天后随访护士按旧剂量宣教，患者因头晕复诊，家属投诉“随访和医生说的不一样”。

根因不是“缺一个 AI”，而是**交接那一刻没有唯一口径、没有留痕**：

- 随访计划停留在 OpenMRS 的自由文本里（B1）
- 交接靠打印单 + 微信群，版本不一致（B2）
- 建单平均延迟 1.6 天，高危随访窗口易错过（B3）
- 信息缺失导致重复确认 2.1 次/例（B4）
- 无审计留痕，投诉无法回溯（B5）
- 数据分散在 OpenMRS / Excel / 微信，口径不统一（B6）

完整业务挖掘、访谈证据（EV-01～EV-18）与需求追溯见 [docs/01-业务挖掘.md](docs/01-业务挖掘.md)、[docs/02-调研记录.md](docs/02-调研记录.md)、[docs/03-现场调研分析.md](docs/03-现场调研分析.md)。

---

## 二、方案一句话

**旁路只读适配器 + 交接单生成 Agent + 人工复核 + 随访任务看板 + 审计日志**；不改写 OpenMRS 生产库，不允许模型直接给用药建议，每条结论都能回到原始就诊记录或知识库章节。

```
OpenMRS 3.2（FHIR/REST，只读）
        │  MRN 脱敏
        ▼
  数据适配器 ──► 交接单 Agent（规则模板，LLM 为后续扩展）
        │               │ 诊断 / 用药变化 / 复诊时间 / 注意事项 / 来源
        ▼               ▼
   护士复核台 ──► 确认后创建随访任务 ──► 随访任务看板
        │
        └──► 审计日志（谁、何时、对什么、做了什么）
```

---

## 三、快速开始

Python 3.10+。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. 接口测试：期望 44 passed
.venv/bin/python -m pytest -q

# 2. 评估 Harness：26 条用例，写 harness/report.json（离线，不调用外部模型）
.venv/bin/python harness/run_eval.py

# 3. 启动 MVP（随访问答会真实调用模型）
.venv/bin/uvicorn app.main:app --reload
# 打开 http://127.0.0.1:8000 ，或 http://127.0.0.1:8000/docs
```

### 模型配置（随访问答）

默认使用 OpenAI 兼容的公共演示端点（无需密钥，仅课程演示）。生产环境请切换为院内模型：

```bash
export LLM_CHAT_URL="https://text.pollinations.ai/openai"  # 或院内 /chat/completions 地址
export LLM_MODEL="openai"
export LLM_API_KEY=""          # 院内模型填密钥
export LLM_TIMEOUT="60"
export LLM_ENABLED="1"         # 设为 0 可强制关闭模型调用
```

每次真实调用都会写入 `logs/llm_calls.jsonl`（请求编号、模型、耗时、返回摘要），审计员可在页面“随访问答 → 模型调用日志”中查看；模型超时或报错时自动降级为知识库原文。

### 演示账号（POC 令牌，生产环境必须替换）

| 角色 | 用户名 | 能做什么 |
| --- | --- | --- |
| 医生 | `doctor` | 查看就诊记录、生成交接单 |
| 随访护士 | `nurse` | 复核/确认/退回交接单、查看全部任务、更新任务 |
| 随访员 | `followup` | 只查看并更新分配给自己的任务 |
| 审计员 | `auditor` | 只读审计日志、指标、交接单 |
| 管理员 | `admin` | 全部权限 |

前端右上角选择角色即可登录；令牌仅用于课程演示。

---

## 四、核心功能

- **就诊记录只读展示**：8 条脱敏 encounter（MRN、诊断、生命体征、医嘱、随访计划），不返回姓名、手机号、身份证号。
- **一键生成结构化交接单**：自动抽取诊断、对比上次用药得到新增/停用/剂量调整、解析复诊时间、按规则分级风险，并给出注意事项与来源；高危患者计划复诊超出 2 周时，会在注意事项里置顶提示护士复核（不改医生计划）。
- **人工复核控制点**：草稿必须由护士确认后才创建随访任务；可退回并填写原因，重新生成时版本号递增。
- **任务状态机**：`待随访 → 已联系 → 已完成`，可转人工；非法流转返回 400，越权更新返回 403。
- **审计与指标**：生成、确认、退回、任务更新、越权访问全部留痕；指标看板展示字段完整率、高风险数量、任务完成率等。
- **随访知识问答**：只引用知识库原文并给出处；涉及剂量、停药、换药的问题强制转人工。

### 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/auth/login` | 演示登录 |
| GET | `/api/visits`、`/api/visits/{id}` | 只读就诊记录 |
| POST | `/api/visits/{id}/handover` | 生成/复用交接单草稿 |
| GET | `/api/handovers` | 交接单列表 |
| POST | `/api/handovers/{id}/confirm` | 护士确认并创建任务 |
| POST | `/api/handovers/{id}/reject` | 退回草稿（必须填原因） |
| GET | `/api/tasks`、`PATCH /api/tasks/{id}` | 任务看板与状态流转 |
| GET | `/api/audit`、`/api/metrics` | 审计与指标 |
| GET | `/api/kb` | 随访知识库条目 |
| POST | `/api/qa` | 有出处问答 / 用药问题转人工 |
| GET | `/api/llm/status`、`/api/llm/logs` | 模型状态；调用日志仅审计员/管理员可读 |
| GET | `/api/skills` | Agent / Skill 契约清单（供评审与测试核查） |
| GET | `/api/me` | 当前登录用户 |
| GET | `/api/health` | 健康检查 |

### Agent 与 Skill 划分

系统由 4 个 Agent 与 8 个 Skill 组成，Skill 是 Agent 之间唯一允许的调用面：输入输出、权限与代码位置都在 [`SKILLS.md`](SKILLS.md) 中逐条列明，运行时可通过 `GET /api/skills` 直接核验（`tests/test_skills.py` 校验字段完整性）。

| Agent | 职责 | 依赖的 Skill |
| --- | --- | --- |
| 数据适配 Agent | 只读拉取 encounter、脱敏、字段标准化 | `visit.read` |
| 交接单 Agent | 抽取诊断/用药变化/复诊时间，分级风险，出草稿 | `handover.compose`、`risk.grade`、`medication.diff`、`kb.retrieve` |
| 随访问答 Agent | 检索知识库 + 模型只依据原文作答，红线转人工 | `kb.retrieve`、`qa.answer` |
| 审计与任务底座 | 护士确认后建任务、状态机、全程留痕 | `task.create`、`audit.write` |

负例边界同样写在 `SKILLS.md`：越权调用 403、未确认不建单、资料未覆盖 `sources=[]` 且转人工、命中剂量/停药/换药不调用模型。

---

## 五、关键设计取舍

1. **只读，不写回 OpenMRS**：第一阶段不改变临床系统事实来源；MVP 用 SQLite 保存交接单与任务，接入真实环境时替换为只读 FHIR Adapter。
2. **人工确认是强制关卡**：Agent 只出草稿，护士确认后才产生任务；这是把“AI 建议”与“临床交接责任”分开。
3. **来源可追溯**：每条注意事项带知识库文档 + 章节；交接单带 OpenMRS encounter 引用，投诉可回溯。
4. **不提供用药建议**：只复述医生已记录的用药变化；问答命中剂量/停药/换药即转人工。
5. **模型只做“依据原文的改写”**：问答先检索知识库，再把原文片段交给模型；模型不可用时降级为原文摘录，输出命中剂量/停药/换药红线立即拦截。**不允许模型自由发挥，也不允许它绕开知识库作答**。

---

## 六、目录结构

```
openmrs-visit-followup/
├── app/
│   ├── main.py          # FastAPI 路由、权限、静态页面
│   ├── store.py         # SQLite 数据层与模拟种子数据
│   ├── agent.py         # 风险分级、用药对比、交接单生成、问答编排
│   ├── skills.py        # 4 个 Agent / 8 个 Skill 的契约注册表
│   ├── llm.py           # 真实模型调用、脱敏日志与降级
│   └── __init__.py
├── static/              # 单页前端（无外部依赖）
├── tests/               # 44 条 pytest：接口回归 / 边界异常 / 模型 / Skill 契约 / 随访规则
│   ├── test_api.py      # 23 条：主流程与权限
│   ├── test_boundary.py # 10 条：异常与边界
│   ├── test_llm.py      # 5 条：模型调用与降级
│   ├── test_skills.py   # 4 条：Agent / Skill 契约
│   └── test_rules.py    # 2 条：高危 2 周复诊规则
├── SKILLS.md            # Agent / Skill 契约说明（名称、输入输出、权限、代码位置）
├── harness/             # 26 条评估用例与执行器
├── data/                # 访谈结构化数据（docs 生成）
├── docs/                # FDE 九阶段交付文档
├── deploy/              # Docker / Render 部署配置
└── requirements.txt
```

---

## 七、验证结果

| 验证 | 命令 | 结果 |
| --- | --- | --- |
| 接口测试 | `pytest -q` | 44 passed |
| 评估 Harness | `python harness/run_eval.py` | 26 / 26 通过，写入 `harness/report.json` |
| 真实模型调用 | `POST /api/qa` + `logs/llm_calls.jsonl` | 有请求编号、耗时与返回摘要 |
| 健康检查 | `GET /api/health` | `{"status":"ok","simulated":true,"llm_enabled":true}` |

> 以上为**接口层模拟验证**。尚未接真实 OpenMRS 实例、未做真实用户 UAT、未上线生产；详见 [docs/05-方案设计与测试评估.md](docs/05-方案设计与测试评估.md) 与 [docs/00-作业总览与评分对照.md](docs/00-作业总览与评分对照.md)。

---

## 八、部署与测试方法

### 8.1 部署地址（如实说明）

- **静态评审站（公网可访问）**：https://poisonspell.github.io/openmrs-visit-followup/
  由 GitHub Pages 承载，展示项目说明、测试结论、交付文档与报告下载。
- **技术博客（公网可访问）**：https://poisonspell.github.io/openmrs-visit-followup/blog.html
  同站发布的课程技术博客《把医生的最后一次改动送到护士手里》，源文见 [docs/技术博客.md](docs/技术博客.md)。
- **交互式 MVP（后端）尚未公网部署**：FastAPI + SQLite + 模型调用需在本地或容器运行；静态站不能代替在线演示，S8-2 已如实记录这一点。
- 本地地址：`http://127.0.0.1:8000`（仅本机可访问，不算交互式公网部署）

本地：

```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Docker：

```bash
docker build -f deploy/Dockerfile -t openmrs-followup .
docker run -p 8000:8000 openmrs-followup
```

Render / Railway：使用 `deploy/render.yaml` 或将启动命令设为
`uvicorn app.main:app --host 0.0.0.0 --port $PORT`，健康检查路径 `/api/health`。

### 8.2 测试方法（陌生人照着能跑）

| 层次 | 命令 | 期望 |
| --- | --- | --- |
| 接口回归 | `pytest -q` | 44 passed |
| 固定评估集 | `python harness/run_eval.py` | 26 / 26，写入 `harness/report.json` |
| 模型调用核验 | 审计员登录 → 随访问答 → 提问 | 回答下方有模型名、耗时、请求编号；页面下方出现同编号日志 |
| 业务闭环 | 医生生成交接单 → 护士确认 → 任务看板 | 草稿必须确认后才出现随访任务 |
| 异常边界 | 空问题、4000 字长文本、乱码/无关内容、越权确认 | 400 / 转人工 / 403，均不崩溃 |
| 日志文件 | `tail logs/llm_calls.jsonl` | 每次真实调用一行 JSON，含 request_id 与 latency_ms |

> 测试环境：Linux + Chromium + Python 3.13；模型为云端 OpenAI 兼容端点（公共演示）。以上均为接口层与页面层验证，不代表真实临床有效性。

### 8.3 测试报告

| 报告 | 路径 | 说明 |
| --- | --- | --- |
| 自测报告 | [docs/测试报告/自测报告_f25011143_余鹏飞.docx](docs/测试报告/自测报告_f25011143_余鹏飞.docx) | 8 方面 22 条用例，含截图、缺陷与已知局限；手写签名待本人补 |
| 互测报告 | [docs/测试报告/互测报告_f25011143_余鹏飞_王嘉铭.docx](docs/测试报告/互测报告_f25011143_余鹏飞_王嘉铭.docx) | 被测人王嘉铭（商品上架与资料审核），16 条用例；被测人签字待补 |

> 静态站与报告均在仓库 `docs/` 下；报告中的“审核结论”“本人手写签名”“被测人签字”按规范留空，需本人与对方完成，未代签。

### 8.4 测试证据与协作记录

| 证据 | 链接 |
| --- | --- |
| 测试与模型调用证据索引 | [docs/测试记录与证据索引.md](docs/测试记录与证据索引.md) |
| 测试证据 Issue | https://github.com/PoisonSpell/openmrs-visit-followup/issues/1 |
| PR / Issue 截图 | [docs/PR与Issue截图/](docs/PR与Issue截图/) |
| Pull Request | https://github.com/PoisonSpell/openmrs-visit-followup/pull/2 |

---

## 九、课程交付索引

| 文档 | 内容 |
| --- | --- |
| [docs/00-作业总览与评分对照.md](docs/00-作业总览与评分对照.md) | 要求 → 交付物对照、27 项任务落点、关键数字索引 |
| [docs/01-业务挖掘.md](docs/01-业务挖掘.md) | 触发事件、基线、章程、决策链、红线 |
| [docs/02-调研记录.md](docs/02-调研记录.md) | 6 角色访谈、矛盾点、18 条证据台账 |
| [docs/03-现场调研分析.md](docs/03-现场调研分析.md) | 现状流程、断点、需求 REQ-01～06、验收 |
| [docs/05-方案设计与测试评估.md](docs/05-方案设计与测试评估.md) | 方案比较、架构、接口、权限、测试与 07-09 预案 |
| [docs/06-上线交接与运营预案.md](docs/06-上线交接与运营预案.md) | 上线检查、培训、回滚、运营指标 |
| [docs/项目一页纸.md](docs/项目一页纸.md) | 课程模板五问 |
| [docs/技术博客.md](docs/技术博客.md) | 课程技术博客（在线版：https://poisonspell.github.io/openmrs-visit-followup/blog.html） |
| [SKILLS.md](SKILLS.md) | 4 个 Agent / 8 个 Skill 契约：名称、输入输出、权限、代码位置、负例边界 |
| [docs/报价与成本/](docs/报价与成本/) | 练 1～练 6 成本、人天、Token、部署、ROI、报价 |

---

## 十、已知不足

- 数据为虚构种子数据，未接真实 OpenMRS 实例；只读 Adapter 尚未做真实 FHIR 联调。
- 随访问答已接入真实模型，但默认使用公共演示端点，**未做院内模型评测与并发压测**；模型不可用时降级为知识库原文。
- **交互式 MVP 后端没有公网部署**：只有 GitHub Pages 静态评审站（展示与报告下载），FastAPI 服务仍需本地/容器运行。
- 未做真实用户 UAT、真实客户试点与生产上线；07–09 阶段只交付预案。
- 任务提醒、超时升级、多站点组织权限尚未实现。
- POC 令牌为明文演示账号，生产必须接入统一身份认证。

## License

MIT，见 [LICENSE](LICENSE)。
