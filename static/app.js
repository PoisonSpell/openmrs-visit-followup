const state = { token: localStorage.getItem("omrs_token") || "", user: null, tab: "visits" };

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));
const riskText = { high: "高风险", medium: "中风险", low: "低风险" };
const statusText = { draft: "待复核", confirmed: "已确认", rejected: "已退回" };
const canGenerate = () => ["doctor", "nurse", "admin"].includes(state.user?.role);
const canReview = () => ["nurse", "admin"].includes(state.user?.role);
const canUpdateTasks = () => ["nurse", "followup", "admin"].includes(state.user?.role);

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), 2600);
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...options, headers });
  let data = null;
  try { data = await res.json(); } catch (_) { /* ignore */ }
  if (!res.ok) {
    const detail = (data && data.detail) || `请求失败（${res.status}）`;
    if (res.status === 401) logout();
    throw new Error(detail);
  }
  return data;
}

function login(username) {
  return api("/api/auth/login", { method: "POST", body: JSON.stringify({ username }) })
    .then((data) => {
      state.token = data.token;
      state.user = data.user;
      localStorage.setItem("omrs_token", data.token);
      $("userChip").textContent = `${data.user.name} · ${data.role_name}`;
      $("userChip").classList.remove("hidden");
      $("loginBtn").textContent = "切换角色";
      $("loginHint").classList.add("hidden");
      applyRole();
      const first = firstTab();
      switchTab(first);
      loadLlmStatus();
      toast("登录成功");
    })
    .catch((e) => toast(e.message));
}

function logout() {
  state.token = "";
  state.user = null;
  localStorage.removeItem("omrs_token");
  $("userChip").classList.add("hidden");
  $("loginHint").classList.remove("hidden");
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
}

function firstTab() {
  const role = state.user?.role;
  if (role === "auditor") return "audit";
  if (role === "followup") return "tasks";
  return "visits";
}

function applyRole() {
  const role = state.user?.role;
  const allowed = {
    visits: ["doctor", "nurse", "admin"],
    handovers: ["doctor", "nurse", "admin", "auditor"],
    tasks: ["nurse", "followup", "admin", "auditor"],
    metrics: ["doctor", "nurse", "followup", "admin", "auditor"],
    audit: ["auditor", "admin"],
    qa: ["doctor", "nurse", "followup", "admin", "auditor"],
  };
  document.querySelectorAll("#tabs button").forEach((btn) => {
    const tab = btn.dataset.tab;
    btn.classList.toggle("hidden", !(allowed[tab] || []).includes(role));
  });
  $("llmLogPanel").classList.toggle("hidden", !["auditor", "admin"].includes(role));
}

function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  const panel = $(`tab-${tab}`);
  if (panel) panel.classList.remove("hidden");
  if (tab === "visits") loadVisits();
  if (tab === "handovers") loadHandovers();
  if (tab === "tasks") loadTasks();
  if (tab === "metrics") loadMetrics();
  if (tab === "audit") loadAudit();
  if (tab === "qa") loadLlmLogs();
}

async function loadVisits() {
  try {
    const data = await api("/api/visits");
    const body = $("visitsBody");
    if (!data.items.length) { body.innerHTML = `<tr><td colspan="7" class="empty">暂无就诊记录</td></tr>`; return; }
    body.innerHTML = data.items.map((v) => `
      <tr>
        <td><b>${esc(v.id)}</b></td>
        <td>${esc(v.mrn)}</td>
        <td>${esc(v.visit_time.replace("T", " "))}</td>
        <td>${esc(v.site)} / ${esc(v.department)}</td>
        <td>${esc(v.diagnoses.join("、"))}</td>
        <td><span class="tag">${esc(v.status)}</span></td>
        <td>${canGenerate() ? `<button class="btn small" data-generate="${esc(v.id)}">生成交接单</button>` : ""}</td>
      </tr>`).join("");
    body.querySelectorAll("[data-generate]").forEach((b) =>
      b.addEventListener("click", () => generate(b.dataset.generate)));
  } catch (e) { toast(e.message); }
}

async function generate(visitId) {
  try {
    const data = await api(`/api/visits/${visitId}/handover`, { method: "POST" });
    toast(data.reused ? "该就诊已有交接单，已打开" : `已生成交接单 #${data.handover.id}`);
    switchTab("handovers");
  } catch (e) { toast(e.message); }
}

