const state = {
  questions: [],
  showAnswers: false,
  lastResult: null,
};

const typeOrder = ["single", "fill"];
const typeLabels = {
  single: "单选题",
  fill: "填空题",
  multi: "多选题",
  judge: "判断题",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function byId(id) {
  return document.getElementById(id);
}

async function apiGet(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`请求失败: ${response.status}`);
  }
  return response.json();
}

async function apiPost(url, data = {}) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `请求失败: ${response.status}`);
  }
  return response.json();
}

function groupByType(questions) {
  const grouped = {};
  for (const question of questions) {
    if (!grouped[question.type]) {
      grouped[question.type] = [];
    }
    grouped[question.type].push(question);
  }
  return grouped;
}

function renderSingleOptions(question) {
  return question.options
    .map((option, index) => {
      const letter = "ABCD"[index] ?? String.fromCharCode(65 + index);
      return `
        <label class="option-line">
          <input type="radio" name="q-${escapeHtml(question.qid)}" value="${letter}">
          <span>${letter}. ${escapeHtml(option)}</span>
        </label>
      `;
    })
    .join("");
}

function renderFillInputs(question) {
  const count = question.blank_count > 1 ? question.blank_count : 1;
  const items = [];
  for (let i = 0; i < count; i += 1) {
    items.push(`
      <div class="fill-line">
        <label>第 ${i + 1} 空：</label>
        <input class="fill-input" type="text" data-qid="${escapeHtml(question.qid)}" data-index="${i}">
      </div>
    `);
  }
  return items.join("");
}

function renderQuestionCard(question, displayIndex) {
  const optionsBlock =
    question.type === "single" ? renderSingleOptions(question) : renderFillInputs(question);

  const answerPanel = state.showAnswers
    ? `
      <div class="answer-panel">
        <div><strong>答案：</strong>${escapeHtml((question.answer || []).join(","))}</div>
        <div><strong>解析：</strong>${escapeHtml(question.analysis || "")}</div>
      </div>
    `
    : "";

  return `
    <article id="card-${escapeHtml(question.qid)}" class="question-card">
      <div class="question-head">${displayIndex}. ${escapeHtml(question.stem)}</div>
      <div>${optionsBlock}</div>
      <div class="question-meta">
        难度：${escapeHtml(question.difficulty)} ｜ 章节：${escapeHtml(question.chapter)}
      </div>
      ${answerPanel}
      <div id="result-${escapeHtml(question.qid)}" class="result-panel hidden"></div>
    </article>
  `;
}

function renderQuestions() {
  const root = byId("questionsRoot");
  const grouped = groupByType(state.questions);
  let html = "";
  let offset = 0;

  for (const type of typeOrder) {
    const list = grouped[type] || [];
    if (!list.length) continue;
    const cards = list
      .map((question, idx) => renderQuestionCard(question, offset + idx + 1))
      .join("");
    offset += list.length;
    html += `
      <section class="type-block">
        <h2 class="type-title">${escapeHtml(typeLabels[type] || type)}（${list.length}）</h2>
        ${cards}
      </section>
    `;
  }

  root.innerHTML = html || "<p>暂无题目。</p>";
}

function collectAnswers() {
  const answers = {};
  for (const question of state.questions) {
    if (question.type === "single") {
      const selected = document.querySelector(`input[name="q-${question.qid}"]:checked`);
      answers[question.qid] = selected ? selected.value : "";
      continue;
    }
    if (question.type === "fill") {
      const nodes = [...document.querySelectorAll(`input.fill-input[data-qid="${question.qid}"]`)];
      if (!nodes.length) {
        answers[question.qid] = "";
      } else if (nodes.length === 1) {
        answers[question.qid] = nodes[0].value;
      } else {
        answers[question.qid] = nodes.map((node) => node.value);
      }
    }
  }
  return answers;
}

function applyResult(items) {
  for (const item of items) {
    const panel = byId(`result-${item.qid}`);
    if (!panel) continue;
    const resultClass = item.correct ? "result-ok" : "result-bad";
    const resultText = item.correct ? "回答正确" : "回答错误";
    panel.classList.remove("hidden");
    panel.innerHTML = `
      <div class="${resultClass}">${resultText}</div>
      <div><strong>你的答案：</strong>${escapeHtml(item.user_answer || "未作答")}</div>
      <div><strong>正确答案：</strong>${escapeHtml(item.correct_answer || "")}</div>
      <div><strong>解析：</strong>${escapeHtml(item.analysis || "")}</div>
    `;
  }
}

function renderSummary(summary) {
  const accuracy = (summary.accuracy * 100).toFixed(2);
  byId("summary").innerHTML = `
    <strong>本次得分：</strong>${summary.correct} / ${summary.total}
    （正确率 ${accuracy}%）
  `;
}

