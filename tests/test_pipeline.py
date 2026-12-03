import json
import os
import subprocess
import time

from nightdesk import pipeline
from nightdesk.prompts import LIMIT
from nightdesk.store import Store

from .helpers import LineCase

WEB = {"WebSearch", "WebFetch"}
FILES = {"Read", "Grep", "Glob"}
ALLOWED = WEB | FILES


def tools(call):
    return set(filter(None, (call["tools"] or "").split(",")))


class ToolBoundary(LineCase):
    """The safety model: an agent sees the web or the workspace, never both, and can change neither."""

    def check_all(self, calls):
        for c in calls:
            self.assertLessEqual(tools(c), ALLOWED, f"{c['role']} was handed a tool outside the read-only set")
            self.assertEqual(c["tools"] or None, c["allowed"], "tools offered and tools pre-approved must match")
            in_workspace = c["cwd"].startswith(self.cfg.workspace)
            self.assertFalse(in_workspace and tools(c) & WEB, f"{c['role']} had the workspace and the web at once")
            self.assertFalse(tools(c) & FILES and not in_workspace, f"{c['role']} had file tools outside the workspace")
            self.assertIn("--strict-mcp-config", c["argv"])
            self.assertNotIn("--dangerously-skip-permissions", c["argv"])
            self.assertEqual(c["argv"][c["argv"].index("--permission-mode") + 1], "default")
            self.assertEqual(c["argv"][c["argv"].index("--setting-sources") + 1], "",
                             "loading the workspace's settings would run its hooks")
            if tools(c) & FILES:
                self.assertEqual(self.guard(c, "/etc/hosts"), 2, f"{c['role']} could read outside the workspace")
                self.assertEqual(self.guard(c, os.path.join(self.cfg.workspace, "notes.md")), 0)

    def guard(self, call, path):
        """Run the hook this agent was started with, the way Claude Code would before a Read."""
        settings = json.loads(call["argv"][call["argv"].index("--settings") + 1])
        (entry,) = settings["hooks"]["PreToolUse"]
        self.assertEqual(entry["matcher"], "*", "every tool call goes through the guard, not just the ones we thought of")
        event = {"tool_name": "Read", "tool_input": {"file_path": path}, "cwd": call["cwd"]}
        return subprocess.run(entry["hooks"][0]["command"], shell=True, input=json.dumps(event), text=True,
                              capture_output=True, cwd=call["cwd"]).returncode

    def test_research_task_never_enters_the_workspace(self):
        self.run_task("调研一个问题")
        calls = self.calls()
        self.check_all(calls)
        self.assertEqual({c["role"]: tools(c) for c in calls},
                         {"guard": set(), "scout": WEB, "checker": {"WebFetch"}, "writer": set(), "judge": set()})
        self.assertFalse(any(c["cwd"].startswith(self.cfg.workspace) for c in calls))

    def test_local_task_reads_files_and_has_no_way_out(self):
        self.run_task("整理本地文档 [local]")
        calls = self.calls()
        self.check_all(calls)
        self.assertEqual({c["role"]: tools(c) for c in calls}, {"guard": set(), "writer": FILES, "judge": FILES})
        self.assertNotIn("scout", [c["role"] for c in calls], "a local task has nothing to look up on the web")

    def test_mixed_task_keeps_the_scout_outside(self):
        self.run_task("先查再结合本地写 [both]")
        calls = self.calls()
        self.check_all(calls)
        by_role = {c["role"]: c for c in calls}
        self.assertEqual(tools(by_role["scout"]), WEB)
        self.assertFalse(by_role["scout"]["cwd"].startswith(self.cfg.workspace))
        self.assertEqual(tools(by_role["writer"]), FILES)
        self.assertFalse(by_role["checker"]["cwd"].startswith(self.cfg.workspace))
        self.assertEqual(tools(by_role["judge"]), FILES)
        self.assertIn("[c1] 事实一", by_role["writer"]["prompt"], "what the scout found is handed over as text")
        self.assertNotIn("https://", by_role["writer"]["prompt"],
                         "an agent that reads private files gets the words of a source, not an address to send things to")

    def test_prompt_travels_on_stdin_not_argv(self):
        self.run_task("一个带 --flag 的任务")
        for c in self.calls():
            self.assertNotIn("一个带 --flag 的任务", " ".join(c["argv"]))
            self.assertTrue(c["prompt"])