async function loadHandovers() {
  try {
    const data = await api("/api/handovers");
    const box = $("handoverList");
    if (!data.items.length) { box.innerHTML = `<div class="empty">暂无交接单。请先在“就诊记录”中生成。</div>`; return; }
    box.innerHTML = data.items.map((h) => {
      const meds = (h.med_changes || []).map((m) => `
        <tr><td>${esc(m.drug)}</td><td>${esc(m.change)}</td><td>${esc(m.from)}</td><td>${esc(m.to)}</td></tr>`).join("");
      const cautions = (h.cautions || []).map((c) =>
        `<li>${esc(c.text)} <span class="tag">${esc((c.sources || []).map((s) => `${s.doc} · ${s.section}`).join("；"))}</span></li>`).join("");
      const sources = (h.sources || []).map((s) => `<span>${esc(s.doc)} · ${esc(s.section)}</span>`).join("");
      const actions = (h.status === "draft" && canReview()) ? `
        <div class="actions">
          <button class="btn primary small" data-confirm="${h.id}">确认并生成随访任务</button>
          <button class="btn danger small" data-reject="${h.id}">退回修改</button>
        </div>` : "";
      return `
        <article class="card">
          <div class="card-head">
            <h3>交接单 #${h.id} · 就诊 ${esc(h.visit_id)} · v${h.version}</h3>
            <div><span class="badge ${h.risk_level}">${riskText[h.risk_level] || h.risk_level}</span>
            <span class="badge ${h.status}">${statusText[h.status] || h.status}</span></div>
          </div>
          <p>${esc(h.summary)}</p>
          <div class="meta">
            <span>复诊/随访日期：<b>${esc(h.followup_due)}</b></span>
            <span>生成人：${esc(h.created_by)} · ${esc(h.created_at.replace("T", " "))}</span>
            ${h.confirmed_by ? `<span>复核人：${esc(h.confirmed_by)}</span>` : ""}
            ${h.reject_reason ? `<span>退回原因：${esc(h.reject_reason)}</span>` : ""}
          </div>
          <table class="mini-table">
            <thead><tr><th>药品</th><th>变化</th><th>原方案</th><th>本次记录</th></tr></thead>
            <tbody>${meds || `<tr><td colspan="4" class="muted">本次未记录用药变更</td></tr>`}</tbody>
          </table>
          <ul class="muted" style="font-size:12px;line-height:1.8;margin:0 0 10px;padding-left:18px">${cautions}</ul>
          <div class="sources">来源：${sources || "无"}</div>
          <p class="muted" style="margin-top:8px">${esc(h.safety_note)}</p>
          ${actions}
        </article>`;
    }).join("");
    box.querySelectorAll("[data-confirm]").forEach((b) =>
      b.addEventListener("click", () => confirmHandover(Number(b.dataset.confirm))));
    box.querySelectorAll("[data-reject]").forEach((b) =>
      b.addEventListener("click", () => rejectHandover(Number(b.dataset.reject))));
  } catch (e) { toast(e.message); }
}

async function confirmHandover(id) {
  try {
    const data = await api(`/api/handovers/${id}/confirm`, {
      method: "POST", body: JSON.stringify({ assignee: "随访员小李" }),
    });
    toast(`已确认，生成随访任务 #${data.task.id}`);
    loadHandovers();
  } catch (e) { toast(e.message); }
}

