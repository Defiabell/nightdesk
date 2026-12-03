"""The line every task goes down: guard -> scout -> writer -> judge, and back.

Agents are headless `claude -p` calls. The tool sets below are the safety model:
no agent ever holds both private files and a way out.

  guard               no tools                       neutral directory
  scout               web search and fetch           neutral directory
  checker             web fetch                      neutral directory
  writer (research)   no tools                       neutral directory
  writer (local)      read-only file tools           the workspace
  judge  (research)   no tools                       neutral directory
  judge  (local)      read-only file tools           the workspace

None of them can write files, run commands, or reach MCP servers. Claude Code's
read tools are not confined to the directory an agent starts in, so agents that
get them also get a PreToolUse hook (pathguard.py) that refuses any path
outside the workspace.

Research does not travel between agents as prose. The scout hands back evidence
cards: one claim, the page it came from, and the sentence on that page it rests
on. A checker opens each page before anything is written; the writer only gets
the cards that held up, and cites them by number. The judge answers yes or no
per item and the score is worked out here, so the evidence part of it is the
share of key points that rest on a checked card, not an impression.

Things that go wrong overnight are handled here too. When the account runs out
of quota the whole line waits for the reset instead of failing every task. Each
finished stage is checkpointed under <data>/tasks/, so a restart or a retry
continues from there rather than paying for the same work twice.
"""
import concurrent.futures as cf
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import prompts as P
from .text import CARD_REF, answer_of, figures, parse_cards, parse_json, points_of, redraw, seal, visible_len

WEB = "WebSearch,WebFetch"
FETCH = "WebFetch"
LOCAL = "Read,Grep,Glob"
NONE = ""
AGENT_TIMEOUT = 25 * 60
IDLE_BEFORE_BRIEF = 8  # seconds the line must stay empty before the brief is written
CHECKPOINT = 2  # bump when the shape of a saved task changes; older checkpoints start over
PATHGUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pathguard.py")
STALL = 3  # a revision that gains fewer points than this ends the task early
QUOTA_MIN_WAIT = 60  # seconds; never hammer a limit that was just hit
QUOTA_BLIND_WAIT = 15 * 60  # when the CLI does not say when the limit resets
LIMIT_WORDS = re.compile(r"usage limit|rate limit|hit your limit|limit reached|too many requests|\b429\b", re.I)


class OutOfQuota(Exception):
    def __init__(self, until):
        super().__init__("out of quota")
        self.until = until


