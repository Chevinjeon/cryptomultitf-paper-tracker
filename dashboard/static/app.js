"use strict";

const $ = (s, el = document) => el.querySelector(s);
const COLORS = { cmtf: "var(--series-1)", trendblend: "var(--series-2)", bench: "var(--bench)" };
const STRAT_NAMES = { cmtf: "CryptoMultiTF", trendblend: "Trend blend", coresat: "Core-satellite", adaptive: "Self-tuning CryptoMultiTF" };
let state = null;
// Served from GitHub Pages (not this Mac): read-only, data from status.json.
const STATIC = !["127.0.0.1", "localhost"].includes(location.hostname);
let feesMode = "after";

const money = (v) => "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = (v) => (v > 0 ? "+" : "") + v.toFixed(2) + "%";
const sign = (v) => (v > 0 ? "pos" : v < 0 ? "neg" : "");
// Date-only strings ("2027-06-21") are calendar dates: read them at local noon so
// they don't shift a day west of UTC.
const asDate = (iso) => new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? iso + "T12:00:00" : iso);
const fmtDate = (iso, opts = { month: "short", day: "numeric", year: "numeric" }) =>
  asDate(iso).toLocaleDateString("en-US", opts);
const fmtDateTime = (iso) =>
  new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  t.hidden = false;
  clearTimeout(t._h);
  t._h = setTimeout(() => (t.hidden = true), isErr ? 8000 : 4000);
}

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `Request failed (${r.status})`);
  return body;
}

async function withButton(btn, busyText, fn) {
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = busyText;
  try { await fn(); } finally { btn.disabled = false; btn.textContent = old; }
}

// ---------- load ----------

async function load() {
  try {
    state = await api(STATIC ? `status.json?t=${Date.now()}` : "/api/status");
    render();
    $("#sync-state").textContent = STATIC
      ? `Updated ${fmtDateTime(state.now)}`
      : state.sync_ok
      ? `Synced ${new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`
      : "Couldn't reach GitHub; showing the last synced data";
  } catch (e) {
    $("#sync-state").textContent = "Dashboard server isn't responding";
    toast(e.message, true);
  }
}

function render() {
  const accts = state.accounts.filter((a) => !a.empty);
  renderVerdict(accts);
  renderAccounts(state.accounts);
  renderEquity(accts);
  renderRuns();
  renderTrades(accts);
  renderStock(state.stock);
  $("#repo-link").href = state.repo_url;
  $("#btn-alert").hidden = STATIC;
  $("#btn-alert").disabled = !state.alerts_configured;
  $("#btn-alert").title = state.alerts_configured ? "" : "Add ntfy_topic to dashboard/local_config.json";
}

function renderVerdict(accts) {
  const ready = accts.filter((a) => a.ready);
  const review = accts.map((a) => a.review_date).sort()[0];
  const daysLeft = review ? Math.max(0, Math.ceil((asDate(review) - new Date()) / 86400000)) : null;
  $("#verdict-head").textContent = ready.length
    ? `${ready.map((a) => a.name).join(" and ")} passed every check.`
    : "Not ready for real money yet.";
  $("#verdict-sub").textContent = ready.length
    ? "Re-read the criteria, fix anything manual, then restart live trading at the original $6.50 budget."
    : `Paper results only count after six months and six round trips. The first decision can happen on ${fmtDate(review)}, and only if every check below has passed by then.`;
  $("#countdown-num").textContent = daysLeft ?? "–";
  $("#countdown-label").textContent = daysLeft === 1 ? "day until the earliest review" : "days until the earliest review";

  $("#readiness").innerHTML = accts.map((a) => `
    <div>
      <h3><span class="swatch" style="background:${COLORS[a.key]}"></span>${esc(a.name)}</h3>
      <ul class="crit">${a.criteria.map(critRow).join("")}</ul>
    </div>`).join("");
}

function critRow(c) {
  const [cls, icon, word] = c.ok ? ["ok", "✓", "Passed"] : c.manual ? ["no", "✕", "Not done"] : ["wait", "◷", "Not yet"];
  const bar = c.progress != null ? `<div class="bar" aria-hidden="true"><span style="width:${(c.progress * 100).toFixed(1)}%"></span></div>` : "";
  return `<li><span class="icon ${cls}" aria-label="${word}">${icon}</span>
    <span class="label">${esc(c.label)}</span><span class="detail">${word}: ${esc(c.detail)}</span>${bar}</li>`;
}

