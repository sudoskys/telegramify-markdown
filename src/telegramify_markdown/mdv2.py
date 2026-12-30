"""Render UTF-16 entity ranges as Telegram MarkdownV2."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from itertools import pairwise

from telegramify_markdown.entity import (
    MessageEntity,
    _entities_by_range,
    _utf16_offsets,
    split_entities,
    utf16_len,
)


def _escape_table(chars: str) -> dict[int, str]:
    return str.maketrans({ch: "\\" + ch for ch in chars})


_MDV2_TRANS = _escape_table("_*[]()~`>#+-=|{}.!\\")
_CODE_TRANS = _escape_table("`\\")
_URL_TRANS = _escape_table(")\\")


def _escape_markdownv2(text: str) -> str:
    return text.translate(_MDV2_TRANS)


def _escape_code(text: str) -> str:
    return text.translate(_CODE_TRANS)


def _escape_url(url: str) -> str:
    return url.translate(_URL_TRANS)


_QUOTES = ("blockquote", "expandable_blockquote")
_CODE = ("pre", "code")
_STYLES = {"bold": "*", "underline": "__", "italic": "_", "strikethrough": "~", "spoiler": "||"}
# For equal spans, backticks must open last. Every marker inside them is literal.
_ORDER = {
    kind: rank for rank, kind in enumerate(
        (*_QUOTES, "text_link", "text_mention", "custom_emoji", "date_time", *_STYLES, *_CODE)
    )
}


def _nesting_key(entity: MessageEntity) -> tuple[bool, int, int, int]:
    return (entity.type not in _QUOTES, entity.offset, -entity.length, _ORDER[entity.type])


def _runs(
    text: str, entities: list[MessageEntity]
) -> Iterator[tuple[int, int, list[MessageEntity]]]:
    """Yield Python slices and their outer-to-inner formatting at each boundary."""
    indices = dict(zip(_utf16_offsets(text), range(len(text) + 1)))
    total = next(reversed(indices))
    events: dict[int, list[MessageEntity]] = {0: []}
    quote_breaks: set[int] = set()
    lines: list[int] = []
    for entity in entities:
        start, end = entity.offset, entity.offset + entity.length
        if end <= start or start not in indices or end not in indices or entity.type not in _ORDER:
            continue
        if entity.type in _QUOTES:
            # MarkdownV2 can quote only whole lines. Include any list prefix
            # and leave the terminating newline free of inline markers.
            if not lines:
                lines = [0] + [offset + 1 for offset, char in zip(indices, text) if char == "\n"]
            start = lines[bisect_right(lines, start) - 1]
            following = bisect_left(lines, end)
            if following < len(lines):
                end = lines[following] - 1
                quote_breaks.add(end)
                events.setdefault(end + 1, [])
            else:
                end = total
            if start >= end:
                continue
            entity = entity.copy_with(offset=start, length=end - start)
        events.setdefault(start, []).append(entity)
        events.setdefault(end, []).append(entity)

    # A style can cover a character only once. Of overlapping occurrences
    # keep the one ending last, bounding active state by the number of kinds.
    active: dict[str, MessageEntity] = {}
    positions = sorted(events)
    positions.append(total)
    for offset, stop in pairwise(positions):
        for entity in events[offset]:
            kind = "blockquote" if entity.type in _QUOTES else entity.type
            old = active.get(kind)
            if entity.offset == offset:
                if old is None or offset + entity.length > old.offset + old.length:
                    active[kind] = entity
            elif old is entity:
                del active[kind]

        if offset in quote_breaks and "blockquote" not in active:
            yield indices[offset], indices[stop], []
            continue
        stack = list(active.values())
        if len(stack) > 1:
            stack.sort(key=_nesting_key)
            for i, entity in enumerate(stack):
                if entity.type in _CODE:
                    del stack[i + 1:]
                    break
        yield indices[offset], indices[stop], stack


def _markers(entity: MessageEntity) -> tuple[str, str]:
    kind = entity.type
    if kind in _STYLES:
        return _STYLES[kind], _STYLES[kind]
    if kind == "blockquote":
        return ">", ""
    if kind == "expandable_blockquote":
        return "**>", "||"
    if kind == "code":
        return "`", "`"
    if kind == "pre":
        # TDLib reads only the first word as the language. Additional info
        # would become visible code, and a backtick could close the fence.
        words = (entity.language or "").partition("`")[0].split(maxsplit=1)
        return "```" + (words[0] if words else "") + "\n", "```"
    if kind == "text_link":
        return "[", f"]({_escape_url(entity.url or '')})"
    if kind == "text_mention":
        user_id = (entity.user or {}).get("id")
        return ("[", f"](tg://user?id={user_id})") if user_id else ("", "")
    if kind == "custom_emoji":
        return "![", f"](tg://emoji?id={entity.custom_emoji_id or ''})"
    if kind == "date_time":
        unix = "" if entity.unix_time is None else str(entity.unix_time)
        url = f"tg://time?unix={unix}"
        if entity.date_time_format is not None:
            url += f"&format={_escape_url(entity.date_time_format)}"
        return "![", f"]({url})"
    raise ValueError(f"Unknown MarkdownV2 entity type {kind!r}")


def entities_to_markdownv2(text: str, entities: list[MessageEntity] | None = None) -> str:
    """Render text and UTF-16 entities for Telegram's MarkdownV2 parse mode.

    Ignore unsupported entities and empty or invalid ranges. Crossing styles
    are closed and reopened at the intersection. Code contents stay literal.
    """
    if not text or not entities:
        return _escape_markdownv2(text)

    parts: list[str] = []
    opened: list[tuple[MessageEntity, str]] = []

    def marker(tag: str) -> None:
        # Telegram greedily reads two underscores as underline. An empty
        # bold span separates an italic marker from the next underscore.
        if tag in ("_", "__") and parts and parts[-1] == "_":
            parts.append("**")
        if tag:
            parts.append(tag)

    for start, end, stack in _runs(text, entities):
        common = 0
        while (
            common < len(opened)
            and common < len(stack)
            and opened[common][0] is stack[common]
        ):
            common += 1

        while len(opened) > common:
            entity, close = opened.pop()
            # Keep standalone fences on their own lines without adding a
            # newline to an inline or quoted code span.
            if entity.type == "pre" and not opened:
                if start == len(text):
                    parts.append("\n")
                elif text.startswith("\n\n", start, end):
                    parts.append("\n")
                    start += 1
            marker(close)

        while len(opened) < len(stack):
            entity = stack[len(opened)]
            opening, close = _markers(entity)
            marker(opening)
            opened.append((entity, close))

        segment = text[start:end]
        if stack and stack[-1].type in _CODE:
            parts.append(_escape_code(segment))
        elif stack and stack[0].type in _QUOTES:
            # A quote continues only if '>' immediately follows the newline,
            # even when the next token closes a style or expandable quote.
            parts.append(_escape_markdownv2(segment).replace("\n", "\n>"))
        else:
            parts.append(_escape_markdownv2(segment))

    return "".join(parts)


def split_markdownv2(
    text: str,
    entities: list[MessageEntity] | None = None,
    max_utf16_len: int = 4096,
) -> list[str]:
    """Split text/entities into MarkdownV2 strings that fit Telegram's length limit.

    ``split_entities()`` limits the plain text length. MarkdownV2 adds escapes and
    formatting markers, so a plain-text chunk near 4096 code units can still become
    too long after ``entities_to_markdownv2()``. This helper splits by the rendered
    MarkdownV2 length instead. Raise ValueError for a nonpositive limit or
    when even one character with its markers and escapes cannot fit.
    """
    pending = split_entities(text, entities or [], max_utf16_len)
    pending.reverse()
    chunks: list[str] = []
    while pending:
        chunk, group = pending.pop()
        rendered = entities_to_markdownv2(chunk, group)
        if utf16_len(rendered) <= max_utf16_len:
            chunks.append(rendered)
            continue

        # Bisect at a code point boundary, never in the middle of a surrogate
        # pair. Each step shortens both children even when one is all whitespace.
        if len(chunk) == 1:
            raise ValueError("A single character renders longer than max_utf16_len in MarkdownV2")
        mid = len(chunk) // 2
        left, right = chunk[:mid], chunk[mid:]
        cut = utf16_len(left)
        before, after = _entities_by_range(group, [(0, cut), (cut, utf16_len(chunk))])
        if right.strip():
            pending.append((right, after))
        if left.strip():
            pending.append((left, before))

    return chunks
