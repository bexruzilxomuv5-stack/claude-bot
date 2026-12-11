"""Media imkoniyatlari: ovoz (tushunish/gapirish), rasm chizish, prezentatsiya,
Word, Excel, grafik, QR-kod, istalgan fayl yaratish va videoni tushunish.

Hammasi bepul xizmatlar bilan ishlaydi:
- Ovozni matnga: Google Speech (SpeechRecognition kutubxonasi)
- Matnni ovozga: Microsoft Edge TTS (edge-tts), o'zbekcha ovoz
- Rasm chizish: pollinations.ai
- Audio/video konvertatsiya: ffmpeg (imageio-ffmpeg ichida keladi)
"""

import asyncio
import io
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
TTS_VOICE_UZ = os.getenv("TTS_VOICE", "uz-UZ-MadinaNeural")
TTS_VOICE_RU = "ru-RU-SvetlanaNeural"
TTS_VOICE_EN = "en-US-AvaNeural"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TelegramBot/1.0)"}

# Rang palitrasi (logo bilan bir xil)
CORAL = (217, 119, 87)
DARK = (31, 30, 29)
CREAM = (250, 247, 242)
GRAY = (110, 106, 100)


# =================================================================== OVOZ
def _ffmpeg(*args: str) -> None:
    # stdin=DEVNULL: ffmpeg klaviaturadan buyruq kutib osilib qolmasin; timeout - har ehtimolga qarshi
    subprocess.run([FFMPEG, "-y", "-nostdin", "-loglevel", "error", *args], check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)


def _transcribe_sync(data: bytes, suffix: str) -> str:
    import speech_recognition as sr

    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in" + suffix)
        wav = os.path.join(d, "out.wav")
        with open(src, "wb") as f:
            f.write(data)
        _ffmpeg("-i", src, "-vn", "-ar", "16000", "-ac", "1", wav)
        r = sr.Recognizer()
        r.operation_timeout = 30  # Google javob bermasa abadiy kutib qolmasin
        with sr.AudioFile(wav) as s:
            audio = r.record(s)
    best = ""
    for lang in ("uz-UZ", "ru-RU", "en-US"):
        try:
            text = r.recognize_google(audio, language=lang)
            if text:
                return text
        except sr.UnknownValueError:
            continue
        except sr.RequestError:
            break  # tarmoq/xizmat xatosi - boshqa tillarni urinib o'tirmaymiz
    return best


async def transcribe(data: bytes, suffix: str = ".ogg") -> str:
    """Ovozli xabar / audio / video ichidagi gapni matnga o'giradi ('' - tushunilmadi)."""
    return await asyncio.wait_for(asyncio.to_thread(_transcribe_sync, data, suffix), 150)


