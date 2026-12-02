import unittest

from nightdesk.text import answer_of, main_part, parse_json, visible_len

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
