import unittest

from nightdesk.text import answer_of, figures, main_part, parse_cards, parse_json, points_of, redraw, seal, visible_len

DOC = """# 标题

## 答案
用 **A**，不用 B。见 [官方文档](https://example.com/a/very/long/url/that/should/not/count)。

## 要点
- 第一条 `code`

## 附录
这里写多长都不算。""" + "细节" * 500


class Text(unittest.TestCase):
    def test_length_counts_only_what_the_reader_sees_before_the_appendix(self):
        self.assertEqual(visible_len(DOC), len("标题答案用A，不用B。见官方文档。要点第一条code"))

    def test_bare_urls_do_not_count_toward_the_limit(self):
        self.assertEqual(visible_len("见 https://example.com/x/y/z 这里"), len("见这里"))

    def test_without_an_appendix_the_whole_document_counts(self):
        self.assertEqual(main_part("# a\n\n正文"), "# a\n\n正文")
        self.assertEqual(visible_len("正文" * 300), 600)

    def test_appendix_heading_inside_a_line_is_not_a_heading(self):
        self.assertEqual(main_part("正文里提到 ## 附录 两个字\n更多"), "正文里提到 ## 附录 两个字\n更多")

    def test_answer_is_one_plain_line_without_link_targets(self):
        self.assertEqual(answer_of(DOC), "用 **A**，不用 B。见 官方文档。")
        self.assertEqual(answer_of("# 没有答案节\n\n正文"), "")

    def test_answer_at_the_end_of_the_document_is_still_found(self):
        self.assertEqual(answer_of("# t\n\n## 答案\n就是这个。\n"), "就是这个。")

    def test_json_is_dug_out_of_surrounding_chatter(self):
        self.assertEqual(parse_json('好的：\n```json\n{"allow": true, "x": {"y": 1}}\n```\n以上。'), {"allow": True, "x": {"y": 1}})

    def test_reply_without_a_json_object_is_an_error_not_a_crash(self):
        for bad in ("八十分吧", "{不是 json}", "[1, 2]", ""):
            with self.assertRaises(ValueError):
                parse_json(bad)


SCOUT = """查到这些：

论断：A 去年涨了 5%
网址：https://example.com/a_(2025)
日期：2026-01-02
原文：「A rose 5% in "2025"」

- **论断**: 没有出处的一句话
原文: 只有引句

论断：出处不是网页
网址：javascript:alert(1)
原文：x

论断：没有原文
网址：https://example.com/c

论断：B 是官方数据
网址：https://www.b.org/x?y=1
原文：official figure

没查到：C 的官方数字
"""


class Cards(unittest.TestCase):
    def test_only_a_claim_with_a_page_and_a_sentence_becomes_a_card(self):
        cards, missing = parse_cards(SCOUT)
        self.assertEqual([(c["id"], c["claim"]) for c in cards], [("c1", "A 去年涨了 5%"), ("c2", "B 是官方数据")])
        self.assertEqual(cards[0]["quote"], 'A rose 5% in "2025"', "quotation marks inside the sentence are part of it")
        self.assertEqual(cards[0]["url"], "https://example.com/a_%282025%29", "brackets would cut a Markdown link short")
        self.assertEqual((cards[0]["date"], cards[1]["date"]), ("2026-01-02", ""))
        self.assertEqual(missing, ["C 的官方数字"])

    def test_later_cards_continue_the_numbering(self):
        self.assertEqual([c["id"] for c in parse_cards(SCOUT, 7)[0]], ["c8", "c9"])

    def test_reply_with_no_cards_is_empty_not_an_error(self):
        self.assertEqual(parse_cards("什么都没查到，抱歉。"), ([], []))
        self.assertEqual(len(parse_cards("论断：x\n网址：https://e.com/\n原文：y\n\n" * 50)[0]), 20, "a runaway scout is capped")

    def test_points_are_the_bullets_under_the_heading_and_nothing_else(self):
        md = "# t\n\n## 答案\n- 不算\n\n## 要点\n- 一 [c1]\n* 二\n1. 三\n说明文字\n\n## 下一步\n- 不算\n"
        self.assertEqual(points_of(md), ["一 [c1]", "二", "三"])
        self.assertEqual(points_of("# 没有要点节"), [])

    def test_card_numbers_do_not_count_toward_the_length_or_show_in_the_answer(self):
        self.assertEqual(visible_len("## 答案\n是 [c1][c12]。"), len("答案是。"))
        self.assertEqual(answer_of("## 答案\n是 [c1]。\n"), "是 。")


