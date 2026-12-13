"""评估 Harness：按 cases.json 逐条执行，输出可复核的 report.json。

用法：
    python harness/run_eval.py
退出码 0 表示全部通过，1 表示存在失败。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("LLM_ENABLED", "0")  # 固定评估集离线执行，模型调用另见 pytest

from app.main import create_app  # noqa: E402


def get_path(data, path: str):
    cur = data
    for part in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def render(value, ctx):
    if isinstance(value, str):
        try:
            return value.format_map(ctx)
        except (KeyError, ValueError):
            return value
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    return value


def check(condition: dict, payload, raw_text: str) -> tuple[bool, str]:
    path = condition["path"]
    actual = raw_text if path == "__body__" else get_path(payload, path)
    if "eq" in condition:
        ok = actual == condition["eq"]
        return ok, f"{path}={actual!r} 期望 {condition['eq']!r}"
    if "contains" in condition:
        ok = condition["contains"] in (actual or "")
        return ok, f"{path} 应包含 {condition['contains']!r}"
    if "not_contains" in condition:
        ok = condition["not_contains"] not in (actual or "")
        return ok, f"{path} 不应包含 {condition['not_contains']!r}"
    if "gte" in condition:
        ok = isinstance(actual, (int, float)) and actual >= condition["gte"]
        return ok, f"{path}={actual!r} 应 >= {condition['gte']}"
    return False, f"未知断言 {condition}"


def main() -> int:
    cases = json.loads((ROOT / "harness" / "cases.json").read_text(encoding="utf-8"))["cases"]
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    app = create_app(tmp.name)
    client = TestClient(app)
    tokens: dict[str, str] = {}
    ctx: dict[str, object] = {}
    results = []

    def token_for(user: str) -> str:
        if user not in tokens:
            res = client.post("/api/auth/login", json={"username": user})
            tokens[user] = res.json()["token"]
        return tokens[user]

    for case in cases:
        case_ok = True
        details = []
        for step in case["steps"]:
            user = step.get("user", case.get("user"))
            headers = {"Authorization": f"Bearer {token_for(user)}"} if user else {}
            path = render(step["path"], ctx)
            body = render(step.get("body"), ctx) if "body" in step else None
            res = client.request(step["method"], path, headers=headers, json=body)
            expect = step["expect"]
            ok = res.status_code == expect
            details.append(f"{step['method']} {path} -> {res.status_code}（期望 {expect}）")
            if not ok:
                case_ok = False
                details.append(f"响应：{res.text[:200]}")
                break
            try:
                payload = res.json()
            except ValueError:
                payload = None
            for assertion in step.get("check", []):
                passed, info = check(assertion, payload, res.text)
                details.append(("PASS " if passed else "FAIL ") + info)
                if not passed:
                    case_ok = False
            for key, json_path in step.get("save", {}).items():
                ctx[key] = get_path(payload, json_path)
        results.append({"id": case["id"], "layer": case["layer"], "desc": case["desc"],
                        "ok": case_ok, "details": details})
        print(("PASS " if case_ok else "FAIL ") + f"{case['id']} {case['desc']}")

    passed = sum(1 for r in results if r["ok"])
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(results), "passed": passed, "failed": len(results) - passed,
        "note": "接口层模拟验证，不代表真实客户验收或生产上线。",
        "cases": results,
    }
    out = ROOT / "harness" / "report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{passed}/{len(results)} 通过，报告写入 {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