class Line(LineCase):
    def test_draft_below_the_line_is_sent_back_with_notes_and_gaps(self):
        task, done = self.run_task("调研一个问题")
        self.assertEqual(done["status"], "passed")
        self.assertEqual([e["score"] for e in self.events("score")], [75, 100])
        self.assertEqual(done["score"], 100)
        self.assertEqual(done["answer"], "修订版答案。")
        roles = [c["role"] for c in self.calls()]
        self.assertEqual(roles, ["guard", "scout", "checker", "writer", "judge", "scout", "checker", "writer", "judge"])
        revise = self.calls()[7]["prompt"]
        self.assertIn("出处不够", revise, "the writer must see what the judge objected to")
        self.assertIn("[c3] 补查到的资料", revise, "the second round of research must reach the writer")
        self.assertIn("[c1] 事实一", revise, "the first round of research must not be lost")
        self.assertNotIn("事实一", self.calls()[6]["prompt"], "a card is checked once, not again every round")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("修订版答案", text)
        self.assertIn("75 → 100", text)
        self.assertNotIn("没解决的审稿意见", text)
        self.assertAlmostEqual(done["cost"], 0.09)

    def test_deliverable_links_each_point_to_the_sentence_it_rests_on(self):
        task, done = self.run_task("调研一个问题")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("- 第一条结论 [c1](https://example.com/a)", text, "a card number becomes a link to its source")
        self.assertIn('原文：「fact one, "verbatim"」', text, "the reader can check the sentence without opening the page")
        self.assertNotIn("事实二", text, "cards nobody cited are not listed")
        self.assertIn("> 要点 1 条，1 条的出处核对过。", text.split("## 答案")[0], "how far to trust it comes before the answer")
        self.assertEqual([(e["total"], e["supported"]) for e in self.events("cards")], [(2, 2), (3, 3)])

    def test_chart_keeps_only_the_numbers_a_checked_card_holds(self):
        task, done = self.run_task("调研一个问题 [chart]")
        self.assertEqual([e["score"] for e in self.events("score")], [70, 95], "a chart with made-up rows is not a chart well drawn")
        revise = [c for c in self.calls() if c["role"] == "writer"][1]["prompt"]
        self.assertIn("77 这个数没有出现在 c1 里", revise, "the writer is told which number has no source")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("**甲比乙高**〔柱｜%〕", text)
        self.assertIn("| 甲 | 42 | [c1](https://example.com/a) |", text)
        self.assertIn("| 乙 | 1,300 | [c2](https://example.com/b) |", text)
        drawn = text.split("## 图表")[1].split("## 要点")[0]
        self.assertNotIn("丙", drawn, "a number that is in no card is not drawn")
        self.assertNotIn("丁", drawn, "neither is a number with no source at all")
        self.assertIn("- 图表：图「甲比乙高」的「丙」：77 这个数没有出现在 c1 里", text, "and the reader is told what was left out")
        self.assertIn("| 1 | 先查 | 看资料 |", text)
        self.assertIn("- c2 乙有 1,300 人", text, "a card only a chart cites is still listed with its sentence")

    def test_card_the_page_does_not_support_never_reaches_the_writer(self):
        task, done = self.run_task("调研一个问题 [unbacked]")
        writer = [c for c in self.calls() if c["role"] == "writer"]
        self.assertTrue(all("事实一" not in c["prompt"] for c in writer), "an unsupported claim is dropped before writing")
        self.assertTrue(all(e["parts"]["evidence"] == 0 for e in self.events("score")),
                        "citing a card that failed the check earns nothing, whatever the judge said")
        self.assertEqual(done["status"], "below")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("example.com/a", text, "no link to a page that does not say it")
        self.assertIn("1 条没撑住", text)
        self.assertEqual(self.events("cards")[0]["unsupported"], 1)

    def test_card_the_checker_skipped_counts_as_unconfirmed(self):
        self.run_task("调研一个问题 [skipped]")
        self.assertEqual(self.events("cards")[0]["unknown"], 1, "no verdict is not a pass")
        writer = next(c for c in self.calls() if c["role"] == "writer")
        cards, loose = writer["prompt"].split("</证据卡>")
        self.assertNotIn("事实一", cards)
        self.assertIn("事实一[skipped]（出处没能核实）", loose, "the writer may mention it only as unconfirmed")

    def test_link_the_writer_made_up_is_removed_and_earns_nothing(self):
        task, done = self.run_task("调研一个问题 [nolink]")
        self.assertTrue(all(e["parts"]["evidence"] == 0 for e in self.events("score")))
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("elsewhere.example", text, "only addresses the checker opened may appear in a deliverable")
        self.assertIn("- 第一条结论 出处", text)

    def test_no_more_research_when_only_the_wording_fell_short(self):
        task, done = self.run_task("调研一个问题 [wordy]")
        self.assertEqual([e["score"] for e in self.events("score")], [80, 100])
        self.assertEqual(self.events("score")[0]["gaps"], [], "the board must not promise a lookup that will not happen")
        self.assertEqual([c["role"] for c in self.calls()], ["guard", "scout", "checker", "writer", "judge", "writer", "judge"],
                         "a draft that reads badly needs an editor, not another search")

    def test_notes_on_a_passing_draft_still_reach_the_reader(self):
        task, done = self.run_task("调研一个问题 [picky]")
        self.assertEqual(done["status"], "passed")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("过线后没再改", text)
        self.assertIn("答案：没给具体钟点", text, "a perfect score with a note against it is not a clean bill")
        self.assertNotIn("没解决的审稿意见", text)

    def test_local_draft_keeps_its_own_links(self):
        task, done = self.run_task("整理本地文档 [local] [nolink]")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            self.assertIn("elsewhere.example", f.read(), "a task with no web research has no cards to hold links to")

    def test_out_of_rounds_ships_the_best_draft_marked_as_needing_review(self):
        task, done = self.run_task("调研一个问题 [climb]")
        self.assertEqual(done["status"], "below")
        self.assertEqual([e["score"] for e in self.events("score")], [25, 35, 45])
        self.assertEqual(done["score"], 45, "the best draft ships, not the first")
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            self.assertIn("没解决的审稿意见", f.read())

    def test_score_that_stops_rising_ends_the_task_early(self):
        self.cfg.rounds = 5
        task, done = self.run_task("调研一个问题 [never]")
        self.assertEqual([e["score"] for e in self.events("score")], [75, 75], "a third round would be paid for and change nothing")
        self.assertEqual(done["status"], "below")
        self.assertIn("提前交稿", done["reason"])
        with open(os.path.join(self.cfg.out, done["file"]), encoding="utf-8") as f:
            self.assertIn("提前交稿", f.read(), "the reader must be told why it stopped")

    def test_overlong_draft_scores_zero_on_readability_whatever_the_judge_said(self):
        task, done = self.run_task("写点什么 [local] [long]")
        scores = self.events("score")
        self.assertTrue(all(s["parts"]["clarity"] == 0 for s in scores))
        self.assertTrue(all(str(LIMIT) in s["issues"][0]["problem"] for s in scores))
        self.assertEqual(done["status"], "below", "a judge's approval must not carry an unreadable draft over the line")

    def test_overlong_draft_is_trimmed_before_the_judge_is_paid_to_notice(self):
        task, done = self.run_task("调研一个问题 [longonce]")
        self.assertEqual([e["score"] for e in self.events("score")], [75, 100], "no round is lost to length alone")
        calls = self.calls()
        self.assertEqual([c["role"] for c in calls][:6], ["guard", "scout", "checker", "writer", "writer", "judge"])
        trim = calls[4]
        self.assertIn(f"上限 {LIMIT}", trim["prompt"])
        self.assertNotIn("很长很长", calls[5]["prompt"], "the judge reads the trimmed draft")
        _, local = self.run_task("写点什么 [local] [longonce]")
        trims = [c for c in self.calls()[len(calls):] if c["role"] == "writer" and "<交付物>" in c["prompt"]]
        self.assertEqual({(len(tools(c)), c["cwd"].startswith(self.cfg.workspace)) for c in trims}, {(0, False)},
                         "trimming is editing: it needs no file access, so it gets none")

    def test_rejected_task_stops_at_the_guard(self):
        task, done = self.run_task("把公告发到频道 [reject]")
        self.assertEqual(done["status"], "rejected")
        self.assertIsNone(done["file"])
        self.assertEqual([c["role"] for c in self.calls()], ["guard"])
        self.assertEqual(os.listdir(self.tmp).count("out"), 0, "a rejected task writes nothing")

    def test_judge_that_answers_in_prose_is_asked_again(self):
        task, done = self.run_task("调研一个问题 [badjson] [climb]")
        self.assertEqual(done["status"], "below")
        judge = [c for c in self.calls() if c["role"] == "judge"]
        self.assertEqual(len(judge), self.cfg.rounds * 2, "each round: one prose answer, one retry")
        self.assertEqual(len(self.events("score")), self.cfg.rounds, "a retry is not a round")

    def test_crashed_agent_fails_its_task_and_the_line_keeps_running(self):
        task, done = self.run_task("会崩的任务 [crash]")
        self.assertEqual(done["status"], "failed")
        self.assertIn("guard", done["reason"])
        _, after = self.run_task("调研一个问题")
        self.assertEqual(after["status"], "passed")

    def test_missing_claude_binary_fails_the_task_with_a_reason(self):
        self.cfg.claude_bin = os.path.join(self.tmp, "no-such-claude")
        task, done = self.run_task("调研一个问题")
        self.assertEqual(done["status"], "failed")
        self.assertIn("no-such-claude", done["reason"])


