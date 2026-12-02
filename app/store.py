"""SQLite 数据层：种子数据、就诊记录、交接单、随访任务与审计日志。

课程模拟数据：患者、机构、指标均为虚构，仅用于训练与演示。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "app.db"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class Store:
    """轻量数据访问层，每次操作使用独立连接，便于测试与并发。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.path = str(db_path or DEFAULT_DB)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.init()

    # ---------- 基础 ----------
    def conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init(self) -> None:
        with self.conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS users(
                    username TEXT PRIMARY KEY, name TEXT, role TEXT, token TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS patients(
                    mrn TEXT PRIMARY KEY, name_masked TEXT, gender TEXT, age INTEGER, phone_masked TEXT
                );
                CREATE TABLE IF NOT EXISTS visits(
                    id TEXT PRIMARY KEY, mrn TEXT, site TEXT, department TEXT, doctor TEXT,
                    visit_time TEXT, chief_complaint TEXT, diagnoses TEXT, vitals TEXT,
                    medications TEXT, previous_medications TEXT, orders TEXT, plan_text TEXT,
                    recent_visit_30d INTEGER, status TEXT
                );
                CREATE TABLE IF NOT EXISTS handovers(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, visit_id TEXT, version INTEGER,
                    status TEXT, risk_level TEXT, summary TEXT, diagnoses TEXT, med_changes TEXT,
                    followup_due TEXT, cautions TEXT, sources TEXT, safety_note TEXT,
                    created_by TEXT, created_at TEXT, confirmed_by TEXT, confirmed_at TEXT,
                    reject_reason TEXT, UNIQUE(visit_id, version)
                );
                CREATE TABLE IF NOT EXISTS tasks(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, handover_id INTEGER, visit_id TEXT,
                    assignee TEXT, due_at TEXT, status TEXT, priority TEXT, notes TEXT,
                    created_at TEXT, updated_at TEXT, updated_by TEXT
                );
                CREATE TABLE IF NOT EXISTS audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, role TEXT,
                    action TEXT, object_type TEXT, object_id TEXT, detail TEXT
                );
                CREATE TABLE IF NOT EXISTS kb(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, section TEXT,
                    content TEXT, tags TEXT
                );
                """
            )
            if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                self._seed(c)

    def _seed(self, c: sqlite3.Connection) -> None:
        users = [
            ("admin", "王管理员", "admin", "tok-admin"),
            ("doctor", "周岚", "doctor", "tok-doctor"),
            ("nurse", "顾晓", "nurse", "tok-nurse"),
            ("followup", "随访员小李", "followup", "tok-followup"),
            ("auditor", "韩梅", "auditor", "tok-auditor"),
        ]
        c.executemany("INSERT INTO users VALUES (?,?,?,?)", users)

        patients = [
            ("MRN-2026-0917", "王**", "男", 64, "138****0123"),
            ("MRN-2026-1032", "李**", "女", 72, "139****0456"),
            ("MRN-2026-1188", "张**", "男", 58, "137****0789"),
            ("MRN-2026-1256", "陈**", "女", 66, "136****0321"),
            ("MRN-2026-1310", "刘**", "男", 45, "135****0654"),
            ("MRN-2026-1377", "赵**", "女", 70, "134****0987"),
            ("MRN-2026-1421", "周**", "女", 33, "133****0112"),
        ]
        c.executemany("INSERT INTO patients VALUES (?,?,?,?,?)", patients)

        visits = [
            {
                "id": "V-20261110-01", "mrn": "MRN-2026-0917", "site": "中心站", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-10T10:40:00",
                "chief_complaint": "头晕、血压控制不佳",
                "diagnoses": ["高血压2级", "2型糖尿病"],
                "vitals": {"血压": "158/96 mmHg", "心率": "78 次/分", "空腹血糖": "7.8 mmol/L"},
                "medications": [
                    {"name": "氨氯地平", "dose": "10mg", "freq": "每日一次"},
                    {"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"},
                ],
                "previous_medications": [
                    {"name": "氨氯地平", "dose": "5mg", "freq": "每日一次"},
                    {"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"},
                ],
                "orders": ["2周后复查血压与空腹血糖"],
                "plan_text": "继续二甲双胍；氨氯地平调整为10mg每日一次；2周后复查血压与空腹血糖；如出现头晕加重、胸闷及时就诊。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261111-02", "mrn": "MRN-2026-1032", "site": "社区站A", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-11T09:10:00",
                "chief_complaint": "咳嗽、咳痰5天",
                "diagnoses": ["社区获得性肺炎"],
                "vitals": {"血压": "132/84 mmHg", "体温": "38.1 ℃"},
                "medications": [{"name": "阿莫西林克拉维酸钾", "dose": "0.625g", "freq": "每日三次"}],
                "previous_medications": [],
                "orders": ["3天后电话随访", "如发热不退转诊"],
                "plan_text": "口服抗生素7天；3天后电话随访；若发热不退或气促加重转诊上级医院。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261112-03", "mrn": "MRN-2026-1188", "site": "中心站", "department": "内分泌门诊",
                "doctor": "周岚", "visit_time": "2026-11-12T14:20:00",
                "chief_complaint": "乏力1月",
                "diagnoses": ["2型糖尿病", "高脂血症"],
                "vitals": {"血压": "128/80 mmHg", "空腹血糖": "6.4 mmol/L"},
                "medications": [
                    {"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"},
                    {"name": "阿托伐他汀", "dose": "20mg", "freq": "每晚一次"},
                ],
                "previous_medications": [{"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"}],
                "orders": ["1个月后复查血脂与糖化血红蛋白"],
                "plan_text": "继续二甲双胍；加用阿托伐他汀20mg每晚一次；1个月后复查血脂与糖化血红蛋白。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261113-04", "mrn": "MRN-2026-1256", "site": "社区站B", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-13T08:50:00",
                "chief_complaint": "血压升高伴头胀",
                "diagnoses": ["高血压3级"],
                "vitals": {"血压": "172/104 mmHg", "心率": "86 次/分"},
                "medications": [{"name": "缬沙坦", "dose": "80mg", "freq": "每日一次"}],
                "previous_medications": [{"name": "缬沙坦", "dose": "80mg", "freq": "每日一次"}],
                "orders": ["2周后复诊", "每日家庭血压监测"],
                "plan_text": "维持缬沙坦80mg每日一次；每日家庭血压监测；2周后复诊；如血压≥180/110或胸痛立即转诊。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261114-05", "mrn": "MRN-2026-0917", "site": "中心站", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-14T09:05:00",
                "chief_complaint": "头晕复诊",
                "diagnoses": ["高血压2级", "2型糖尿病"],
                "vitals": {"血压": "158/96 mmHg", "心率": "80 次/分"},
                "medications": [
                    {"name": "氨氯地平", "dose": "10mg", "freq": "每日一次"},
                    {"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"},
                ],
                "previous_medications": [
                    {"name": "氨氯地平", "dose": "10mg", "freq": "每日一次"},
                    {"name": "二甲双胍", "dose": "0.5g", "freq": "每日两次"},
                ],
                "orders": ["1周后复诊", "记录头晕发作时间"],
                "plan_text": "维持氨氯地平10mg每日一次；1周后复诊；记录头晕发作时间与血压。",
                "recent_visit_30d": 1, "status": "待生成交接",
            },
            {
                "id": "V-20261115-06", "mrn": "MRN-2026-1310", "site": "中心站", "department": "全科门诊",
                "doctor": "李医生", "visit_time": "2026-11-15T11:30:00",
                "chief_complaint": "腹泻2天",
                "diagnoses": ["急性胃肠炎"],
                "vitals": {"血压": "118/76 mmHg", "体温": "37.6 ℃"},
                "medications": [{"name": "口服补液盐", "dose": "1袋", "freq": "按需"}],
                "previous_medications": [],
                "orders": ["2天后电话随访"],
                "plan_text": "清淡饮食；口服补液盐；2天后电话随访；症状加重及时就诊。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261116-07", "mrn": "MRN-2026-1377", "site": "社区站A", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-16T15:10:00",
                "chief_complaint": "双膝疼痛加重",
                "diagnoses": ["骨关节炎", "高血压2级"],
                "vitals": {"血压": "140/86 mmHg"},
                "medications": [
                    {"name": "塞来昔布", "dose": "200mg", "freq": "每日一次"},
                    {"name": "氨氯地平", "dose": "5mg", "freq": "每日一次"},
                ],
                "previous_medications": [{"name": "氨氯地平", "dose": "5mg", "freq": "每日一次"}],
                "orders": ["2周后复诊"],
                "plan_text": "加用塞来昔布200mg每日一次，餐后服用；2周后复诊评估疼痛与血压。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
            {
                "id": "V-20261117-08", "mrn": "MRN-2026-1421", "site": "社区站B", "department": "全科门诊",
                "doctor": "周岚", "visit_time": "2026-11-17T10:00:00",
                "chief_complaint": "咽痛3天",
                "diagnoses": ["急性上呼吸道感染"],
                "vitals": {"血压": "120/80 mmHg", "体温": "37.2 ℃"},
                "medications": [{"name": "对乙酰氨基酚", "dose": "0.5g", "freq": "必要时"}],
                "previous_medications": [],
                "orders": [],
                "plan_text": "多饮水休息；对乙酰氨基酚必要时服用；3天不缓解复诊。",
                "recent_visit_30d": 0, "status": "待生成交接",
            },
        ]
        c.executemany(
            """INSERT INTO visits VALUES (:id,:mrn,:site,:department,:doctor,:visit_time,
               :chief_complaint,:diagnoses,:vitals,:medications,:previous_medications,
               :orders,:plan_text,:recent_visit_30d,:status)""",
            [
                {
                    **v,
                    "diagnoses": _j(v["diagnoses"]),
                    "vitals": _j(v["vitals"]),
                    "medications": _j(v["medications"]),
                    "previous_medications": _j(v["previous_medications"]),
                    "orders": _j(v["orders"]),
                }
                for v in visits
            ],
        )

        kb = [
            ("高血压随访要点", "家庭血压与复诊", "建议患者每日固定时间测量家庭血压并记录；复诊时携带记录。出现血压≥180/110 mmHg、胸痛、呼吸困难、意识改变时立即转诊。", ["高血压"]),
            ("2型糖尿病随访要点", "血糖监测与足部检查", "按医嘱监测空腹或餐后血糖；每3个月复查糖化血红蛋白；每日检查足部皮肤，出现破溃、红肿及时就诊。低血糖（出汗、心慌、手抖）时及时进食并联系医生。", ["2型糖尿病", "糖尿病"]),
            ("用药变更交接规范", "交接单必填项", "用药变更必须写明药名、旧剂量、新剂量、频次、生效时间、确认医生与原始记录位置；交接单只复述医生已记录内容，不得自行给出剂量调整建议。", ["用药", "交接", "通用"]),
            ("隐私与数据红线", "脱敏与导出", "患者姓名、身份证号、手机号不得出现在导出文件与模型输入中，统一使用 MRN 编号；审计日志保留操作人、时间、对象与动作，不得覆盖删除。", ["隐私", "合规", "通用"]),
            ("复诊与转诊规则", "高危与转诊指征", "高危患者应在2周内复诊；出现病情加重、治疗无效或超出基层处理能力的表现时转诊上级医院，并在交接单中写明转诊原因与接收人。", ["复诊", "转诊", "通用"]),
        ]
        c.executemany("INSERT INTO kb(title,section,content,tags) VALUES (?,?,?,?)",
                      [(t, s, ct, _j(tags)) for t, s, ct, tags in kb])

        self._audit(c, "system", "system", "seed", "database", "-", "载入课程模拟数据")

    # ---------- 用户 ----------
    @staticmethod
    def _user(row: sqlite3.Row | None) -> dict | None:
        if not row:
            return None
        return {"username": row["username"], "name": row["name"], "role": row["role"], "token": row["token"]}

    def login(self, username: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            return self._user(row)

    def user_by_token(self, token: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM users WHERE token=?", (token,)).fetchone()
            return self._user(row)

    # ---------- 就诊 ----------
    @staticmethod
    def _visit(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "mrn": row["mrn"], "site": row["site"], "department": row["department"],
            "doctor": row["doctor"], "visit_time": row["visit_time"],
            "chief_complaint": row["chief_complaint"],
            "diagnoses": _load(row["diagnoses"], []), "vitals": _load(row["vitals"], {}),
            "medications": _load(row["medications"], []),
            "previous_medications": _load(row["previous_medications"], []),
            "orders": _load(row["orders"], []), "plan_text": row["plan_text"],
            "recent_visit_30d": bool(row["recent_visit_30d"]), "status": row["status"],
        }

    def list_visits(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM visits"
        args: tuple = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        sql += " ORDER BY visit_time DESC"
        with self.conn() as c:
            return [self._visit(r) for r in c.execute(sql, args).fetchall()]

    def get_visit(self, visit_id: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM visits WHERE id=?", (visit_id,)).fetchone()
            return self._visit(row) if row else None

    def get_patient(self, mrn: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM patients WHERE mrn=?", (mrn,)).fetchone()
            if not row:
                return None
            return {"mrn": row["mrn"], "name_masked": row["name_masked"],
                    "gender": row["gender"], "age": row["age"], "phone_masked": row["phone_masked"]}

    def set_visit_status(self, visit_id: str, status: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE visits SET status=? WHERE id=?", (status, visit_id))

    # ---------- 交接单 ----------
    @staticmethod
    def _handover(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "visit_id": row["visit_id"], "version": row["version"],
            "status": row["status"], "risk_level": row["risk_level"], "summary": row["summary"],
            "diagnoses": _load(row["diagnoses"], []), "med_changes": _load(row["med_changes"], []),
            "followup_due": row["followup_due"], "cautions": _load(row["cautions"], []),
            "sources": _load(row["sources"], []), "safety_note": row["safety_note"],
            "created_by": row["created_by"], "created_at": row["created_at"],
            "confirmed_by": row["confirmed_by"], "confirmed_at": row["confirmed_at"],
            "reject_reason": row["reject_reason"],
        }

    def active_handover(self, visit_id: str) -> dict | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM handovers WHERE visit_id=? AND status IN ('draft','confirmed') ORDER BY version DESC LIMIT 1",
                (visit_id,),
            ).fetchone()
            return self._handover(row) if row else None

    def create_handover(self, visit_id: str, data: dict, actor: str) -> dict:
        with self.conn() as c:
            version = c.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM handovers WHERE visit_id=?", (visit_id,)
            ).fetchone()[0]
            cur = c.execute(
                """INSERT INTO handovers(visit_id,version,status,risk_level,summary,diagnoses,
                   med_changes,followup_due,cautions,sources,safety_note,created_by,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (visit_id, version, "draft", data["risk_level"], data["summary"],
                 _j(data["diagnoses"]), _j(data["med_changes"]), data["followup_due"],
                 _j(data["cautions"]), _j(data["sources"]), data["safety_note"], actor, _now()),
            )
            hid = cur.lastrowid
            c.execute("UPDATE visits SET status='已生成交接' WHERE id=?", (visit_id,))
            row = c.execute("SELECT * FROM handovers WHERE id=?", (hid,)).fetchone()
            return self._handover(row)

    def get_handover(self, handover_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM handovers WHERE id=?", (handover_id,)).fetchone()
            return self._handover(row) if row else None

    def list_handovers(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM handovers ORDER BY id DESC").fetchall()
            return [self._handover(r) for r in rows]

    def confirm_handover(self, handover_id: int, actor: str) -> dict | None:
        with self.conn() as c:
            cur = c.execute(
                "UPDATE handovers SET status='confirmed', confirmed_by=?, confirmed_at=? WHERE id=? AND status='draft'",
                (actor, _now(), handover_id),
            )
            if cur.rowcount == 0:
                return None
            row = c.execute("SELECT * FROM handovers WHERE id=?", (handover_id,)).fetchone()
            c.execute("UPDATE visits SET status='已确认交接' WHERE id=?", (row["visit_id"],))
            return self._handover(row)

    def reject_handover(self, handover_id: int, actor: str, reason: str) -> dict | None:
        with self.conn() as c:
            cur = c.execute(
                "UPDATE handovers SET status='rejected', confirmed_by=?, confirmed_at=?, reject_reason=? "
                "WHERE id=? AND status='draft'",
                (actor, _now(), reason, handover_id),
            )
            if cur.rowcount == 0:
                return None
            row = c.execute("SELECT * FROM handovers WHERE id=?", (handover_id,)).fetchone()
            c.execute("UPDATE visits SET status='待生成交接' WHERE id=?", (row["visit_id"],))
            return self._handover(row)

    # ---------- 任务 ----------
    @staticmethod
    def _task(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "handover_id": row["handover_id"], "visit_id": row["visit_id"],
            "assignee": row["assignee"], "due_at": row["due_at"], "status": row["status"],
            "priority": row["priority"], "notes": row["notes"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "updated_by": row["updated_by"],
        }

    def create_task(self, handover: dict, assignee: str, due_at: str, actor: str) -> dict:
        with self.conn() as c:
            now = _now()
            cur = c.execute(
                """INSERT INTO tasks(handover_id,visit_id,assignee,due_at,status,priority,notes,
                   created_at,updated_at,updated_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (handover["id"], handover["visit_id"], assignee, due_at, "待随访",
                 handover["risk_level"], "由交接单确认自动生成", now, now, actor),
            )
            row = c.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()
            return self._task(row)

    def list_tasks(self, assignee: str | None = None) -> list[dict]:
        sql = "SELECT * FROM tasks"
        args: tuple = ()
        if assignee:
            sql += " WHERE assignee=?"
            args = (assignee,)
        sql += " ORDER BY due_at ASC, id ASC"
        with self.conn() as c:
            return [self._task(r) for r in c.execute(sql, args).fetchall()]

    def get_task(self, task_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._task(row) if row else None

    def update_task(self, task_id: int, status: str, notes: str, actor: str) -> dict | None:
        with self.conn() as c:
            cur = c.execute(
                "UPDATE tasks SET status=?, notes=COALESCE(?,notes), updated_at=?, updated_by=? WHERE id=?",
                (status, notes, _now(), actor, task_id),
            )
            if cur.rowcount == 0:
                return None
            row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._task(row)

    # ---------- 审计 ----------
    def _audit(self, c: sqlite3.Connection, actor: str, role: str, action: str,
               object_type: str, object_id: str | int, detail: str) -> None:
        c.execute(
            "INSERT INTO audit(ts,actor,role,action,object_type,object_id,detail) VALUES (?,?,?,?,?,?,?)",
            (_now(), actor, role, action, object_type, str(object_id), detail),
        )

    def audit(self, actor: str, role: str, action: str, object_type: str,
              object_id: str | int, detail: str) -> None:
        with self.conn() as c:
            self._audit(c, actor, role, action, object_type, object_id, detail)

    def list_audit(self, limit: int = 100) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    # ---------- 指标 ----------
    def metrics(self) -> dict:
        with self.conn() as c:
            total_visits = c.execute("SELECT COUNT(*) FROM visits").fetchone()[0]
            confirmed = c.execute("SELECT COUNT(*) FROM handovers WHERE status='confirmed'").fetchone()[0]
            drafts = c.execute("SELECT COUNT(*) FROM handovers WHERE status='draft'").fetchone()[0]
            high = c.execute("SELECT COUNT(*) FROM handovers WHERE risk_level='high'").fetchone()[0]
            tasks = c.execute("SELECT status, COUNT(*) n FROM tasks GROUP BY status").fetchall()
            task_map = {r["status"]: r["n"] for r in tasks}
            total_tasks = sum(task_map.values())
            done = task_map.get("已完成", 0)
            with_fields = 0
            for row in c.execute("SELECT * FROM handovers WHERE status IN ('draft','confirmed')").fetchall():
                h = self._handover(row)
                if h["diagnoses"] and h["med_changes"] is not None and h["followup_due"] and h["cautions"] and h["sources"]:
                    with_fields += 1
            denom = confirmed + drafts
            return {
                "total_visits": total_visits,
                "drafts": drafts,
                "confirmed": confirmed,
                "high_risk": high,
                "open_tasks": total_tasks - done,
                "task_completion_rate": round(done / total_tasks * 100, 1) if total_tasks else 0.0,
                "field_completeness_rate": round(with_fields / denom * 100, 1) if denom else 0.0,
                "task_status": task_map,
                "simulated": True,
            }

    # ---------- 知识库 ----------
    def kb_all(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM kb").fetchall()
            return [{"id": r["id"], "title": r["title"], "section": r["section"],
                     "content": r["content"], "tags": _load(r["tags"], [])} for r in rows]

    def kb_search(self, query: str, limit: int = 3) -> list[dict]:
        import re
        clean = re.sub(r"[\s，。！？、；：,.!?;:]+", " ", query or "").strip()
        terms = [t for t in clean.split(" ") if len(t) >= 2]
        grams: list[str] = []
        for n in (4, 3, 2):
            grams.extend({clean[i:i + n] for i in range(max(0, len(clean) - n + 1)) if " " not in clean[i:i + n]})
        scored = []
        for doc in self.kb_all():
            text = doc["title"] + doc["section"] + doc["content"] + " ".join(doc["tags"])
            score = sum(len(t) - 1 for t in terms if t in text)
            score += sum(n for n in (4, 3, 2) for g in grams if len(g) == n and g in text)
            if score:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:limit]]