class Pipeline:
    def __init__(self, store, cfg):
        self.store, self.cfg = store, cfg
        self.neutral = tempfile.mkdtemp(prefix="nightdesk-")  # cwd for agents that must not see the workspace
        self.inbox = os.path.join(cfg.data, "inbox.txt")
        self.pool = cf.ThreadPoolExecutor(cfg.workers)
        self.procs, self.active, self.unbriefed = set(), set(), []
        self.lock = threading.Lock()
        self.idle_since = None
        self.stopping = False
        self.wake = threading.Event()  # set on shutdown so nothing sleeps through it
        self.tasks_dir = os.path.join(cfg.data, "tasks")
        self.hold_until, self.holding = 0.0, False  # no agent starts before this time: the account is out of quota
        self.spent, self.over_budget = 0.0, False  # what this run of the server has cost, for --budget
        self.texts, self.failed, open_ = {}, set(), {}
        paused = False
        for e in store.events:
            if e["type"] == "task_added":
                self.texts[e["task"]] = e["text"]
                open_[e["task"]] = True
            elif e["type"] == "task_retry":
                open_[e["task"]] = True
                self.failed.discard(e["task"])
            elif e["type"] == "task_done":
                open_.pop(e["task"], None)
                if e.get("status") == "failed":
                    self.failed.add(e["task"])
            elif e["type"] in ("budget_pause", "budget_resume"):
                paused = e["type"] == "budget_pause"
        self.next_id = max([int(t[1:]) for t in self.texts] or [0]) + 1
        self.unfinished = [task for task in open_ if task in self.texts]
        self.was_paused = paused

    def resume(self):
        """Unfinished work from before a restart continues from its last checkpoint. Call once the server is sure to run."""
        if self.was_paused:  # a new run starts with a fresh budget
            self.store.emit("budget_resume")
            self.was_paused = False
        todo, self.unfinished = self.unfinished, []
        for task in todo:
            self.store.emit("task_resume" if self.load(task) else "task_restart", task=task)
            self.submit(task, self.texts[task])

    def retry(self, task):
        """Put a failed task back on the line. It continues from its last checkpoint."""
        with self.lock:
            if task not in self.failed:
                return False
            self.failed.discard(task)
        self.store.emit("task_retry", task=task)
        self.submit(task, self.texts[task])
        return True

    # --- checkpoints ------------------------------------------------------
    def state_path(self, task):
        return os.path.join(self.tasks_dir, task + ".json")

    def load(self, task):
        try:
            with open(self.state_path(task), encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            return {}
        return s if isinstance(s, dict) and s.get("v") == CHECKPOINT else {}

    def save(self, task, s):
        os.makedirs(self.tasks_dir, exist_ok=True)
        tmp = self.state_path(task) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False)
        os.replace(tmp, self.state_path(task))

    def forget(self, task):
        try:
            os.remove(self.state_path(task))
        except OSError:
            pass

    def add(self, text):
        text = re.sub(r"\s+", " ", text).strip()[:2000]
        if not text:
            return None
        with self.lock:
            task = f"t{self.next_id}"
            self.next_id += 1
            self.texts[task] = text
        self.store.emit("task_added", task=task, text=text)
        self.submit(task, text)
        return task

    def submit(self, task, text):
        with self.lock:
            self.active.add(task)
        self.pool.submit(self.run, task, text)

    # --- one agent call -------------------------------------------------
    def command(self, system, tools, role=None):
        # No setting sources: a workspace's own .claude/ hooks would otherwise run commands on this machine.
        cmd = [self.cfg.claude_bin, "-p", "--model", self.cfg.models.get(role) or self.cfg.model, "--output-format", "stream-json",
               "--verbose", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
               "--permission-mode", "default", "--setting-sources", "", "--system-prompt", system, "--tools", tools]
        if self.cfg.fallback_model:
            cmd += ["--fallback-model", self.cfg.fallback_model]
        if self.cfg.task_budget:  # a brake on one runaway call; the task as a whole is checked between rounds
            cmd += ["--max-budget-usd", f"{self.cfg.task_budget:g}"]
        if tools:
            cmd += ["--allowedTools", tools]
        if tools == LOCAL:  # read tools reach the whole disk unless something stops them
            guard = " ".join(shlex.quote(x) for x in (sys.executable, PATHGUARD, self.cfg.workspace))
            cmd += ["--settings", json.dumps({"hooks": {"PreToolUse": [
                {"matcher": "*", "hooks": [{"type": "command", "command": guard}]}]}})]
        return cmd

    def gate(self):
        """Blocks while the account is out of quota or this run is over its budget."""
        while not self.stopping:
            with self.lock:
                wait = self.hold_until - time.time()
                over = bool(self.cfg.budget) and self.spent >= self.cfg.budget
                say_over = over and not self.over_budget
                self.over_budget = self.over_budget or over
                say_back = not over and wait <= 0 and self.holding
                if say_back:
                    self.holding = False
            if say_over:
                self.store.emit("budget_pause", spent=round(self.spent, 2), budget=self.cfg.budget)
            if say_back:
                self.store.emit("quota_resume")
            if not over and wait <= 0:
                return
            self.wake.wait(5 if over else min(wait, 5))  # over budget lasts until a restart raises it
        raise RuntimeError("夜班正在收工")

    def hold(self, until):
        now = time.time()
        until = max(until or now + QUOTA_BLIND_WAIT, now + QUOTA_MIN_WAIT)
        with self.lock:
            news = not self.holding or until > self.hold_until + 5
            self.hold_until, self.holding = max(until, self.hold_until), True
        if news:
            self.store.emit("quota_wait", until=round(until))

    def agent(self, task, stage, rnd, prompt, system, tools, cwd):
        """One agent call. Running out of quota is not a failure: wait for the reset, then ask again."""
        while True:
            self.gate()
            try:
                return self.call(task, stage, rnd, prompt, system, tools, cwd)
            except OutOfQuota as e:
                self.hold(e.until)

    def call(self, task, stage, rnd, prompt, system, tools, cwd):
        self.store.emit("stage_start", task=task, stage=stage, round=rnd)
        t0, cost, text, err, limited, reset = time.time(), 0.0, None, None, False, None
        try:
            # The prompt goes in on stdin: variadic flags like --allowedTools swallow a positional prompt.
            proc = subprocess.Popen(self.command(system, tools, stage), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, cwd=cwd, text=True, encoding="utf-8")
        except OSError as e:
            self.store.emit("stage_end", task=task, stage=stage, round=rnd, ok=False, ms=0, cost=0)
            raise RuntimeError(f"{stage} 启动不了 {self.cfg.claude_bin}：{e}") from e
        self.procs.add(proc)
        killer = threading.Timer(AGENT_TIMEOUT, proc.kill)
        killer.start()
        try:
            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except BrokenPipeError:
                pass  # the process died before reading; the empty result below reports it
            for line in proc.stdout:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get("type") == "assistant":
                    for b in (d.get("message") or {}).get("content") or []:
                        if b.get("type") == "tool_use":
                            i = b.get("input") or {}
                            label = i.get("query") or i.get("url") or i.get("pattern") or os.path.basename(i.get("file_path") or "")
                            self.store.emit("tool", task=task, stage=stage, name=b.get("name"), label=str(label)[:160])
                elif d.get("type") == "rate_limit_event":
                    info = d.get("rate_limit_info") if isinstance(d.get("rate_limit_info"), dict) else {}
                    if not str(info.get("status") or "allowed").startswith("allowed"):
                        limited = True
                        reset = info.get("resetsAt") if isinstance(info.get("resetsAt"), (int, float)) else None
                elif d.get("type") == "result":
                    cost = d.get("total_cost_usd") or 0.0
                    if d.get("is_error") or not d.get("result"):
                        err = str(d.get("result") or d.get("subtype"))[:300]
                    else:
                        text = d["result"].strip()
            proc.wait()
        finally:
            killer.cancel()
            self.procs.discard(proc)
            proc.stdout.close()
        ok = text is not None
        with self.lock:
            self.spent += cost
        self.store.emit("stage_end", task=task, stage=stage, round=rnd, ok=ok, ms=int((time.time() - t0) * 1000),
                        cost=round(cost, 4))
        if not ok and (limited or LIMIT_WORDS.search(err or "")):
            raise OutOfQuota(reset)
        if not ok:
            raise RuntimeError(f"{stage} 没有产出：{err or '进程异常退出或超时'}")
        return text, cost

    def agent_json(self, task, stage, rnd, prompt, system, tools, cwd):
        """Agents that must answer in JSON get asked again when they don't."""
        cost, hint = 0.0, ""
        for _ in range(3):
            text, c = self.agent(task, stage, rnd, prompt + hint, system, tools, cwd)
            cost += c
            try:
                return parse_json(text), cost
            except ValueError:
                hint = P.BAD_JSON_HINT
        raise RuntimeError(f"{stage} 连续三次没给出合法 JSON")

    # --- one task through the line --------------------------------------
    def run(self, task, text):
        s = self.load(task)  # whatever an earlier run of this task already paid for
        s.setdefault("v", CHECKPOINT)
        s.setdefault("cost", 0.0)
        s.setdefault("history", [])
        title = s.get("title") or text[:24]

        def spend(c):
            s["cost"] = round(s["cost"] + c, 4)

        try:
            if "kind" not in s:
                v, c = self.agent_json(task, "guard", 1, P.GUARD_PROMPT.format(text=text), P.GUARD_SYS, NONE, self.neutral)
                spend(c)
                kind = v.get("kind") if v.get("kind") in ("research", "draft", "both") else "research"
                criteria = [str(x) for x in v.get("criteria") or [] if x][:6] if isinstance(v.get("criteria"), list) else []
                title = str(v.get("title") or text)[:24]
                self.store.emit("guard_verdict", task=task, allow=bool(v.get("allow")), kind=kind, title=title,
                                reason=str(v.get("reason") or ""), criteria=criteria)
                if not v.get("allow") or not criteria:
                    return self.finish(task, title, "rejected", s["cost"], reason=str(v.get("reason") or "闸门没给出验收清单"))
                s.update(kind=kind, criteria=criteria, title=title)
                self.save(task, s)
            kind, criteria = s["kind"], s["criteria"]

            local, web = kind in ("draft", "both"), kind in ("research", "both")
            brief = f"任务：{text}\n\n验收清单：\n" + "\n".join(f"- {x}" for x in criteria) + "\n\n"
            if web and "cards" not in s:
                found, c = self.agent(task, "scout", 1, brief + P.SCOUT_PROMPT, P.SCOUT_SYS, WEB, self.neutral)
                spend(c)
                s["cards"], s["missing"] = parse_cards(found)
                self.save(task, s)
            if web:
                self.check(task, s, 1, spend)
            w_tools, w_cwd = (LOCAL, self.cfg.workspace) if local else (NONE, self.neutral)
            j_tools, j_cwd = (LOCAL, self.cfg.workspace) if local else (NONE, self.neutral)
            how = (P.WRITER_LOCAL if local else "") + (P.WRITER_CARDS if web else "")

            def held():
                return [c for c in s.get("cards", []) if c["verdict"] == "supported"]

            def source():
                if not web:
                    return how
                loose = [f"{c['claim']}（出处没能核实）" for c in s["cards"] if c["verdict"] == "unknown"] + s["missing"]
                return (f"<证据卡>\n{P.cards_block(held(), bare=True) or '（没有通过核对的证据卡）'}\n</证据卡>\n\n"
                        + ("<没核实>\n" + "\n".join(f"- {x}" for x in loose) + "\n</没核实>\n\n" if loose else "") + how)

            if "draft" not in s:
                draft, c = self.agent(task, "writer", 1, brief + source() + "写出交付物。\n\n" + P.fmt(kind), P.WRITER_SYS,
                                      w_tools, w_cwd)
                spend(c)
                s["draft"] = self.fit(task, 1, draft, brief, spend)
                s["round"] = 1
                self.save(task, s)

            why = ""
            while True:
                rnd, draft = s["round"], s["draft"]
                if len(s["history"]) < rnd:  # this draft has not been judged yet
                    n = visible_len(draft)
                    seen = f"<证据卡>\n{P.cards_block(held(), bare=True)}\n</证据卡>\n\n" if web else ""
                    g, c = self.agent_json(
                        task, "judge", rnd, brief + seen + f"<交付物>\n{draft}\n</交付物>\n\n审这份交付物。\n\n"
                        + P.JUDGE_PROMPT.format(check=P.JUDGE_CHECK[kind], length=f"实测附录之前有 {n} 个字，上限 {P.LIMIT}。"),
                        P.JUDGE_SYS, j_tools, j_cwd)
                    spend(c)
                    score, parts, issues, gaps, met, points = self.grade(g, draft, kind, criteria, held())
                    if parts["criteria"] == 50 and parts["evidence"] == 30:
                        gaps = []  # more research helps when facts are missing, not when the draft only reads badly
                    self.store.emit("score", task=task, round=rnd, score=score, parts=parts, criteria_met=met, points=points,
                                    issues=[{"where": x["where"], "problem": x["problem"]} for x in issues], gaps=gaps)
                    s["history"].append(score)
                    if "best" not in s or score > s["best"]["score"]:
                        s["best"] = {"score": score, "draft": draft, "issues": issues, "points": points}
                    s["review"] = {"issues": issues, "gaps": gaps}
                    self.save(task, s)
                score, review = s["history"][rnd - 1], s["review"]
                if score >= self.cfg.passing or rnd >= self.cfg.rounds:
                    break
                if rnd > 1 and score - s["history"][rnd - 2] < STALL:
                    why = f"第 {rnd} 轮只比上一轮多 {score - s['history'][rnd - 2]} 分，再改也难过线，提前交稿"
                    break
                if self.cfg.task_budget and s["cost"] >= self.cfg.task_budget:
                    why = f"已花 ${s['cost']:.2f}，到了单任务预算 ${self.cfg.task_budget:g}，用最好的一版交稿"
                    break
                if web and review["gaps"] and not review.get("scouted"):
                    more, c = self.agent(task, "scout", rnd + 1, brief + P.SCOUT_MORE.format(
                        gaps="\n".join(f"- {x}" for x in review["gaps"])) + P.SCOUT_PROMPT, P.SCOUT_SYS, WEB, self.neutral)
                    spend(c)
                    cards, missing = parse_cards(more, len(s["cards"]))
                    s["cards"] += cards
                    s["missing"] = (s["missing"] + missing)[:6]
                    review["scouted"] = True
                    self.save(task, s)
                if web:
                    self.check(task, s, rnd + 1, spend)
                fixes = "\n".join(f"- {x['where']}：{x['problem']} → {x['fix']}" for x in review["issues"])
                revised, c = self.agent(task, "writer", rnd + 1, brief + source() + f"<上一版>\n{draft}\n</上一版>\n\n"
                                        f"<审稿意见>\n{fixes}\n</审稿意见>\n\n" + P.WRITER_REVISE + P.fmt(kind),
                                        P.WRITER_SYS, w_tools, w_cwd)
                spend(c)
                s["draft"] = self.fit(task, rnd + 1, revised, brief, spend)
                s["round"] = rnd + 1
                self.save(task, s)
            best = s["best"]
            passed = best["score"] >= self.cfg.passing
            rel = self.write(task, text, title, best["draft"], s["history"], s["cost"], best["issues"], passed, why,
                             s.get("cards") if web else None, best["points"], kind)
            if self.finish(task, title, "passed" if passed else "below", s["cost"], score=best["score"], file=rel,
                           answer=answer_of(best["draft"]), reason=why):
                self.forget(task)
        except Exception as e:  # a broken task must not take the line down; its checkpoint stays for a retry
            self.finish(task, title, "failed", s["cost"], reason=str(e)[:300])

    def fit(self, task, rnd, draft, brief, spend):
        """A draft over the length limit goes back for trimming before the judge is paid to say so.

        Length is something this code can measure, so it does not take a judging round to find out. Trimming is
        editing text that already exists: no tools, whatever the task. Two tries, then the judge sees it as it is.
        """
        for _ in range(2):
            n = visible_len(draft)
            if n <= P.LIMIT:
                break
            draft, c = self.agent(task, "writer", rnd, brief + P.WRITER_TRIM.format(n=n, limit=P.LIMIT, target=P.LIMIT - 50)
                                  + f"<交付物>\n{draft}\n</交付物>", P.WRITER_SYS, NONE, self.neutral)
            spend(c)
        return draft

    def check(self, task, s, rnd, spend):
        """Open the page behind every card that has not been checked yet."""
        todo = [c for c in s["cards"] if "verdict" not in c]
        if not todo:
            return
        v, c = self.agent_json(task, "checker", rnd, P.CHECK_PROMPT.format(cards=P.cards_block(todo)), P.CHECK_SYS, FETCH,
                               self.neutral)
        spend(c)
        verdicts = v.get("verdicts") if isinstance(v.get("verdicts"), list) else []
        said = {str(x.get("id")): x for x in verdicts if isinstance(x, dict)}
        for card in todo:  # a card the checker skipped was not checked: it does not count as supported
            x = said.get(card["id"], {})
            card["verdict"] = x.get("verdict") if x.get("verdict") in ("supported", "unsupported") else "unknown"
            card["note"] = str(x.get("note") or "")[:200]
        self.save(task, s)
        count = {k: sum(x["verdict"] == k for x in s["cards"]) for k in ("supported", "unsupported", "unknown")}
        marks = "".join({"supported": "y", "unsupported": "n"}.get(x["verdict"], "q") for x in s["cards"])  # one letter a card
        self.store.emit("cards", task=task, round=rnd, total=len(s["cards"]), marks=marks, **count)

    @staticmethod
    def grade(g, draft, kind, criteria, cards):
        """Turn the judge's yes-and-no answers into a score. Nothing in the reply is trusted to be well-formed.

        criteria 50: the share of checklist items met. evidence 30: the share of key points that rest on a
        source, which for anything from the web means a card the checker confirmed. clarity 20: answer first
        (10), no filler (5), shown as a figure where there was something to show (5), and nothing at all for a
        draft that is over the length limit.
        """
        def rows(key):
            return [x for x in g.get(key) or [] if isinstance(x, dict)] if isinstance(g.get(key), list) else []

        said = rows("criteria_met")
        met = [{"item": item, "met": i < len(said) and said[i].get("met") is True,
                "note": str(said[i].get("note") or "")[:200] if i < len(said) else ""} for i, item in enumerate(criteria)]
        backed = {}
        for x in rows("points"):
            try:
                backed[int(x.get("n"))] = (x.get("backed") is True, str(x.get("note") or "")[:200])
            except (TypeError, ValueError):
                pass
        good = {c["id"] for c in cards}
        points, issues = [], []
        for i, line in enumerate(points_of(draft), 1):
            refs = CARD_REF.findall(line)
            ok, note = backed.get(i, (False, ""))
            bad = [r for r in refs if r not in good]
            problem = ("没标证据卡号" if kind == "research" and not refs else
                       f"标的 {'、'.join(bad)} 不是核对通过的证据卡" if bad else
                       "" if ok else note or "出处没有撑住这句话")
            points.append(not problem)
            if problem:
                issues.append({"where": f"要点第 {i} 条", "problem": problem,
                               "fix": "换成出处实际支持的说法；撑不住就删掉，或挪到「没确认的」并写明没确认什么"})
        _, undrawn = figures(draft, cards, kind)  # a chart row that fails the number check is cut before it is published
        issues += [{"where": "图表", "problem": x, "fix": "数值照抄出处里原样出现的数字并标上出处；对不上就删掉这一行"} for x in undrawn[:3]]
        clarity = g.get("clarity") if isinstance(g.get("clarity"), dict) else {}
        parts = {"criteria": int(50 * sum(m["met"] for m in met) / len(met) + 0.5) if met else 0,
                 "evidence": int(30 * sum(points) / len(points) + 0.5) if points else 0,
                 "clarity": 10 * (clarity.get("answer_first") is True) + 5 * (clarity.get("no_filler") is True)
                 + 5 * (clarity.get("shown") is True and not undrawn)}
        issues += [{"where": str(x.get("where") or ""), "problem": str(x.get("problem") or ""), "fix": str(x.get("fix") or "")}
                   for x in rows("issues")[:6]]
        length = visible_len(draft)
        if length > P.LIMIT:  # too long to read is a fail on readability, whatever the judge felt
            parts["clarity"] = 0
            issues.insert(0, {"where": "附录之前", "problem": f"有 {length} 个字，上限 {P.LIMIT}", "fix": "砍到上限以内，细节挪进附录"})
        gaps = [str(x) for x in g.get("gaps") or []][:5] if kind != "draft" and isinstance(g.get("gaps"), list) else []
        return sum(parts.values()), parts, issues[:10], gaps, met, points

    def write(self, task, text, title, body, history, cost, issues, passed, why="", cards=None, points=(), kind="research"):
        held = [c for c in cards or [] if c.get("verdict") == "supported"]
        body = redraw(body, figures(body, held, kind)[0])
        if cards is not None:
            body = seal(body, cards)
        if points:  # how far to trust it, before anything else: more use to a reader than the score
            weak = len(points) - sum(points)
            line = f"> 要点 {len(points)} 条，{sum(points)} 条的出处核对过" + (f"，{weak} 条没撑住，别直接引用" if weak else "") + "。"
            head, sep, rest = body.partition("\n")
            body = f"{head}\n\n{line}\n{rest}" if head.startswith("# ") else f"{line}\n\n{body}"
        now = datetime.datetime.now()
        slug = re.sub(r"[^\w一-鿿]+", "-", title).strip("-")[:32] or task
        rel = os.path.join(now.strftime("%Y-%m-%d"), f"{now.strftime('%H%M')}-{task}-{slug}.md")
        foot = ["", "---", f"- 任务：{text}",
                f"- 判官打分：{' → '.join(map(str, history))}（{self.cfg.passing} 分出稿）。"
                "分数由判官逐条打勾算出，核对过的出处也只说明原文写了这句话，不等于内容正确。",
                f"- 按 API 价折算约 ${cost:.2f}"]
        if why:
            foot.append(f"- {why}")
        if issues:  # a draft over the line can still have notes against it; the reader gets them either way
            foot += ["", "**判官还提了这些，过线后没再改**" if passed else "**没解决的审稿意见**"]
            foot += [f"- {x['where']}：{x['problem']}" for x in issues]
        path = os.path.join(self.cfg.out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body.rstrip() + "\n" + "\n".join(foot) + "\n")
        return rel.replace(os.sep, "/")

    def finish(self, task, title, status, cost, score=None, file=None, reason="", answer=""):
        if self.stopping:  # killed by shutdown, not finished: leave it open so the next start picks it up
            return False
        self.store.emit("task_done", task=task, status=status, score=score, file=file, reason=reason, answer=answer,
                        cost=round(cost, 4))
        with self.lock:
            self.active.discard(task)
            if status == "failed":
                self.failed.add(task)
            self.unbriefed.append({"task": task, "title": title, "status": status, "score": score, "file": file,
                                   "reason": reason, "answer": answer})
        return True

    def archive(self, restore=False):
        """Hide finished tasks from the board, or bring them all back. Files stay where they are."""
        with self.store.lock:
            state, done = {}, set()
            for e in self.store.events:
                if e["type"] == "task_done":
                    done.add(e["task"])
                elif e["type"] == "task_retry":  # back on the line: not something to file away
                    done.discard(e["task"])
                elif e["type"] in ("task_archived", "task_unarchived"):
                    state[e["task"]] = e["type"] == "task_archived"
        hidden = {t for t, v in state.items() if v}
        todo = sorted(hidden if restore else done - hidden, key=lambda t: int(t[1:]))
        for t in todo:
            self.store.emit("task_unarchived" if restore else "task_archived", task=t)
        return len(todo)

    # --- housekeeping ---------------------------------------------------
    def tick(self):
        """Drain the inbox file; write the brief once the line has gone quiet."""
        if os.path.exists(self.inbox) and os.path.getsize(self.inbox):
            taken = self.inbox + ".taking"
            os.replace(self.inbox, taken)
            with open(taken, encoding="utf-8") as f:
                for line in f:
                    self.add(line)
            os.remove(taken)
        with self.lock:
            idle = not self.active
            self.idle_since = (self.idle_since or time.time()) if idle else None
            ready = idle and self.unbriefed and time.time() - self.idle_since > IDLE_BEFORE_BRIEF
            items, self.unbriefed = (self.unbriefed, []) if ready else ([], self.unbriefed)
        if items:
            self.brief(items)

    def brief(self, items):
        now = datetime.datetime.now()
        rel = os.path.join(now.strftime("%Y-%m-%d"), f"brief-{now.strftime('%H%M%S')}.md")
        groups = [("passed", "可直接用"), ("below", "要你过目：没到出稿线，交付物照出，卡点见文末"), ("rejected", "被闸门拦下，没做"),
                  ("failed", "出错")]
        lines = [f"# 夜班晨报 {now.strftime('%Y-%m-%d %H:%M')}", ""]
        count = {}
        for key, label in groups:
            rows = [x for x in items if x["status"] == key]
            count[key] = len(rows)
            if not rows:
                continue
            lines += [f"## {label}（{len(rows)}）"]
            for x in rows:
                name = os.path.basename(x["file"]) if x["file"] else ""
                tail = f"{x['score']} 分 · [{name}]({name})" if name else x["reason"]
                lines.append(f"- {x['title']}：{tail}" + (f"\n  {x['answer']}" if x.get("answer") else ""))
            lines.append("")
        path = os.path.join(self.cfg.out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        self.store.emit("brief", file=rel.replace(os.sep, "/"), **count)

    def stop(self):
        self.stopping = True
        self.wake.set()
        for p in list(self.procs):
            p.terminate()
        self.pool.shutdown(wait=False, cancel_futures=True)
        shutil.rmtree(self.neutral, ignore_errors=True)