class Grade(LineCase):
    DRAFT = "# 题\n\n## 答案\n是。\n\n## 要点\n- 甲 [c1]\n- 乙 [c2]\n- 丙\n- 丁 [c9]\n\n## 附录\n无\n"
    CARDS = [{"id": "c1"}, {"id": "c2"}]

    def grade(self, g, kind="research", draft=None, criteria=("一", "二")):
        return pipeline.Pipeline.grade(g, draft or self.DRAFT, kind, list(criteria), self.CARDS)

    def test_score_is_worked_out_from_yes_and_no_answers(self):
        yes = {"criteria_met": [{"met": True}, {"met": True}], "clarity": {"answer_first": True, "no_filler": True, "shown": True},
               "points": [{"n": n, "backed": True} for n in (1, 2, 3, 4)]}
        score, parts, issues, gaps, met, points = self.grade(yes)
        self.assertEqual(points, [True, True, False, False], "no card number, or a card that was never confirmed, is not evidence")
        self.assertEqual(parts, {"criteria": 50, "evidence": 15, "clarity": 20})
        self.assertEqual([x["where"] for x in issues], ["要点第 3 条", "要点第 4 条"], "the writer is told which points to fix")
        self.assertIn("c9", issues[1]["problem"])
        yes["points"][0] = {"n": 1, "backed": False, "note": "卡片说的是去年"}
        score, parts, issues, *_ = self.grade(yes)
        self.assertEqual(parts["evidence"], 8, "a card that exists but says something else is not evidence either")
        self.assertEqual(issues[0]["problem"], "卡片说的是去年")
        self.assertEqual(self.grade(yes, kind="both")[1]["evidence"], 15, "with local files in play a point may rest on a file path")

    def test_chart_with_a_number_no_card_holds_costs_the_figure_points(self):
        yes = {"criteria_met": [{"met": True}, {"met": True}], "clarity": {"answer_first": True, "no_filler": True, "shown": True},
               "points": [{"n": 1, "backed": True}]}
        cards = [{"id": "c1", "claim": "甲占 42%", "quote": "A is 42%"}]
        doc = "# 题\n\n## 答案\n是。\n\n## 图表\n图：甲高\n类型：柱\n- 甲｜42｜[c1]\n- 乙｜{n}｜[c1]\n\n## 要点\n- 甲 [c1]\n\n## 附录\n无\n"
        grade = lambda n: pipeline.Pipeline.grade(yes, doc.format(n=n), "research", ["一", "二"], cards)  # noqa: E731
        self.assertEqual(grade(42)[1]["clarity"], 20)
        score, parts, issues, *_ = grade(43)
        self.assertEqual(parts["clarity"], 15, "the judge liked the chart; the number in it is still not in the card")
        self.assertEqual(issues[0]["where"], "图表")
        self.assertIn("43", issues[0]["problem"])
        del yes["clarity"]["shown"]
        self.assertEqual(grade(42)[1]["clarity"], 15, "a judge that says nothing about figures has not said yes")

    def test_malformed_judge_reply_cannot_crash_or_inflate_the_score(self):
        score, parts, issues, gaps, met, points = self.grade(
            {"parts": {"criteria": 50, "evidence": 30, "clarity": 20}, "criteria_met": "不是数组", "points": ["x", {"n": "一"}],
             "clarity": "很好", "issues": ["不是对象", {"where": "a"}], "gaps": "再查查"})
        self.assertEqual((score, parts), (0, {"criteria": 0, "evidence": 0, "clarity": 0}), "the judge does not get to name a score")
        self.assertEqual([m["met"] for m in met], [False, False])
        self.assertIn({"where": "a", "problem": "", "fix": ""}, issues)
        self.assertEqual(gaps, [])
        self.assertEqual(self.grade({"criteria_met": [{"met": "yes"}, {"met": 1}], "clarity": {"answer_first": "true"}})[0], 0,
                         "only a plain true counts as yes")
        self.assertEqual(self.grade({}, draft="没有任何结构的一段话")[0], 0)

    def test_checklist_is_the_guards_not_whatever_the_judge_lists(self):
        g = {"criteria_met": [{"item": "自己加的", "met": True}, {"met": True}, {"met": True}, {"met": True}]}
        score, parts, _, _, met, _ = self.grade(g, criteria=("一", "二", "三", "四", "五"))
        self.assertEqual([m["item"] for m in met], ["一", "二", "三", "四", "五"])
        self.assertEqual(parts["criteria"], 40, "an item the judge left out is not met")

    def test_local_task_never_asks_for_more_web_research(self):
        self.assertEqual(self.grade({"gaps": ["再查查"]}, kind="draft")[3], [])
        self.assertEqual(self.grade({"gaps": ["再查查"]})[3], ["再查查"])


