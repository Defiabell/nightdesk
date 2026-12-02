#!/usr/bin/env python3
"""Stands in for `claude -p` in tests: same flags in, same stream-json out, no model behind it.

What it does is steered by markers in the task text:
  [reject]   guard refuses the task
  [local]    guard files it as a local drafting task        [both]  web research plus local files
  [never]    judge never gives a passing score
  [long]     writer overruns the length limit
  [badjson]  judge answers with prose until it is told off
  [crash]    guard dies without output
  [hang]     scout never returns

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


DOC = """# 测试标题

## 答案
{answer}

## 要点
- 第一条结论 [出处](https://example.com/a)

## 附录
{appendix}
"""


def main():
    system, prompt = flag("--system-prompt") or "", sys.stdin.read()
    role = next(r for r, mark in (("guard", "闸门"), ("scout", "调研员"), ("writer", "执笔人"), ("judge", "审稿人")) if mark in system)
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
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "测试查询"}}]}})
        return result("补查到的资料" if "只补查" in prompt else "调研笔记：事实一 https://example.com/a")

    if role == "writer":
        if "[local]" in prompt or "[both]" in prompt:
            out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/ws/notes.md"}}]}})
        answer = "修订版答案。" if "<上一版>" in prompt else "初稿答案。"
        if "[long]" in prompt:
            answer += "很长" * 300
        return result(DOC.format(answer=answer, appendix="依据写在这里。" * 80))

    # judge
    if "[badjson]" in prompt and "不是合法 JSON" not in prompt:
        return result("我觉得写得还行，给八十分吧。")
    good = "修订版答案" in prompt and "[never]" not in prompt
    return result(json.dumps({
        "criteria_met": [{"item": "回答了问题", "met": True, "note": "见答案"}, {"item": "有出处", "met": good, "note": ""}],
        "parts": {"criteria": 48, "evidence": 28, "clarity": 19} if good else {"criteria": 35, "evidence": 20, "clarity": 15},
        "issues": [] if good else [{"where": "要点", "problem": "出处不够", "fix": "补一条出处"}],
        "gaps": [] if good else ["缺一手数据"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