function renderAccounts(all) {
  $("#accounts").innerHTML = all.map((a) => {
    if (a.empty) return `<article class="account" style="--c:${COLORS[a.key]}"><h2>${esc(a.name)}</h2>
      <p class="blurb">${esc(a.blurb)}</p><div class="empty">No runs yet. The first update fills this in.</div></article>`;
    const holdings = a.holdings.filter((h) => h.qty > 0);
    return `<article class="account" style="--c:${COLORS[a.key]}">
      <h2>${esc(a.name)}</h2>
      <p class="blurb">${esc(a.blurb)}</p>
      <div class="figures">
        <div><span class="fig-val">${money(a.equity_after_fees)}</span><span class="fig-lab">value after fees</span></div>
        <div><span class="fig-val ${sign(a.return_after_fees)}">${pct(a.return_after_fees)}</span><span class="fig-lab">since ${fmtDate(a.started, { month: "short", day: "numeric" })}</span></div>
        <div><span class="fig-val ${sign(a.return_after_fees - a.return_bh)}">${(a.return_after_fees - a.return_bh >= 0 ? "+" : "") + (a.return_after_fees - a.return_bh).toFixed(2)} pts</span><span class="fig-lab">vs buy-and-hold (${pct(a.return_bh)})</span></div>
      </div>
      <ul class="signal">
        ${a.signals.map((s) => `<li><b>${s.symbol.split("/")[0]}</b> ${esc(s.text)}</li>`).join("")}
        <li><b>Holding</b> ${holdings.length ? holdings.map((h) => `${h.qty.toFixed(6)} ${h.symbol.split("/")[0]} (${money(h.value)})`).join(", ") : "Nothing. All cash."}</li>
      </ul>
    </article>`;
  }).join("");
}

// ---------- chart ----------