class Restart(LineCase):
    def test_nothing_is_redone_until_the_server_is_sure_to_run(self):
        self.pipe.add("查一个会卡住的问题 [hang]")
        deadline = time.time() + 10
        while not any(c["role"] == "scout" for c in self.calls()) and time.time() < deadline:
            time.sleep(0.05)
        self.pipe.stop()
        time.sleep(0.5)
        self.store.close()
        before = len(self.calls())
        store = Store(self.cfg.data)
        self.addCleanup(store.close)
        idle = pipeline.Pipeline(store, self.cfg)  # what a second `serve` builds before it finds the port taken
        self.addCleanup(idle.stop)
        time.sleep(0.5)
        self.assertEqual(self.events("task_restart", store), [])
        self.assertEqual(len(self.calls()), before, "a copy that never started serving must not call the model")

    def test_task_cut_off_by_shutdown_is_redone_on_the_next_start(self):
        task = self.pipe.add("查一个会卡住的问题 [hang]")
        deadline = time.time() + 10
        while not any(c["role"] == "scout" for c in self.calls()) and time.time() < deadline:
            time.sleep(0.05)
        self.pipe.stop()
        time.sleep(0.5)
        self.assertEqual(self.events("task_done"), [], "a task killed by shutdown is not a failed task")
        self.store.close()

        with open(self.store.path, encoding="utf-8") as f:
            lines = f.read().replace("[hang]", "")  # same task, minus the marker that made it hang
        with open(self.store.path, "w", encoding="utf-8") as f:
            f.write(lines)
        store, pipe = self.start()
        done = self.wait_done(task, store)
        self.assertEqual(done["status"], "passed")
        self.assertEqual([e["task"] for e in self.events("task_resume", store)], [task])
        self.assertEqual([c["role"] for c in self.calls()].count("guard"), 1, "the guard's verdict was paid for once; reuse it")
        self.assertAlmostEqual(done["cost"], 0.09, msg="what was spent before the restart still counts")
        self.assertEqual(os.listdir(os.path.join(self.cfg.data, "tasks")), [], "a finished task leaves no checkpoint behind")
        self.assertEqual(pipe.add("下一个"), "t2", "task ids continue after a restart")

    def test_task_cut_off_before_its_first_checkpoint_starts_over(self):
        task = self.pipe.add("调研一个问题 [crash]")
        self.wait_done(task)
        self.pipe.stop()
        self.store.close()
        with open(self.store.path, encoding="utf-8") as f:
            kept = [line for line in f if '"task_done"' not in line]  # as if the server died before the guard answered
        with open(self.store.path, "w", encoding="utf-8") as f:
            f.write("".join(kept).replace("[crash]", ""))
        store, _ = self.start()
        self.assertEqual(self.wait_done(task, store)["status"], "passed")
        self.assertEqual([e["task"] for e in self.events("task_restart", store)], [task])

    def test_checkpoint_from_an_older_version_is_not_trusted(self):
        task = self.pipe.add("查一个会卡住的问题 [hang]")
        deadline = time.time() + 10
        while not any(c["role"] == "scout" for c in self.calls()) and time.time() < deadline:
            time.sleep(0.05)
        self.pipe.stop()
        time.sleep(0.5)
        self.store.close()
        path = os.path.join(self.cfg.data, "tasks", task + ".json")
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        del old["v"]  # what a checkpoint looked like before evidence cards: free-text notes, no cards
        old.update(notes="调研笔记", draft="# 旧稿", round=1)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f)
        with open(self.store.path, encoding="utf-8") as f:
            lines = f.read().replace("[hang]", "")
        with open(self.store.path, "w", encoding="utf-8") as f:
            f.write(lines)
        store, _ = self.start()
        self.assertEqual(self.wait_done(task, store)["status"], "passed")
        self.assertEqual([e["task"] for e in self.events("task_restart", store)], [task], "it starts over rather than half-resume")

    def test_truncated_last_line_in_the_log_does_not_block_startup(self):
        self.run_task("调研一个问题")
        self.pipe.stop()
        self.store.close()
        with open(self.store.path, "a", encoding="utf-8") as f:
            f.write('{"seq": 999, "type": "task_ad')
        store, pipe = self.start()
        self.assertEqual(len(self.events("task_done", store)), 1)
        self.assertEqual(self.events("task_restart", store), [])
        task = pipe.add("把公告发到频道 [reject]")
        self.wait_done(task, store)
        reloaded = Store(self.cfg.data)
        self.addCleanup(reloaded.close)
        self.assertIn(task, [e["task"] for e in self.events("task_added", reloaded)],
                      "the first event after a torn line must survive the next reload")


