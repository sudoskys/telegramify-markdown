"""Property-based fuzz tests for the converters and splitters.

Inputs mix Markdown syntax fragments with arbitrary Unicode so that Hypothesis
reaches nested and malformed structures. Set HYPOTHESIS_PROFILE=thorough (or run
``pdm run test-fuzz``) for a longer search than the default CI budget.
"""

import logging
import os
import re
import unittest
from html.parser import HTMLParser

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from telegramify_markdown import (
    MessageEntity,
    convert,
    entities_to_markdownv2,
    richify,
    split_entities,
    split_markdownv2,
    split_rich,
)
from telegramify_markdown.entity import utf16_len

settings.register_profile(
    "ci", max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.register_profile(
    "thorough", max_examples=5000, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

_FRAGMENTS = [
    "\n", "\n\n", " ", "  \n", "\t", "    ",
    "# ", "## ", "###### ", "> ", ">> ", "- ", "* ", "1. ", "10) ", "- [ ] ", "- [x] ",
    "**", "*", "_", "__", "~~", "~", "`", "``", "```", "```python\n", "~~~js\n", "\n```\n",
    "||", "$", "$$", "\\(", "\\)", "\\", "[", "](", ")", "![", "[^1]", "[^1]: ",
    "| a | b |\n", "|---|:-:|\n", " | ", "---\n", "***\n",
    "<", ">", "&", "&amp;", "&lt;", "&#x1F600;", '"', "'",
    "<b>", "</b>", "<br>", "<details>", "<!-- -->",
    "https://example.com/a_b?c=d&e", "<https://example.com>", "user@example.com",
    "😀", "👨‍👩‍👧", "🇨🇳", "​", "‮", "中文", "é", "\U0001d400",
    "\\frac{a}{b}", "\\alpha", "^2", "_{i}",
]

markdown_text = st.lists(
    st.one_of(st.sampled_from(_FRAGMENTS), st.text(max_size=12)),
    max_size=60,
).map("".join)


def _is_surrogate_boundary(text: str, utf16_offset: int) -> bool:
    """Whether a UTF-16 offset falls on a code point boundary of text."""
    position = 0
    for char in text:
        if position == utf16_offset:
            return True
        position += 2 if ord(char) > 0xFFFF else 1
        if position > utf16_offset:
            return False
    return position == utf16_offset


class _TagBalance(HTMLParser):
    """Collects tag nesting errors in an HTML fragment."""

    VOID = {"br", "hr", "img", "input"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}>, open: {self.stack}")
            return
        self.stack.pop()


def _tag_errors(html_text: str) -> list[str]:
    parser = _TagBalance()
    parser.feed(html_text)
    parser.close()
    return parser.errors + [f"unclosed <{tag}>" for tag in parser.stack]


def _visible_text(html_text: str) -> str:
    """Rendered text without markup and without whitespace."""

    class _Text(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []

        def handle_data(self, data):
            self.parts.append(data)

    parser = _Text()
    parser.feed(html_text)
    parser.close()
    return re.sub(r"\s+", "", "".join(parser.parts))


class EntityFuzzTest(unittest.TestCase):
    """convert() and split_entities() keep entities inside their text."""

    @given(markdown_text, st.booleans())
    def test_convert_entities_stay_in_bounds(self, markdown, latex_escape):
        text, entities = convert(markdown, latex_escape=latex_escape)
        total = utf16_len(text)
        for entity in entities:
            self.assertGreater(entity.length, 0, entity)
            self.assertGreaterEqual(entity.offset, 0, entity)
            self.assertLessEqual(entity.offset + entity.length, total, entity)
            self.assertTrue(_is_surrogate_boundary(text, entity.offset), entity)
            self.assertTrue(_is_surrogate_boundary(text, entity.offset + entity.length), entity)
        entities_to_markdownv2(text, entities)

    @given(markdown_text, st.integers(min_value=1, max_value=80))
    def test_split_matches_character_by_character_packing(self, markdown, limit):
        text, entities = convert(markdown)
        widths = [len(char.encode("utf-16-le")) // 2 for char in text]
        if any(width > limit for width in widths):
            with self.assertRaises(ValueError):
                split_entities(text, entities, limit)
            return

        # Reference model packs one character at a time and checks every
        # entity against every chunk, including chunks skipped as blank.
        expected = []
        start = offset = 0
        while start < len(text):
            end = start
            remaining = limit
            while end < len(text) and widths[end] <= remaining:
                remaining -= widths[end]
                end += 1
            if end < len(text) and "\n" in text[start:end]:
                end = text.rindex("\n", start, end) + 1
            stop = offset + sum(widths[start:end])
            if text[start:end].strip():
                group = []
                for entity in entities:
                    overlap = range(
                        max(entity.offset, offset), min(entity.offset + entity.length, stop)
                    )
                    if overlap:
                        group.append(
                            dict(entity.to_dict(), offset=overlap.start - offset, length=len(overlap))
                        )
                expected.append((text[start:end], group))
            start, offset = end, stop

        chunks = split_entities(text, entities, limit)
        self.assertEqual(
            [(chunk, [e.to_dict() for e in group]) for chunk, group in chunks],
            expected,
        )


class MarkdownV2FuzzTest(unittest.TestCase):
    @given(
        st.text(alphabet="a中文😀🇨🇳_*[]()~`>#+-=|{}.!\\", min_size=1, max_size=150),
        st.integers(min_value=14, max_value=80),
    )
    def test_split_styled_code_round_trips(self, text, limit):
        length = len(text.encode("utf-16-le")) // 2
        entities = [MessageEntity(kind, 0, length) for kind in ("code", "italic", "underline")]
        chunks = split_markdownv2(text, entities, limit)
        decoded = []
        for chunk in chunks:
            self.assertLessEqual(len(chunk.encode("utf-16-le")) // 2, limit)
            match = re.fullmatch(r"___`((?:[^\\`]|\\[\\`])+)`_\*\*__", chunk)
            self.assertIsNotNone(match, chunk)
            decoded.append(re.sub(r"\\(.)", r"\1", match[1]))
        self.assertEqual("".join(decoded), text)


class RichFuzzTest(unittest.TestCase):
    """richify() and split_rich() produce well-formed chunks within budget."""

    @given(markdown_text)
    def test_richify_html_is_well_formed(self, markdown):
        html_text = richify(markdown).html
        self.assertEqual(_tag_errors(html_text), [], html_text)

    @given(markdown_text, st.integers(min_value=64, max_value=2048))
    def test_split_rich_chunks_are_well_formed_and_lossless(self, markdown, byte_limit):
        rich = richify(markdown)
        logger = logging.getLogger("telegramify_markdown")
        records: list[logging.LogRecord] = []
        handler = logging.Handler(logging.WARNING)
        handler.emit = records.append
        logger.addHandler(handler)
        try:
            chunks = split_rich(rich, byte_limit=byte_limit)
        finally:
            logger.removeHandler(handler)

        for chunk in chunks:
            self.assertEqual(_tag_errors(chunk.html), [], chunk.html)
            if len(chunk.html.encode("utf-8")) > byte_limit:
                # The PRD allows an unsplittable block to pass through, but
                # never silently.
                self.assertTrue(
                    records,
                    chunk.html,
                )
        self.assertEqual(
            "".join(_visible_text(chunk.html) for chunk in chunks),
            _visible_text(rich.html),
        )

    @given(
        st.sampled_from(["", "python", "c++", "js"]),
        st.text(alphabet=st.sampled_from("ab <&>\"'\n😀中"), min_size=1, max_size=3000),
        st.integers(min_value=64, max_value=1024),
    )
    def test_oversized_code_block_splits_into_code_blocks(self, language, code, byte_limit):
        rich = richify(f"```{language}\n{code}\n```")
        chunks = split_rich(rich, byte_limit=byte_limit)
        open_tag = f'<pre><code class="language-{language}">' if language else "<pre>"
        close_tag = "</code></pre>" if language else "</pre>"
        for chunk in chunks:
            self.assertTrue(chunk.html.startswith(open_tag), chunk.html)
            self.assertTrue(chunk.html.endswith(close_tag), chunk.html)
            self.assertLessEqual(len(chunk.html.encode("utf-8")), byte_limit)
        self.assertEqual(
            "".join(_visible_text(chunk.html) for chunk in chunks),
            _visible_text(rich.html),
        )


if __name__ == "__main__":
    unittest.main()