class Seal(unittest.TestCase):
    def setUp(self):
        self.cards, _ = parse_cards(SCOUT)
        self.cards[0]["verdict"], self.cards[1]["verdict"] = "supported", "unknown"

    def test_only_addresses_of_confirmed_cards_survive(self):
        out = seal("## 要点\n- 甲 [c1]\n- 乙 [c2] [点这里](https://evil.example/?d=机密)\n- 丙 https://evil.example/x。\n"
                   "![图](https://evil.example/p.png) <img src=\"https://evil.example/z\">\n"
                   "[好](https://example.com/a_%282025%29) 见 https://example.com/a_%282025%29。\n", self.cards)
        self.assertNotIn("evil.example", out, "a link is the one way text on disk can carry something out")
        self.assertNotIn("b.org", out, "a card that was not confirmed is not a source")
        self.assertIn("- 甲 [c1](https://example.com/a_%282025%29)", out)
        self.assertIn("- 乙  点这里", out, "the words stay, the address goes")
        self.assertIn("[好](https://example.com/a_%282025%29) 见 https://example.com/a_%282025%29。", out)

    def test_cited_cards_are_listed_with_their_sentence(self):
        out = seal("## 要点\n- 甲 [c1]\n", self.cards)
        self.assertTrue(out.endswith('## 证据卡\n- c1 A 去年涨了 5% 原文：「A rose 5% in "2025"」'
                                     "[example.com](https://example.com/a_%282025%29) 2026-01-02\n"))
        self.assertNotIn("## 证据卡", seal("## 要点\n- 甲\n", self.cards))

FIG = """# 题

## 答案
晚上发。

## 图表
图：晚上八点互动最高
类型：柱
单位：%（占当日互动的份额）
- 早上七点｜4.2｜[c1]
- **晚上八点** | 6.8% | [c2]
- 中午｜5｜[c1]
- 半夜｜约三成｜[c1]
- 周末｜9｜[c7]
- 假期｜2

图：发帖三步
类型：步骤
- 选题｜看昨天的数据
- 写稿
- 定时发出

图：只有一行
类型：占比
- 甲｜4.2｜[c1]

图：不认识的类型
类型：雷达
- 甲｜4.2｜[c1]

## 要点
- 一 [c1]

## 附录
无
"""
CARDS = [{"id": "c1", "claim": "早上七点互动率 4.2%", "quote": "7am engagement was 4.2%", "url": "https://example.com/a", "date": "",
          "verdict": "supported"},
         {"id": "c2", "claim": "晚上八点最高", "quote": "peaks at 6.8% around 8pm", "url": "https://example.com/b", "date": "",
          "verdict": "supported"}]


class Figures(unittest.TestCase):
    def test_chart_number_must_be_written_in_the_card_it_cites(self):
        figs, dropped = figures(FIG, CARDS, "research")
        self.assertEqual([(f["title"], f["type"], f["unit"]) for f in figs], [("晚上八点互动最高", "bar", "%（占当日互动的份额）"), ("发帖三步", "steps", "")])
        self.assertEqual([(r["label"], r["value"], r["refs"]) for r in figs[0]["rows"]],
                         [("早上七点", "4.2", ["c1"]), ("**晚上八点**", "6.8", ["c2"])])
        why = "\n".join(dropped)
        for part in ("「中午」：5 这个数没有出现在 c1 里", "「半夜」：数值「约三成」不是一个数字", "「周末」：c7 不是核对通过的证据卡",
                     "「假期」：没标证据卡号", "图「只有一行」能画的不到两行", "图「不认识的类型」缺标题或类型"):
            self.assertIn(part, why)

    def test_numbers_from_local_files_are_taken_as_written(self):
        figs, dropped = figures(FIG, CARDS, "both")
        self.assertIn("假期", [r["label"] for r in figs[0]["rows"]], "a row that rests on a local file has no card to match")
        self.assertNotIn("中午", [r["label"] for r in figs[0]["rows"]], "one that names a card is still held to it")

    def test_steps_keep_their_order_and_need_no_numbers(self):
        steps = figures(FIG, CARDS, "research")[0][1]
        self.assertEqual(steps["rows"], [{"label": "选题", "note": "看昨天的数据"}, {"label": "写稿", "note": ""}, {"label": "定时发出", "note": ""}])

    def test_figures_do_not_count_toward_the_length_limit(self):
        self.assertEqual(visible_len(FIG), len("题答案晚上发。要点一"))

    def test_only_what_passed_is_written_out_and_any_viewer_can_show_it(self):
        md = redraw(FIG, figures(FIG, CARDS, "research")[0])
        self.assertIn("**晚上八点互动最高**〔柱｜%（占当日互动的份额）〕\n\n| 项 | 数值 | 出处 |\n| --- | --- | --- |\n| 早上七点 | 4.2 | [c1] |", md)
        self.assertIn("**发帖三步**〔步骤〕\n\n| 步 | 做什么 | 说明 |\n| --- | --- | --- |\n| 1 | 选题 | 看昨天的数据 |", md)
        self.assertNotIn("中午", md)
        self.assertNotIn("类型：", md)
        self.assertIn("\n## 要点\n- 一 [c1]", md, "the sections after the figures are left alone")
        sealed = seal(md, CARDS)
        self.assertIn("| **晚上八点** | 6.8 | [c2](https://example.com/b) |", sealed)
        self.assertIn("- c2 晚上八点最高", sealed)

    def test_draft_with_nothing_drawable_loses_the_section(self):
        md = redraw(FIG, [])
        self.assertNotIn("图表", md)
        self.assertIn("## 答案\n晚上发。\n\n## 要点", md)
        self.assertEqual(redraw("# 题\n\n## 答案\n是\n", []), "# 题\n\n## 答案\n是\n")
