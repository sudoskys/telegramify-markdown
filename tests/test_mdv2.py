"""tests for entities_to_markdownv2"""

import pathlib
import unittest
from itertools import permutations

from telegramify_markdown import markdownify
from telegramify_markdown.entity import MessageEntity, utf16_len
from telegramify_markdown.mdv2 import (
    _escape_code,
    _escape_markdownv2,
    _escape_url,
    entities_to_markdownv2,
    split_markdownv2,
)

TESTS_DIR = pathlib.Path(__file__).parent


# ── 第一层：基础转义 ──


class EscapeMarkdownV2Test(unittest.TestCase):
    def test_escape_plain_text(self):
        """20 个特殊字符全部转义"""
        special = "_*[]()~`>#+-=|{}.!\\"
        result = _escape_markdownv2(special)
        # 每个字符前都应该有反斜杠
        for ch in special:
            self.assertIn(f"\\{ch}", result)

    def test_no_escape_needed(self):
        self.assertEqual(_escape_markdownv2("hello world"), "hello world")

    def test_mixed(self):
        self.assertEqual(_escape_markdownv2("a*b"), "a\\*b")


class EscapeCodeTest(unittest.TestCase):
    def test_escape_code(self):
        """code 内只转义 ` 和 \\"""
        self.assertEqual(_escape_code("a`b\\c*d"), "a\\`b\\\\c*d")

    def test_no_escape_needed(self):
        self.assertEqual(_escape_code("hello"), "hello")


class EscapeUrlTest(unittest.TestCase):
    def test_escape_url(self):
        """URL 内只转义 ) 和 \\"""
        self.assertEqual(_escape_url("http://a.com/b(c)d\\e"), "http://a.com/b(c\\)d\\\\e")

    def test_no_escape_needed(self):
        self.assertEqual(_escape_url("https://example.com"), "https://example.com")


# ── 第二层：单一 entity type ──


class BoldTest(unittest.TestCase):
    def test_bold(self):
        text = "hello world"
        entities = [MessageEntity(type="bold", offset=0, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "*hello* world")

    def test_bold_middle(self):
        text = "say hello please"
        entities = [MessageEntity(type="bold", offset=4, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "say *hello* please")


class ItalicTest(unittest.TestCase):
    def test_italic(self):
        text = "hello world"
        entities = [MessageEntity(type="italic", offset=0, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "_hello_ world")


class UnderlineTest(unittest.TestCase):
    def test_underline(self):
        text = "hello"
        entities = [MessageEntity(type="underline", offset=0, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "__hello__")


class StrikethroughTest(unittest.TestCase):
    def test_strikethrough(self):
        text = "deleted"
        entities = [MessageEntity(type="strikethrough", offset=0, length=7)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "~deleted~")


class SpoilerTest(unittest.TestCase):
    def test_spoiler(self):
        text = "secret"
        entities = [MessageEntity(type="spoiler", offset=0, length=6)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "||secret||")


class CodeTest(unittest.TestCase):
    def test_code(self):
        text = "use print()"
        entities = [MessageEntity(type="code", offset=4, length=7)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "use `print()`")

    def test_code_with_backtick(self):
        """code 内的反引号应被转义"""
        text = "a`b"
        entities = [MessageEntity(type="code", offset=0, length=3)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "`a\\`b`")

    def test_code_special_chars_not_escaped(self):
        """code 内的 * _ 等不应被转义"""
        text = "a*b_c"
        entities = [MessageEntity(type="code", offset=0, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "`a*b_c`")


class PreTest(unittest.TestCase):
    def test_fence_metadata_cannot_leak_into_visible_code(self):
        self.assertEqual(markdownify("```python title=demo\nvalue\n```"), "```python\nvalue\n```")

    def test_pre_no_lang(self):
        text = "line1\nline2"
        entities = [MessageEntity(type="pre", offset=0, length=11)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "```\nline1\nline2\n```")

    def test_pre_with_lang(self):
        text = "print(1)"
        entities = [MessageEntity(type="pre", offset=0, length=8, language="python")]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "```python\nprint(1)\n```")

    def test_adjacent_pre_blocks_do_not_gain_blank_line(self):
        text = "a\n\nb"
        entities = [
            MessageEntity(type="pre", offset=0, length=1, language="py"),
            MessageEntity(type="pre", offset=3, length=1, language="py"),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "```py\na\n```\n```py\nb\n```")

    def test_pre_before_text_keeps_single_separator_line(self):
        text = "a\n\ntext"
        entities = [MessageEntity(type="pre", offset=0, length=1, language="py")]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "```py\na\n```\ntext")


class TextLinkTest(unittest.TestCase):
    def test_text_link(self):
        text = "click here"
        entities = [MessageEntity(type="text_link", offset=0, length=10, url="https://example.com")]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "[click here](https://example.com)")

    def test_text_link_url_with_paren(self):
        text = "link"
        entities = [MessageEntity(type="text_link", offset=0, length=4, url="https://a.com/b(c)")]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "[link](https://a.com/b(c\\))")


class CustomEmojiTest(unittest.TestCase):
    def test_custom_emoji(self):
        text = "😀"
        entities = [MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="12345")]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "![😀](tg://emoji?id=12345)")


