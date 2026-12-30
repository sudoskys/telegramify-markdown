from __future__ import annotations

import dataclasses
from bisect import bisect_right
from collections.abc import Iterator
from typing import Optional


def utf16_len(text: str) -> int:
    """Return the length of text measured in UTF-16 code units.

    Telegram measures entity offsets and lengths in UTF-16 code units,
    not Python str characters. Characters outside the BMP (codepoint > 0xFFFF)
    take 2 UTF-16 code units (a surrogate pair); all others take 1.
    """
    # surrogatepass counts a lone surrogate as one code unit; a plain encode
    # raises on it.
    if text.isascii():
        return len(text)
    return len(text.encode("utf-16-le", "surrogatepass")) >> 1


@dataclasses.dataclass(slots=True)
class MessageEntity:
    """Telegram-compatible MessageEntity.

    offset and length are in UTF-16 code units.
    This is library-agnostic -- not tied to any specific bot library.
    """

    type: str
    offset: int
    length: int
    url: Optional[str] = None
    language: Optional[str] = None
    custom_emoji_id: Optional[str] = None
    user: Optional[dict] = None
    unix_time: Optional[int] = None
    date_time_format: Optional[str] = None

    def to_dict(self) -> dict:
        """Convert to a dict suitable for the Telegram Bot API."""
        result: dict = {"type": self.type, "offset": self.offset, "length": self.length}
        if self.url is not None:
            result["url"] = self.url
        if self.user is not None:
            result["user"] = self.user
        if self.language is not None:
            result["language"] = self.language
        if self.custom_emoji_id is not None:
            result["custom_emoji_id"] = self.custom_emoji_id
        if self.unix_time is not None:
            result["unix_time"] = self.unix_time
        if self.date_time_format is not None:
            result["date_time_format"] = self.date_time_format
        return result

    def copy_with(self, **changes) -> "MessageEntity":
        """Return a copy with selected fields replaced."""
        return dataclasses.replace(self, **changes)


def _build_utf16_offset_table(text: str) -> list[int]:
    """Build a cumulative UTF-16 offset table for each character position.

    Returns a list of length len(text)+1 where result[i] is the UTF-16
    offset of text[i] (or the total length for i == len(text)).
    """
    offsets = [0] * (len(text) + 1)
    cum = 0
    for i, ch in enumerate(text):
        offsets[i] = cum
        cum += 2 if ord(ch) > 0xFFFF else 1
    offsets[len(text)] = cum
    return offsets


def _split_text(text: str, max_utf16_len: int) -> Iterator[tuple[int, str]]:
    """Yield each nonblank chunk with its original UTF-16 start offset."""
    if max_utf16_len <= 0:
        raise ValueError("max_utf16_len must be greater than 0")
    if utf16_len(text) <= max_utf16_len:
        if text.strip():
            yield 0, text
        return

    offsets = _build_utf16_offset_table(text)
    start = 0
    while start < len(text):
        end = bisect_right(offsets, offsets[start] + max_utf16_len, lo=start) - 1
        if end == start:
            raise ValueError("A single character exceeds max_utf16_len")
        if end < len(text):
            newline = text.rfind("\n", start, end)
            if newline >= start:
                end = newline + 1
        chunk = text[start:end]
        if chunk.strip():
            yield offsets[start], chunk
        start = end


def _entities_by_range(
    entities: list[MessageEntity], ranges: list[tuple[int, int]]
) -> list[list[MessageEntity]]:
    """Clip entities to ordered, disjoint UTF-16 ranges, preserving input order."""
    groups: list[list[MessageEntity]] = [[] for _ in ranges]
    ends = [end for _, end in ranges]
    for entity in entities:
        stop = entity.offset + entity.length
        # Seek directly to the first possible overlap, even for unsorted entities.
        for index in range(bisect_right(ends, entity.offset), len(ranges)):
            start, end = ranges[index]
            if start >= stop:
                break
            left = max(entity.offset, start)
            right = min(stop, end)
            if left < right:
                groups[index].append(entity.copy_with(offset=left - start, length=right - left))
    return groups


def split_entities(
    text: str,
    entities: list[MessageEntity],
    max_utf16_len: int,
) -> list[tuple[str, list[MessageEntity]]]:
    """Split text at newlines when possible, clipping entities into each chunk.

    Whitespace-only chunks are omitted because Telegram rejects them. Raise
    ValueError for a nonpositive UTF-16 limit or a character that cannot fit.
    """
    chunks = list(_split_text(text, max_utf16_len))
    if not chunks:
        return []
    if len(chunks) == 1 and len(chunks[0][1]) == len(text):
        return [(text, list(entities))]
    ranges = [(start, start + utf16_len(chunk)) for start, chunk in chunks]
    groups = _entities_by_range(entities, ranges)
    return [(chunk, group) for (_, chunk), group in zip(chunks, groups)]
