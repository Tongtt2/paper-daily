const state = { index: null, date: null, day: null, mode: "relevant", tag: null, q: "" };
const $ = (s) => document.querySelector(s);

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const md = (s) => DOMPurify.sanitize(marked.parse(s || ""));
const scoreCls = (s) => (s >= 7.5 ? "hi" : s >= 5 ? "mid" : "lo");
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");

async function getJSON(url) {
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  return { d: h.get("d"), p: h.get("p") };
}
function setHash(d, p) {
  const h = new URLSearchParams();
  if (d) h.set("d", d);
  if (p) h.set("p", p);
  history.replaceState(null, "", "#" + h.toString());
}

async function init() {
  try {
    state.index = await getJSON("data/index.json");
  } catch {
    $("#list").innerHTML = `<div class="empty">还没有数据。等待 GitHub Actions 首次运行，或在本地执行 <code>python -m paperdaily.main</code>。</div>`;
    return;
  }
  const idx = state.index;
  document.title = idx.title;
  $("#site-title").textContent = idx.title;
  $("#updated").textContent = "更新于 " + (idx.updated || "").replace("T", " ").slice(0, 16);

  $("#date-list").innerHTML = idx.days.map((d) =>
    `<li data-date="${esc(d.date)}"><span>${esc(d.date)}</span><span class="n">${d.relevant}/${d.total}</span></li>`).join("");
  $("#date-select").innerHTML = idx.days.map((d) =>
    `<option value="${esc(d.date)}">${esc(d.date)}（相关 ${d.relevant}）</option>`).join("");
  $("#date-list").onclick = (e) => { const li = e.target.closest("li"); if (li) loadDay(li.dataset.date); };
  $("#date-select").onchange = (e) => loadDay(e.target.value);

  $("#tags").innerHTML = (idx.tags || []).map((t) => `<span class="chip" data-tag="${esc(t)}">${esc(t)}</span>`).join("");
  $("#tags").onclick = (e) => {
    const c = e.target.closest(".chip"); if (!c) return;
    state.tag = state.tag === c.dataset.tag ? null : c.dataset.tag;
    render();
  };
  $("#mode").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    state.mode = b.dataset.mode; render();
  };
  $("#search").oninput = (e) => { state.q = e.target.value.trim().toLowerCase(); render(); };
  $("#reader-close").onclick = closeReader;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeReader(); });

  const { d, p } = readHash();
  const first = idx.days.find((x) => x.date === d) || idx.days[0];
  if (!first) { $("#list").innerHTML = `<div class="empty">暂无数据</div>`; return; }
  await loadDay(first.date);
  if (p) openReader(p);
}

async function loadDay(date) {
  state.date = date;
  setHash(date);
  document.querySelectorAll("#date-list li").forEach((li) => li.classList.toggle("on", li.dataset.date === date));
  $("#date-select").value = date;
  $("#list").innerHTML = `<div class="empty">加载中…</div>`;
  try {
    state.day = await getJSON(`data/daily/${date}.json`);
  } catch (e) {
    $("#list").innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`;
    return;
  }
  render();
}

function filtered() {
  let ps = state.day?.papers || [];
  if (state.mode === "deep") ps = ps.filter((p) => p.deep_read);
  if (state.mode === "relevant") ps = ps.filter((p) => p.relevant);
  if (state.tag) ps = ps.filter((p) => (p.tags || []).includes(state.tag));
  if (state.q) ps = ps.filter((p) =>
    [p.title, p.abstract, p.tldr, (p.authors || []).join(" "), p.venue].join(" ").toLowerCase().includes(state.q));
  return ps;
}

function render() {
  document.querySelectorAll("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.mode === state.mode));
  document.querySelectorAll("#tags .chip").forEach((c) => c.classList.toggle("on", c.dataset.tag === state.tag));
  const all = state.day?.papers || [];
  const ps = filtered();
  $("#stats").textContent = `${state.date}：共筛选 ${all.length} 篇，相关 ${all.filter((p) => p.relevant).length} 篇，` +
    `精读 ${all.filter((p) => p.deep_read).length} 篇 · 当前显示 ${ps.length} 篇`;
  if (!ps.length) {
    $("#list").innerHTML = `<div class="empty">这个筛选条件下没有论文${state.mode !== "all" ? "，试试「全部」" : ""}</div>`;
    return;
  }
  $("#list").innerHTML = ps.map(card).join("");
  $("#list").querySelectorAll("[data-act]").forEach((b) => b.onclick = () => {
    const id = b.closest(".card").dataset.id;
    if (b.dataset.act === "read") openReader(id);
    if (b.dataset.act === "abs") b.closest(".card").querySelector(".abstract").toggleAttribute("hidden");
  });
}

function authorsShort(a) {
  if (!a || !a.length) return "";
  return a.length > 4 ? a.slice(0, 3).join(", ") + " 等" : a.join(", ");
}

function card(p) {
  const url = safeUrl(p.url), pdf = safeUrl(p.pdf_url);
  return `<div class="card" data-id="${esc(p.id)}">
    <div class="card-head">
      <div class="score ${scoreCls(p.score)}" title="相关度评分">${Number(p.score).toFixed(1)}</div>
      <div>
        <h3>${url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(p.title)}</a>` : esc(p.title)}</h3>
        <div class="meta">${esc(p.venue)} · ${esc(p.published)} · ${esc(authorsShort(p.authors))}</div>
        ${(p.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}
      </div>
    </div>
    ${p.tldr ? `<div class="tldr">${esc(p.tldr)}</div>` : ""}
    ${p.reason ? `<div class="reason"><b>筛选理由：</b>${esc(p.reason)}</div>` : ""}
    <div class="actions">
      ${p.deep_read ? `<button class="btn primary" data-act="read">📖 精读${p.fulltext_used ? "（全文）" : "（仅摘要）"}</button>` : ""}
      ${p.abstract ? `<button class="btn" data-act="abs">摘要</button>` : ""}
      ${url ? `<a class="btn" href="${esc(url)}" target="_blank" rel="noopener">原文</a>` : ""}
      ${pdf ? `<a class="btn" href="${esc(pdf)}" target="_blank" rel="noopener">PDF</a>` : ""}
    </div>
    <div class="abstract" hidden>${esc(p.abstract)}</div>
  </div>`;
}

function openReader(id) {
  const p = (state.day?.papers || []).find((x) => x.id === id);
  if (!p || !p.deep_read) return;
  const url = safeUrl(p.url), pdf = safeUrl(p.pdf_url);
  $("#reader-links").innerHTML =
    (url ? `<a class="btn" href="${esc(url)}" target="_blank" rel="noopener">原文</a>` : "") +
    (pdf ? `<a class="btn" href="${esc(pdf)}" target="_blank" rel="noopener">PDF</a>` : "");
  $("#reader-body").innerHTML =
    `<h1>${esc(p.title)}</h1>
     <div class="paper-meta">${esc(p.venue)} · ${esc(p.published)} · 评分 ${Number(p.score).toFixed(1)}<br>${esc((p.authors || []).join(", "))}</div>` +
    md(p.deep_read);
  $("#reader").hidden = false;
  $("#reader").scrollTop = 0;
  document.body.style.overflow = "hidden";
  setHash(state.date, id);
}

function closeReader() {
  if ($("#reader").hidden) return;
  $("#reader").hidden = true;
  document.body.style.overflow = "";
  setHash(state.date);
}

init();