function clearResultPanels() {
  for (const panel of document.querySelectorAll(".result-panel")) {
    panel.classList.add("hidden");
    panel.innerHTML = "";
  }
  byId("summary").innerHTML = "";
}

async function loadStats() {
  const stats = await apiGet("/api/stats");
  const byType = stats.by_type || {};
  byId("stats").innerHTML = `
    <div class="stats-grid">
      <div class="stats-card">
        <div class="label">题目总数</div>
        <div class="value">${stats.total_questions || 0}</div>
      </div>
      <div class="stats-card">
        <div class="label">单选题</div>
        <div class="value">${byType.single || 0}</div>
      </div>
      <div class="stats-card">
        <div class="label">填空题</div>
        <div class="value">${byType.fill || 0}</div>
      </div>
      <div class="stats-card">
        <div class="label">历史提交次数</div>
        <div class="value">${stats.attempts_count || 0}</div>
      </div>
      <div class="stats-card">
        <div class="label">平均正确率</div>
        <div class="value">${((stats.avg_accuracy || 0) * 100).toFixed(2)}%</div>
      </div>
      <div class="stats-card">
        <div class="label">错题本题数</div>
        <div class="value">${stats.wrong_book_count || 0}</div>
      </div>
    </div>
  `;
}

async function loadQuestions() {
  const include = state.showAnswers ? 1 : 0;
  const payload = await apiGet(`/api/questions?types=single,fill&include_answers=${include}`);
  state.questions = payload.questions || [];
  renderQuestions();
}

async function submitAnswers() {
  const answers = collectAnswers();
  const payload = await apiPost("/api/submit", { answers });
  state.lastResult = payload;
  renderSummary(payload.summary);
  applyResult(payload.items || []);
  await loadStats();
}

function redo() {
  for (const input of document.querySelectorAll("input[type='radio']")) {
    input.checked = false;
  }
  for (const input of document.querySelectorAll("input.fill-input")) {
    input.value = "";
  }
  clearResultPanels();
}

async function toggleAnswers() {
  state.showAnswers = !state.showAnswers;
  byId("answerBtn").textContent = state.showAnswers ? "隐藏答案" : "查看全部答案";
  await loadQuestions();
}

async function showWrongPanel() {
  const panel = byId("wrongPanel");
  panel.classList.remove("hidden");
  const payload = await apiGet("/api/wrong-questions");
  const list = payload.items || [];
  byId("wrongList").innerHTML = list.length
    ? list
        .map(
          (item) => `
      <article class="wrong-item">
        <div><strong>${escapeHtml(item.qid)}</strong> · ${escapeHtml(item.type_label)}</div>
        <div>${escapeHtml(item.stem)}</div>
        <div>累计错误：${item.wrong_count} 次，最近错误答案：${escapeHtml(item.last_wrong_answer || "未作答")}</div>
        <div><strong>正确答案：</strong>${escapeHtml((item.answer || []).join(","))}</div>
        <div><strong>解析：</strong>${escapeHtml(item.analysis || "")}</div>
      </article>
    `
        )
        .join("")
    : "<p>错题本为空。</p>";
}

async function clearWrongPanel() {
  await apiPost("/api/wrong-questions/clear", {});
  byId("wrongList").innerHTML = "<p>错题本已清空。</p>";
  await loadStats();
}

async function rebuildQuestionBank() {
  await apiPost("/api/rebuild", {});
  state.showAnswers = false;
  byId("answerBtn").textContent = "查看全部答案";
  await loadQuestions();
  await loadStats();
  clearResultPanels();
}

function bindEvents() {
  byId("submitBtn").addEventListener("click", submitAnswers);
  byId("redoBtn").addEventListener("click", redo);
  byId("answerBtn").addEventListener("click", toggleAnswers);
  byId("wrongBtn").addEventListener("click", showWrongPanel);
  byId("closeWrongBtn").addEventListener("click", () => {
    byId("wrongPanel").classList.add("hidden");
  });
  byId("clearWrongBtn").addEventListener("click", clearWrongPanel);
  byId("refreshBtn").addEventListener("click", rebuildQuestionBank);
  byId("exportBtn").addEventListener("click", () => {
    window.location.href = "/api/export/scores.csv";
  });
}

async function bootstrap() {
  if (window.location.protocol === "file:") {
    byId("summary").innerHTML = `
      <span class="result-bad">
        请不要直接双击打开 index.html。请先运行 Python 服务，再访问 http://127.0.0.1:8000
      </span>
    `;
    return;
  }
  bindEvents();
  await loadQuestions();
  await loadStats();
}

bootstrap().catch((error) => {
  byId("summary").innerHTML = `<span class="result-bad">加载失败：${escapeHtml(error.message)}</span>`;
});
