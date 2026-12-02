// Reading view for a deliverable or a morning brief. Served under a CSP that
// only allows scripts from this origin; rendered markdown is also allowlisted
// tag by tag, because the text comes from agents that read the open web.
(async () => {
  const app = document.getElementById("app");
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const enc = (f) => String(f).split("/").map(encodeURIComponent).join("/");
  const rel = decodeURIComponent(location.pathname.replace(/^\/read\//, ""));
  const KIND = { research: "调研", draft: "起草", both: "调研＋起草" };
  const pad = (n) => String(n).padStart(2, "0");
  const when = (ts) => { const d = new Date(ts * 1000); return `${d.getMonth() + 1} 月 ${d.getDate()} 日 ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  const dur = (s) => (s >= 60 ? `${Math.floor(s / 60)} 分 ${pad(Math.round(s % 60))} 秒` : `${Math.round(s)} 秒`);
  const usd = (n) => "$" + (n || 0).toFixed(2);

  let data;
  try {
    data = await (await fetch("/api/events?from=0")).json();
  } catch (e) {
    app.innerHTML = '<div class="loading">连不上夜班服务，稍后刷新。</div>';
    return;
  }
  const PASS = data.pass;
  const tasks = new Map();
  const briefs = [];
  for (const e of data.events) {
    if (e.type === "brief") { briefs.push(e); continue; }
    if (!e.task) continue;
    if (e.type === "task_added") tasks.set(e.task, { id: e.task, text: e.text, added: e.ts, scores: [], tools: 0, criteria: [] });
    const t = tasks.get(e.task);
    if (!t) continue;
    if (e.type === "task_restart") Object.assign(t, { scores: [], tools: 0, added: e.ts });
    if (e.type === "tool") t.tools++;
    if (e.type === "guard_verdict") Object.assign(t, { title: e.title, kind: e.kind, criteria: e.criteria || [], reason: e.reason });
    if (e.type === "score") t.scores.push(e);
    if (e.type === "task_done") Object.assign(t, { status: e.status, score: e.score, file: e.file, cost: e.cost, done: e.ts, doneSeq: e.seq, failReason: e.reason });
  }
  const trail = (t) => t.scores.map((s) => `<span class="${s.score >= PASS ? "ok" : ""}">${s.score}</span>`).join("<i>→</i>");
  const bestRound = (t) => t.scores.reduce((b, s) => (!b || s.score > b.score ? s : b), null);

  function safeHtml(md, links = true) {
    const doc = new DOMParser().parseFromString(marked.parse(md, { gfm: true }), "text/html");
    const ALLOW = new Set("h1 h2 h3 h4 h5 h6 p ul ol li strong em b i code pre blockquote table thead tbody tr th td a hr br del".split(" "));
    (function walk(node) {
      for (const el of [...node.children]) {
        walk(el);
        const tag = el.tagName.toLowerCase();
        if (!ALLOW.has(tag) || (tag === "a" && !links)) { el.replaceWith(doc.createTextNode(el.textContent)); continue; }
        for (const a of [...el.attributes]) {
          if (tag === "a" && a.name === "href" && /^https?:\/\//i.test(a.value)) continue;
          el.removeAttribute(a.name);
        }
        if (tag === "a") { el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); }
      }
    })(doc.body);
    for (const table of doc.body.querySelectorAll("table")) {
      const wrap = doc.createElement("div");
      wrap.setAttribute("class", "tw");
      table.replaceWith(wrap);
      wrap.appendChild(table);
    }
    return doc.body.innerHTML;
  }

  // What the reader is meant to read is the part before the appendix. Older
  // long-form files have no appendix heading: show their first section only.
  function split(md) {
    md = md.replace(/\n---\n- 任务：[\s\S]*$/, "");
    let title = null;
    md = md.replace(/^\s*#\s+(.+)\n/, (_, h) => { title = h.replace(/[`*_]/g, "").trim(); return ""; });
    const ap = md.search(/^##\s*附录/m);
    let main = md, rest = "";
    if (ap >= 0) { main = md.slice(0, ap); rest = md.slice(ap).replace(/^##.*\n/, ""); }
    else {
      const heads = [...md.matchAll(/^##\s/gm)].map((m) => m.index);
      if (heads.length > 1) { main = md.slice(0, heads[1]); rest = md.slice(heads[1]); }
    }
    let answer = "";
    main = main.replace(/^##\s*答案\s*\n([\s\S]*?)(?=^##\s|$(?![\s\S]))/m, (_, a) => { answer = a.trim(); return ""; });
    return { title, answer, main: main.trim(), rest: rest.trim() };
  }
  const count = (md) => md.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/https?:\/\/\S+|[#*`>|\-\s]/g, "").length;

  // ---- 晨报 ----
  const brief = briefs.find((b) => b.file === rel);
  if (brief) {
    const prev = briefs.filter((b) => b.seq < brief.seq).pop();
    const mine = [...tasks.values()].filter((t) => t.doneSeq && t.doneSeq < brief.seq && (!prev || t.doneSeq > prev.seq));
    const n = (s) => mine.filter((t) => t.status === s).length;
    const bits = [[n("passed"), "个可直接用"], [n("below"), "个要你过目"], [n("rejected"), "个被闸门拦下没做"], [n("failed"), "个出错"]]
      .filter(([c]) => c).map(([c, l]) => c + " " + l);
    const cost = mine.reduce((a, t) => a + (t.cost || 0), 0);
    const span = mine.length ? Math.max(...mine.map((t) => t.done)) - Math.min(...mine.map((t) => t.added)) : 0;
    const groups = [
      ["passed", "可直接用", `判官打分到了 ${PASS} 分`],
      ["below", "要你过目", `改满轮数还没到 ${PASS} 分，文档照出，附判官没放过的问题`],
      ["rejected", "被闸门拦下", "要发消息、推代码、改东西的活，流水线不接"],
      ["failed", "出错", "流水线自己出了问题，不是任务的问题"],
    ];
    const texts = await Promise.all(mine.map((t) => (t.file ? fetch("/files/" + enc(t.file)).then((r) => (r.ok ? r.text() : "")).catch(() => "") : "")));
    mine.forEach((t, i) => { t.answer = texts[i] ? split(texts[i]).answer : ""; });
    const card = (t) => {
      const b = bestRound(t);
      const body = t.status === "rejected" || t.status === "failed" ? `<div class="why">${esc(t.failReason || t.reason || "")}</div>`
        : t.answer ? `<div class="ans">${safeHtml(t.answer, !t.file)}</div>`
        : `<div class="why">这份是旧的长格式，没有单独的答案，点开看第一节。</div>`;
      const flag = t.status === "below" && b && b.issues && b.issues[0] ? `<div class="flag">判官没放过：${esc(b.issues[0].problem)}</div>` : "";
      const inner = `<div class="row"><span class="t">${esc(t.title || t.text)}</span>${t.score != null ? `<span class="s">${t.score} 分</span>` : ""}</div>${body}${flag}`;
      return t.file ? `<a class="item" href="/read/${enc(t.file)}">${inner}</a>` : `<div class="item">${inner}</div>`;
    };
    document.body.className = "brief";
    document.title = "夜班 · 晨报";
    app.innerHTML = `<div class="eyebrow">晨报 <span class="chip">${when(brief.ts)}</span><span class="chip">${bits.join(" · ")}</span><span class="chip">${usd(cost)}</span></div>
      ${[["passed", "可直接用"], ["below", "要你过目"], ["rejected", "被拦下"], ["failed", "出错"]].map(([k, label]) => {
        const rows = mine.filter((t) => t.status === k);
        return rows.length ? `<section class="group ${k}"><h2>${label}</h2><div class="items">${rows.map(card).join("")}</div></section>` : "";
      }).join("")}`;
    return;
  }

  // ---- 交付物 ----
  const res = await fetch("/files/" + enc(rel));
  if (!res.ok) { app.innerHTML = '<div class="loading">找不到这份文件。</div>'; return; }
  const D = split(await res.text());
  const t = [...tasks.values()].find((x) => x.file === rel);
  const ok = t && t.status === "passed";
  const best = t && bestRound(t);
  const P = (best && best.parts) || {};
  const met = (best && best.criteria_met) || [];
  const issues = (best && best.issues) || [];
  const legacy = !D.answer;
  const fold = (label, html, open) => (html ? `<details class="fold"${open ? " open" : ""}><summary>${label}</summary><div class="in">${html}</div></details>` : "");
  const judge = !t ? "" : `<div class="trail">${trail(t)}<em>${PASS} 分出稿</em></div>
      ${[["验收清单", P.criteria, 50], ["出处属实", P.evidence, 30], ["简短好读", P.clarity, 20]].map(([l, v, cap]) =>
        `<div class="part"><span>${l}</span><u><i style="width:${v == null ? 0 : (v / cap) * 100}%"></i></u><em>${v == null ? "—" : v}／${cap}</em></div>`).join("")}
      ${issues.length ? `<h4>${ok ? "还提了这些" : "没放过的问题"}</h4><ul class="list">${issues.map((x) => `<li>${x.where ? `<b>${esc(x.where)}</b>　` : ""}${esc(x.problem)}</li>`).join("")}</ul>` : ""}
      <h4>验收清单</h4><ol class="list">${t.criteria.map((c, i) => { const m = met.find((x) => x.item === c) || met[i]; return `<li class="${m ? (m.met ? "yes" : "no") : ""}">${esc(c)}</li>`; }).join("")}</ol>
      <p class="fine">${dur(t.done - t.added)} · ${usd(t.cost)} · ${t.tools} 次工具调用<br>原话：${esc(t.text)}</p>`;
  document.body.className = !t ? "" : ok ? "passed" : "below";
  document.title = "夜班 · " + (D.title || (t && t.title) || rel);
  app.innerHTML = `<div class="eyebrow">${t ? `<span class="pill">${ok ? "可直接用" : "要你过目"} · ${t.score} 分</span><span class="chip">${KIND[t.kind] || ""}</span><span class="chip">${when(t.done)}</span>` : ""}</div>
    <h1>${esc(D.title || (t && t.title) || rel)}</h1>
    ${D.answer ? `<div class="answer">${safeHtml(D.answer)}</div>` : ""}
    <article class="doc brief-doc">${safeHtml(D.main)}</article>
    ${legacy && D.rest ? `<p class="fine">这份是旧的长格式，上面只是它的第一节。</p>` : ""}
    ${fold(`${legacy ? "展开全文" : "附录：依据与出处"}<i>约 ${count(D.rest)} 字</i>`, D.rest ? `<article class="doc">${safeHtml(D.rest)}</article>` : "")}
    ${fold(`判官怎么看<i>${t ? (ok ? "过了" : `${issues.length} 条没解决`) : ""}</i>`, judge, false)}`;
})();