class DateTimeTest(unittest.TestCase):
    def test_date_time(self):
        text = "22:45 tomorrow"
        entities = [
            MessageEntity(
                type="date_time",
                offset=0,
                length=utf16_len(text),
                unix_time=1647531900,
                date_time_format="wDT",
            )
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "![22:45 tomorrow](tg://time?unix=1647531900&format=wDT)")

    def test_date_time_without_format(self):
        text = "22:45 tomorrow"
        entities = [
            MessageEntity(
                type="date_time",
                offset=0,
                length=utf16_len(text),
                unix_time=1647531900,
            )
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "![22:45 tomorrow](tg://time?unix=1647531900)")


class BlockquoteTest(unittest.TestCase):
    def test_quote_uses_whole_lines_and_stops_before_the_following_heading(self):
        self.assertEqual(markdownify("- > hi"), ">⦁ hi\n")
        self.assertEqual(markdownify("> - a\n# b"), ">⦁ a\n📌 *__b__*")

    def test_style_resumes_only_after_the_quote_terminating_newline(self):
        self.assertEqual(markdownify("> ||hidden\n\nrest||"), ">||hidden||\n||\nrest||")

    def test_blockquote_single_line(self):
        text = "quoted text"
        entities = [MessageEntity(type="blockquote", offset=0, length=11)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, ">quoted text")

    def test_blockquote_multi_line(self):
        text = "line1\nline2\nline3"
        entities = [MessageEntity(type="blockquote", offset=0, length=utf16_len(text))]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, ">line1\n>line2\n>line3")


class ExpandableBlockquoteTest(unittest.TestCase):
    def test_quote_continues_before_markers_after_a_newline(self):
        entities = [MessageEntity("expandable_blockquote", 0, 4), MessageEntity("bold", 0, 2)]
        self.assertEqual(entities_to_markdownv2("x\ny\n", entities), "**>*x\n>*y||\n")

    def test_normal_quote_after_expandable_quote_needs_a_separator(self):
        entities = [MessageEntity("expandable_blockquote", 0, 1), MessageEntity("blockquote", 2, 1)]
        self.assertEqual(entities_to_markdownv2("a\nb", entities), "**>a||\n**>b")

    def test_consecutive_quotes_share_a_style_across_the_line_break(self):
        entities = [
            MessageEntity("blockquote", 2, 1),
            MessageEntity("bold", 0, 3),
            MessageEntity("blockquote", 0, 1),
        ]
        self.assertEqual(entities_to_markdownv2("a\nb", entities), ">*a\n>b*")

    def test_expandable_blockquote(self):
        text = "summary\ndetails"
        entities = [MessageEntity(type="expandable_blockquote", offset=0, length=utf16_len(text))]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "**>summary\n>details||")

    def test_expandable_blockquote_with_same_range_bold(self):
        """相同范围的 bold 应在 expandable blockquote 标记前闭合。"""
        text = "line1\nline2"
        entities = [
            MessageEntity(type="bold", offset=0, length=utf16_len(text)),
            MessageEntity(type="expandable_blockquote", offset=0, length=utf16_len(text)),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "**>*line1\n>line2*||")


