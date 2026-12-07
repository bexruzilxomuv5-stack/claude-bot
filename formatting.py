"""Claude yozgan Markdown matnni Telegram HTML formatiga o'giradi va bo'laklaydi."""

import html
import re

FENCE_RE = re.compile(r"(```[^\n]*\n[\s\S]*?(?:```|\Z))")
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s\"]+)\)")
BOLD_RE = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*")
BOLD_U_RE = re.compile(r"(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)")
STRIKE_RE = re.compile(r"~~(?!\s)(.+?)(?<!\s)~~")
ITALIC_RE = re.compile(r"(?<![*\w])\*(?![\s*])([^*\n]+?)(?<!\s)\*(?![*\w])")
ITALIC_U_RE = re.compile(r"(?<!\w)_(?![\s_])([^_\n]+?)(?<!\s)_(?!\w)")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
LIST_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
HR_RE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")


def _inline(text: str) -> str:
    out = []
    pos = 0
    for m in INLINE_CODE_RE.finditer(text):
        out.append(_format_plain(text[pos : m.start()]))
        out.append(f"<code>{html.escape(m.group(1), quote=False)}</code>")
        pos = m.end()
    out.append(_format_plain(text[pos:]))
    return "".join(out)


def _format_plain(text: str) -> str:
    t = html.escape(text, quote=False)
    t = LINK_RE.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', t)
    t = BOLD_RE.sub(r"<b>\1</b>", t)
    t = BOLD_U_RE.sub(r"<b>\1</b>", t)
    t = STRIKE_RE.sub(r"<s>\1</s>", t)
    t = ITALIC_RE.sub(r"<i>\1</i>", t)
    t = ITALIC_U_RE.sub(r"<i>\1</i>", t)
    return t


def _text_block(block: str) -> str:
    lines = block.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        # Jadval -> monospaced blok (Telegram jadval ko'rsatmaydi)
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            out.append("<pre>" + html.escape("\n".join(rows), quote=False) + "</pre>")
            continue
        # Iqtibos
        if stripped.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(_inline(lines[i].strip()[1:].lstrip()))
                i += 1
            out.append("<blockquote>" + "\n".join(quote) + "</blockquote>")
            continue
        if HR_RE.match(line):
            out.append("──────────")
        elif m := HEADING_RE.match(line):
            out.append(f"<b>{_inline(m.group(1))}</b>")
        elif m := LIST_RE.match(line):
            indent = "  " * (len(m.group(1).replace("\t", "  ")) // 2)
            out.append(f"{indent}• {_inline(m.group(2))}")
        else:
            out.append(_inline(line))
        i += 1
    return "\n".join(out)


def md_to_html(md: str) -> str:
    parts = FENCE_RE.split(md)
    out = []
    for part in parts:
        if part.startswith("```"):
            header, _, body = part.partition("\n")
            lang = header[3:].strip().split(" ")[0]
            if body.endswith("```"):
                body = body[:-3]
            body = body.rstrip("\n")
            code = html.escape(body, quote=False)
            if lang and re.fullmatch(r"[\w+#.-]+", lang):
                out.append(f'<pre><code class="language-{lang}">{code}</code></pre>')
            else:
                out.append(f"<pre>{code}</pre>")
        elif part:
            out.append(_text_block(part))
    return "".join(out).strip()


def split_markdown(md: str, limit: int = 3500) -> list[str]:
    """Uzun javobni bo'laklarga bo'ladi, kod bloklarini buzmasdan."""
    chunks: list[str] = []
    cur = ""
    in_fence = False
    fence_header = "```"

    def push():
        nonlocal cur
        if cur.strip():
            chunks.append(cur.rstrip("\n"))
        cur = ""

    for line in md.split("\n"):
        # juda uzun bitta qatorni majburan bo'lamiz
        while len(line) > limit:
            piece, line = line[:limit], line[limit:]
            if cur:
                if in_fence:
                    cur += "```\n"
                push()
                if in_fence:
                    cur = fence_header + "\n"
            cur += piece + "\n"
            if in_fence:
                cur += "```\n"
            push()
            if in_fence:
                cur = fence_header + "\n"
        if len(cur) + len(line) + 5 > limit and cur.strip():
            if in_fence:
                cur += "```\n"
                push()
                cur = fence_header + "\n"
            else:
                push()
        cur += line + "\n"
        if line.strip().startswith("```"):
            if in_fence:
                in_fence = False
            else:
                in_fence = True
                fence_header = line.strip()
    push()
    return chunks or [""]
