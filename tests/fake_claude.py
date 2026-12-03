#!/usr/bin/env python3
"""Stands in for `claude -p` in tests: same flags in, same stream-json out, no model behind it.

What it does is steered by markers in the task text:
  [reject]   guard refuses the task
  [local]    guard files it as a local drafting task        [both]  web research plus local files
  [never]    judge gives the same failing score every round
  [climb]    judge's score rises ten points a round and never passes
  [unbacked] checker finds that the page does not say what the scout's first card claims
  [skipped]  checker says nothing about the scout's first card
  [nolink]   writer cites no card and writes its own link instead
  [wordy]    judge's only complaint about the first draft is how it reads, though it still asks for more facts
  [picky]    judge passes the revision and still has a note on it
  [chart]    scout's cards carry numbers; writer draws a chart with two rows the cards bear out, one number that is
             in no card and one row with no source, plus a list of steps
  [long]     writer overruns the length limit, and still does when asked to trim
  [longonce] writer overruns the length limit until it is asked to trim
  [badjson]  judge answers with prose until it is told off
  [crash]    guard dies without output
  [hang]     scout never returns
  [limit]    scout's first call hits the usage limit (a rate_limit_event that names the reset time)
  [limitwords]  same, but the CLI only says so in words
  [flaky]    writer's first call dies without output

Every call is appended to $FAKE_CLAUDE_LOG so tests can check which tools each role was given, and where.
"""
import json
import os
import sys
import time


def flag(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(text):
    out({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.01})


def first_time(name):
    """True once per test for each name: lets a call fail the first time and work the second."""
    mark = os.environ.get("FAKE_CLAUDE_LOG", "") + "." + name
    if os.path.exists(mark):
        return False
    open(mark, "w").close()
    return True


DOC = """# 测试标题

## 答案
{answer}
{figure}
## 要点
- 第一条结论 {cite}

## 附录
{appendix}
"""


FIGURE = """
## 图表
图：甲比乙高
类型：柱
单位：%
- 甲｜42｜[c1]
- 乙 | 1,300 | [c2]
- 丙｜77｜[c1]
- 丁｜5

图：三步做完
类型：步骤
1. 先查｜看资料
2. 再写
"""


def main():
    system, prompt = flag("--system-prompt") or "", sys.stdin.read()
    role = next(r for r, mark in (("guard", "闸门"), ("scout", "调研员"), ("checker", "核对员"), ("writer", "执笔人"), ("judge", "审稿人")) if mark in system)
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"role": role, "tools": flag("--tools"), "allowed": flag("--allowedTools"),
                                "cwd": os.path.realpath(os.getcwd()), "argv": sys.argv[1:], "prompt": prompt},
                               ensure_ascii=False) + "\n")
    out({"type": "system", "subtype": "init"})

    if role == "guard":
        if "[crash]" in prompt:
            sys.exit(1)
        kind = "draft" if "[local]" in prompt else "both" if "[both]" in prompt else "research"
        allow = "[reject]" not in prompt
        return result("好的，结果如下：\n" + json.dumps({
            "allow": allow, "reason": "可以做" if allow else "要对外发送，不接", "kind": kind, "title": "测试任务",
            "criteria": ["回答了问题", "有出处"] if allow else []}, ensure_ascii=False))

    if role == "scout":
        if "[hang]" in prompt:
            time.sleep(120)
        if "[limit]" in prompt and first_time("limit"):
            out({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": int(time.time()) + 1,
                                                                 "rateLimitType": "five_hour"}})
            return out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "", "total_cost_usd": 0})
        if "[limitwords]" in prompt and first_time("limitwords"):
            return out({"type": "result", "subtype": "success", "is_error": True, "total_cost_usd": 0,
                        "result": "You've hit your limit · resets 3am"})
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "测试查询"}}]}})
        if "只补查" in prompt:
            return result("论断：补查到的资料\n网址：https://example.com/more\n日期：2026-01-02\n原文：more facts here")
        if "[chart]" in prompt:
            return result("论断：甲占 42%\n网址：https://example.com/a\n日期：2026-01-01\n原文：A is 42% of the total\n\n"
                          "论断：乙有 1,300 人\n网址：https://example.com/b\n日期：\n原文：B has 1,300 people")
        return result("查到这些：\n\n论断：事实一" + "".join(m for m in ("[unbacked]", "[skipped]") if m in prompt)
                      + "\n网址：https://example.com/a\n日期：2026-01-01\n原文：「fact one, \"verbatim\"」\n\n"
                      "论断：事实二\n网址：https://example.com/b\n日期：\n原文：fact two\n\n没查到：一件没查到的事")

    if role == "checker":
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebFetch", "input": {"url": "https://example.com/a"}}]}})
        cards = [block.split("\n") for block in prompt.split("<证据卡>")[1].split("</证据卡>")[0].strip().split("\n\n")]
        return result(json.dumps({"verdicts": [
            {"id": c[0], "verdict": "unsupported" if "[unbacked]" in c[1] else "supported", "note": "原文是另一个数"}
            for c in cards if "[skipped]" not in c[1]]}, ensure_ascii=False))

    if role == "writer":
        if "[local]" in prompt or "[both]" in prompt:
            out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/ws/notes.md"}}]}})
        if "[flaky]" in prompt and first_time("flaky"):
            sys.exit(1)
        answer = "修订版答案。" if "<上一版>" in prompt or "修订版答案" in prompt else "初稿答案。"
        if "[long]" in prompt or ("[longonce]" in prompt and "<交付物>" not in prompt):
            answer += "很长" * 300
        revisions = prompt.count("〔改〕") + 1 if "<上一版>" in prompt else 0  # lets the judge see how often it was revised
        cite = "[出处](https://elsewhere.example/x?q=secret)" if "[nolink]" in prompt else "[c1]" if "<证据卡>" in prompt or "[c1]" in prompt else "notes.md"
        figure = FIGURE if "[chart]" in prompt else ""
        return result(DOC.format(answer=answer, cite=cite, figure=figure, appendix="依据写在这里。" * 80 + "〔改〕" * revisions))

    # judge
    if "[badjson]" in prompt and "不是合法 JSON" not in prompt:
        return result("我觉得写得还行，给八十分吧。")
    revised = "修订版答案" in prompt
    good = revised and "[never]" not in prompt and "[climb]" not in prompt
    revisions = prompt.count("〔改〕")
    climbing, wordy = "[climb]" in prompt, "[wordy]" in prompt and not revised
    issues = [] if good else [{"where": "要点", "problem": "出处不够", "fix": "补一条出处"}]
    if "[picky]" in prompt:
        issues.append({"where": "答案", "problem": "没给具体钟点", "fix": "补上"})
    return result(json.dumps({
        "criteria_met": [{"item": "回答了问题", "met": True, "note": "见答案"}, {"item": "有出处", "met": good or wordy, "note": ""}],
        "points": [{"n": 1, "backed": not climbing, "note": "" if not climbing else "出处说的是另一件事"}],
        "clarity": {"answer_first": not wordy and (not climbing or revisions >= 1), "no_filler": not wordy and (not climbing or revisions >= 2),
                    "shown": not wordy and (not climbing or revisions >= 2)},
        "issues": issues, "gaps": [] if good else ["缺一手数据"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
