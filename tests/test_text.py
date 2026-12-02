import unittest

from nightdesk.text import answer_of, main_part, parse_cards, parse_json, points_of, seal, visible_len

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