# ── 第三层：组合与边界 ──


class NestedEntityTest(unittest.TestCase):
    def test_italic_underline_separator_survives_heading_and_adjacency(self):
        self.assertEqual(markdownify("# *hey*"), "📌 *___hey_**__*")
        self.assertEqual(markdownify("##### *hey* there"), "_hey there_")
        self.assertEqual(
            entities_to_markdownv2("xy", [MessageEntity("italic", 0, 1), MessageEntity("underline", 1, 1)]),
            "_x_**__y__",
        )

    def test_crossing_styles_close_and_reopen_without_changing_coverage(self):
        entities = [MessageEntity("italic", 1, 2), MessageEntity("bold", 0, 2)]
        self.assertEqual(entities_to_markdownv2("abc", entities), "*a_b_*_c_")

    def test_invalid_ranges_cannot_switch_escaping_mode(self):
        invalid = [
            MessageEntity("code", 0, 0),
            MessageEntity("pre", 2, -2),
            MessageEntity("bold", 1, 1),
            MessageEntity("expandable_blockquote", 0, 4),
        ]
        self.assertEqual(entities_to_markdownv2("😀!", invalid), r"😀\!")

    def test_only_exact_boundaries_survive_between_adjacent_emoji(self):
        entities = [
            MessageEntity("bold", 2, 2),
            MessageEntity("code", 0, 3),
            MessageEntity("italic", 3, 2),
        ]
        self.assertEqual(entities_to_markdownv2("😀📌!", entities), r"😀*📌*\!")

    def test_user_mention_keeps_the_user_id(self):
        mention = MessageEntity("text_mention", 0, 3, user={"id": 123})
        self.assertEqual(entities_to_markdownv2("Ada", [mention]), "[Ada](tg://user?id=123)")
        self.assertEqual(entities_to_markdownv2("Ada", [mention.copy_with(user=None)]), "Ada")

    def test_nested_bold_italic(self):
        """嵌套 entity：bold 包含 italic"""
        text = "bold italic end"
        # bold: 整个文本
        # italic: "italic" (offset=5, length=6)
        entities = [
            MessageEntity(type="bold", offset=0, length=15),
            MessageEntity(type="italic", offset=5, length=6),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "*bold _italic_ end*")

    def test_nested_italic_in_bold(self):
        """bold(0-10) 包含 italic(3-7)"""
        text = "abcdefghij"
        entities = [
            MessageEntity(type="bold", offset=0, length=10),
            MessageEntity(type="italic", offset=3, length=4),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "*abc_defg_hij*")

    def test_same_range_bold_underline(self):
        """相同范围的 bold+underline 应正确嵌套，不交叉"""
        text = "hello"
        entities = [
            MessageEntity(type="bold", offset=0, length=5),
            MessageEntity(type="underline", offset=0, length=5),
        ]
        result = entities_to_markdownv2(text, entities)
        # 应该是 *__hello__* 或 __*hello*__，不能交叉
        self.assertIn("hello", result)
        # 验证不会出现交叉标记
        self.assertNotIn("*__hello*__", result)
        self.assertNotIn("__*hello__*", result)


