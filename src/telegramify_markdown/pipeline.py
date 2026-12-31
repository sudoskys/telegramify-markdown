"""Pipeline: convert markdown → list[Text | File | Photo] with splitting."""

from __future__ import annotations

from telegramify_markdown.config import RenderConfig
from telegramify_markdown.converter import Segment, convert_with_segments
from telegramify_markdown.entity import MessageEntity, _entities_by_range, split_entities, utf16_len
from telegramify_markdown.logger import logger
from telegramify_markdown.code_file import get_filename
from telegramify_markdown.content import ContentTrace, File, Photo, Text


def _trim_newlines(text: str, start_utf16: int) -> tuple[str, int]:
    """Newlines removed from the left each advance the offset by one unit."""
    trimmed = text.lstrip("\n")
    return trimmed.rstrip("\n"), start_utf16 + len(text) - len(trimmed)


async def process_markdown(
    content: str,
    *,
    max_message_length: int = 4096,
    latex_escape: bool = True,
    render_mermaid: bool = True,
    min_file_lines: int = 1,
    config: RenderConfig | None = None,
) -> list[Text | File | Photo]:
    """Full async pipeline: markdown → list of sendable content pieces.

    :param content: Raw markdown text.
    :param max_message_length: Maximum UTF-16 code units per text message.
    :param latex_escape: Whether to convert LaTeX to Unicode.
    :param render_mermaid: Whether to render Mermaid diagrams as images.
        When *False*, mermaid blocks remain inline as ``pre`` entities with
        ``language="mermaid"``.
    :param min_file_lines: Minimum line count for a code block to be extracted
        as a separate file.  Set to ``0`` to disable file extraction entirely
        (all code blocks stay inline as ``pre`` entities).
    :param config: Render configuration. Uses the global config if None.

    Pipeline steps:

    1. Convert markdown to (text, entities, segments) via converter
    2. Walk segments in order:
       - mermaid → render as Photo (or File on failure), unless *render_mermaid* is False
       - code_block → extract as File if line count ≥ *min_file_lines*
       - text regions → collect and split by *max_message_length*
         and Telegram's limit of 100 entities per message
    3. Return ordered list of Text | File | Photo
    """
    full_text, full_entities, segments = convert_with_segments(
        content, latex_escape=latex_escape, config=config
    )

    # Build a sorted list of segments to extract (as File/Photo instead of inline text).
    # - code_block: extract when min_file_lines > 0 and the block is long enough
    # - mermaid: extract when render_mermaid is enabled
    special_segments = [
        s
        for s in segments
        if (
            s.kind == "code_block"
            and min_file_lines > 0
            and len(s.raw_code.split("\n")) >= min_file_lines
        )
        or (s.kind == "mermaid" and render_mermaid)
    ]

    special_segments.sort(key=lambda s: s.text_start)

    # Plan all text ranges before rendering media. File contents and trimmed
    # newlines leave gaps in the original UTF-16 coordinate space.
    regions: list[str] = []
    ranges: list[tuple[int, int]] = []
    cursor_py = cursor_utf16 = 0
    for segment in [*special_segments, None]:
        end = segment.text_start if segment else len(full_text)
        region, start = _trim_newlines(full_text[cursor_py:end], cursor_utf16)
        regions.append(region)
        ranges.append((start, start + utf16_len(region)))
        if segment:
            cursor_py = segment.text_end
            cursor_utf16 = segment.utf16_end

    pieces: list[Text | Segment] = []
    groups = _entities_by_range(full_entities, ranges)
    for region, group, segment in zip(regions, groups, [*special_segments, None]):
        for chunk, chunk_entities in split_entities(region, group, max_message_length):
            body, start = _trim_newlines(chunk, 0)
            [entities] = _entities_by_range(chunk_entities, [(start, start + utf16_len(body))])
            pieces.append(Text(body, entities, ContentTrace(source_type="text")))
        if segment:
            pieces.append(segment)

    result: list[Text | File | Photo] = []
    for piece in pieces:
        if isinstance(piece, Text):
            result.append(piece)
        elif piece.kind == "mermaid":
            await _handle_mermaid(result, piece, config)
        else:
            _handle_code_block(result, piece)
    return result


def _handle_code_block(
    result: list[Text | File | Photo],
    seg: Segment,
) -> None:
    """Extract a code block as a File."""
    lang = seg.language or ""
    raw_code = seg.raw_code
    file_name = get_filename(raw_code, lang)
    result.append(
        File(
            file_name=file_name,
            file_data=raw_code.encode("utf-8"),
            content_trace=ContentTrace(
                source_type="file",
                extra={"language": lang},
            ),
        )
    )


async def _handle_mermaid(
    result: list[Text | File | Photo],
    seg: Segment,
    config: RenderConfig | None = None,
) -> None:
    """Render a mermaid diagram as a Photo, or fall back to File."""
    from telegramify_markdown.mermaid import support_mermaid

    raw_code = seg.raw_code
    if not support_mermaid():
        logger.warning("Mermaid support not available (missing aiohttp/Pillow). Sending as file.")
        result.append(
            File(
                file_name="mermaid.txt",
                file_data=raw_code.encode("utf-8"),
                content_trace=ContentTrace(source_type="mermaid"),
            )
        )
        return

    try:
        from telegramify_markdown.mermaid import render_mermaid, get_mermaid_live_url

        img_data, _caption_url = await render_mermaid(raw_code, config=config)
        edit_url = get_mermaid_live_url(raw_code, config)
        # 用 text_link entity 避免长 URL 撑爆 caption 长度限制
        caption = "Edit on mermaid.live"
        result.append(
            Photo(
                file_name="mermaid.webp",
                file_data=img_data.read(),
                content_trace=ContentTrace(source_type="mermaid"),
                caption_text=caption,
                caption_entities=[
                    MessageEntity(
                        type="text_link",
                        offset=0,
                        length=utf16_len(caption),
                        url=edit_url,
                    )
                ],
            )
        )
    except Exception as e:
        logger.error(f"Mermaid rendering failed: {e}")
        result.append(
            File(
                file_name="invalid_mermaid.txt",
                file_data=raw_code.encode("utf-8"),
                content_trace=ContentTrace(source_type="mermaid"),
            )
        )
