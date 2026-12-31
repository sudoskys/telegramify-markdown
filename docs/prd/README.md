# PRD Index

`docs/prd/` holds product and API specifications: what the system should do,
what is out of scope, and what we currently accept as true. Revising a PRD is
normal design work. `docs/adr/` holds architecture decisions: why a path was
chosen and what was rejected. The two link in one direction: ADR frontmatter
`prds: [slug]` references PRD slugs; PRDs do not back-link ADRs.

## Product Boundaries

| PRD | Boundary | Owner |
|---|---|---|
| [render-config](./render-config.md) | Symbol/Mermaid configuration and its scoping | `src/telegramify_markdown/config.py` |
| [rich-message](./rich-message.md) | Telegram Bot API 10.1 Rich Message output | `src/telegramify_markdown/rich.py` |

## System Architecture

telegramify-markdown owns Markdown-to-Telegram formatting transformations. It
does not own Telegram transport or wrapper SDK compatibility.

```text
Markdown input
  -> pyromark event stream
  -> one output backend:
       - plain text + MessageEntity
       - MarkdownV2 string
       - InputRichMessage
```

The existing entity backend remains the stable default. Rich Message support is
a parallel output surface for Bot API 10.1 structured messages.

## Text and MarkdownV2 delivery

`convert()` returns plain text and entities with half-open UTF-16 ranges.
`split_entities()` and `telegramify()` prefer line breaks, omit whitespace-only
chunks and retain each intersecting entity's metadata, order and local range.
Each chunk stays within the 100 entities Telegram keeps per message, counting
both parts of a style that another style or code cuts in two.
`split_markdownv2()` budgets the rendered string including markers and escapes.
All three reject nonpositive limits and raise `ValueError` when one character
cannot fit. In MarkdownV2, two units fit 😀 or an escaped exclamation mark.
A bold emoji takes four.

`markdownify()` renders the same MarkdownV2 as passing `convert()` to
`entities_to_markdownv2()`. Equal-range code is innermost regardless of input
order. Nested repeats apply a style once. Crossed styles retain coverage by
closing and reopening. Quotes cover whole lines, including list prefixes.
Markers inside code are literal, so quoted code must contain no added prefixes.
Empty, out-of-bounds and surrogate-splitting ranges contribute no markers.
Telegram may normalize combinations outside its [nesting rules](https://core.telegram.org/bots/api#formatting-options).

## Split Standard

Do not split PRDs by table count. Split by product boundary. A PRD deserves its
own file when at least one boundary is independent enough that merging would
hide real decisions:

| Boundary | Split signal |
|---|---|
| Actor | Different primary actor: bot developer, maintainer, Telegram API consumer |
| Business outcome | Different success metric or product promise |
| State machine | Different lifecycle: message conversion, splitting, media rendering |
| Authority | Different source of truth: Telegram API contract, parser event stream, generated output |
| Vocabulary | Same word means different things across backends |
| Acceptance gate | Different proof: unit golden, server validation, pipeline output |
| Interface boundary | Different public/internal contract |

## PRD Standard

A PRD must let a new engineer rebuild the owned product surface without reading
the code. If the current implementation disappeared, an engineer should be able
to use the PRD to derive:

- owned data facts and authorities;
- public/internal interfaces and required fields;
- conversion semantics;
- error semantics;
- acceptance cases that prove the contract works.

Forbidden content in PRD:

- Implementation steps or cutover order
- Compatibility stance labels
- Status-machine vocabulary
- "we might" or "we will probably" phrasing
- ADR rationale that belongs in `docs/adr/`
