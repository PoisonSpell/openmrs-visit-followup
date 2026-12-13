"""真实大模型调用：OpenAI 兼容 /chat/completions，带超时、降级与调用日志。

默认使用无需密钥的公共演示端点（仅课程演示）；生产环境通过环境变量切换为院内模型：
    LLM_CHAT_URL  完整 chat/completions 地址
    LLM_MODEL     模型名
    LLM_API_KEY   密钥（公共演示端点可留空）
    LLM_TIMEOUT   超时秒数，默认 60
    LLM_ENABLED   设为 0 可强制关闭模型调用
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CHAT_URL = "https://text.pollinations.ai/openai"
DEFAULT_MODEL = "openai"
LOG_PATH = Path(os.getenv("LLM_LOG_PATH", str(ROOT / "logs" / "llm_calls.jsonl")))

SYSTEM_PROMPT = (
    "你是社区卫生服务中心的随访交接助手。只能依据<资料>中的原文回答，不得补充资料以外的知识，"
    "不得编造。资料没有覆盖时，回答“资料未覆盖，请转人工确认”。"
    "禁止给出剂量调整、停药、换药等用药建议，遇到此类问题只提示转人工。"
    "用中文回答，不超过 120 字。"
)

_BLOCK_PATTERNS = ["剂量", "停药", "换药", "加量", "减量", "改药", "用药建议", "吃什么药", "能不能停"]


def mask_pii(text: str) -> str:
    """日志脱敏：遮蔽手机号、身份证号与常见姓名后缀，避免敏感信息落盘。"""
    if not text:
        return ""
    text = re.sub(r"1[3-9]\d{9}", "1**********", text)
    text = re.sub(r"\b\d{17}[\dXx]\b", "******************", text)
    text = re.sub(r"([\u4e00-\u9fa5]{2,4})(先生|女士|阿姨|叔叔|大爷|大妈)", r"**\2", text)
    return text


def _provider_of(url: str) -> str:
    for key in ("pollinations", "deepseek", "openai", "dashscope", "aliyun", "moonshot", "localhost", "127.0.0.1"):
        if key in url:
            return "local" if key in ("localhost", "127.0.0.1") else key
    return "custom"


class LLMClient:
    """最小可用的模型客户端；失败一律降级，不阻塞业务流程。"""

    def __init__(self, chat_url: str | None = None, model: str | None = None,
                 api_key: str | None = None, timeout: float | None = None,
                 enabled: bool | None = None, log_path: Path | None = None):
        self.chat_url = (chat_url or os.getenv("LLM_CHAT_URL") or DEFAULT_CHAT_URL).strip()
        self.model = (model or os.getenv("LLM_MODEL") or DEFAULT_MODEL).strip()
        self.api_key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")
        self.timeout = float(timeout if timeout is not None else os.getenv("LLM_TIMEOUT", "60"))
        env_enabled = os.getenv("LLM_ENABLED", "1").lower() not in ("0", "false", "no")
        self.enabled = env_enabled if enabled is None else enabled
        self.provider = _provider_of(self.chat_url)
        self.log_path = log_path or LOG_PATH
        self.calls = 0
        self.last: dict | None = None

    # ---------- 状态与日志 ----------
    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "model": self.model,
            "chat_url": self.chat_url,
            "key_configured": bool(self.api_key),
            "calls": self.calls,
            "last": self.last,
            "note": "公共演示端点，仅课程演示；生产须替换为院内模型。" if self.provider == "pollinations" else "",
        }

    def _write_log(self, record: dict) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def logs(self, limit: int = 20) -> list[dict]:
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return list(reversed(out))

    # ---------- 调用 ----------
    def chat(self, messages: list[dict], purpose: str = "qa", temperature: float = 0.2) -> dict:
        request_id = f"llm-{uuid.uuid4().hex[:12]}"
        started = time.perf_counter()
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        question = question.split("问题：")[-1] if "问题：" in question else question
        question = mask_pii(question)[:80]
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "request_id": request_id,
            "purpose": purpose,
            "provider": self.provider,
            "model": self.model,
            "question": question,
        }
        if not self.enabled:
            record |= {"ok": False, "error": "模型调用已关闭", "latency_ms": 0}
            self._write_log(record)
            return {"ok": False, "request_id": request_id, "latency_ms": 0, "error": "模型调用已关闭"}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model, "messages": messages, "temperature": temperature}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(self.chat_url, json=payload, headers=headers)
            latency_ms = int((time.perf_counter() - started) * 1000)
            record["latency_ms"] = latency_ms
            record["http_status"] = resp.status_code
            if resp.status_code >= 400:
                record |= {"ok": False, "error": f"HTTP {resp.status_code}"}
                self._write_log(record)
                self.last = record
                return {"ok": False, "request_id": request_id, "latency_ms": latency_ms,
                        "error": f"模型返回 HTTP {resp.status_code}"}
            data = resp.json()
            content = (data["choices"][0]["message"]["content"] or "").strip()
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            record |= {"ok": False, "latency_ms": latency_ms, "error": f"{type(exc).__name__}: {exc}"[:160]}
            self._write_log(record)
            self.last = record
            return {"ok": False, "request_id": request_id, "latency_ms": latency_ms,
                    "error": "模型调用失败，已降级到知识库原文"}

        record |= {
            "ok": True,
            "latency_ms": latency_ms,
            "response_id": data.get("id"),
            "model_returned": data.get("model") or self.model,
            "usage": data.get("usage") or {},
            "answer_preview": mask_pii(content)[:120],
        }
        self._write_log(record)
        self.calls += 1
        self.last = record
        return {"ok": True, "request_id": request_id, "latency_ms": latency_ms,
                "content": content, "model": record["model_returned"], "usage": record["usage"]}


def build_messages(question: str, docs: list[dict]) -> list[dict]:
    context = "\n\n".join(
        f"[{d['title']} · {d['section']}]\n{d['content'][:800]}" for d in docs[:2]
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"<资料>\n{context}\n</资料>\n\n问题：{question}"},
    ]


def contains_medical_advice(text: str) -> bool:
    return any(p in (text or "") for p in _BLOCK_PATTERNS)


def looks_unknown(text: str) -> bool:
    return any(k in (text or "") for k in ("未覆盖", "不知道", "无法回答", "没有相关信息", "资料中没有"))