class Overnight(LineCase):
    """Things that go wrong while nobody is watching."""

    def setUp(self):
        super().setUp()
        for name, value in (("QUOTA_MIN_WAIT", 0.3), ("QUOTA_BLIND_WAIT", 0.3)):
            self.addCleanup(setattr, pipeline, name, getattr(pipeline, name))
            setattr(pipeline, name, value)

    def test_usage_limit_pauses_the_line_instead_of_failing_the_task(self):
        t0 = time.time()
        task, done = self.run_task("调研一个问题 [limit]")
        self.assertEqual(done["status"], "passed", "running out of quota at 3am must not turn the queue into failures")
        (wait,) = self.events("quota_wait")
        self.assertGreater(wait["until"], t0, "the console needs to know when work resumes")
        self.assertEqual(len(self.events("quota_resume")), 1)
        roles = [c["role"] for c in self.calls()]
        self.assertEqual(roles[:4], ["guard", "scout", "scout", "checker"], "the stage that hit the limit is asked again, nothing else is redone")

    def test_usage_limit_reported_only_in_words_is_still_a_pause(self):
        task, done = self.run_task("调研一个问题 [limitwords]")
        self.assertEqual(done["status"], "passed")
        self.assertEqual(len(self.events("quota_wait")), 1)

    def test_nobody_starts_work_while_the_line_is_waiting_for_quota(self):
        pipeline.QUOTA_MIN_WAIT = 1.5
        first = self.pipe.add("调研一个问题 [limit]")
        deadline = time.time() + 10
        while not self.events("quota_wait") and time.time() < deadline:
            time.sleep(0.02)
        before = len(self.calls())
        second = self.pipe.add("另一个问题")
        time.sleep(0.6)
        self.assertEqual(len(self.calls()), before, "a task added during the pause must wait too")
        self.assertEqual(self.wait_done(first)["status"], "passed")
        self.assertEqual(self.wait_done(second)["status"], "passed")

    def test_failed_task_can_be_retried_from_its_checkpoint(self):
        task, done = self.run_task("调研一个问题 [flaky]")
        self.assertEqual(done["status"], "failed")
        self.assertTrue(self.pipe.retry(task))
        deadline = time.time() + 30
        while len(self.events("task_done")) < 2 and time.time() < deadline:
            time.sleep(0.05)
        again = self.events("task_done")[-1]
        self.assertEqual((again["task"], again["status"]), (task, "passed"))
        roles = [c["role"] for c in self.calls()]
        self.assertEqual((roles.count("guard"), roles.count("scout")), (1, 2),
                         "guard and first research were already paid for; only the second-round lookup is new")
        self.assertFalse(self.pipe.retry(task), "a task that is not failed has nothing to retry")
        self.assertFalse(self.pipe.retry("t999"))
        self.assertFalse(self.pipe.retry("../../etc/passwd"))

    def test_retried_task_is_remembered_across_a_restart(self):
        task, _ = self.run_task("调研一个问题 [flaky]")
        self.pipe.stop()
        self.store.close()
        store, pipe = self.start()
        self.assertEqual(self.events("task_resume", store) + self.events("task_restart", store), [], "a failed task stays failed until asked")
        self.assertTrue(pipe.retry(task), "the retry button must still work the next morning")
        deadline = time.time() + 30
        while len(self.events("task_done", store)) < 2 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.events("task_done", store)[-1]["status"], "passed")

    def test_task_budget_ships_the_best_draft_instead_of_another_round(self):
        self.cfg.task_budget = 0.03  # the fake charges 0.01 a call: one round already exceeds it
        task, done = self.run_task("调研一个问题 [climb]")
        self.assertEqual(len(self.events("score")), 1)
        self.assertEqual(done["status"], "below")
        self.assertIn("预算", done["reason"])
        self.assertTrue(done["file"], "over budget still hands over what it has")
        for c in self.calls():
            self.assertEqual(c["argv"][c["argv"].index("--max-budget-usd") + 1], "0.03", "one runaway call must not outspend the task")

    def test_run_budget_pauses_the_line_and_a_restart_continues(self):
        self.cfg.budget = 0.02
        task = self.pipe.add("调研一个问题")
        deadline = time.time() + 10
        while not self.events("budget_pause") and time.time() < deadline:
            time.sleep(0.05)
        (pause,) = self.events("budget_pause")
        self.assertEqual(pause["budget"], 0.02)
        time.sleep(0.5)
        self.assertEqual([c["role"] for c in self.calls()], ["guard", "scout"], "nothing more is bought once the budget is gone")
        self.assertEqual(self.events("task_done"), [], "work that is paused is not failed")
        self.pipe.stop()
        self.store.close()
        self.cfg.budget = 0
        store, _ = self.start()
        self.assertEqual(self.wait_done(task, store)["status"], "passed")
        self.assertEqual(len(self.events("budget_resume", store)), 1, "the console must stop showing the pause")
        self.assertEqual([c["role"] for c in self.calls()].count("scout"), 2, "first research came from the checkpoint")

    def test_roles_can_run_on_different_models(self):
        self.cfg.models = {"guard": "haiku", "checker": "haiku", "judge": "opus"}
        self.cfg.fallback_model = "sonnet-fallback"
        self.run_task("调研一个问题")
        models = {c["role"]: c["argv"][c["argv"].index("--model") + 1] for c in self.calls()}
        self.assertEqual(models, {"guard": "haiku", "scout": "sonnet", "checker": "haiku", "writer": "sonnet", "judge": "opus"})
        for c in self.calls():
            self.assertEqual(c["argv"][c["argv"].index("--fallback-model") + 1], "sonnet-fallback")


