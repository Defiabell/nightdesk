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
  const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
  const STILL = matchMedia("(prefers-reduced-motion: reduce)").matches;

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
    if (e.type === "task_restart") Object.assign(t, { scores: [], tools: 0, added: e.ts, cards: null });
    if (e.type === "cards") t.cards = e;
    if (e.type === "tool") t.tools++;
    if (e.type === "guard_verdict") Object.assign(t, { title: e.title, kind: e.kind, criteria: e.criteria || [], reason: e.reason });
    if (e.type === "score") t.scores.push(e);
    if (e.type === "task_done") Object.assign(t, { status: e.status, score: e.score, file: e.file, cost: e.cost, done: e.ts, doneSeq: e.seq, failReason: e.reason });
  }
  const trail = (t) => t.scores.map((s) => `<span class="${s.score >= PASS ? "ok" : ""}">${s.score}</span>`).join("<i>→</i>");
  const bestRound = (t) => t.scores.reduce((b, s) => (!b || s.score > b.score ? s : b), null);

  function safeHtml(md, links = true, inline = false) {
    const doc = new DOMParser().parseFromString(inline ? marked.parseInline(md, { gfm: true }) : marked.parse(md, { gfm: true }), "text/html");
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
        if (tag === "a") {
          el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer");
          // a card number that links to its source says more as the name of the site
          const id = el.textContent, site = hostOf(el.getAttribute("href") || "");
          if (/^c\d+$/.test(id) && site) {
            const no = doc.createElement("i");
            no.textContent = id;
            el.setAttribute("class", "src"); el.setAttribute("title", "证据卡 " + id); el.textContent = site; el.prepend(no);
          }
        }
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
    const take = (from, name) => {
      let got = "";
      const left = from.replace(new RegExp("^##\\s*" + name + "\\s*\\n([\\s\\S]*?)(?=^##\\s|$(?![\\s\\S]))", "m"), (_, a) => { got = a.trim(); return ""; });
      return [got, left];
    };
    let answer, figs, points, next, unsure, cards, trust = null;
    [answer, main] = take(main, "答案");
    [figs, main] = take(main, "图表");
    [points, main] = take(main, "要点");
    [next, main] = take(main, "下一步");
    [unsure, main] = take(main, "没确认的");
    [cards, rest] = take(rest, "证据卡");
    main = main.replace(/^>\s*要点 (\d+) 条，(\d+) 条的出处核对过[^\n]*\n?/m, (_, n, k) => { trust = [+n, +k]; return ""; });
    return { title, answer, figs, points, next, unsure, cards, trust, main: main.trim(), rest: rest.trim() };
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

  // ---- 图 ----
  // Figures arrive as the tables the pipeline wrote after checking every number against its card.
  const FIG = { 柱: "bar", 线: "line", 占比: "share", 步骤: "steps" };
  const bullets = (sec) => [...sec.matchAll(/^\s*(?:[-*+]|\d+[.、)])\s+(.+)$/gm)].map((m) => m[1].trim());
  function parseFigs(sec) {
    const figs = [];
    let cur = null;
    for (const line of sec.split("\n")) {
      const h = line.match(/^\*\*(.+)\*\*〔([^｜〕]+)(?:｜([^〕]*))?〕\s*$/);
      if (h) { cur = FIG[h[2]] ? { title: h[1], type: FIG[h[2]], unit: h[3] || "", rows: [], seen: 0 } : null; if (cur) figs.push(cur); continue; }
      if (!cur || !/^\s*\|/.test(line) || cur.seen++ < 2) continue;
      const c = line.trim().replace(/^\||\|$/g, "").split("|").map((x) => x.trim());
      if (cur.type === "steps") cur.rows.push({ label: c[1] || "", note: c.slice(2).join("|") });
      else {
        const n = parseFloat((c[1] || "").replace(/,/g, ""));
        if (isFinite(n)) cur.rows.push({ label: c[0], text: c[1], n, src: c.slice(2).join("|") });
      }
    }
    return figs.filter((f) => f.rows.length >= 2);
  }
  const inline = (md) => safeHtml(md, true, true);
  const short = (unit) => (unit.length <= 2 ? unit : "");  // a long unit is said once, in the caption, not beside every number
  const num = (r) => `<span class="n" data-n="${r.n}" data-as="${esc(r.text)}">${esc(r.text)}</span>`;
  const sources = (rows) => { const seen = new Set(); return rows.map((r) => inline(r.src)).filter((h) => h && !seen.has(h) && seen.add(h)).join(" "); };
  const caption = (f) => `<figcaption><b>${inline(f.title)}</b>${f.unit ? `<span class="unit">单位：${esc(f.unit)}</span>` : ""}<button type="button" class="replay" title="重播">↻</button></figcaption>`;

  function barFig(f) {
    const max = Math.max(...f.rows.map((r) => Math.abs(r.n))) || 1;
    return `<figure class="fig bar" data-fig>${caption(f)}<div class="bars">${f.rows.map((r, i) =>
      `<div class="brow${Math.abs(r.n) === max ? " top" : ""}${r.n < 0 ? " neg" : ""}" style="--w:${(Math.abs(r.n) / max) * 100}%;--i:${i}">
        <span class="bl">${inline(r.label)}</span><span class="bt"><i></i></span><span class="bv">${num(r)}<small>${esc(short(f.unit))}</small></span><span class="bs">${inline(r.src)}</span></div>`).join("")}</div><div class="from">${sources(f.rows)}</div></figure>`;
  }
  function lineFig(f) {
    const W = 560, H = 250, L = 34, R = 34, T = 40, B = 46, v = f.rows.map((r) => r.n);
    const min = Math.min(...v), max = Math.max(...v), span = max - min || Math.abs(max) || 1;
    const lo = min >= 0 && min <= max * 0.6 ? 0 : min - span * 0.25, hi = max + span * 0.12;
    const x = (i) => L + (i * (W - L - R)) / (f.rows.length - 1), y = (n) => T + ((hi - n) * (H - T - B)) / (hi - lo);
    const pts = f.rows.map((r, i) => `${x(i).toFixed(1)},${y(r.n).toFixed(1)}`).join(" ");
    const top = v.indexOf(max);
    return `<figure class="fig line" data-fig>${caption(f)}<svg viewBox="0 0 ${W} ${H}" role="img">
      <line class="base" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
      <polygon class="area" points="${L},${H - B} ${pts} ${W - R},${H - B}"/>
      <polyline class="path" pathLength="1" points="${pts}"/>
      ${f.rows.map((r, i) => `<g class="pt${i === top ? " top" : ""}" style="--i:${i}"><circle cx="${x(i)}" cy="${y(r.n)}" r="5"/>
        <text class="v" x="${x(i)}" y="${y(r.n) - 14}">${esc(r.text)}</text><text class="l" x="${x(i)}" y="${H - B + 24}">${esc(r.label.replace(/[*_`]/g, "").slice(0, 9))}</text></g>`).join("")}
    </svg><div class="from">${sources(f.rows)}</div></figure>`;
  }
  function shareFig(f) {
    const rows = f.rows.filter((r) => r.n > 0), sum = rows.reduce((a, r) => a + r.n, 0) || 1;
    let at = 0;
    const big = rows.reduce((a, r) => (r.n > a.n ? r : a), rows[0]);
    return `<figure class="fig share" data-fig>${caption(f)}<div class="pie"><svg viewBox="0 0 42 42" role="img">
      <circle class="hole" cx="21" cy="21" r="15.915"/>
      <g transform="rotate(-90 21 21)">${rows.map((r, i) => { const p = (r.n / sum) * 100, c = `<circle class="seg c${i % 8}" cx="21" cy="21" r="15.915" style="--p:${p};--i:${i};stroke-dashoffset:${-at}"/>`; at += p; return c; }).join("")}</g>
      <text class="pc" x="21" y="21.5">${Math.round((big.n / sum) * 100)}%</text><text class="pl" x="21" y="26.5">${esc(big.label.replace(/[*_`]/g, "").slice(0, 7))}</text>
    </svg><ul class="legend">${rows.map((r, i) => `<li style="--i:${i}"><i class="c${i % 8}"></i><span>${inline(r.label)}</span><b>${num(r)}<small>${esc(short(f.unit))}</small></b><em>${f.unit === "%" ? "" : Math.round((r.n / sum) * 100) + "%"}</em><span class="bs">${inline(r.src)}</span></li>`).join("")}</ul></div><div class="from">${sources(f.rows)}</div></figure>`;
  }
  function stepsFig(f) {
    return `<figure class="fig steps" data-fig data-steps>${caption(f)}<ol class="flow">${f.rows.map((r, i) =>
      `<li style="--i:${i}"><span class="no">${i + 1}</span><b>${inline(r.label)}</b>${r.note ? `<small>${inline(r.note)}</small>` : ""}</li>`).join("")}</ol></figure>`;
  }
  const draw = (f) => ({ bar: barFig, line: lineFig, share: shareFig, steps: stepsFig }[f.type](f));

  // Numbers count up to the value that was written; the text that ends up on the page is the original.
  function countUp(el) {
    const n = +el.dataset.n, as = el.dataset.as, dec = (as.split(".")[1] || "").replace(/\D/g, "").length, comma = as.includes(",");
    const show = (x) => (comma ? x.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec }) : x.toFixed(dec));
    const t0 = performance.now(), ms = 900;
    (function tick(now) {
      const k = Math.min(1, (now - t0) / ms);
      el.textContent = k < 1 ? show(n * (1 - Math.pow(1 - k, 3))) : as;
      if (k < 1) requestAnimationFrame(tick);
    })(t0);
  }
  function play(fig) {
    fig.classList.remove("play");
    void fig.offsetWidth;
    fig.classList.add("play");
    if (STILL) return;
    fig.querySelectorAll(".n[data-n]").forEach(countUp);
    if (fig.dataset.steps != null) {  // walk through the steps one at a time, hold on the last, start over
      clearInterval(fig.timer);
      const li = [...fig.querySelectorAll(".flow li")];
      let k = -1;
      const step = () => { k = k >= li.length ? 0 : k + 1; li.forEach((el, i) => { el.classList.toggle("on", i === k); el.classList.toggle("done", i < k); }); };
      step();
      fig.timer = setInterval(step, 1500);
    }
  }
  function animate(root) {
    const io = new IntersectionObserver((seen) => seen.forEach((x) => { if (x.isIntersecting) { io.unobserve(x.target); play(x.target); } }), { threshold: 0.25 });
    root.querySelectorAll("[data-fig]").forEach((fig) => {
      io.observe(fig);
      const again = fig.querySelector(".replay");
      if (again) again.addEventListener("click", () => play(fig));
    });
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

  // What can be drawn is drawn; anything in a shape this page does not know stays as text.
  const figs = parseFigs(D.figs);
  const lines = bullets(D.points);
  let marks = best && Array.isArray(best.points) && best.points.length === lines.length ? best.points : null;
  if (!marks && D.trust && D.trust[0] === lines.length && D.trust[1] === lines.length) marks = lines.map(() => true);
  const held = marks ? marks.filter(Boolean).length : D.trust ? D.trust[1] : null;
  const total = marks ? marks.length : D.trust ? D.trust[0] : lines.length;
  const C = t && t.cards;
  const ring = (score) => `<svg class="ringsvg" viewBox="0 0 42 42"><circle class="hole" cx="21" cy="21" r="15.915"/><circle class="arc" cx="21" cy="21" r="15.915" transform="rotate(-90 21 21)" style="--p:${Math.max(0, Math.min(100, score))}"/>
      <text class="pc" x="21" y="23.2"><tspan class="n" data-n="${score}" data-as="${score}">${score}</tspan></text></svg>`;
  const glance = !t || legacy ? "" : `<div class="glance" data-fig>
      <div class="g score">${ring(t.score)}<div><b>${ok ? "可直接用" : "要你过目"}</b><span>${PASS} 分出稿${t.scores.length > 1 ? ` · 改了 ${t.scores.length - 1} 轮` : ""}</span></div></div>
      ${held == null || !total ? "" : `<div class="g"><div class="pips">${(marks || lines.map((_, i) => i < held)).map((m, i) => `<i class="${m ? "y" : "n"}" style="--i:${i}"></i>`).join("")}</div>
        <div><b>${held}／${total}</b><span>条要点的出处核对过</span></div></div>`}
      ${C && C.marks ? `<div class="g"><div class="pips cards">${[...C.marks].map((m, i) => `<i class="${m}" style="--i:${i}"></i>`).join("")}</div>
        <div><b>${C.supported}／${C.total}</b><span>张证据卡通过核对</span></div></div>` : ""}
      <div class="g"><div><b>${dur(t.done - t.added)}</b><span>${usd(t.cost)} · ${t.tools} 次工具调用</span></div></div>
    </div>`;
  const pointList = !lines.length ? "" : `<h2 class="sec">要点</h2><ul class="points" data-fig>${lines.map((l, i) => {
      const m = marks ? marks[i] : null;
      return `<li class="${m == null ? "" : m ? "y" : "n"}" style="--i:${i}"><span class="ic">${m === false ? "!" : m ? "✓" : "·"}</span><div>${inline(l)}${m === false ? '<em class="weak">出处没撑住，别直接引用</em>' : ""}</div></li>`;
    }).join("")}</ul>`;
  const todo = bullets(D.next), open = bullets(D.unsure);
  const pair = !todo.length && !open.length ? "" : `<div class="pair${todo.length && open.length ? "" : " one"}">
      ${todo.length ? `<section><h2 class="sec">下一步</h2><ol class="acts" data-fig>${todo.map((l, i) => `<li style="--i:${i}"><span class="ic">${i + 1}</span><div>${inline(l)}</div></li>`).join("")}</ol></section>` : ""}
      ${open.length ? `<section><h2 class="sec">没确认的</h2><ul class="acts unsure" data-fig>${open.map((l, i) => `<li style="--i:${i}"><span class="ic">?</span><div>${inline(l)}</div></li>`).join("")}</ul></section>` : ""}</div>`;
  const CARD = /^- (c\d+) (.*?) 原文：「(.*)」\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)(?: (\S+))?$/;
  const cardRows = D.cards.split("\n").filter((l) => l.trim());
  const parsed = cardRows.map((l) => l.match(CARD));
  const cardGrid = !cardRows.length ? "" : parsed.every(Boolean)
    ? `<div class="ecards">${parsed.map((m) => `<a class="ecard" href="${esc(m[5])}" target="_blank" rel="noopener noreferrer"><span class="id">${m[1]}</span><b>${esc(m[2])}</b><q>${esc(m[3])}</q><span class="at">${esc(m[4])}${m[6] ? " · " + esc(m[6]) : ""} ↗</span></a>`).join("")}</div>`
    : `<article class="doc">${safeHtml(D.cards)}</article>`;

  document.body.className = !t ? "" : ok ? "passed" : "below";
  document.title = "夜班 · " + (D.title || (t && t.title) || rel);
  app.innerHTML = `<div class="eyebrow">${t ? `<span class="pill">${ok ? "可直接用" : "要你过目"} · ${t.score} 分</span><span class="chip">${KIND[t.kind] || ""}</span><span class="chip">${when(t.done)}</span>` : ""}</div>
    <h1>${esc(D.title || (t && t.title) || rel)}</h1>
    ${D.answer ? `<div class="answer">${safeHtml(D.answer)}</div>` : ""}
    ${glance}
    ${figs.length ? `<div class="figs${figs.length > 1 ? " two" : ""}">${figs.map(draw).join("")}</div>` : D.figs ? `<article class="doc brief-doc">${safeHtml(D.figs)}</article>` : ""}
    ${pointList}
    ${pair}
    ${D.main ? `<article class="doc brief-doc">${safeHtml(D.main)}</article>` : ""}
    ${legacy && D.rest ? `<p class="fine">这份是旧的长格式，上面只是它的第一节。</p>` : ""}
    ${fold(`证据卡<i>${cardRows.length} 张，每张都打开原网页核对过</i>`, cardGrid)}
    ${fold(`${legacy ? "展开全文" : "附录：依据与出处"}<i>约 ${count(D.rest)} 字</i>`, D.rest ? `<article class="doc">${safeHtml(D.rest)}</article>` : "")}
    ${fold(`判官怎么看<i>${t ? (ok ? "过了" : `${issues.length} 条没解决`) : ""}</i>`, judge, false)}`;
  animate(app);
})();