function lineChart(el, series, { height = 300 } = {}) {
  el.innerHTML = "";
  const pts = series.flatMap((s) => s.values);
  const times = [...new Set(series.flatMap((s) => s.values.map((p) => +new Date(p.t))))].sort((a, b) => a - b);
  if (times.length < 2 || Math.max(...series.map((s) => s.values.length)) < 2) {
    el.innerHTML = `<div class="empty">The chart starts once there are two updates.<br>The next one runs ${fmtDateTime(state.next_run)}.</div>`;
    return;
  }
  const W = Math.max(320, el.clientWidth || 800), H = height;
  const narrow = W < 560; // phones: drop end labels (the legend still names every line)
  const m = { l: 56, r: narrow ? 12 : 120, t: 12, b: 28 };
  const ys = pts.map((p) => p.v);
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.08 || hi * 0.01 || 1;
  lo -= pad; hi += pad;
  const t0 = times[0], t1 = times[times.length - 1];
  const x = (t) => m.l + ((t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const ticks = niceTicks(lo, hi, 5);
  const fmtTick = (v) => "$" + (Math.abs(v) >= 10000 ? (v / 1000).toFixed(0) + "k" : v.toLocaleString("en-US", { maximumFractionDigits: 0 }));
  const xt = [t0, t0 + (t1 - t0) / 2, t1];
  const spanDays = (t1 - t0) / 86400000;
  const xFmt = (t) => fmtDate(new Date(t).toISOString(), spanDays > 400 ? { month: "short", year: "numeric" } : { month: "short", day: "numeric" });

  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map((s) => s.name).join(", "))} over time">`;
  svg += `<g class="grid">${ticks.map((v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${ticks.map((v) => `<text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${fmtTick(v)}</text>`).join("")}`;
  svg += xt.map((t, i) => `<text x="${x(t)}" y="${H - 6}" text-anchor="${["start", "middle", "end"][i]}">${xFmt(t)}</text>`).join("") + `</g>`;
  const ends = [];
  for (const s of series) {
    const d = s.values.map((p, i) => `${i ? "L" : "M"}${x(+new Date(p.t)).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
    svg += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" ${s.dash ? 'stroke-dasharray="5 4"' : ""}/>`;
    const lp = s.values[s.values.length - 1];
    ends.push({ y: y(lp.v), text: `${s.name} ${fmtTick(lp.v)}` });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 15) ends[i].y = ends[i - 1].y + 15;
  if (!narrow) svg += ends.map((e) => `<text class="endlab" x="${W - m.r + 8}" y="${e.y + 4}">${esc(e.text)}</text>`).join("");
  svg += `<line class="xhair" y1="${m.t}" y2="${H - m.b}" x1="0" x2="0" visibility="hidden"/>`;
  svg += `<rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent" class="hit"/></svg>`;
  svg += `<div class="legend">${series.map((s) => `<span><i class="${s.dash ? "dash" : ""}" style="--c:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`;
  el.innerHTML = svg;

  const tip = document.createElement("div");
  tip.className = "tip"; tip.hidden = true; el.appendChild(tip);
  const xh = $(".xhair", el), hit = $(".hit", el), svgEl = $("svg", el);
  const move = (ev) => {
    const r = svgEl.getBoundingClientRect();
    const px = ((ev.clientX - r.left) / r.width) * W;
    const t = t0 + ((px - m.l) / (W - m.l - m.r)) * (t1 - t0);
    const near = times.reduce((a, b) => (Math.abs(b - t) < Math.abs(a - t) ? b : a));
    xh.setAttribute("x1", x(near)); xh.setAttribute("x2", x(near)); xh.setAttribute("visibility", "visible");
    const rows = series.map((s) => {
      const p = s.values.find((q) => +new Date(q.t) === near);
      return p ? `<div class="row"><i style="width:10px;height:2px;background:${s.color};display:inline-block"></i>${esc(s.name)}: <b>${money(p.v)}</b></div>` : "";
    }).join("");
    tip.innerHTML = `<div>${fmtDateTime(new Date(near).toISOString())}</div>${rows}`;
    tip.hidden = false;
    const left = (x(near) / W) * r.width;
    tip.style.left = Math.min(left + 12, r.width - tip.offsetWidth - 4) + "px";
    tip.style.top = "8px";
  };
  hit.addEventListener("pointermove", move);
  hit.addEventListener("pointerleave", () => { tip.hidden = true; xh.setAttribute("visibility", "hidden"); });
}

function niceTicks(lo, hi, n) {
  const step0 = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => s >= step0);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(+v.toFixed(6));
  return out;
}

function renderEquity(accts) {
  const key = feesMode === "after" ? "after_fees" : "paper";
  const series = accts.map((a) => ({
    name: a.name, color: COLORS[a.key], values: a.series.map((p) => ({ t: p.t, v: p[key] })),
  }));
  if (accts[0]) series.push({ name: "Buy-and-hold", color: COLORS.bench, dash: true, values: accts[0].series.map((p) => ({ t: p.t, v: p.bh })) });
  lineChart($("#equity-chart"), series);

  // The accounts update on different schedules, so join their points by time.
  const byTime = new Map();
  accts.forEach((a, k) => a.series.forEach((p) => {
    const r = byTime.get(p.t) || { t: p.t, vals: accts.map(() => null), bh: p.bh };
    r.vals[k] = p[key];
    byTime.set(p.t, r);
  }));
  const rows = [...byTime.values()].sort((a, b) => +new Date(a.t) - +new Date(b.t));
  $("#equity-table").innerHTML = `<table><thead><tr><th>Update</th>${accts.map((a) => `<th class="num">${esc(a.name)}</th>`).join("")}<th class="num">Buy-and-hold</th></tr></thead>
    <tbody>${rows.slice().reverse().map((r) => `<tr><td>${fmtDateTime(r.t)}</td>${r.vals.map((v) => `<td class="num">${v == null ? "" : money(v)}</td>`).join("")}<td class="num">${money(r.bh)}</td></tr>`).join("")}</tbody></table>`;
}