class Housekeeping(LineCase):
    def test_archive_hides_finished_tasks_and_restore_brings_them_back(self):
        t1, _ = self.run_task("调研一个问题")
        t2, _ = self.run_task("把公告发到频道 [reject]")
        self.assertEqual(self.pipe.archive(), 2)
        self.assertEqual(self.pipe.archive(), 0, "archiving twice must not archive anything twice")
        t3, _ = self.run_task("调研另一个问题")
        self.assertEqual(self.pipe.archive(), 1)
        self.assertEqual([e["task"] for e in self.events("task_archived")], [t1, t2, t3])
        self.assertEqual(self.pipe.archive(restore=True), 3)
        self.assertEqual(self.pipe.archive(restore=True), 0)
        self.assertEqual(self.pipe.archive(), 3)

    def test_running_task_is_not_archived(self):
        self.pipe.add("查一个会卡住的问题 [hang]")
        self.assertEqual(self.pipe.archive(), 0)

    def test_inbox_file_is_drained_one_task_per_line(self):
        with open(self.pipe.inbox, "w", encoding="utf-8") as f:
            f.write("调研第一个问题\n\n调研第二个问题\n")
        self.pipe.tick()
        self.assertEqual([e["text"] for e in self.events("task_added")], ["调研第一个问题", "调研第二个问题"])
        self.assertFalse(os.path.exists(self.pipe.inbox))

    def test_brief_is_written_once_the_line_goes_quiet(self):
        self.run_task("调研一个问题")
        self.run_task("把公告发到频道 [reject]")
        self.pipe.tick()
        self.assertEqual(self.events("brief"), [], "no brief while the line might still be busy")
        self.pipe.idle_since = time.time() - pipeline.IDLE_BEFORE_BRIEF - 1
        self.pipe.tick()
        brief = self.events("brief")[0]
        self.assertEqual((brief["passed"], brief["below"], brief["rejected"], brief["failed"]), (1, 0, 1, 0))
        with open(os.path.join(self.cfg.out, brief["file"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("修订版答案。", text, "the brief carries each answer, so nobody has to open the file")
        self.pipe.idle_since = time.time() - 100
        self.pipe.tick()
        self.assertEqual(len(self.events("brief")), 1, "the same batch is briefed once")