async function rejectHandover(id) {
  const reason = prompt("请填写退回原因（会写入审计日志）：", "交接信息与就诊记录不一致");
  if (!reason) return;
  try {
    await api(`/api/handovers/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) });
    toast("已退回，等待重新生成");
    loadHandovers();
  } catch (e) { toast(e.message); }
}

const TRANSITIONS = {
  "待随访": ["已联系", "转人工"],
  "已联系": ["已完成", "转人工"],
  "转人工": ["已完成"],
  "已完成": [],
};
const COLUMNS = ["待随访", "已联系", "已完成", "转人工"];

async function loadTasks() {
  try {
    const data = await api("/api/tasks");
    const board = $("taskBoard");
    board.innerHTML = COLUMNS.map((col) => {
      const items = data.items.filter((t) => t.status === col);
      return `
        <div class="column">
          <h3>${col} <span class="tag">${items.length}</span></h3>
          ${items.length ? items.map((t) => `
            <div class="task">
              <b>${esc(t.visit_id)}</b>
              <div>负责人：${esc(t.assignee)}</div>
              <div>随访日期：${esc(t.due_at)}</div>
              <div>优先级：<span class="badge ${t.priority}">${riskText[t.priority] || t.priority}</span></div>
              ${t.notes ? `<div class="muted">${esc(t.notes)}</div>` : ""}
              <div class="row">
                ${canUpdateTasks() ? (TRANSITIONS[t.status] || []).map((next) =>
                  `<button class="btn small" data-task="${t.id}" data-next="${next}">${next}</button>`).join("") : ""}
              </div>
            </div>`).join("") : `<div class="empty">无任务</div>`}
        </div>`;
    }).join("");
    board.querySelectorAll("[data-task]").forEach((b) =>
      b.addEventListener("click", () => updateTask(Number(b.dataset.task), b.dataset.next)));
  } catch (e) { toast(e.message); }
}

async function updateTask(id, status) {
  let notes = "";
  if (status === "转人工") {
    notes = prompt("请填写转人工原因（会写入审计日志）：", "患者联系不上或信息不一致");
    if (notes === null) return;
  }
  try {
    await api(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify({ status, notes }) });
    toast(`任务 #${id} 已更新为「${status}」`);
    loadTasks();
  } catch (e) { toast(e.message); }
}

async function loadMetrics() {
  try {
    const m = await api("/api/metrics");
    const cards = [
      ["就诊记录", m.total_visits, "条"],
      ["已确认交接单", m.confirmed, "条"],
      ["待复核草稿", m.drafts, "条"],
      ["高风险患者", m.high_risk, "例"],
      ["未结随访任务", m.open_tasks, "条"],
      ["字段完整率", m.field_completeness_rate, "%"],
      ["任务完成率", m.task_completion_rate, "%"],
    ];
    $("metricCards").innerHTML = cards.map(([label, value, unit]) => `
      <div class="metric"><div class="label">${label}</div><div class="value">${value}<small style="font-size:12px"> ${unit}</small></div></div>`).join("");
  } catch (e) { toast(e.message); }
}

async function loadAudit() {
  try {
    const data = await api("/api/audit?limit=100");
    const body = $("auditBody");
    body.innerHTML = data.items.map((a) => `
      <tr>
        <td>${esc(a.ts.replace("T", " "))}</td><td>${esc(a.actor)}</td><td>${esc(a.role)}</td>
        <td>${esc(a.action)}</td><td>${esc(a.object_type)} #${esc(a.object_id)}</td><td>${esc(a.detail)}</td>
      </tr>`).join("") || `<tr><td colspan="6" class="empty">暂无日志</td></tr>`;
  } catch (e) { toast(e.message); }
}

async function askQuestion(event) {
  event.preventDefault();
  const question = $("qaInput").value.trim();
  if (!question) return;
  try {
    const data = await api("/api/qa", { method: "POST", body: JSON.stringify({ question }) });
    const sources = (data.sources || []).map((s) => `<span>${esc(s.doc)} · ${esc(s.section)}</span>`).join("");
    const llm = data.llm || {};
    const meta = llm.used
      ? `模型：${esc(llm.model || "-")} · 耗时 ${esc(llm.latency_ms)} ms · 请求编号 ${esc(llm.request_id)}${llm.guarded ? " · 输出命中红线，已替换为原文" : ""}`
      : `未调用模型：${esc(llm.reason || "未启用")}`;
    const box = $("qaAnswer");
    box.innerHTML = `
      ${data.escalated ? `<div class="escalated">已转人工</div>` : ""}
      <p>${esc(data.answer)}</p>
      <div class="sources">出处：${sources || "无"}</div>
      <div class="llm-meta">${meta}</div>`;
    box.classList.remove("hidden");
    if (["auditor", "admin"].includes(state.user?.role)) loadLlmLogs();
  } catch (e) { toast(e.message); }
}

async function loadLlmStatus() {
  try {
    const s = await api("/api/llm/status");
    $("llmChip").textContent = s.enabled ? `模型：${s.provider} · 真实调用` : "模型：未启用";
  } catch (_) { $("llmChip").textContent = "模型：未知"; }
}

async function loadLlmLogs() {
  if (!["auditor", "admin"].includes(state.user?.role)) return;
  try {
    const data = await api("/api/llm/logs?limit=10");
    const body = $("llmLogBody");
    body.innerHTML = data.items.map((l) => `
      <tr>
        <td>${esc(l.ts.replace("T", " "))}</td>
        <td>${esc(l.request_id)}</td>
        <td>${esc(l.model_returned || l.model)}</td>
        <td>${esc(l.latency_ms)} ms</td>
        <td>${l.ok ? "成功" : "失败"}</td>
        <td>${esc(l.question)}<br><span class="muted">${esc(l.answer_preview || l.error || "")}</span></td>
      </tr>`).join("") || `<tr><td colspan="6" class="empty">暂无调用记录</td></tr>`;
  } catch (_) { /* 非审计角色不展示 */ }
}

$("loginBtn").addEventListener("click", () => login($("roleSelect").value));
$("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (btn) switchTab(btn.dataset.tab);
});
$("refreshVisits").addEventListener("click", loadVisits);
$("refreshHandovers").addEventListener("click", loadHandovers);
$("refreshTasks").addEventListener("click", loadTasks);
$("refreshAudit").addEventListener("click", loadAudit);
$("qaForm").addEventListener("submit", askQuestion);

(async function init() {
  if (!state.token) return;
  try {
    state.user = await api("/api/me");
    $("userChip").textContent = `${state.user.name} · ${state.user.role_name}`;
    $("userChip").classList.remove("hidden");
    $("loginBtn").textContent = "切换角色";
    $("loginHint").classList.add("hidden");
    $("roleSelect").value = state.user.role;
    applyRole();
    switchTab(firstTab());
    loadLlmStatus();
  } catch (_) { logout(); }
})();
