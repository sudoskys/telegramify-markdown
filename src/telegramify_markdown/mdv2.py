"""Render UTF-16 entity ranges as Telegram MarkdownV2."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from telegramify_markdown.entity import (
    MessageEntity,
    _entities_by_range,
    _surrogate_offsets,
    split_entities,
    utf16_len,
)


_RESERVED = "_*[]()~`>#+-=|{}.!\\"
_NEEDS_ESCAPE = re.compile(f"[{re.escape(_RESERVED)}]")
_MDV2_TRANS = str.maketrans({ch: "\\" + ch for ch in _RESERVED})


def _escape_markdownv2(text: str) -> str:
    return text.translate(_MDV2_TRANS)


def _escape_code(text: str) -> str:
    return text.replace("\\", "\\\\").replace("`", "\\`")


def _escape_url(url: str) -> str:
    return url.replace("\\", "\\\\").replace(")", "\\)")


_QUOTES = ("blockquote", "expandable_blockquote")
_CODE = ("pre", "code")
_STYLES = {
    "bold": ("*", "*"),
    "underline": ("__", "__"),
    "italic": ("_", "_"),
    "strikethrough": ("~", "~"),
    "spoiler": ("||", "||"),
}
# For equal spans, backticks must open last. Every marker inside them is literal.
_ORDER = {
    kind: rank
    for rank, kind in enumerate(
        (*_QUOTES, "text_link", "text_mention", "custom_emoji", "date_time", *_STYLES, *_CODE)
    )
}


_Span = tuple[int, int, MessageEntity]


def _spans(text: str, entities: list[MessageEntity]) -> list[_Span]:
    """Resolve UTF-16 offsets once and align quotes to complete lines."""
    interiors = _surrogate_offsets(text)
    size = len(text) + len(interiors)
    spans: list[_Span] = []
    quotes: list[_Span] = []
    lines: list[int] = []
    for entity in entities:
        start, end = entity.offset, entity.offset + entity.length
        if not 0 <= start < end <= size or entity.type not in _ORDER:
            continue
        if interiors:
            left = bisect_left(interiors, start)
            right = bisect_left(interiors, end, left)
            if (left < len(interiors) and interiors[left] == start) or (
                right < len(interiors) and interiors[right] == end
            ):
                continue
            start -= left
            end -= right
        if entity.type in _QUOTES:
            if text[end - 1] == "\n":
                end -= 1
            if (start and text[start - 1] != "\n") or (end < len(text) and text[end] != "\n"):
                if not lines:
                    lines = [0] + [i + 1 for i, char in enumerate(text) if char == "\n"]
                start = lines[bisect_right(lines, start) - 1]
                following = bisect_left(lines, end + 1)
                end = lines[following] - 1 if following < len(lines) else len(text)
            if start >= end:
                continue
            quotes.append((start, end, entity))
        else:
            spans.append((start, end, entity))

    # Telegram treats consecutive lines starting with ">" as a single quote.
    if quotes:
        quotes.sort(key=lambda q: q[0])
        first, last, quote = quotes[0]
        for start, end, entity in quotes[1:]:
            if start <= last or (
                start == last + 1 and quote.type == entity.type == "blockquote"
            ):
                last = max(last, end)
            else:
                spans.append((first, last, quote))
                first, last, quote = start, end, entity
        spans.append((first, last, quote))
    spans.sort(key=lambda s: (s[0], s[2].type not in _QUOTES, -s[1], _ORDER[s[2].type]))
    return spans


def _markers(entity: MessageEntity) -> tuple[str, str]:
    kind = entity.type
    if kind in _STYLES:
        return _STYLES[kind]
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


@dataclass(slots=True)
class _Frame:
    # A crossing span closes at its parent's boundary, then resumes until end.
    stop: int
    end: int
    entity: MessageEntity
    close: str


def entities_to_markdownv2(text: str, entities: list[MessageEntity] | None = None) -> str:
    """Render text and UTF-16 entities for Telegram's MarkdownV2 parse mode.

    Ignore unsupported entities and empty or invalid ranges. Crossing styles
    are closed and reopened at the intersection. Code contents stay literal.
    """
    if not text or not entities:
        return _escape_markdownv2(text)

    needs_escape = _NEEDS_ESCAPE.search(text) is not None
    parts: list[str] = []
    opened: list[_Frame] = []
    resume: list[_Frame] = []
    cursor = 0

    def marker(tag: str) -> None:
        # Empty bold separates ambiguous underscores and prevents a quote
        # after an expandable quote from turning its "||" into a spoiler.
        if tag in ("_", "__") and parts and parts[-1] == "_":
            parts.append("**")
        elif tag == ">" and parts[-2:] == ["||", "\n"]:
            parts.append("**")
        if tag:
            parts.append(tag)

    def emit(stop: int) -> None:
        nonlocal cursor
        body = text[cursor:stop]
        in_code = opened and opened[-1].entity.type in _CODE
        if needs_escape:
            body = _escape_code(body) if in_code else _escape_markdownv2(body)
        if not in_code and opened and opened[0].entity.type in _QUOTES:
            body = body.replace("\n", "\n>")
        parts.append(body)
        cursor = stop

    def begin(entity: MessageEntity, end: int) -> None:
        stop = min(end, opened[-1].stop) if opened else end
        opening, close = _markers(entity)
        marker(opening)
        opened.append(_Frame(stop, end, entity, close))

    def reopen() -> None:
        while resume:
            frame = resume.pop()
            if frame.end > cursor:
                begin(frame.entity, frame.end)

    def advance(target: int) -> None:
        nonlocal cursor
        while opened and opened[-1].stop <= target:
            pos = opened[-1].stop
            if pos > cursor:
                emit(pos)
            while opened and opened[-1].stop == pos:
                frame = opened.pop()
                if frame.entity.type == "pre" and not opened:
                    if pos == len(text):
                        parts.append("\n")
                    elif text.startswith("\n\n", pos, target):
                        parts.append("\n")
                        cursor += 1
                marker(frame.close)
                if frame.end > pos:
                    resume.append(frame)
                if frame.entity.type in _QUOTES and pos < len(text):
                    emit(pos + 1)
            if resume:
                reopen()
        if target > cursor:
            emit(target)

    for start, end, entity in _spans(text, entities):
        if start > cursor:
            advance(start)
        # No marker is meaningful inside backticks. Keep any visible tail.
        while opened and opened[-1].entity.type in _CODE and end > cursor:
            advance(opened[-1].stop)
        if end <= cursor:
            continue
        if not opened:
            begin(entity, end)
        elif entity.type in _QUOTES:
            # Quotes must be outermost even when a style starts on an earlier line.
            while opened:
                frame = opened.pop()
                marker(frame.close)
                resume.append(frame)
            begin(entity, end)
            reopen()
        else:
            # One frame per kind bounds stack depth even for repeated styles.
            for i, frame in enumerate(opened):
                if frame.entity.type == entity.type:
                    if end > frame.end:
                        frame.end = end
                        frame.stop = min(end, opened[i - 1].stop) if i else end
                    break
            else:
                begin(entity, end)

    advance(len(text))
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