class CodeSharingRangeTest(unittest.TestCase):
    def test_code_is_innermost_for_every_order_of_stacked_styles(self):
        entities = [MessageEntity(kind, 2, 3) for kind in ("code", "italic", "bold")]
        for order in permutations(entities):
            self.assertEqual(entities_to_markdownv2("📌a_b", list(order)), "📌*_`a_b`_*")

    def test_code_from_markdown_and_clipped_code_have_the_same_nesting(self):
        self.assertEqual(markdownify("Run **`npm i`** now"), "Run *`npm i`* now")
        self.assertEqual(
            split_markdownv2("ab😀cd", [MessageEntity("code", 2, 2), MessageEntity("bold", 0, 6)], 6),
            ["*ab*", "*`😀`*", "*cd*"],
        )

    def test_style_that_starts_inside_code_resumes_after_it(self):
        entities = [MessageEntity("italic", 1, 4), MessageEntity("code", 0, 3)]
        self.assertEqual(entities_to_markdownv2("a_b📌", entities), "`a_b`_📌_")

    def test_pre_is_literal_even_if_a_style_starts_inside_it(self):
        entities = [MessageEntity("pre", 0, 3, language="py"), MessageEntity("bold", 1, 1)]
        self.assertEqual(entities_to_markdownv2("a_b", entities), "```py\na_b\n```")

    def test_code_is_innermost_when_ranges_are_equal(self):
        """Markers inside backticks are literal, so code has to be the inner entity"""
        cases = [
            (MessageEntity(type="bold", offset=0, length=3), "*`a_b`*"),
            (
                MessageEntity(type="text_link", offset=0, length=3, url="https://a.io"),
                "[`a_b`](https://a.io)",
            ),
        ]
        code = MessageEntity(type="code", offset=0, length=3)
        for outer, expected in cases:
            # convert() lists the code entity first; the order must not matter.
            for entities in ([code, outer], [outer, code]):
                with self.subTest(outer=outer.type, first=entities[0].type):
                    self.assertEqual(entities_to_markdownv2("a_b", entities), expected)


class AdjacentEntityTest(unittest.TestCase):
    def test_adjacent_entities(self):
        """相邻 entity：bold 紧接 italic"""
        text = "bolditalic"
        entities = [
            MessageEntity(type="bold", offset=0, length=4),
            MessageEntity(type="italic", offset=4, length=6),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "*bold*_italic_")


class EmojiUtf16Test(unittest.TestCase):
    def test_emoji_utf16_offset(self):
        """emoji 的 UTF-16 offset 正确性"""
        # 📌 = U+1F4CC = 2 UTF-16 code units
        text = "📌bold"
        entities = [MessageEntity(type="bold", offset=2, length=4)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "📌*bold*")

    def test_emoji_before_and_after(self):
        text = "📌hello📌"
        entities = [MessageEntity(type="bold", offset=2, length=5)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "📌*hello*📌")


class NoEntitiesTest(unittest.TestCase):
    def test_no_entities(self):
        text = "hello *world*"
        result = entities_to_markdownv2(text, [])
        self.assertEqual(result, "hello \\*world\\*")

    def test_none_entities(self):
        text = "hello"
        result = entities_to_markdownv2(text, None)
        self.assertEqual(result, "hello")


class SplitMarkdownV2Test(unittest.TestCase):
    def test_short_chunks_can_still_split_around_astral_characters(self):
        self.assertEqual(split_markdownv2("📌!", [], 3), ["📌", r"\!"])
        self.assertEqual(
            split_markdownv2("📌a", [MessageEntity("bold", 0, 3)], 4),
            ["*📌*", "*a*"],
        )

    def test_single_character_fits_after_omitting_blank_chunk(self):
        self.assertEqual(split_markdownv2(" !", [], 2), [r"\!"])

    def test_unsplittable_output_raises(self):
        for text, limit in [("!", 1), ("📌", 1), ("", 0)]:
            with self.subTest(text=text, limit=limit), self.assertRaises(ValueError):
                split_markdownv2(text, [], limit)

    def test_split_respects_rendered_limit_after_escaping(self):
        text = ("a.b! " * 30).strip()
        chunks = split_markdownv2(text, [], max_utf16_len=20)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(utf16_len(chunk), 20)
        self.assertEqual("".join(chunks), entities_to_markdownv2(text, []))

    def test_split_exp2_respects_telegram_limit(self):
        from telegramify_markdown import convert

        md = (TESTS_DIR / "exp2.md").read_text(encoding="utf-8")
        text, entities = convert(md)
        chunks = split_markdownv2(text, entities, max_utf16_len=4096)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(utf16_len(chunk), 4096)


