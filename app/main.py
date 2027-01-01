"""FastAPI 应用：OpenMRS 就诊记录 → 结构化交接单 → 人工复核 → 随访任务。

启动：uvicorn app.main:app --reload
"""

from __future__ import annotations

from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .agent import answer_question, build_handover
from .llm import LLMClient
from .skills import skill_catalog
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

ROLE_NAMES = {
    "admin": "管理员", "doctor": "医生", "nurse": "随访护士",
    "followup": "随访员", "auditor": "审计员",
}


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="OpenMRS 就诊记录与随访交接", version="0.2.0")
    store = Store(db_path)
    app.state.store = store
    app.state.llm = LLMClient()

    def current_user(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict:
        token = (authorization or "").removeprefix("Bearer ").strip()
        user = store.user_by_token(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="未登录或令牌无效")
        return user

    def roles(*allowed: str):
        def dependency(request: Request, user: dict = Depends(current_user)) -> dict:
            if user["role"] not in allowed:
                store.audit(user["username"], user["role"], "denied_access",
                            "endpoint", request.url.path, "角色无权访问")
                raise HTTPException(status_code=403, detail="当前角色无权执行该操作")
            return user
        return dependency

    # ---------- 认证 ----------
    @app.post("/api/auth/login")
    def login(payload: dict = Body(...)) -> dict:
        username = (payload.get("username") or "").strip()
        user = store.login(username)
        if not user:
            raise HTTPException(status_code=401, detail="用户不存在")
        store.audit(user["username"], user["role"], "login", "user", username, "POC 演示登录")
        return {"token": user["token"], "user": {k: user[k] for k in ("username", "name", "role")},
                "role_name": ROLE_NAMES.get(user["role"], user["role"])}

    @app.get("/api/me")
    def me(user: dict = Depends(current_user)) -> dict:
        return {"username": user["username"], "name": user["name"], "role": user["role"],
                "role_name": ROLE_NAMES.get(user["role"], user["role"])}

    # ---------- 就诊记录 ----------
    @app.get("/api/visits")
    def visits(status: str | None = None,
               user: dict = Depends(roles("doctor", "nurse", "admin"))) -> dict:
        return {"items": store.list_visits(status), "total": len(store.list_visits(status))}

    @app.get("/api/visits/{visit_id}")
    def visit_detail(visit_id: str,
                     user: dict = Depends(roles("doctor", "nurse", "admin"))) -> dict:
        visit = store.get_visit(visit_id)
        if not visit:
            raise HTTPException(status_code=404, detail="就诊记录不存在")
        return visit

    # ---------- 交接单 ----------
    @app.post("/api/visits/{visit_id}/handover")
    def generate_handover(visit_id: str,
                          user: dict = Depends(roles("doctor", "nurse", "admin"))) -> dict:
        visit = store.get_visit(visit_id)
        if not visit:
            raise HTTPException(status_code=404, detail="就诊记录不存在")
        existing = store.active_handover(visit_id)
        if existing:
            return {"handover": existing, "reused": True}
        draft = build_handover(store, visit)
        handover = store.create_handover(visit_id, draft, user["username"])
        store.audit(user["username"], user["role"], "generate_handover",
                    "handover", handover["id"],
                    f"就诊 {visit_id}，风险 {handover['risk_level']}，来源 {len(handover['sources'])} 条")
        return {"handover": handover, "reused": False}

    @app.get("/api/handovers")
    def handovers(user: dict = Depends(roles("doctor", "nurse", "admin", "auditor"))) -> dict:
        items = store.list_handovers()
        return {"items": items, "total": len(items)}

    @app.post("/api/handovers/{handover_id}/confirm")
    def confirm(handover_id: int, payload: dict = Body(default={}),
                user: dict = Depends(roles("nurse", "admin"))) -> dict:
        handover = store.get_handover(handover_id)
        if not handover:
            raise HTTPException(status_code=404, detail="交接单不存在")
        if handover["status"] != "draft":
            raise HTTPException(status_code=409, detail=f"交接单状态为 {handover['status']}，不能确认")
        confirmed = store.confirm_handover(handover_id, user["username"])
        if not confirmed:
            raise HTTPException(status_code=409, detail="交接单已被处理")
        assignee = payload.get("assignee") or "随访员小李"
        task = store.create_task(confirmed, assignee, confirmed["followup_due"], user["username"])
        store.audit(user["username"], user["role"], "confirm_handover", "handover", handover_id,
                    f"确认并生成任务 {task['id']}，负责人 {assignee}")
        return {"handover": confirmed, "task": task}

    @app.post("/api/handovers/{handover_id}/reject")
    def reject(handover_id: int, payload: dict = Body(default={}),
               user: dict = Depends(roles("nurse", "admin"))) -> dict:
        handover = store.get_handover(handover_id)
        if not handover:
            raise HTTPException(status_code=404, detail="交接单不存在")
        if handover["status"] != "draft":
            raise HTTPException(status_code=409, detail="仅草稿可退回")
        reason = (payload.get("reason") or "").strip()
        if not reason:
            raise HTTPException(status_code=400, detail="退回必须填写原因")
        rejected = store.reject_handover(handover_id, user["username"], reason)
        store.audit(user["username"], user["role"], "reject_handover", "handover", handover_id, reason)
        return {"handover": rejected}

    # ---------- 随访任务 ----------
    @app.get("/api/tasks")
    def tasks(user: dict = Depends(roles("nurse", "followup", "admin", "auditor"))) -> dict:
        assignee = user["name"] if user["role"] == "followup" else None
        items = store.list_tasks(assignee)
        return {"items": items, "total": len(items)}

    TRANSITIONS = {
        "待随访": {"已联系", "转人工"},
        "已联系": {"已完成", "转人工"},
        "转人工": {"已完成"},
        "已完成": set(),
    }

    @app.patch("/api/tasks/{task_id}")
    def update_task(task_id: int, payload: dict = Body(...),
                    user: dict = Depends(roles("nurse", "followup", "admin"))) -> dict:
        task = store.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if user["role"] == "followup" and task["assignee"] != user["name"]:
            store.audit(user["username"], user["role"], "denied_access", "task", task_id, "非本人任务")
            raise HTTPException(status_code=403, detail="只能更新分配给自己的任务")
        new_status = payload.get("status")
        if new_status not in TRANSITIONS.get(task["status"], set()):
            raise HTTPException(status_code=400,
                                detail=f"非法状态流转：{task['status']} → {new_status}")
        updated = store.update_task(task_id, new_status, payload.get("notes"), user["username"])
        store.audit(user["username"], user["role"], "update_task", "task", task_id,
                    f"{task['status']} → {new_status}；{payload.get('notes') or ''}")
        return updated

    # ---------- 审计与指标 ----------
    @app.get("/api/audit")
    def audit(limit: int = 100, user: dict = Depends(roles("auditor", "admin"))) -> dict:
        items = store.list_audit(limit)
        return {"items": items, "total": len(items)}

    @app.get("/api/metrics")
    def metrics(user: dict = Depends(current_user)) -> dict:
        return store.metrics()

    # ---------- 知识问答 ----------
    @app.get("/api/kb")
    def kb(user: dict = Depends(current_user)) -> dict:
        return {"items": store.kb_all()}

    @app.post("/api/qa")
    def qa(payload: dict = Body(...), user: dict = Depends(current_user)) -> dict:
        question = (payload.get("question") or "").strip()
        if not question:
            raise HTTPException(status_code=400, detail="问题不能为空")
        result = answer_question(store, question, app.state.llm)
        used = result.get("llm", {}).get("used")
        store.audit(user["username"], user["role"], "ask_kb", "kb", "-",
                    f"{question[:60]}；转人工={result['escalated']}；模型调用={used}")
        return result

    @app.get("/api/llm/status")
    def llm_status(user: dict = Depends(current_user)) -> dict:
        return app.state.llm.status()

    @app.get("/api/skills")
    def skills(user: dict = Depends(current_user)) -> dict:
        """返回 Agent / Skill 契约，供评审与测试核查。"""
        return skill_catalog()

    @app.get("/api/llm/logs")
    def llm_logs(limit: int = 20, user: dict = Depends(roles("auditor", "admin"))) -> dict:
        items = app.state.llm.logs(limit)
        return {"items": items, "total": len(items)}

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "service": "openmrs-visit-followup", "simulated": True,
                "llm_enabled": app.state.llm.enabled, "llm_provider": app.state.llm.provider}

    # ---------- 前端 ----------
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    return app


app = create_app()