function renderRuns() {
  const running = (state.runs || []).some((r) => r.status !== "completed");
  const btn = $("#btn-run");
  btn.disabled = running;
  btn.textContent = running ? "Update running" : STATIC ? "Run an update on GitHub" : "Run an update now";
  btn.title = "Safe anytime: each 4-hour bar is only counted once, and missed bars are caught up.";
  $("#next-run").textContent = `Next automatic update: ${fmtDateTime(state.next_run)} (your time). Your laptop can be closed.`;
  if (!state.runs) {
    $("#runs").innerHTML = `<li><span class="error">Couldn't read GitHub runs. Is the gh command logged in?</span></li>`;
    return;
  }
  const label = (r) => r.status !== "completed" ? ["Running", "wait"] : r.conclusion === "success" ? ["Succeeded", "ok"] : ["Failed", "no"];
  $("#runs").innerHTML = state.runs.slice(0, 6).map((r) => {
    const [txt, cls] = label(r);
    return `<li><span>${fmtDateTime(r.createdAt)} <span class="muted">${r.event === "schedule" ? "scheduled" : "manual"}</span></span>
      <a class="st ${cls === "ok" ? "pos" : cls === "no" ? "neg" : ""}" href="${r.url}" target="_blank" rel="noopener">${txt}</a></li>`;
  }).join("") || `<li class="muted">No runs yet.</li>`;
}

function renderTrades(accts) {
  const trades = accts.flatMap((a) => a.trades.map((t) => ({ ...t, acct: a.name }))).sort((a, b) => b.time.localeCompare(a.time));
  $("#trades").innerHTML = trades.length
    ? `<table><thead><tr><th>When</th><th>Account</th><th>Trade</th><th class="num">Price</th><th class="num">Amount</th></tr></thead><tbody>
      ${trades.slice(0, 15).map((t) => `<tr><td>${fmtDate(t.time, { month: "short", day: "numeric" })}</td><td>${esc(t.acct)}</td>
        <td>${t.stop ? "Stop-loss sell" : t.side === "buy" ? "Buy" : "Sell"} ${t.symbol.split("/")[0]}</td>
        <td class="num">${money(t.price)}</td><td class="num">${money(t.notional)}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">No trades yet. Both accounts are waiting in cash for their trend signals to turn up, and your phone gets an alert when one does.</p>`;
}

// ---------- backtests ----------

function renderStock(s) {
  const el = $("#stock");
  el.hidden = !s;
  if (!s) return;
  const pts = (v) => v == null ? "n/a" : `${v > 0 ? "+" : ""}${v.toFixed(2)} pts`;
  $("#stock-figs").innerHTML = `
    <div><span class="fig-val">${money(s.equity)}</span><span class="fig-lab">account value</span></div>
    <div><span class="fig-val ${sign(s.return_pct)}">${pct(s.return_pct)}</span><span class="fig-lab">since ${fmtDate(s.start, { month: "short", day: "numeric" })}</span></div>
    <div><span class="fig-val ${sign(s.excess_pts)}">${pts(s.excess_pts)}</span><span class="fig-lab">vs SPY (${s.spy_pct == null ? "n/a" : pct(s.spy_pct)})</span></div>
    <div><span class="fig-val">${s.max_dd.toFixed(1)}%</span><span class="fig-lab">worst drop</span></div>`;
  lineChart($("#stock-chart"), [
    { name: "Stock system", color: COLORS.cmtf, values: s.series.map((p) => ({ t: p.t, v: p.equity })) },
    { name: "SPY", color: COLORS.bench, dash: true, values: s.series.filter((p) => p.spy != null).map((p) => ({ t: p.t, v: p.spy })) },
  ], { height: 220 });
  const L = s.latest;
  const sig = (v) => v ? `<span class="${v === "bullish" ? "pos" : v === "bearish" ? "neg" : "muted"}">${esc(v)}</span>` : `<span class="muted">n/a</span>`;
  $("#stock-signals-head").textContent = L ? `Latest signals (${fmtDate(L.date, { month: "short", day: "numeric" })}${L.dry ? ", practice run" : ""})` : "Latest signals";
  $("#stock-signals").innerHTML = L
    ? `<table><thead><tr><th>Stock</th><th>Buffett</th><th>Lynch</th><th>Technical</th><th>Decision</th></tr></thead><tbody>
      ${L.rows.map((r) => `<tr><td>${esc(r.ticker)}</td><td>${sig(r.Buffett)}</td><td>${sig(r.Lynch)}</td><td>${sig(r.Technical)}</td>
        <td>${r.action === "hold" || !r.quantity ? "Hold" : `${esc(r.action[0].toUpperCase() + r.action.slice(1))} ${r.quantity}`}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">No run yet. The first runs on the next weekday at 10 AM New York time.</p>`;
  $("#stock-runs").innerHTML = s.runs.length ? s.runs.slice(0, 6).map((r) => {
    const ok = r.status === "ok", closed = r.status === "market closed";
    const what = ok ? (r.orders ? esc(r.orders) : "No trades") : closed ? "Market closed" : esc((r.error || r.status).replace(/^[A-Za-z]+Error: /, ""));
    return `<li><span>${fmtDateTime(r.time)}</span><span class="${ok ? "pos" : closed ? "muted" : "neg"}">${what}</span></li>`;
  }).join("") : `<li class="muted">No paper runs yet.</li>`;
  $("#stock-note").textContent = `${s.snapshots} value snapshot${s.snapshots === 1 ? "" : "s"} so far. A run with any failed AI call places no orders. No go-live rules are written for this account yet.`;
}