def clean_for_speech(md: str) -> str:
    t = re.sub(r"```.*?```", " (kod matnli xabarda) ", md, flags=re.S)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[*_`#>|~]", "", t)
    t = re.sub(r"^\s*[-•]\s*", "", t, flags=re.M)
    return re.sub(r"\n{2,}", "\n", t).strip()


def pick_voice(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return TTS_VOICE_UZ
    cyr = sum("а" <= c.lower() <= "я" or c.lower() in "ёўқғҳ" for c in letters) / len(letters)
    if cyr > 0.3:
        return TTS_VOICE_RU
    uz_marks = re.search(r"\b(va|bu|men|siz|uchun|bilan|qanday|emas|bo'l|qil|kerak)\b", text.lower())
    en_marks = re.search(r"\b(the|and|is|are|you|this|with|for)\b", text.lower())
    if en_marks and not uz_marks:
        return TTS_VOICE_EN
    return TTS_VOICE_UZ


async def synthesize(text: str) -> bytes:
    """Matnni Telegram ovozli xabari (OGG/Opus) qilib qaytaradi."""
    import edge_tts

    text = text[:3000]
    with tempfile.TemporaryDirectory() as d:
        mp3 = os.path.join(d, "v.mp3")
        ogg = os.path.join(d, "v.ogg")
        await asyncio.wait_for(edge_tts.Communicate(text, pick_voice(text)).save(mp3), 60)
        await asyncio.to_thread(_ffmpeg, "-i", mp3, "-c:a", "libopus", "-b:a", "48k", ogg)
        with open(ogg, "rb") as f:
            return f.read()


def _video_frames_sync(data: bytes, duration: int, count: int = 4) -> list[bytes]:
    frames = []
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "v.mp4")
        with open(src, "wb") as f:
            f.write(data)
        duration = max(duration, 1)
        for i in range(count):
            t = duration * (i + 0.5) / count
            out = os.path.join(d, f"f{i}.jpg")
            try:
                _ffmpeg("-ss", f"{t:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=768:-2", out)
                with open(out, "rb") as f:
                    frames.append(f.read())
            except Exception:
                pass
    return frames


async def video_frames(data: bytes, duration: int) -> list[bytes]:
    return await asyncio.to_thread(_video_frames_sync, data, duration)


# ================================================================ RASM CHIZISH
_IMG_LOCK = threading.Lock()
_IMG_LAST = [0.0]
_IMG_GAP = 8.0  # bepul xizmat so'rovlar orasida tanaffus talab qiladi


def _fetch_image(prompt: str, width: int, height: int, seed: int | None = None,
                 attempts: int = 4, deadline: float | None = None) -> bytes:
    q = {"width": width, "height": height, "nologo": "true"}
    if seed is not None:
        q["seed"] = seed
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:900])
           + "?" + urllib.parse.urlencode(q))
    last_err = None
    # So'rovlar navbat bilan, oralarida tanaffus; tezlik cheklovida (402/429) qayta urinadi
    with _IMG_LOCK:
        for attempt in range(attempts):
            if deadline is not None and time.monotonic() > deadline:
                raise RuntimeError("time budget exceeded")
            wait = _IMG_GAP - (time.monotonic() - _IMG_LAST[0])
            if wait > 0:
                time.sleep(wait)
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                    data = r.read()
                _IMG_LAST[0] = time.monotonic()
                if not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")):
                    raise RuntimeError("image service returned no image")
                return data
            except urllib.error.HTTPError as e:
                _IMG_LAST[0] = time.monotonic()
                last_err = e
                if e.code in (402, 429, 500, 502, 503) and attempt + 1 < attempts:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise
    raise RuntimeError(f"image service busy, try again later ({last_err})")


SIZES = {"square": (1024, 1024), "portrait": (832, 1216), "landscape": (1216, 832)}


async def generate_image(prompt: str, aspect: str = "square") -> bytes:
    w, h = SIZES.get(aspect, SIZES["square"])
    return await asyncio.to_thread(_fetch_image, prompt, w, h)


# ================================================================ PREZENTATSIYA
def _build_pptx(title: str, subtitle: str, slides: list[dict], images: dict[int, bytes]) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    rgb = lambda c: RGBColor(*c)  # noqa: E731
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height
    blank = prs.slide_layouts[6]

    def bg(slide, color):
        f = slide.background.fill
        f.solid()
        f.fore_color.rgb = rgb(color)

    def box(slide, x, y, w, h, color):
        s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(color)
        s.line.fill.background()
        return s

    def text(slide, x, y, w, h, value, size, color, bold=False, align=PP_ALIGN.LEFT):
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = value
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.color.rgb = rgb(color)
        r.font.name = "Segoe UI"
        return tf

    # --- titul slayd
    s = prs.slides.add_slide(blank)
    bg(s, DARK)
    box(s, Inches(0.8), Inches(2.6), Inches(0.12), Inches(2.0), CORAL)
    text(s, Inches(1.2), Inches(2.4), Inches(11), Inches(1.6), title, 44, (255, 255, 255), bold=True)
    if subtitle:
        text(s, Inches(1.2), Inches(3.9), Inches(11), Inches(1.0), subtitle, 22, (200, 195, 188))

    # --- kontent slaydlar
    for i, sl in enumerate(slides):
        s = prs.slides.add_slide(blank)
        bg(s, CREAM)
        box(s, 0, 0, W, Inches(0.12), CORAL)
        text(s, Inches(0.7), Inches(0.45), Inches(12), Inches(1.0), sl.get("title", ""), 32, DARK, bold=True)
        box(s, Inches(0.7), Inches(1.35), Inches(1.2), Emu(38100), CORAL)
        img = images.get(i)
        body_w = Inches(6.9) if img else Inches(11.9)
        tb = s.shapes.add_textbox(Inches(0.7), Inches(1.7), body_w, Inches(5.2))
        tf = tb.text_frame
        tf.word_wrap = True
        bullets = [b for b in sl.get("bullets", []) if str(b).strip()]
        size = 22 if len(bullets) <= 4 else 19 if len(bullets) <= 6 else 16
        for j, b in enumerate(bullets):
            p = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            p.space_after = Pt(12)
            r1 = p.add_run()
            r1.text = "●  "
            r1.font.size = Pt(size - 6)
            r1.font.color.rgb = rgb(CORAL)
            r2 = p.add_run()
            r2.text = str(b)
            r2.font.size = Pt(size)
            r2.font.color.rgb = rgb(DARK)
            r2.font.name = "Segoe UI"
        if img:
            try:
                s.shapes.add_picture(io.BytesIO(img), Inches(7.9), Inches(1.7), width=Inches(4.8))
            except Exception:
                pass
        text(s, Inches(11.8), Inches(6.9), Inches(1.2), Inches(0.4), str(i + 2), 12, GRAY, align=PP_ALIGN.RIGHT)
        notes = sl.get("notes")
        if notes:
            s.notes_slide.notes_text_frame.text = str(notes)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


PPTX_IMAGE_BUDGET = 60.0  # rasmlar uchun ko'pi bilan shuncha soniya kutiladi


async def create_presentation(title: str, subtitle: str, slides: list[dict]) -> tuple[bytes, int]:
    """(pptx fayl, qo'yilgan rasmlar soni) qaytaradi."""
    images: dict[int, bytes] = {}
    deadline = time.monotonic() + PPTX_IMAGE_BUDGET

    # Bepul rasm xizmati sekin: ko'pi bilan 4 ta rasm, umumiy vaqt chegarasi bilan,
    # tezlik cheklovida qayta urinmasdan (vaqt tugasa qolgan slaydlar rasmsiz qoladi)
    wanted = [(i, sl["image_prompt"]) for i, sl in enumerate(slides)
              if str(sl.get("image_prompt") or "").strip()][:4]
    for i, prompt in wanted:
        if time.monotonic() > deadline:
            break
        try:
            images[i] = await asyncio.to_thread(_fetch_image, prompt, 1024, 1024, None, 1, deadline)
        except Exception:
            pass
    data = await asyncio.to_thread(_build_pptx, title, subtitle, slides, images)
    return data, len(images)


# ===================================================================== WORD
def _add_runs(par, text: str):
    for part in re.split(r"(\*\*[^*]+\*\*)", text):
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            par.add_run(part[2:-2]).bold = True
        elif part:
            par.add_run(part)


def _build_docx(title: str, markdown: str) -> bytes:
    import docx
    from docx.shared import Pt

    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(12)
    if title:
        d.add_heading(title, 0)
    lines = markdown.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        s = ln.strip()
        if not s:
            i += 1
            continue
        if s.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                ncol = max(len(r) for r in rows)
                t = d.add_table(rows=len(rows), cols=ncol)
                t.style = "Table Grid"
                for ri, r in enumerate(rows):
                    for ci in range(ncol):
                        cell = t.cell(ri, ci)
                        cell.text = ""
                        _add_runs(cell.paragraphs[0], r[ci] if ci < len(r) else "")
                        if ri == 0:
                            for run in cell.paragraphs[0].runs:
                                run.bold = True
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            d.add_heading(m.group(2).strip("# "), min(len(m.group(1)), 4))
        elif re.match(r"^[-*•]\s+", s):
            _add_runs(d.add_paragraph(style="List Bullet"), re.sub(r"^[-*•]\s+", "", s))
        elif re.match(r"^\d+[.)]\s+", s):
            _add_runs(d.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", s))
        else:
            _add_runs(d.add_paragraph(), s)
        i += 1
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


# ==================================================================== EXCEL
def _cell_value(v):
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if s.startswith("="):
        return s
    try:
        num = s.replace(" ", "").replace(" ", "")
        if re.fullmatch(r"-?\d+", num):
            return int(num)
        if re.fullmatch(r"-?\d+[.,]\d+", num):
            return float(num.replace(",", "."))
    except Exception:
        pass
    return s


def _build_xlsx(sheets: list[dict]) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sh in sheets or [{"name": "Sheet1", "rows": []}]:
        ws = wb.create_sheet(str(sh.get("name") or "Sheet")[:31])
        for row in sh.get("rows", []):
            ws.append([_cell_value(v) for v in row])
        if ws.max_row >= 1:
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="D97757")
                c.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
        for ci in range(1, ws.max_column + 1):
            width = max((len(str(c.value)) for c in ws[get_column_letter(ci)] if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(ci)].width = min(max(width + 2, 8), 60)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ==================================================================== GRAFIK
def _build_chart(kind: str, title: str, labels: list, series: list[dict], x_label: str, y_label: str) -> bytes:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    palette = ["#D97757", "#3B6EA5", "#5FA36A", "#E0A93B", "#8E6CC0", "#4BA3A6", "#C2566B"]
    fig, ax = plt.subplots(figsize=(10, 6), dpi=150)
    fig.patch.set_facecolor("#FAF7F2")
    ax.set_facecolor("#FAF7F2")
    labels = [str(x) for x in labels]
    if kind == "pie":
        vals = series[0]["values"] if series else []
        ax.pie(vals, labels=labels, autopct="%1.1f%%", colors=palette[: len(vals)] * 3,
               startangle=90, wedgeprops={"edgecolor": "white", "linewidth": 2})
        ax.axis("equal")
    else:
        n = max(len(series), 1)
        for k, s in enumerate(series):
            vals = [float(v) for v in s.get("values", [])]
            name = s.get("name") or None
            color = palette[k % len(palette)]
            if kind == "line":
                ax.plot(labels[: len(vals)], vals, marker="o", linewidth=2.5, color=color, label=name)
            elif kind == "barh":
                ax.barh(labels[: len(vals)], vals, color=color, label=name)
            else:
                xs = [i + (k - (n - 1) / 2) * (0.8 / n) for i in range(len(vals))]
                ax.bar(xs, vals, width=0.8 / n, color=color, label=name)
        if kind == "bar":
            ax.set_xticks(range(len(labels)))
            ax.set_xticklabels(labels, rotation=30 if len(labels) > 6 else 0, ha="right" if len(labels) > 6 else "center")
        ax.grid(axis="y" if kind != "barh" else "x", alpha=0.3)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        if x_label:
            ax.set_xlabel(x_label)
        if y_label:
            ax.set_ylabel(y_label)
        if any(s.get("name") for s in series) and len(series) > 1:
            ax.legend(frameon=False)
    ax.set_title(title, fontsize=16, fontweight="bold", color="#1F1E1D", pad=16)
    fig.tight_layout()
    out = io.BytesIO()
    fig.savefig(out, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return out.getvalue()


# ============================================================ JADVAL RASMI
def _wrap(text: str, width: int) -> str:
    import textwrap

    return "\n".join(textwrap.fill(part, width) if part else "" for part in str(text).split("\n"))


def _build_table_image(title: str, headers: list, rows: list, highlight_col: int, note: str) -> bytes:
    """Solishtirma jadvalni telefon ekranida yaxshi o'qiladigan PNG rasmga aylantiradi."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from matplotlib.patches import Rectangle

    headers = [str(h) for h in headers]
    ncol = max(len(headers), max((len(r) for r in rows), default=0), 1)
    headers += [""] * (ncol - len(headers))
    rows = [[str(c) for c in r][:ncol] + [""] * (ncol - len(r)) for r in rows]
    hl = highlight_col if 0 < highlight_col < ncol else -1

    # O'lchamlar dyuymda. Ustun kengligi matn uzunligiga qarab, uzun matn qatorlarga bo'linadi.
    CH, LINE, PADX, PADY, FS = 0.092, 0.24, 0.14, 0.13, 11
    lens = [max([len(headers[c])] + [len(r[c]) for r in rows]) for c in range(ncol)]
    chars = [min(max(n, 5), 26) for n in lens]
    head = [_wrap(h, chars[c]) for c, h in enumerate(headers)]
    cells = [[_wrap(r[c], chars[c]) for c in range(ncol)] for r in rows]
    col_w = [ch * CH + 2 * PADX for ch in chars]
    hdr_h = max(h.count("\n") + 1 for h in head) * LINE + 2 * PADY
    row_h = [max(cell.count("\n") + 1 for cell in row) * LINE + 2 * PADY for row in cells]

    M = 0.35  # chet
    table_w = sum(col_w)
    title_h = 0.75
    note_txt = _wrap(note, int(table_w / 0.075)) if note else ""
    note_h = (note_txt.count("\n") + 1) * 0.2 + 0.2 if note_txt else 0
    W = table_w + 2 * M
    H = M + title_h + hdr_h + sum(row_h) + note_h + M

    fig = plt.figure(figsize=(W, H), dpi=180)
    fig.patch.set_facecolor("#FAF7F2")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.axis("off")

    ax.text(M, M + 0.32, title, fontsize=16, fontweight="bold", color="#1F1E1D", va="center")
    y = M + title_h

    def draw_row(values, top, height, bg, color, bold_first, header=False):
        x = M
        for c in range(ncol):
            face = bg
            if c == hl:
                face = "#D97757" if header else "#FBE6DC"
            ax.add_patch(Rectangle((x, top), col_w[c], height, facecolor=face, edgecolor="#E4DDD3", linewidth=0.8))
            weight = "bold" if header or (bold_first and c == 0) else "normal"
            ax.text(x + PADX, top + PADY, values[c], fontsize=FS, color=color, fontweight=weight,
                    va="top", ha="left", linespacing=1.35)
            x += col_w[c]

    draw_row(head, y, hdr_h, "#1F1E1D", "white", False, header=True)
    y += hdr_h
    for i, row in enumerate(cells):
        draw_row(row, y, row_h[i], "#FFFFFF" if i % 2 == 0 else "#F4EFE8", "#1F1E1D", True)
        y += row_h[i]
    if note_txt:
        ax.text(M, y + 0.18, note_txt, fontsize=9, color="#6E6A64", va="top")

    out = io.BytesIO()
    fig.savefig(out, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return out.getvalue()


# ==================================================================== QR-KOD
def _build_qr(content: str) -> bytes:
    import qrcode

    qr = qrcode.QRCode(border=3, box_size=12, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(content)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


# ================================================================ ASBOBLAR
def safe_filename(name: str, default_ext: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", (name or "").strip())[:80] or "fayl"
    if not os.path.splitext(name)[1]:
        name += default_ext
    return name


MEDIA_TOOLS = [
    {
        "name": "generate_image",
        "description": (
            "Draw / generate a NEW picture from a text description (illustrations, art, logos ideas, "
            "posters, wallpapers, photos-like scenes). The image is sent to the user automatically. "
            "Write the prompt in detailed ENGLISH (subject, style, colors, lighting, composition) even if the "
            "user wrote in Uzbek. Cannot edit the user's existing photos, and text inside images is often wrong."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Detailed English description of the image"},
                "aspect": {"type": "string", "enum": ["square", "portrait", "landscape"]},
            },
            "required": ["prompt", "aspect"],
        },
    },
    {
        "name": "create_presentation",
        "description": (
            "Create a PowerPoint presentation (.pptx) and send it to the user as a file. Use whenever the user asks "
            "for a presentation / slides / taqdimot / prezentatsiya. Write real, specific content in the user's "
            "language: usually 6-12 slides, 3-6 concise bullets each, a conclusion slide at the end. Optionally add "
            "an English image_prompt per slide for an illustration (use for about half of the slides; leave empty "
            "otherwise). Put speaker notes in notes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "e.g. Suniy_intellekt.pptx"},
                "title": {"type": "string"},
                "subtitle": {"type": "string", "description": "Subtitle / author line; empty string if none"},
                "slides": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "bullets": {"type": "array", "items": {"type": "string"}},
                            "notes": {"type": "string"},
                            "image_prompt": {"type": "string"},
                        },
                        "required": ["title", "bullets"],
                    },
                },
            },
            "required": ["filename", "title", "subtitle", "slides"],
        },
    },
    {
        "name": "create_word_document",
        "description": (
            "Create a Word document (.docx) and send it to the user as a file: essays (referat, insho), letters, "
            "applications (ariza), CVs (rezyume), contracts, reports, instructions. Content is Markdown: '#'/'##' "
            "headings, '-' bullets, '1.' numbered items, **bold**, and '|' tables. Write the complete, final text."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "e.g. Ariza.docx"},
                "title": {"type": "string", "description": "Document title; empty string for none (e.g. letters)"},
                "markdown": {"type": "string"},
            },
            "required": ["filename", "title", "markdown"],
        },
    },
    {
        "name": "create_excel",
        "description": (
            "Create an Excel spreadsheet (.xlsx) and send it to the user: tables, budgets, schedules, lists, "
            "calculations. Each sheet has rows; the first row is the header. Cells are strings; numbers are converted "
            "automatically; Excel formulas starting with '=' are kept (e.g. '=SUM(B2:B10)')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "e.g. Byudjet.xlsx"},
                "sheets": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                        },
                        "required": ["name", "rows"],
                    },
                },
            },
            "required": ["filename", "sheets"],
        },
    },
    {
        "name": "create_chart",
        "description": (
            "Draw a chart / graph / diagram from numbers and send it as an image: bar, horizontal bar (barh), "
            "line, or pie. Use when the user wants data visualised."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["bar", "barh", "line", "pie"]},
                "title": {"type": "string"},
                "labels": {"type": "array", "items": {"type": "string"}},
                "series": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "values": {"type": "array", "items": {"type": "number"}},
                        },
                        "required": ["name", "values"],
                    },
                },
                "x_label": {"type": "string"},
                "y_label": {"type": "string"},
            },
            "required": ["kind", "title", "labels", "series", "x_label", "y_label"],
        },
    },
    {
        "name": "create_table_image",
        "description": (
            "Render a comparison table / solishtirma jadval as a clean image and send it. Telegram cannot display "
            "Markdown tables, so use this whenever a table is the clearest answer: comparing servers, VPS/hosting "
            "plans, CPUs, phones, prices, tariffs, specs, pros/cons, plans. First column = item names (or the "
            "feature names when comparing a few options side by side). Keep cells short (numbers, units, a few "
            "words). highlight_col = index of the recommended/best column (0 = none). Up to ~7 columns and ~20 rows; "
            "for bigger data use create_excel. Still give a short text summary and your recommendation in the chat."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "headers": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                "highlight_col": {"type": "integer", "description": "Column index to highlight, 0 for none"},
                "note": {"type": "string", "description": "Small footnote, e.g. prices as of a date / source; may be empty"},
            },
            "required": ["title", "headers", "rows", "highlight_col", "note"],
        },
    },
    {
        "name": "create_qr_code",
        "description": "Create a QR code image for a link, text, phone number, Wi-Fi info, etc. and send it.",
        "input_schema": {
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
    },
    {
        "name": "create_file",
        "description": (
            "Send any text-based file to the user: code (.py, .js, .html, .css, .java, .cpp, .sql...), .txt, .csv, "
            ".json, .md, .srt, etc. Use when the user asks for a file, or when code is long (over ~80 lines) - "
            "then send the file and keep the chat reply short."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "with extension, e.g. calculator.py"},
                "content": {"type": "string"},
            },
            "required": ["filename", "content"],
        },
    },
    {
        "name": "send_voice",
        "description": (
            "Read a text aloud and send it as a Telegram voice message (Uzbek, Russian or English voice is chosen "
            "automatically). Use when the user asks you to say something by voice / ovozli qilib."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Plain text to speak, no Markdown"}},
            "required": ["text"],
        },
    },
]

# Kutubxonaga avtomatik saqlanadigan asboblar: mavzu (library_topic) ixtiyoriy maydon
LIBRARY_SAVED_TOOLS = {"create_table_image", "create_excel", "create_word_document", "create_presentation",
                       "create_chart", "create_file"}
for _t in MEDIA_TOOLS:
    if _t["name"] in LIBRARY_SAVED_TOOLS:
        _t["input_schema"]["properties"]["library_topic"] = {
            "type": "string",
            "description": "Library topic to file this under, short, in the user's language "
                           "(e.g. Serverlar, Mashinalar, Telefonlar, Narxlar, Hujjatlar). Always set it.",
        }


def _rows_to_md(headers: list, rows: list) -> str:
    h = [str(x) for x in headers]
    lines = ["| " + " | ".join(h) + " |", "|" + "---|" * len(h)]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def _library_text(name: str, args: dict) -> str:
    """Kutubxonada saqlanadigan matn (bot keyin shundan o'qib javob beradi)."""
    try:
        if name == "create_table_image":
            return (_s(args, "title") + "\n\n" + _rows_to_md(args.get("headers") or [], args.get("rows") or [])
                    + ("\n\n" + _s(args, "note") if _s(args, "note") else ""))
        if name == "create_excel":
            return "\n\n".join(f"## {sh.get('name', '')}\n" + _rows_to_md((sh.get("rows") or [[]])[0], (sh.get("rows") or [])[1:])
                               for sh in args.get("sheets") or [] if isinstance(sh, dict))
        if name == "create_word_document":
            return _s(args, "title") + "\n\n" + _s(args, "markdown")
        if name == "create_presentation":
            parts = [_s(args, "title"), _s(args, "subtitle")]
            for sl in args.get("slides") or []:
                if isinstance(sl, dict):
                    parts.append("## " + str(sl.get("title", "")) + "\n" + "\n".join("- " + str(b) for b in sl.get("bullets") or []))
            return "\n\n".join(p for p in parts if p)
        if name == "create_chart":
            series = args.get("series") or []
            return _s(args, "title") + "\n\n" + _rows_to_md(["", *[s.get("name", "") for s in series]],
                                                            [[lbl, *[(s.get("values") or [None] * 99)[i] if i < len(s.get("values") or []) else "" for s in series]]
                                                             for i, lbl in enumerate(args.get("labels") or [])])
        if name == "create_file":
            return _s(args, "content")[:60_000]
    except Exception:
        pass
    return ""


def _library_meta(name: str, args: dict, title: str) -> dict:
    return {"topic": _s(args, "library_topic") or "Boshqa", "title": title, "text": _library_text(name, args),
            "kind": "table" if name in ("create_table_image", "create_excel") else "document"}


MEDIA_STATUS = {
    "generate_image": "🎨 Rasm chizyapman…",
    "create_presentation": "📊 Prezentatsiya tayyorlayapman…",
    "create_word_document": "📝 Word hujjat tayyorlayapman…",
    "create_excel": "📗 Excel jadval tayyorlayapman…",
    "create_chart": "📈 Grafik chizyapman…",
    "create_table_image": "📋 Solishtirma jadval chizyapman…",
    "create_qr_code": "🔳 QR-kod yasayapman…",
    "create_file": "📄 Fayl tayyorlayapman…",
    "send_voice": "🎙 Ovozli xabar yozyapman…",
}


def _s(args: dict, key: str, default: str = "") -> str:
    v = args.get(key, default)
    return v if isinstance(v, str) else default


async def run_media_tool(name: str, args: dict, outbox: list) -> tuple[str, bool]:
    """Media asbobini bajaradi; tayyor faylni outbox ga qo'shadi. (natija, xato) qaytaradi."""
    try:
        if not isinstance(args, dict):
            raise ValueError("invalid input")
        if name == "generate_image":
            prompt = _s(args, "prompt").strip()
            if not prompt:
                raise ValueError("prompt is required")
            data = await generate_image(prompt, _s(args, "aspect", "square"))
            outbox.append({"kind": "photo", "data": data})
            return "Image generated and sent to the user.", False

        if name == "create_presentation":
            slides = args.get("slides")
            if not isinstance(slides, list) or not slides:
                raise ValueError("slides must be a non-empty list")
            slides = [s for s in slides if isinstance(s, dict)]
            for s in slides:
                if not isinstance(s.get("bullets"), list):
                    s["bullets"] = []
            data, n_img = await create_presentation(_s(args, "title", "Prezentatsiya"), _s(args, "subtitle"), slides)
            fn = safe_filename(_s(args, "filename"), ".pptx")
            outbox.append({"kind": "document", "data": data, "filename": fn,
                           "library": _library_meta(name, args, _s(args, "title") or fn)})
            asked = sum(1 for s in slides if str(s.get("image_prompt") or "").strip())
            img_note = (f" Illustrations were added to {n_img} slide(s)" +
                        (f" (the free image service only managed {n_img} of {asked} requested)" if n_img < asked else "")
                        + "." if asked else "")
            return (f"Presentation '{fn}' with {len(slides) + 1} slides created and sent as a file.{img_note} "
                    "Describe the result accurately to the user."), False

        if name == "create_word_document":
            md = _s(args, "markdown")
            if not md.strip():
                raise ValueError("markdown is required")
            data = await asyncio.to_thread(_build_docx, _s(args, "title"), md)
            fn = safe_filename(_s(args, "filename"), ".docx")
            outbox.append({"kind": "document", "data": data, "filename": fn,
                           "library": _library_meta(name, args, _s(args, "title") or fn)})
            return f"Word document '{fn}' created and sent as a file.", False

        if name == "create_excel":
            sheets = args.get("sheets")
            if not isinstance(sheets, list) or not sheets:
                raise ValueError("sheets must be a non-empty list")
            data = await asyncio.to_thread(_build_xlsx, sheets)
            fn = safe_filename(_s(args, "filename"), ".xlsx")
            outbox.append({"kind": "document", "data": data, "filename": fn,
                           "library": _library_meta(name, args, fn.rsplit(".", 1)[0].replace("_", " "))})
            return f"Excel file '{fn}' created and sent.", False

        if name == "create_chart":
            series = args.get("series")
            if not isinstance(series, list) or not series:
                raise ValueError("series must be a non-empty list")
            data = await asyncio.to_thread(
                _build_chart, _s(args, "kind", "bar"), _s(args, "title"), args.get("labels") or [],
                series, _s(args, "x_label"), _s(args, "y_label"))
            outbox.append({"kind": "photo", "data": data, "library": _library_meta(name, args, _s(args, "title") or "Grafik")})
            return "Chart created and sent as an image.", False

        if name == "create_table_image":
            rows = args.get("rows")
            headers = args.get("headers")
            if not isinstance(rows, list) or not rows or not isinstance(headers, list):
                raise ValueError("headers and non-empty rows are required")
            rows = [r if isinstance(r, list) else [r] for r in rows][:40]
            hc = args.get("highlight_col", 0)
            hc = hc if isinstance(hc, int) else 0
            data = await asyncio.to_thread(_build_table_image, _s(args, "title"), headers, rows, hc, _s(args, "note"))
            outbox.append({"kind": "photo", "data": data, "library": _library_meta(name, args, _s(args, "title") or "Jadval")})
            return ("Comparison table image created, sent, and saved to the user's library. "
                    "Don't repeat the whole table as text."), False

        if name == "create_qr_code":
            content = _s(args, "content")
            if not content:
                raise ValueError("content is required")
            data = await asyncio.to_thread(_build_qr, content)
            outbox.append({"kind": "photo", "data": data})
            return "QR code created and sent.", False

        if name == "create_file":
            content = _s(args, "content")
            if len(content) > 2_000_000:
                raise ValueError("file too large")
            fn = safe_filename(_s(args, "filename"), ".txt")
            outbox.append({"kind": "document", "data": content.encode("utf-8"), "filename": fn,
                           "library": _library_meta(name, args, fn)})
            return f"File '{fn}' sent to the user.", False

        if name == "send_voice":
            text = clean_for_speech(_s(args, "text"))
            if not text:
                raise ValueError("text is required")
            data = await synthesize(text)
            outbox.append({"kind": "voice", "data": data})
            return "Voice message sent.", False

        return f"Unknown tool: {name}", True
    except Exception as e:
        return f"Tool error: {e}", True
