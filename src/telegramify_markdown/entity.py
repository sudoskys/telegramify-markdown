from __future__ import annotations

import dataclasses
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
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


# Telegram silently drops the formatting entities of a message beyond this count.
_MAX_ENTITIES = 100
_STYLES = frozenset({"bold", "italic", "underline", "strikethrough", "spoiler"})
_STYLE_BREAKS = _STYLES | {"code", "pre"}

_ASTRAL = re.compile(r"[\U00010000-\U0010ffff]")


def _surrogate_offsets(text: str) -> list[int]:
    """Return the UTF-16 offsets that fall inside a surrogate pair."""
    if text.isascii():
        return []
    return [match.start() + n for n, match in enumerate(_ASTRAL.finditer(text), 1)]


def _entity_limit(
    opened: list[MessageEntity], entities: Iterable[MessageEntity], start: int, limit: int
) -> int:
    """Lower limit to the offset where a chunk from start would exceed _MAX_ENTITIES.

    opened holds the entities that continue into the chunk. The sorted entities
    that start inside it are appended.
    """
    count = len(opened)
    for entity in entities:
        if entity.offset >= limit:
            break
        count += 1
        # Telegram cuts a style in two where another style or code starts
        # inside it, and counts both parts.
        if entity.type in _STYLE_BREAKS:
            count += sum(
                e.type in _STYLES and max(e.offset, start) < entity.offset < e.offset + e.length
                for e in opened
            )
        if count > _MAX_ENTITIES and entity.offset > start:
            return entity.offset
        opened.append(entity)
    return limit


def _split_text(
    text: str, max_utf16_len: int, entities: list[MessageEntity]
) -> Iterator[tuple[int, str]]:
    """Yield each nonblank chunk with its original UTF-16 start offset."""
    if max_utf16_len <= 0:
        raise ValueError("max_utf16_len must be greater than 0")

    entities = sorted(entities, key=lambda e: e.offset)
    offsets = [e.offset for e in entities]
    interiors = _surrogate_offsets(text)
    opened: list[MessageEntity] = []
    start = offset = 0
    while start < len(text):
        following = (entities[i] for i in range(bisect_left(offsets, offset), len(entities)))
        limit = _entity_limit(opened, following, offset, offset + max_utf16_len)
        # Counting an interior at the limit rounds the cut down to the pair's start.
        end = min(len(text), limit - bisect_right(interiors, limit))
        if end == start:
            raise ValueError("A single character exceeds max_utf16_len")
        if end < len(text):
            newline = text.rfind("\n", start, end)
            if newline >= start:
                end = newline + 1
        chunk = text[start:end]
        if chunk.strip():
            yield offset, chunk
        offset += utf16_len(chunk)
        start = end
        opened = [e for e in opened if e.offset < offset < e.offset + e.length]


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

    Each chunk fits max_utf16_len and Telegram's limit of 100 entities per message.
    Whitespace-only chunks are omitted because Telegram rejects them. Raise
    ValueError for a nonpositive UTF-16 limit or a character that cannot fit.
    """
    chunks = list(_split_text(text, max_utf16_len, entities))
    if not chunks:
        return []
    if len(chunks) == 1 and len(chunks[0][1]) == len(text):
        return [(text, list(entities))]
    ranges = [(start, start + utf16_len(chunk)) for start, chunk in chunks]
    groups = _entities_by_range(entities, ranges)
    return [(chunk, group) for (_, chunk), group in zip(chunks, groups)]
