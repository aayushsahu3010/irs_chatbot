"""Structure-aware packing adapted from main's core/chunk_builder.py v2.1."""

import re
from dataclasses import dataclass
from functools import lru_cache


TARGET_TOKENS = 400
MAX_TOKENS = 512
MIN_TOKENS = 60
ROWS_PER_CHUNK = 15
ROWS_TOKENS = 450
CHUNKER_VERSION = "structure-v2.1"
_SENTENCE = re.compile(r"(?<=[.!?।॥])\s+|\n+")
_BLOCK = re.compile(r" / block (\d+)(?:–(\d+))?$")


class ReviewRequired(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None = None
    section: str | None = None
    kind: str = "text"
    table_context: str = ""


@lru_cache(maxsize=2)
def token_counter(path=""):
    if path:
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(path)
        return lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)
    # Offline inventory uses a conservative UTF-8 byte budget. Production indexing
    # requires the configured tokenizer so chunk boundaries remain reproducible.
    return lambda text: len(text.encode("utf-8"))


def section_heading(section):
    return _BLOCK.sub("", section or "")


def _pieces(text, count):
    """Split on sentence breaks first, then word boundaries for oversized sentences."""
    if count(text) <= MAX_TOKENS:
        yield text
        return
    sentences = _SENTENCE.split(text)
    for sentence in sentences:
        if count(sentence) <= TARGET_TOKENS:
            if sentence.strip():
                yield sentence.strip()
            continue
        current = ""
        for word in sentence.split():
            if count(word) > MAX_TOKENS:
                raise ReviewRequired("oversized_text_token")
            candidate = f"{current} {word}".strip()
            if current and count(candidate) > TARGET_TOKENS:
                yield current
                current = word
            else:
                current = candidate
        if current:
            yield current


def chunks(source, count=None):
    count = count or token_counter()
    pending = []
    output = []

    def flush():
        if not pending:
            return
        first, last = pending[0], pending[-1]
        section = first.section
        final_anchor = _BLOCK.search(last.section or "")
        if section != last.section and _BLOCK.search(section or "") and final_anchor:
            section = f"{section}–{final_anchor.group(2) or final_anchor.group(1)}"
        lines = [block.text for block in pending]
        if first.table_context:
            lines.insert(0, first.table_context)
        chunk = Block("\n\n".join(lines), first.page, section, first.kind, first.table_context)
        if (output and chunk.kind == output[-1].kind == "text"
                and first.page == output[-1].page
                and section_heading(first.section) == section_heading(output[-1].section)
                and count(chunk.text) < MIN_TOKENS):
            prior = output[-1]
            merged = prior.text + "\n\n" + chunk.text
            if count(merged) <= MAX_TOKENS:
                start = _BLOCK.search(prior.section or "")
                anchor = f"{section_heading(prior.section)} / block {start.group(1)}–{final_anchor.group(2) or final_anchor.group(1)}" if start and final_anchor else prior.section
                output[-1] = Block(merged, prior.page, anchor)
                pending.clear()
                return
        output.append(chunk)
        pending.clear()

    for block in source:
        pieces = (block.text,) if block.kind == "table" else _pieces(block.text, count)
        for piece in pieces:
            candidate = Block(piece, block.page, block.section, block.kind, block.table_context)
            if pending:
                first = pending[0]
                same_scope = first.page == block.page and first.kind == block.kind
                if block.kind == "table":
                    same_scope = same_scope and first.section == block.section
                    limit = ROWS_TOKENS
                else:
                    same_scope = same_scope and section_heading(first.section) == section_heading(block.section)
                    limit = TARGET_TOKENS
                combined = "\n\n".join([first.table_context, *(item.text for item in pending), piece])
                if (not same_scope or count(combined) > limit
                        or block.kind == "table" and len(pending) >= ROWS_PER_CHUNK):
                    flush()
            single = "\n\n".join(filter(None, (block.table_context, piece)))
            if count(single) > MAX_TOKENS:
                raise ReviewRequired("oversized_table_row" if block.kind == "table" else "oversized_passage")
            pending.append(candidate)
    flush()
    yield from output