class EmptyTextTest(unittest.TestCase):
    def test_empty_text(self):
        result = entities_to_markdownv2("", [])
        self.assertEqual(result, "")

    def test_empty_text_none_entities(self):
        result = entities_to_markdownv2("", None)
        self.assertEqual(result, "")


class RoundtripTest(unittest.TestCase):
    """使用 convert() 的输出做往返验证"""

    def test_roundtrip_basic(self):
        """convert 的输出经过 entities_to_markdownv2 应生成合法 MarkdownV2"""
        from telegramify_markdown.converter import convert

        text, entities = convert("**bold** and _italic_")
        result = entities_to_markdownv2(text, entities)
        # 验证结果包含预期标记
        self.assertIn("*", result)
        self.assertIn("_", result)

    def test_roundtrip_code(self):
        from telegramify_markdown.converter import convert

        text, entities = convert("use `print()` function")
        result = entities_to_markdownv2(text, entities)
        self.assertIn("`", result)

    def test_roundtrip_link(self):
        from telegramify_markdown.converter import convert

        text, entities = convert("[click](https://example.com)")
        result = entities_to_markdownv2(text, entities)
        self.assertIn("[", result)
        self.assertIn("https://example.com", result)

    def test_markdownify_blockquote_before_code_block_without_blank_line(self):
        md = ">Text example 1\n```py\nSecond line example\nThird line example\n```"
        result = markdownify(md, latex_escape=False)
        self.assertEqual(
            result,
            ">Text example 1\n```py\nSecond line example\nThird line example\n```",
        )

    def test_markdownify_blockquote_before_code_block_with_blank_line(self):
        md = ">Text example 1\n\n```py\nSecond line example\nThird line example\n```"
        result = markdownify(md, latex_escape=False)
        self.assertEqual(
            result,
            ">Text example 1\n\n```py\nSecond line example\nThird line example\n```",
        )


class SpecialCharInEntityTest(unittest.TestCase):
    """entity 内部包含特殊字符"""

    def test_bold_with_special_chars(self):
        """bold 内的特殊字符也需要转义"""
        text = "a.b"
        entities = [MessageEntity(type="bold", offset=0, length=3)]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "*a\\.b*")


class PreBeforeBlockquoteTest(unittest.TestCase):
    """pre block 与 blockquote 共存时的行映射"""

    def test_pre_before_blockquote(self):
        """pre block 在 blockquote 前面，``` 不应干扰 blockquote 行索引"""
        text = "code\nquoted"
        entities = [
            MessageEntity(type="pre", offset=0, length=4),
            MessageEntity(type="blockquote", offset=5, length=6),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertIn(">quoted", result)
        self.assertNotIn(">code", result)

    def test_pre_inside_blockquote_keeps_prefixes_out_of_code(self):
        source = "> quote\n> ```py\n> a\n> b\n> ```\n> after"
        self.assertEqual(markdownify(source), ">quote\n>```py\na\nb```\n>after")

    def test_blockquote_not_at_start(self):
        """blockquote 不在文本开头"""
        text = "normal\nquoted"
        entities = [
            MessageEntity(type="blockquote", offset=7, length=6),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertEqual(result, "normal\n>quoted")

    def test_multiple_pre_before_blockquote(self):
        """多个 pre block 在 blockquote 前面"""
        text = "a\nb\nquoted"
        entities = [
            MessageEntity(type="pre", offset=0, length=1),
            MessageEntity(type="pre", offset=2, length=1),
            MessageEntity(type="blockquote", offset=4, length=6),
        ]
        result = entities_to_markdownv2(text, entities)
        self.assertIn(">quoted", result)


if __name__ == "__main__":
    unittest.main()