async function runBacktest(ev) {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const body = { strategy: f.get("strategy"), start: f.get("start"), end: f.get("end"), fee_pct: +f.get("fee_pct") };
  const btn = $("#btn-bt"), out = $("#bt-result");
  await withButton(btn, "Running…", async () => {
    try {
      const { id } = await api("/api/backtest", { method: "POST", body: JSON.stringify(body) });
      const t0 = Date.now();
      for (;;) {
        out.innerHTML = `<p class="running">Running ${STRAT_NAMES[body.strategy]} from ${fmtDate(body.start)} to ${fmtDate(body.end)}… ${Math.round((Date.now() - t0) / 1000)}s</p>`;
        await new Promise((r) => setTimeout(r, 1500));
        const job = await api(`/api/backtest/${id}`);
        if (job.state === "done") { showResult(job.result); loadHistory(); toast("Backtest finished"); return; }
        if (job.state === "error") throw new Error(`The backtest failed: ${job.error}`);
      }
    } catch (e) {
      out.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    }
  });
}

function showResult(r) {
  const out = $("#bt-result");
  out.innerHTML = `
    <div class="bt-figs">
      <div><span class="fig-val ${sign(r.return_pct)}">${pct(r.return_pct)}</span><span class="fig-lab">${STRAT_NAMES[r.strategy]}</span></div>
      <div><span class="fig-val ${sign(r.bh_pct)}">${pct(r.bh_pct)}</span><span class="fig-lab">buy-and-hold</span></div>
      <div><span class="fig-val ${sign(r.excess_pts)}">${(r.excess_pts > 0 ? "+" : "") + r.excess_pts.toFixed(2)} pts</span><span class="fig-lab">difference</span></div>
      <div><span class="fig-val">${r.max_dd.toFixed(1)}%</span><span class="fig-lab">worst drop (hold: ${r.bh_max_dd.toFixed(1)}%)</span></div>
      <div><span class="fig-val">${r.sharpe ?? "n/a"}</span><span class="fig-lab">Sharpe ratio</span></div>
      <div><span class="fig-val">${r.orders}</span><span class="fig-lab">trades at ${r.fee_pct.toFixed(2)}% each</span></div>
    </div>
    <div id="bt-chart" class="chart"></div>
    ${r.choices ? `<details class="choices"><summary>Settings it picked (${r.choices.length - 1} switches)</summary>
      <p class="muted">Each month it switches to whichever of 54 settings made the most over the past year. Before 2019 there isn't a full year of history, so it uses the original settings. In the test written down beforehand, it failed: it chased last year's winner and fell behind the fixed version.</p>
      <table><thead><tr><th>From</th><th>Settings</th></tr></thead><tbody>
      ${r.choices.map((c) => `<tr><td>${fmtDate(c.from, { month: "short", year: "numeric" })}</td><td>${esc(c.params)}${c.original ? " (original)" : ""}</td></tr>`).join("")}
      </tbody></table></details>` : ""}`;
  lineChart($("#bt-chart"), [
    { name: STRAT_NAMES[r.strategy], color: r.strategy === "trendblend" ? COLORS.trendblend : COLORS.cmtf, values: r.series.map((p) => ({ t: p.t, v: p.strat })) },
    { name: "Buy-and-hold", color: COLORS.bench, dash: true, values: r.series.map((p) => ({ t: p.t, v: p.bh })) },
  ], { height: 240 });
}

