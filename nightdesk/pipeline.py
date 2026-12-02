"""The line every task goes down: guard -> scout -> writer -> judge, and back.

Agents are headless `claude -p` calls. The tool sets below are the safety model:
no agent ever holds both private files and a way out.

  guard               no tools                       neutral directory
  scout               web search and fetch           neutral directory
  writer (research)   no tools                       neutral directory
  writer (local)      read-only file tools           the workspace
  judge  (research)   web search and fetch           neutral directory
  judge  (local)      read-only file tools           the workspace

None of them can write files, run commands, or reach MCP servers. Claude Code's
read tools are not confined to the directory an agent starts in, so agents that
get them also get a PreToolUse hook (pathguard.py) that refuses any path
outside the workspace.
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
from .text import answer_of, parse_json, visible_len

WEB = "WebSearch,WebFetch"
LOCAL = "Read,Grep,Glob"
NONE = ""
AGENT_TIMEOUT = 25 * 60
IDLE_BEFORE_BRIEF = 8  # seconds the line must stay empty before the brief is written
PARTS = (("criteria", 50), ("evidence", 30), ("clarity", 20))
PATHGUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pathguard.py")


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
        done = {e["task"] for e in store.events if e["type"] == "task_done"}
        added = [(e["task"], e["text"]) for e in store.events if e["type"] == "task_added"]
        self.next_id = max([int(t[1:]) for t, _ in added] or [0]) + 1
        self.unfinished = [(task, text) for task, text in added if task not in done]

    def resume(self):
        """Unfinished work from before a restart starts over. Call once the server is sure to run."""
        todo, self.unfinished = self.unfinished, []
        for task, text in todo:
            self.store.emit("task_restart", task=task)
            self.submit(task, text)

    def add(self, text):
        text = re.sub(r"\s+", " ", text).strip()[:2000]
        if not text:
            return None
        with self.lock:
            task = f"t{self.next_id}"
            self.next_id += 1
        self.store.emit("task_added", task=task, text=text)
        self.submit(task, text)
        return task

    def submit(self, task, text):
        with self.lock:
            self.active.add(task)
        self.pool.submit(self.run, task, text)

    # --- one agent call -------------------------------------------------
    def command(self, system, tools):
        # No setting sources: a workspace's own .claude/ hooks would otherwise run commands on this machine.
        cmd = [self.cfg.claude_bin, "-p", "--model", self.cfg.model, "--output-format", "stream-json", "--verbose",
               "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--permission-mode", "default",
               "--setting-sources", "", "--system-prompt", system, "--tools", tools]
        if tools:
            cmd += ["--allowedTools", tools]
        if tools == LOCAL:  # read tools reach the whole disk unless something stops them
            guard = " ".join(shlex.quote(x) for x in (sys.executable, PATHGUARD, self.cfg.workspace))
            cmd += ["--settings", json.dumps({"hooks": {"PreToolUse": [
                {"matcher": "*", "hooks": [{"type": "command", "command": guard}]}]}})]
        return cmd

    def agent(self, task, stage, rnd, prompt, system, tools, cwd):
        self.store.emit("stage_start", task=task, stage=stage, round=rnd)
        t0, cost, text, err = time.time(), 0.0, None, None
        try:
            # The prompt goes in on stdin: variadic flags like --allowedTools swallow a positional prompt.
            proc = subprocess.Popen(self.command(system, tools), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
        self.store.emit("stage_end", task=task, stage=stage, round=rnd, ok=ok, ms=int((time.time() - t0) * 1000),
                        cost=round(cost, 4))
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
        cost = 0.0
        try:
            v, c = self.agent_json(task, "guard", 1, P.GUARD_PROMPT.format(text=text), P.GUARD_SYS, NONE, self.neutral)
            cost += c
            kind = v.get("kind") if v.get("kind") in ("research", "draft", "both") else "research"
            criteria = [str(x) for x in v.get("criteria") or [] if x][:6] if isinstance(v.get("criteria"), list) else []
            title = str(v.get("title") or text)[:24]
            self.store.emit("guard_verdict", task=task, allow=bool(v.get("allow")), kind=kind, title=title,
                            reason=str(v.get("reason") or ""), criteria=criteria)
            if not v.get("allow") or not criteria:
                return self.finish(task, title, "rejected", cost, reason=str(v.get("reason") or "闸门没给出验收清单"))

            local = kind in ("draft", "both")
            brief = f"任务：{text}\n\n验收清单：\n" + "\n".join(f"- {x}" for x in criteria) + "\n\n"
            notes = ""
            if kind in ("research", "both"):
                notes, c = self.agent(task, "scout", 1, brief + P.SCOUT_PROMPT, P.SCOUT_SYS, WEB, self.neutral)
                cost += c
            w_tools, w_cwd = (LOCAL, self.cfg.workspace) if local else (NONE, self.neutral)
            j_tools, j_cwd = (LOCAL, self.cfg.workspace) if local else (WEB, self.neutral)
            how = P.WRITER_LOCAL if local else P.WRITER_NOTES_ONLY

            def source():
                return (f"<调研笔记>\n{notes}\n</调研笔记>\n\n" if notes else "") + how

            draft, c = self.agent(task, "writer", 1, brief + source() + "写出交付物。\n\n" + P.FORMAT, P.WRITER_SYS, w_tools, w_cwd)
            cost += c

            best, history = None, []
            for rnd in range(1, self.cfg.rounds + 1):
                n = visible_len(draft)
                g, c = self.agent_json(
                    task, "judge", rnd, brief + f"<交付物>\n{draft}\n</交付物>\n\n审这份交付物。\n\n"
                    + P.JUDGE_PROMPT.format(check=P.JUDGE_CHECK_LOCAL if local else P.JUDGE_CHECK, length=f"实测附录之前有 {n} 个字，上限 {P.LIMIT}。"),
                    P.JUDGE_SYS, j_tools, j_cwd)
                cost += c
                score, parts, issues, gaps, met = self.grade(g, n, kind)
                self.store.emit("score", task=task, round=rnd, score=score, parts=parts, criteria_met=met,
                                issues=[{"where": x["where"], "problem": x["problem"]} for x in issues], gaps=gaps)
                history.append(score)
                if best is None or score > best[0]:
                    best = (score, draft, issues)
                if score >= self.cfg.passing or rnd == self.cfg.rounds:
                    break
                if gaps:
                    more, c = self.agent(task, "scout", rnd + 1, brief + P.SCOUT_MORE + "\n".join(f"- {x}" for x in gaps),
                                         P.SCOUT_SYS, WEB, self.neutral)
                    cost += c
                    notes += "\n\n## 补查\n" + more
                fixes = "\n".join(f"- {x['where']}：{x['problem']} → {x['fix']}" for x in issues)
                draft, c = self.agent(task, "writer", rnd + 1, brief + source() + f"<上一版>\n{draft}\n</上一版>\n\n"
                                      f"<审稿意见>\n{fixes}\n</审稿意见>\n\n" + P.WRITER_REVISE + P.FORMAT,
                                      P.WRITER_SYS, w_tools, w_cwd)
                cost += c
            score, body, issues = best
            passed = score >= self.cfg.passing
            rel = self.write(task, text, title, body, history, cost, [] if passed else issues)
            self.finish(task, title, "passed" if passed else "below", cost, score=score, file=rel, answer=answer_of(body))
        except Exception as e:  # a broken task must not take the line down
            self.finish(task, text[:24], "failed", cost, reason=str(e)[:300])

    @staticmethod
    def grade(g, length, kind):
        """Turn the judge's reply into a score. Nothing in the reply is trusted to be well-formed."""
        raw = g.get("parts") if isinstance(g.get("parts"), dict) else {}
        parts = {}
        for key, cap in PARTS:
            try:
                parts[key] = max(0, min(cap, int(raw.get(key) or 0)))
            except (TypeError, ValueError):
                parts[key] = 0
        issues = [{"where": str(x.get("where") or ""), "problem": str(x.get("problem") or ""), "fix": str(x.get("fix") or "")}
                  for x in (g.get("issues") or [])[:8] if isinstance(x, dict)]
        if length > P.LIMIT:  # too long to read is a fail on readability, whatever the judge felt
            parts["clarity"] = 0
            issues.insert(0, {"where": "附录之前", "problem": f"有 {length} 个字，上限 {P.LIMIT}", "fix": "砍到上限以内，细节挪进附录"})
        gaps = [str(x) for x in (g.get("gaps") or [])[:5]] if kind != "draft" else []
        met = [{"item": str(x.get("item") or ""), "met": bool(x.get("met")), "note": str(x.get("note") or "")[:200]}
               for x in (g.get("criteria_met") or [])[:8] if isinstance(x, dict)]
        return sum(parts.values()), parts, issues, gaps, met

    def write(self, task, text, title, body, history, cost, open_issues):
        now = datetime.datetime.now()
        slug = re.sub(r"[^\w一-鿿]+", "-", title).strip("-")[:32] or task
        rel = os.path.join(now.strftime("%Y-%m-%d"), f"{now.strftime('%H%M')}-{task}-{slug}.md")
        foot = ["", "---", f"- 任务：{text}",
                f"- 判官打分：{' → '.join(map(str, history))}（{self.cfg.passing} 分出稿）。分数是模型对照验收清单打的，不等于内容正确。",
                f"- 按 API 价折算约 ${cost:.2f}"]
        if open_issues:
            foot += ["", "**没解决的审稿意见**"] + [f"- {x['where']}：{x['problem']}" for x in open_issues]
        path = os.path.join(self.cfg.out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body.rstrip() + "\n" + "\n".join(foot) + "\n")
        return rel.replace(os.sep, "/")

    def finish(self, task, title, status, cost, score=None, file=None, reason="", answer=""):
        if self.stopping:  # killed by shutdown, not finished: leave it open so the next start redoes it
            return
        self.store.emit("task_done", task=task, status=status, score=score, file=file, reason=reason, answer=answer,
                        cost=round(cost, 4))
        with self.lock:
            self.active.discard(task)
            self.unbriefed.append({"task": task, "title": title, "status": status, "score": score, "file": file,
                                   "reason": reason, "answer": answer})

    def archive(self, restore=False):
        """Hide finished tasks from the board, or bring them all back. Files stay where they are."""
        with self.store.lock:
            state, done = {}, set()
            for e in self.store.events:
                if e["type"] == "task_done":
                    done.add(e["task"])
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
        for p in list(self.procs):
            p.terminate()
        self.pool.shutdown(wait=False, cancel_futures=True)
        shutil.rmtree(self.neutral, ignore_errors=True)