async function loadHistory() {
  if (STATIC) return;
  const h = await api("/api/backtests").catch(() => []);
  $("#bt-history").innerHTML = h.length
    ? `<table><thead><tr><th>Strategy</th><th>Period</th><th class="num">Fee</th><th class="num">Return</th><th class="num">vs hold</th></tr></thead><tbody>
      ${h.slice(0, 10).map((r) => `<tr><td>${STRAT_NAMES[r.strategy]}</td><td>${fmtDate(r.start, { month: "short", year: "numeric" })} to ${fmtDate(r.end, { month: "short", year: "numeric" })}</td>
        <td class="num">${r.fee_pct.toFixed(2)}%</td><td class="num ${sign(r.return_pct)}">${pct(r.return_pct)}</td><td class="num ${sign(r.excess_pts)}">${(r.excess_pts > 0 ? "+" : "") + r.excess_pts.toFixed(2)}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">None yet. Pick a strategy and period above.</p>`;
}

// ---------- wiring ----------

$("#btn-sync").addEventListener("click", (e) => withButton(e.target, "Syncing…", async () => {
  if (STATIC) { await load(); toast("Refreshed"); return; }
  try { await api("/api/sync", { method: "POST" }); await load(); toast("Synced with GitHub"); } catch (err) { toast(err.message, true); }
}));
$("#btn-run").addEventListener("click", (e) => withButton(e.target, "Starting…", async () => {
  if (STATIC) { window.open(state.workflow_url, "_blank", "noopener"); toast("On GitHub, click Run workflow, then Run workflow again to confirm."); return; }
  try { await api("/api/run-paper", { method: "POST" }); toast("Today's update started on GitHub. It takes about a minute."); setTimeout(load, 5000); }
  catch (err) { toast(err.message, true); }
}));
$("#btn-alert").addEventListener("click", (e) => withButton(e.target, "Sending…", async () => {
  try { await api("/api/test-alert", { method: "POST" }); toast("Test alert sent. Check your phone."); } catch (err) { toast(err.message, true); }
}));
document.querySelectorAll(".seg-btn").forEach((b) => b.addEventListener("click", () => {
  feesMode = b.dataset.fees;
  document.querySelectorAll(".seg-btn").forEach((o) => o.setAttribute("aria-checked", String(o === b)));
  renderEquity(state.accounts.filter((a) => !a.empty));
}));
$("[data-table-toggle]").addEventListener("click", (e) => {
  const tbl = $("#equity-table"), chart = $("#equity-chart");
  tbl.hidden = !tbl.hidden; chart.hidden = !tbl.hidden ? true : false;
  e.target.textContent = tbl.hidden ? "Show as table" : "Show as chart";
});
document.querySelectorAll("[data-range]").forEach((c) => c.addEventListener("click", () => {
  const [s, e] = c.dataset.range.split(",");
  $("#bt-form [name=start]").value = s; $("#bt-form [name=end]").value = e;
}));
$("#bt-form").addEventListener("submit", runBacktest);
if (STATIC) {
  $("#btn-sync").textContent = "Refresh";
  $("#lab").innerHTML = `<div class="panel-head"><h2 id="lab-head">Backtest</h2></div>
    <p class="muted">Backtests need the price data and engine on your Mac, so they only run in the local dashboard. On your Mac, run <code>~/cryptomultitf-paper-tracker/dashboard/run.sh</code>.</p>
    <p class="muted">This page is read-only and refreshes after every update.</p>`;
}
window.addEventListener("resize", () => { clearTimeout(window._rz); window._rz = setTimeout(() => state && renderEquity(state.accounts.filter((a) => !a.empty)), 150); });
setInterval(load, 5 * 60 * 1000);
load();
loadHistory();
