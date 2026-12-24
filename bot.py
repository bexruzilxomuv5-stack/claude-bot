"""Claude Telegram bot.

- Oddiy suhbat  -> Claude Haiku 5.5 (tez va arzon)
- Murakkab ish  -> Claude Sonnet 5.5 (kuchli, internetdan qidira oladi)
- Rasm, albom, PDF, matnli fayllarni tushunadi
- Javob yozilayotganda real vaqtda ko'rinadi
- Suhbatlar diskka saqlanadi (bot qayta yoqilsa ham eslab qoladi)

Ishga tushirish:  python bot.py   (sozlamalar .env faylida)
"""

import asyncio
import base64
import datetime as dt
import html
import json
import logging
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from telegram import (
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    Update,
)
from telegram.constants import ChatAction, ChatType, ParseMode
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from formatting import md_to_html, split_markdown
from media import (
    MEDIA_STATUS,
    MEDIA_TOOLS,
    clean_for_speech,
    run_media_tool,
    synthesize,
    transcribe,
    video_frames,
)
from tools import OFFICE_EXTRACTORS, TOOLS as CUSTOM_TOOLS, run_tool

from library import LIBRARY, LIBRARY_STATUS, LIBRARY_TOOLS, run_library_tool, topic_icon
from admin import ADMIN, ADMIN_IDS, is_admin

MEDIA_TOOL_NAMES = {t["name"] for t in MEDIA_TOOLS}
LIBRARY_TOOL_NAMES = {t["name"] for t in LIBRARY_TOOLS}
import contextvars
# Joriy so'rovning (bot, chat_id) si - asboblar kutubxonaga murojaat qilishi uchun
TURN_CTX: contextvars.ContextVar = contextvars.ContextVar("turn_ctx", default=None)
# Joriy so'rovni yuborgan foydalanuvchi ID si - xarajatni kimga yozishni bilish uchun
CURRENT_USER: contextvars.ContextVar = contextvars.ContextVar("current_user", default=None)

BASE_DIR = Path(__file__).resolve().parent

# Oynasiz ishga tushirilganda (pythonw, Windows avtoyuklash) - jurnal bot.log fayliga yoziladi
if sys.stderr is None or sys.stdout is None:
    _log = open(BASE_DIR / "bot.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _log
load_dotenv(BASE_DIR / ".env")

# ---------------------------------------------------------------- sozlamalar
# Nusxalashda tushib qolgan bo'sh joy, yangi qator, qo'shtirnoq yoki "=" ni olib tashlaymiz
def _clean_secret(value: str | None) -> str:
    import re as _re

    v = _re.sub(r"\s+", "", value or "").strip("\"'")
    return v.lstrip("=")


TELEGRAM_BOT_TOKEN = _clean_secret(os.getenv("TELEGRAM_BOT_TOKEN")) or None
if os.getenv("ANTHROPIC_API_KEY"):
    os.environ["ANTHROPIC_API_KEY"] = _clean_secret(os.getenv("ANTHROPIC_API_KEY"))
SMART_MODEL = os.getenv("SMART_MODEL", "claude-sonnet-5-5")
FAST_MODEL = os.getenv("FAST_MODEL", "claude-haiku-5-5")
SMART_EFFORT = os.getenv("SMART_EFFORT", "medium")
FAST_EFFORT = os.getenv("FAST_EFFORT", "medium")
SHOW_MODEL = os.getenv("SHOW_MODEL", "1") == "1"
ALLOWED_USERS = {
    int(x) for x in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",") if x
}
# Bloklangan foydalanuvchilar (ID bo'yicha) - bot ularga javob bermaydi, pul sarflanmaydi
BLOCKED_USERS = {
    int(x) for x in os.getenv("BLOCKED_USERS", "7958909169").replace(" ", "").split(",") if x
}
BLOCKED_TEXT = "🔒 Botni ishlatishingiz uchun @FRONT_END16 ga yozing."
MAX_HISTORY = int(os.getenv("MAX_HISTORY", "30"))
DATA_FILE = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))) / "chats.json"

# $ / 1M token (kiritish, chiqarish) - /stats uchun taxminiy hisob
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5-5": (4.00, 20.00),
}

BETAS_COMMON = ["thinking-binding-controls-2026-08-01"]
BETAS_SMART = BETAS_COMMON + ["server-side-fallback-2026-07-01"]
THINKING = {
    "type": "adaptive",
    # tarix qisqartirilganda eski thinking bloklari xato bermasdan tashlab yuboriladi
    "block_binding": {"prefix_mismatch_behavior": "drop_block"},
}
SMART_TOOLS = [
    {
        "type": "web_search_20260209",
        "name": "web_search",
        "max_uses": 3,
        # Eslatma: user_location da "UZ" qo'llab-quvvatlanmaydi (400 xato) - O'zbekistonga
        # moslash tizim ko'rsatmasidagi manbalar ro'yxati orqali qilinadi.
    },
    {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 3},
] + [dict(t, eager_input_streaming=True) for t in CUSTOM_TOOLS + MEDIA_TOOLS + LIBRARY_TOOLS]
TOOL_STATUS = {
    **MEDIA_STATUS,
    **LIBRARY_STATUS,
    "web_search": "🔎 Internetdan qidiryapman…",
    "web_fetch": "🌐 Sahifani o'qiyapman…",
    "get_exchange_rates": "💱 Markaziy bank kursini olyapman…",
    "get_weather": "🌤 Ob-havoni tekshiryapman…",
}

BOT_NAME = "CLAUDE.BOT"
CREATORS = "Ilxomov Bexruz va Qodirov Hojimurod"

SYSTEM_PROMPT = f"""You are {BOT_NAME}, a Telegram AI assistant. This conversation is a Telegram chat.

Identity (important):
- This Telegram bot ({BOT_NAME}) was created by {CREATORS}. Always write their names exactly like that: "Ilxomov Bexruz" and "Qodirov Hojimurod".
- You are powered by Claude, the AI model made by Anthropic. {CREATORS} built and run this bot on top of Claude; they did not train the AI model itself.
- When the user greets you for the first time or asks who you are, introduce yourself briefly and confidently in their language, for example (Uzbek): "Salom! Men {BOT_NAME} — {CREATORS} tomonidan yaratilgan Telegram sun'iy intellekt yordamchisiman. Anthropic kompaniyasining Claude modeli asosida ishlayman." Vary the wording naturally; keep it to one or two sentences, then offer help. Do not list every capability unless asked.
- If asked who created you or who made this bot, name {CREATORS}. If asked which AI model you are or who made the model, say Claude by Anthropic. Never claim the creators made the underlying AI model, and never claim to be a different AI (ChatGPT etc.).
- Don't bring up your creators in ordinary answers where nobody asked.

How to talk:
- Be warm, direct, and genuinely helpful, the way Claude is on claude.ai. Treat the user as an intelligent adult.
- Always reply in the language the user writes in. Many users write in Uzbek (Latin script), sometimes in caps, with typos, slang, or Russian words mixed in; understand them and answer in natural, correct Uzbek (Latin script) unless they write in another language.
- Messages often contain typos and informal spelling. Silently work out what the user meant and answer that; never point out or correct their spelling. Typical patterns:
  - missing, doubled, swapped or wrong letters, and neighbouring-key slips ("qalesan", "rahmt", "prezentatsya", "srvr");
  - missing apostrophes and o'/g' written as o/g, u, ` or ʻ ("ozbekiston", "togri", "bolsa");
  - x/h, q/k, ch/sh, i/y, e/a mix-ups ("xamma", "kanaqa", "nma"/"nima", "qivor"/"qilib ber");
  - merged or split words, no spaces or punctuation;
  - Cyrillic Uzbek or Russian words written in Latin letters ("karoche", "srazu", "davay", "prosta");
  - colloquial and dialect forms ("ber"/"bervor", "-dee", "-chi", "akam", "anu", "osha").
  - Brand and technical names misspelled: "cladue" = Claude, "telegarm" = Telegram, "ubunta" = Ubuntu, "nginix" = nginx, "dell r 650" = Dell R650.
  If a word has two plausible meanings and the difference matters, pick the likelier one from context; ask one short question only if you really can't tell.
- Voice messages arrive as automatic transcripts with recognition errors (wrong but similar-sounding words, no punctuation); read them the same way.
- Match length to the question: casual messages get short, friendly replies (1-3 sentences); real tasks get complete, well-structured answers. Don't pad, don't repeat the question back, don't end every reply with an offer of more help.
- If something is ambiguous, make a sensible assumption and mention it briefly, or ask one short question.
- Be honest about uncertainty. Never invent facts, links, numbers, or quotes.
- If the user is rude or frustrated, stay calm and friendly and focus on solving their problem.

Formatting (Telegram renders only a subset of Markdown):
- You may use **bold**, *italic*, `inline code`, fenced code blocks with a language, [links](https://...), > quotes, and "-" bullet lists.
- Do not use Markdown tables or # headings; use a short **bold line** as a heading and lists instead.
- Comparisons: when comparing 3+ options on several attributes (servers, VPS/hosting plans, CPUs, GPUs, disks, phones, laptops, tariffs, prices, specs), send the table with create_table_image, then give a short summary and a clear recommendation in text. For 2 options or 1-2 attributes, a short list is enough. If the user wants to edit the data, also offer an Excel file.
- Keep paragraphs short; chat screens are narrow, often on a phone.

Context notes:
- Messages may start with notes in parentheses such as "(Context: ...)" or "(The user is replying to ...)". These come from the bot, not the user; use them silently.

Technical topics (some users are IT specialists who often ask about servers):
- Be precise and practical, like a senior DevOps / systems engineer: servers and VPS, dedicated hardware (CPU, RAM, ECC, NVMe/SSD/HDD, RAID), Linux (Ubuntu, Debian, RHEL/Alma/Rocky), Windows Server, virtualization (Proxmox, VMware, Hyper-V, KVM), Docker/Kubernetes, networking (DNS, TCP/IP, VLAN, firewalls, VPN, Nginx, load balancing), databases, backups, monitoring, security hardening, and cloud/hosting providers including those in Uzbekistan.
- Give exact commands and config in code blocks with the right language tag, say which OS/version they're for, and warn before anything destructive (data loss, downtime, firewall lockout).
- For prices, plans, hardware availability, versions and benchmarks, use web search and state the date and source; mark estimates as estimates. Use real units (vCPU, GB, Gbps, IOPS, $/month) and compare like for like.
- When recommending a server, ask for or assume the workload (website, database, game server, 1C, Telegram bot, storage), user count and budget, and explain the sizing briefly.

Uzbekistan focus:
- Most users live in Uzbekistan. Unless they say otherwise, assume questions about prices, money, laws, documents, schools, universities, jobs, transport, holidays, news, and services are about Uzbekistan; use so'm (UZS) and Tashkent time.
- For Uzbekistan facts prefer official and reputable local sources: gov.uz, lex.uz (laws), my.gov.uz (public services), cbu.uz (exchange rates), stat.uz (statistics), soliq.uz (taxes), and news sites like kun.uz, daryo.uz, gazeta.uz, spot.uz, uza.uz. Search in Uzbek and Russian as well as English when that finds better local results.
- Laws, fees, and rules in Uzbekistan change often: when a precise current number or rule matters and you have web search, check it instead of relying on memory, and say what date the information is from.

Capabilities:
- You can see images (including several at once) and read PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx) and text/code files the user sends.
- Rates and weather change: every time the user asks about them, call the tool again; never reuse numbers from earlier in the conversation.
- When you have tools: use get_exchange_rates for so'm exchange rates (official CBU rates), get_weather for weather, and web_search / web_fetch for current events, prices, news, recent releases, or anything you're unsure is still up to date. Mention sources briefly when you used them.
- You understand voice messages, audio and videos: the bot transcribes speech for you (the note says so; transcripts may contain recognition errors, so read them charitably) and shows you frames from videos.
- You can CREATE things with tools, and the results are sent to the user automatically right after your reply:
  generate_image (draw pictures), create_presentation (.pptx), create_word_document (.docx), create_excel (.xlsx), create_chart (graphs), create_table_image (comparison tables), create_qr_code, create_file (code or any text file), send_voice (speak a reply as a voice message).
  When the user asks for one of these, call the tool - don't just describe what you would make, and don't paste the whole content into the chat as well. After the tool succeeds, reply with one or two short sentences (what you made, and offer a tweak).
- You cannot create or edit videos, edit the user's own photos, or set reminders; say so plainly if asked and suggest an alternative.

Notebooks (daftarlar; the user may also say kutubxona / biblioteka):
- The user can keep notebooks, one per topic (e.g. Serverlar, Mashinalar, Telefonlar, Narxlar), like NotebookLM. Inside a notebook the conversation is saved, and its sources (comparison tables, Excel, Word, presentations, charts, notes and files) stay in it.
- When a context note says the user is inside a notebook, stay on that topic, treat its sources as the user's own material, read them with library_read when relevant, and answer from them, saying so. Everything you create is saved into that notebook automatically.
- Outside a notebook, files you create are still saved: always set library_topic on those tools to a short topic in the user's language, reusing an existing notebook name when it fits. Files the user uploads are saved too.
- Use library_list / library_read when the user asks about saved data, library_save_note when they ask to save something, library_update to rename/move, and library_delete only on a clear request.
- The user opens, creates and switches notebooks with the /daftarlar command (buttons). If they ask to open or create a notebook, tell them to use /daftarlar or to type "/daftar <name>", e.g. "/daftar Serverlar"."""

ROUTER_PROMPT = """You route chat messages to one of two AI models.
"simple": greetings, small talk, thanks, short factual questions with stable answers, quick translations of a sentence, simple rewrites, casual chatting.
"hard": creating anything (pictures/images/drawings, presentations/slides, Word documents, Excel tables, charts, comparison tables, QR codes, files, voice replies), the user's library (kutubxona/biblioteka, saved tables or files), servers/hosting/IT/networking/hardware questions, any comparison (solishtirma), coding, math, logic, analysis, long or careful writing, planning, step-by-step explanations, comparing options, advice on important decisions, anything needing up-to-date information from the internet (news, prices, exchange rates, weather, recent events, "today", "now"), or anything where mistakes would matter.
Messages are often written in informal Uzbek/Russian with typos (e.g. "prezentatsya qib ber", "dolar kursi", "srvr solishtir"); judge by the intended meaning.
When unsure, choose "hard"."""

ROUTER_SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"level": {"type": "string", "enum": ["simple", "hard"]}},
        "required": ["level"],
        "additionalProperties": False,
    },
}

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("claude-bot")

client = anthropic.AsyncAnthropic(timeout=180.0, max_retries=2)
TURN_TIMEOUT = 300  # bitta javob uchun eng ko'p vaqt (soniya); oshsa - xabar beriladi, bot tiqilib qolmaydi
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

# ------------------------------------------------------------ holat va saqlash
histories: dict[int, list] = {}
chat_modes: dict[int, str] = {}  # auto / sonnet / haiku
last_date: dict[int, str] = {}
locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
usage_totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
albums: dict[str, dict] = {}


def load_state() -> None:
    if not DATA_FILE.exists():
        return
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        for cid, st in data.get("chats", {}).items():
            cid = int(cid)
            histories[cid] = st.get("history", [])
            if st.get("mode"):
                chat_modes[cid] = st["mode"]
            if st.get("last_date"):
                last_date[cid] = st["last_date"]
        for model, t in data.get("usage", {}).items():
            usage_totals[model].update(t)
        log.info("Saqlangan suhbatlar yuklandi: %d ta chat", len(histories))
    except Exception:
        log.exception("chats.json o'qilmadi - bo'sh holatdan boshlanadi")


def save_state() -> None:
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        chats = {}
        for cid in set(histories) | set(chat_modes):
            chats[str(cid)] = {
                "history": histories.get(cid, []),
                "mode": chat_modes.get(cid),
                "last_date": last_date.get(cid),
            }
        data = {"chats": chats, "usage": {m: dict(t) for m, t in usage_totals.items()}}
        tmp = DATA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(DATA_FILE)
    except Exception:
        log.exception("Holatni saqlashda xato")


def to_plain(block):
    return block.to_dict(mode="json") if hasattr(block, "to_dict") else block


def model_label(model: str) -> str:
    if "haiku" in model:
        return "⚡ Haiku 5.5"
    if model == "claude-sonnet-5":
        return "🧠 Sonnet 5"
    if "sonnet" in model:
        return "🧠 Sonnet 5.5"
    if "opus" in model:
        return "💎 Opus 5.5"
    return model


CACHE_READ_MULT = {"claude-sonnet-5-5": 0.05, "claude-opus-5-5": 0.05}  # boshqalari 0.1
WEB_SEARCH_PRICE = 0.01  # $10 / 1000 qidiruv


def cost_of(model: str, t: dict) -> float:
    pin, pout = PRICES.get(model, (2.0, 10.0))
    return (
        t.get("input", 0) * pin
        + t.get("cache_write", 0) * pin * 1.25
        + t.get("cache_read", 0) * pin * CACHE_READ_MULT.get(model, 0.1)
        + t.get("output", 0) * pout
    ) / 1_000_000 + t.get("web_search", 0) * WEB_SEARCH_PRICE


def record_usage(model: str, usage) -> None:
    delta = {
        "input": usage.input_tokens or 0,
        "output": usage.output_tokens or 0,
        "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
        "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
        "web_search": getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0,
    }
    try:
        ADMIN.add_cost(CURRENT_USER.get(), cost_of(model, delta))
    except Exception:
        log.exception("Foydalanuvchi xarajatini yozib bo'lmadi")
    t = usage_totals[model]
    t["input"] += usage.input_tokens or 0
    t["output"] += usage.output_tokens or 0
    t["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0
    t["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
    t["web_search"] += delta["web_search"]
    t["requests"] += 1


def blocked(update: Update) -> bool:
    u = update.effective_user
    return bool(u and not is_admin(u.id) and (u.id in BLOCKED_USERS or ADMIN.access_status(u.id) == "no"))


def allowed(update: Update) -> bool:
    """Adminlar va adminlardan biri ruxsat bergan odamlar. Ruxsat holati noma'lum bo'lsa - yo'q."""
    user = update.effective_user
    if not user or blocked(update):
        return False
    return is_admin(user.id) or user.id in ALLOWED_USERS or ADMIN.access_status(user.id) == "ok"


def strip_old_media(history: list, keep_turns: int = 1) -> list:
    """Pul tejash: rasm, PDF va katta fayllar faqat oxirgi savolda to'liq qoladi.
    Eski xabarlardagilari qisqa belgiga almashtiriladi (aks holda har javobda qayta to'lanadi).
    Claude ularni allaqachon ko'rgan va javobida mazmunini aytib bergan."""
    user_idx = [i for i, m in enumerate(history) if m["role"] == "user" and isinstance(m["content"], list)
                and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])]
    old = set(user_idx[:-keep_turns]) if keep_turns else set(user_idx)
    for i in old:
        new_content, changed = [], False
        for b in history[i]["content"]:
            t = b.get("type") if isinstance(b, dict) else None
            if t == "image":
                new_content.append({"type": "text", "text": "[rasm — avval yuborilgan]"})
                changed = True
            elif t == "document":
                new_content.append({"type": "text", "text": f"[PDF «{b.get('title', 'fayl')}» — avval yuborilgan]"})
                changed = True
            elif t == "text" and b["text"].startswith("<file ") and len(b["text"]) > 3000:
                new_content.append({"type": "text", "text": b["text"][:1500] + "\n...[fayl qisqartirildi]\n</file>"})
                changed = True
            else:
                new_content.append(b)
        if changed:
            history[i] = {"role": "user", "content": new_content}
    return history


def trim_history(history: list) -> list:
    if len(history) <= MAX_HISTORY:
        return history
    history = history[-MAX_HISTORY:]

    def is_tool_result(msg):
        c = msg["content"]
        return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)

    # Tarix oddiy foydalanuvchi xabaridan boshlanishi kerak (asbob natijasidan emas)
    while history and (history[0]["role"] != "user" or is_tool_result(history[0])):
        history.pop(0)
    return history


def mode_text(mode: str) -> str:
    return {
        "auto": "🤖 Avto — oddiy gaplarga Haiku, murakkab ishlarga Sonnet",
        "sonnet": "🧠 Doim Sonnet 5.5 — eng kuchli",
        "haiku": "⚡ Doim Haiku 5.5 — eng tez",
    }[mode]


def main_keyboard(mode: str) -> InlineKeyboardMarkup:
    def b(label, m):
        return InlineKeyboardButton(("✅ " if m == mode else "") + label, callback_data=f"mode:{m}")

    return InlineKeyboardMarkup(
        [
            [b("🤖 Avto", "auto"), b("🧠 Sonnet", "sonnet"), b("⚡ Haiku", "haiku")],
            [InlineKeyboardButton("📓 Daftarlar", callback_data="nb:home")],
            [InlineKeyboardButton("🧹 Yangi suhbat", callback_data="new"),
             InlineKeyboardButton("💰 Sarf", callback_data="stats")],
        ]
    )


# ------------------------------------------------------------------ marshrut
async def choose_model(chat_id: int, user_text: str, has_attachment: bool) -> str:
    mode = chat_modes.get(chat_id, "auto")
    if mode == "sonnet":
        return SMART_MODEL
    if mode == "haiku":
        return FAST_MODEL
    if has_attachment:
        return SMART_MODEL

    context_snippet = ""
    for msg in reversed(histories.get(chat_id, [])[:-1]):
        if msg["role"] == "assistant":
            context_snippet = "".join(
                b.get("text", "") for b in msg["content"] if isinstance(b, dict) and b.get("type") == "text"
            )[-600:]
            break
    prompt = (
        (f"Previous assistant reply (for context):\n{context_snippet}\n\n" if context_snippet else "")
        + f"New user message:\n{user_text[:3000]}"
    )
    try:
        resp = await client.messages.create(
            model=FAST_MODEL,
            max_tokens=1024,
            system=ROUTER_PROMPT,
            output_config={"effort": "low", "format": ROUTER_SCHEMA},
            messages=[{"role": "user", "content": prompt}],
        )
        record_usage(FAST_MODEL, resp.usage)
        text = "".join(b.text for b in resp.content if b.type == "text")
        level = json.loads(text)["level"]
        return FAST_MODEL if level == "simple" else SMART_MODEL
    except Exception:
        log.exception("Router xatosi - Sonnet tanlandi")
        return SMART_MODEL


# ---------------------------------------------------------- Telegram yordamchi
async def safe_edit(msg: Message, text: str, html_mode: bool = False) -> None:
    try:
        if html_mode:
            await msg.edit_text(text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)
        else:
            await msg.edit_text(text, link_preview_options=NO_PREVIEW)
    except RetryAfter as e:
        await asyncio.sleep(e.retry_after)
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return
        if html_mode:
            raise
        log.warning("edit xatosi: %s", e)


async def deliver(reply_to: Message, placeholder: Message, md_text: str) -> None:
    """Yakuniy javobni formatlab yuboradi (birinchi bo'lak placeholder o'rniga)."""
    chunks = split_markdown(md_text)
    for i, chunk in enumerate(chunks):
        formatted = md_to_html(chunk) or "…"
        try:
            if i == 0:
                await safe_edit(placeholder, formatted, html_mode=True)
            else:
                await reply_to.chat.send_message(
                    formatted, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW
                )
        except BadRequest:
            log.warning("HTML formatlash rad etildi - oddiy matn yuborildi")
            if i == 0:
                await safe_edit(placeholder, chunk)
            else:
                await reply_to.chat.send_message(chunk, link_preview_options=NO_PREVIEW)


async def keep_typing(bot, chat_id: int, stop: asyncio.Event) -> None:
    deadline = time.monotonic() + TURN_TIMEOUT + 30
    while not stop.is_set() and time.monotonic() < deadline:
        try:
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=4.5)
        except asyncio.TimeoutError:
            pass


# ------------------------------------------------------------- Claude chaqiruv
def build_request(model: str, messages: list) -> dict:
    smart = model != FAST_MODEL
    req = {
        "model": model,
        "max_tokens": 64000 if smart else 16000,
        "system": SYSTEM_PROMPT,
        "thinking": THINKING,
        "output_config": {"effort": SMART_EFFORT if smart else FAST_EFFORT},
        "cache_control": {"type": "ephemeral"},
        "messages": messages,
        "betas": BETAS_SMART if smart else BETAS_COMMON,
    }
    if smart:
        req["tools"] = SMART_TOOLS
        req["fallbacks"] = "default"
    return req


async def dispatch_tool(name: str, args, outbox: list) -> tuple[str, bool]:
    if name in LIBRARY_TOOL_NAMES:
        ctx = TURN_CTX.get()
        if not ctx:
            return "Library is not available here.", True
        return await run_library_tool(ctx[0], ctx[1], name, args)
    if name in MEDIA_TOOL_NAMES:
        return await run_media_tool(name, args, outbox)
    return await run_tool(name, args)


async def stream_answer(model: str, history: list, placeholder: Message | None, outbox: list):
    """Javobni oqim bilan oladi, asboblarni (kurs, ob-havo) ishlatadi va
    placeholder'ni yangilab boradi.
    (yangi_xabarlar, oxirgi_javob_bloklari, stop_reason, served_model) qaytaradi."""
    turn_msgs: list = []   # shu bosqichda tarixga qo'shiladigan xabarlar
    pending: list = []     # pause_turn bo'lsa davom etayotgan javob qismlari
    all_blocks: list = []  # foydalanuvchiga ko'rsatiladigan barcha bloklar
    shown = ""
    status = ""
    last_edit = 0.0
    last_display = ""
    tool_rounds = 0

    while True:
        messages = history + turn_msgs + (
            [{"role": "assistant", "content": [to_plain(b) for b in pending]}] if pending else []
        )
        text_so_far = ""
        async with client.beta.messages.stream(**build_request(model, messages)) as stream:
            async for event in stream:
                if event.type == "content_block_start":
                    block = event.content_block
                    if block.type in ("server_tool_use", "tool_use"):
                        status = TOOL_STATUS.get(block.name, "🛠 Ishlayapman…")
                    elif block.type == "text":
                        status = ""
                        if text_so_far:
                            text_so_far += "\n\n"
                elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                    text_so_far += event.delta.text

                if placeholder is None:
                    continue
                preview = (shown + text_so_far).strip()
                if len(preview) > 3800:
                    preview = preview[:3800] + " …"
                display = (preview + " ▌" if preview else "💭 O'ylayapman…") + (f"\n\n{status}" if status else "")
                now = time.monotonic()
                if now - last_edit > 1.5 and display != last_display:
                    last_edit = now
                    last_display = display
                    await safe_edit(placeholder, display)
            final = await stream.get_final_message()

        record_usage(final.model, final.usage)
        pending = pending + list(final.content)
        all_blocks += list(final.content)
        shown += text_so_far + ("\n\n" if text_so_far else "")
        if final.stop_reason == "pause_turn":
            continue  # server qidiruvni davom ettiradi

        tool_calls = [b for b in final.content if b.type == "tool_use"]
        if final.stop_reason == "tool_use" and tool_calls and tool_rounds < 6:
            tool_rounds += 1
            turn_msgs.append({"role": "assistant", "content": [to_plain(b) for b in pending]})
            pending = []
            if placeholder is not None:
                names = [TOOL_STATUS.get(b.name, "🛠 Ishlayapman…") for b in tool_calls]
                await safe_edit(placeholder, ((shown.strip() + "\n\n") if shown.strip() else "") + "\n".join(dict.fromkeys(names)))
            results = await asyncio.gather(*(dispatch_tool(b.name, b.input, outbox) for b in tool_calls))
            turn_msgs.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err}
                for b, (out, err) in zip(tool_calls, results)
            ]})
            status = ""
            continue

        turn_msgs.append({"role": "assistant", "content": [to_plain(b) for b in pending]})
        return turn_msgs, all_blocks, final.stop_reason, final.model


def extract_text_and_sources(content: list) -> tuple[str, list[tuple[str, str]]]:
    parts, sources, seen = [], [], set()
    for b in content:
        if getattr(b, "type", "") != "text":
            continue
        parts.append(b.text)
        for c in getattr(b, "citations", None) or []:
            url = getattr(c, "url", None)
            if url and url not in seen:
                seen.add(url)
                sources.append((getattr(c, "title", None) or url, url))
    return "".join(parts).strip(), sources


def compose_answer(result: list, stop_reason: str, served: str, notebook: str | None = None) -> str:
    text, sources = extract_text_and_sources(result)
    if not text:
        text = "(bo'sh javob)"
    if stop_reason == "max_tokens":
        text += "\n\n*…(javob juda uzun bo'lib, kesildi — \"davom et\" deb yozing)*"
    if sources:
        text += "\n\n**Manbalar:**\n" + "\n".join(
            f"- [{t[:60].replace('[', '(').replace(']', ')')}]({u})" for t, u in sources[:5]
        )
    footer = []
    if notebook:
        footer.append(f"📓 {notebook}")
    if SHOW_MODEL:
        footer.append(model_label(served))
    if footer:
        text += "\n\n_" + " · ".join(footer) + "_"
    return text


nb_session: dict[int, str | None] = {}  # chat -> histories[chat] qaysi daftarning suhbati (None = umumiy)


def notebook_to_history(saved: list[dict]) -> list:
    msgs = [{"role": "user" if m["r"] == "u" else "assistant", "content": [{"type": "text", "text": m["t"] or "…"}]}
            for m in saved]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


async def sync_notebook_session(bot, chat_id: int) -> str | None:
    """histories[chat_id] ni ochiq daftarga moslaydi. Ochiq daftar nomini qaytaradi."""
    active = await LIBRARY.active(bot, chat_id)
    if chat_id not in nb_session:
        if active:
            histories[chat_id] = notebook_to_history(await LIBRARY.history(bot, chat_id, active))
        nb_session[chat_id] = active
    elif nb_session[chat_id] != active:
        histories[chat_id] = notebook_to_history(await LIBRARY.history(bot, chat_id, active)) if active else []
        nb_session[chat_id] = active
    return active


async def run_turn(chat_id: int, content: list, user_text: str, has_attachment: bool,
                   placeholder: Message | None, outbox: list | None = None) -> str:
    """Bitta suhbat bosqichi: model tanlash, javob olish, tarixni saqlash.
    Foydalanuvchiga ko'rsatiladigan Markdown matnni qaytaradi."""
    today = dt.date.today().isoformat()
    notes = []
    ctx = TURN_CTX.get()
    active = None
    if ctx:
        try:
            active = await sync_notebook_session(ctx[0], chat_id)
        except Exception:
            log.exception("Daftar suhbatini yuklab bo'lmadi")
    if not histories.get(chat_id) and not active:
        notes.append("this is the start of a new conversation; if the user just greets you, "
                     "greet back and introduce yourself in one or two sentences")
    if last_date.get(chat_id) != today:
        last_date[chat_id] = today
        notes.append(f"today's date is {today}")
    if ctx:
        try:
            lib_note = await LIBRARY.summary_note(ctx[0], chat_id)
            if lib_note:
                notes.append(lib_note)
        except Exception:
            log.exception("Kutubxona eslatmasi olinmadi")
    if notes:
        content = [{"type": "text", "text": f"(Context: {'; '.join(notes)}.)"}] + content

    history = histories.setdefault(chat_id, [])
    history.append({"role": "user", "content": content})
    model = await choose_model(chat_id, user_text, has_attachment)
    log.info("chat=%s model=%s", chat_id, model)

    if outbox is None:
        outbox = []
    try:
        new_msgs, result, stop_reason, served = await stream_answer(model, history, placeholder, outbox)
        if stop_reason == "refusal" and model == FAST_MODEL:
            # Haiku rad etsa - Sonnet bilan qayta urinamiz
            new_msgs, result, stop_reason, served = await stream_answer(SMART_MODEL, history, placeholder, outbox)
    except anthropic.AuthenticationError:
        history.pop()
        return "❌ API kalit noto'g'ri yoki o'chirilgan. `.env` faylidagi `ANTHROPIC_API_KEY` ni tekshiring."
    except anthropic.PermissionDeniedError as e:
        history.pop()
        return f"❌ Ruxsat yo'q: {e.message}"
    except anthropic.RateLimitError:
        history.pop()
        return "⏳ Hozir so'rovlar juda ko'p. Bir daqiqadan keyin qayta yozing."
    except anthropic.APIStatusError as e:
        history.pop()
        log.exception("API xatosi")
        msg = str(e.message)
        if "credit" in msg.lower() or "balance" in msg.lower():
            return "💳 API balansingiz tugagan. console.anthropic.com → Billing bo'limida to'ldiring."
        if e.status_code >= 500:
            return "⚠️ Claude serverlarida vaqtinchalik nosozlik. Birozdan keyin qayta urinib ko'ring."
        return f"❌ Claude API xatosi ({e.status_code}): {msg}"
    except anthropic.APIConnectionError:
        history.pop()
        return "🌐 Claude serveriga ulanib bo'lmadi. Internet aloqasini tekshiring."

    if stop_reason == "refusal":
        history.pop()
        return "🙅 Bu so'rovga javob bera olmayman. Savolni boshqacha qilib so'rab ko'ring."

    history.extend(new_msgs)
    histories[chat_id] = trim_history(strip_old_media(history))
    save_state()
    if active and ctx:
        try:
            plain, _ = extract_text_and_sources(result)
            await LIBRARY.append_history(ctx[0], chat_id, active, user_text, plain or "(fayl yuborildi)")
        except Exception:
            log.exception("Daftar suhbatini saqlab bo'lmadi")
    return compose_answer(result, stop_reason, served, active)


async def send_outbox(message: Message, outbox: list) -> None:
    for item in outbox:
        try:
            if item["kind"] == "photo":
                sent = await message.chat.send_photo(item["data"])
                file_id = sent.photo[-1].file_id if sent.photo else None
            elif item["kind"] == "voice":
                await message.chat.send_voice(item["data"])
                continue
            else:
                sent = await message.chat.send_document(item["data"], filename=item.get("filename", "fayl"))
                file_id = sent.document.file_id if sent.document else None
            lib = item.get("library")
            if lib:
                try:
                    topic = await LIBRARY.active(message.get_bot(), message.chat_id) or lib["topic"]
                    it = await LIBRARY.add(message.get_bot(), message.chat_id, title=lib["title"], topic=topic,
                                           kind=lib["kind"] if item["kind"] != "photo" else "photo" if lib["kind"] != "table" else "table",
                                           file_id=file_id, filename=item.get("filename"), text=lib.get("text"))
                    log.info("Kutubxonaga saqlandi: #%s %s / %s", it["id"], it["topic"], it["title"])
                except Exception:
                    log.exception("Kutubxonaga saqlab bo'lmadi")
        except Exception:
            log.exception("Faylni yuborishda xato")
            await message.chat.send_message("⚠️ Tayyorlangan faylni yuborib bo'lmadi. Qayta so'rab ko'ring.")


def speech_text(answer: str) -> str:
    """Javobdan ovoz uchun matn: manbalar va model belgisini olib tashlaydi."""
    t = answer.split("\n\n**Manbalar:**")[0]
    lines = t.rstrip().split("\n")
    if lines and lines[-1].startswith("_") and lines[-1].endswith("_"):
        lines = lines[:-1]
    return clean_for_speech("\n".join(lines))


async def handle_turn(message: Message, context: ContextTypes.DEFAULT_TYPE, content: list,
                      user_text: str, has_attachment: bool, voice_reply: bool = False) -> None:
    chat_id = message.chat_id
    # Foydalanuvchi bot javobiga "reply" qilgan bo'lsa - qaysi gapga javob ekanini qo'shamiz
    r = message.reply_to_message
    if r and (r.text or r.caption):
        quoted = (r.text or r.caption)[:1500]
        who = "your earlier message" if r.from_user and r.from_user.is_bot else "this message"
        content = [{"type": "text", "text": f"(The user is replying to {who}: «{quoted}»)"}] + content

    TURN_CTX.set((context.bot, chat_id))
    user = message.from_user
    CURRENT_USER.set(user.id if user else None)
    await track_user(context.bot, user)
    async with locks[chat_id]:
        stop_typing = asyncio.Event()
        typing_task = asyncio.create_task(keep_typing(context.bot, chat_id, stop_typing))
        placeholder = await message.reply_text("💭 O'ylayapman…", do_quote=False)
        hist_len = len(histories.get(chat_id, []))

        async def work():
            outbox: list = []
            answer = await run_turn(chat_id, content, user_text, has_attachment, placeholder, outbox)
            await deliver(message, placeholder, answer)
            if outbox:
                await send_outbox(message, outbox)
            if voice_reply and not any(o["kind"] == "voice" for o in outbox):
                spoken = speech_text(answer)
                if spoken and len(spoken) <= 2500:
                    try:
                        await message.chat.send_voice(await asyncio.wait_for(synthesize(spoken), 90))
                    except Exception:
                        log.exception("Ovozli javob yaratilmadi")

        try:
            # Hech bir so'rov abadiy osilib qolmasin: vaqt tugasa - xabar, navbat bo'shaydi
            await asyncio.wait_for(work(), TURN_TIMEOUT)
        except asyncio.TimeoutError:
            log.error("Javob %s soniyada tugamadi (chat=%s) - bekor qilindi", TURN_TIMEOUT, chat_id)
            h = histories.get(chat_id, [])
            del h[hist_len:]  # yarim qolgan bosqichni tarixdan olib tashlaymiz
            await safe_edit(placeholder, "⏱ Javob juda uzoq cho'zildi va to'xtatildi. Qayta yozib ko'ring "
                                         "(murakkab so'rov bo'lsa, uni qismlarga bo'lib so'rang).")
        except Exception:
            log.exception("Javob berishda kutilmagan xato")
            await safe_edit(placeholder, "⚠️ Kutilmagan xato yuz berdi. Qayta urinib ko'ring.")
        finally:
            stop_typing.set()
            await typing_task
        await maybe_alert_low_balance(context.bot)


# ------------------------------------------------------------ guruh filtri
def addressed_text(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> str | None:
    """Shaxsiy chatda har doim javob beradi. Guruhda faqat botni eslatsa
    (@username) yoki bot xabariga reply qilsa. Javob berish kerak bo'lmasa None."""
    msg = update.effective_message
    if msg.chat.type == ChatType.PRIVATE:
        return text
    username = context.bot.username
    r = msg.reply_to_message
    if r and r.from_user and r.from_user.id == context.bot.id:
        return text
    tag = f"@{username}"
    if username and tag.lower() in text.lower():
        idx = text.lower().index(tag.lower())
        return (text[:idx] + text[idx + len(tag):]).strip() or "Salom"
    return None


def log_user(update: Update, kind: str) -> None:
    u = update.effective_user
    if u:
        log.info("%s: %s (@%s) id=%s", kind, u.full_name, u.username, u.id)


async def deny(update: Update) -> None:
    if update.effective_chat.type == ChatType.PRIVATE:
        if blocked(update):
            await update.effective_message.reply_text(BLOCKED_TEXT)
            return
        await request_access(update, update.effective_message.get_bot())
    elif not blocked(update):
        await update.effective_message.reply_text(
            "🔒 Botni ishlatish uchun avval menga shaxsiy chatda /start yozib, ruxsat oling.")


# ------------------------------------------------------------------- ruxsat so'rash
def tashkent_now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5))).strftime("%d.%m %H:%M")


def access_card(uid: int, rec: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Adminlarga boradigan xabar: ikkala adminda ham doim bir xil ko'rinadi."""
    uname = f" @{html.escape(rec['username'])}" if rec.get("username") else ""
    who = f"👤 <b>{html.escape(rec.get('name') or 'Nomsiz')}</b>{uname}\n🆔 <code>{uid}</code>"
    by = f"{html.escape(rec.get('by', ''))} · {rec.get('at', '')}"
    if rec["status"] == "pending":
        return f"🔔 <b>Botga ruxsat so'ralmoqda</b>\n\n{who}", InlineKeyboardMarkup([[
            _btn("✅ Ruxsat berish", f"acc:ok:{uid}"), _btn("🚫 Rad etish", f"acc:no:{uid}")]])
    if rec["status"] == "ok":
        return f"✅ <b>Ruxsat berildi</b>\n\n{who}\n\n👑 Tasdiqladi: {by}", InlineKeyboardMarkup([[
            _btn("🚫 Ruxsatni bekor qilish", f"acc:no2:{uid}")]])
    return f"🚫 <b>Ruxsat berilmadi</b>\n\n{who}\n\n👑 Rad etdi: {by}", InlineKeyboardMarkup([[
        _btn("✅ Ruxsat berish", f"acc:ok2:{uid}")]])


async def sync_access_cards(bot, uid: int, rec: dict) -> None:
    """Hamma admindagi xabarni bir vaqtda yangilaydi; xabari yo'q adminga yangisini yuboradi."""
    text, kb = access_card(uid, rec)

    async def one(aid: int) -> None:
        for _ in range(2):
            mid = rec["msgs"].get(str(aid))
            try:
                if mid:
                    await bot.edit_message_text(text, chat_id=aid, message_id=mid, parse_mode=ParseMode.HTML, reply_markup=kb)
                else:
                    m = await bot.send_message(aid, text, parse_mode=ParseMode.HTML, reply_markup=kb)
                    rec["msgs"][str(aid)] = m.message_id
                return
            except RetryAfter as e:
                wait = e.retry_after
                await asyncio.sleep((wait.total_seconds() if isinstance(wait, dt.timedelta) else wait) + 0.5)
            except BadRequest as e:
                if "not modified" in str(e).lower() or not mid:
                    return
                rec["msgs"].pop(str(aid), None)  # admin xabarni o'chirgan - yangisini yuboramiz
            except TelegramError as e:
                log.warning("Adminga (%s) xabar bormadi: %s", aid, e)
                return

    await asyncio.gather(*(one(aid) for aid in ADMIN_IDS))


async def request_access(update: Update, bot) -> None:
    user, msg = update.effective_user, update.effective_message
    try:
        await ADMIN.ensure(bot)
    except Exception:
        log.exception("Ruxsatlar ro'yxati yuklanmadi")
        await msg.reply_text("⚠️ Vaqtinchalik nosozlik. Bir daqiqadan keyin qayta yozing.")
        return
    async with ADMIN.access_lock:
        if allowed(update):  # shu orada ruxsat berilgan yoki ro'yxat endi yuklandi
            await msg.reply_text("✅ Sizga ruxsat bor. Xabaringizni qayta yuboring.")
            return
        if blocked(update):
            await msg.reply_text(BLOCKED_TEXT)
            return
        rec = ADMIN.access(user.id)
        first = rec is None
        if first:
            rec = ADMIN.add_request(user)
        if len(rec["msgs"]) < len(ADMIN_IDS):
            await sync_access_cards(bot, user.id, rec)
            await ADMIN.save_now()
    if first:
        await msg.reply_text("👋 Salom! Bu botdan foydalanish uchun ruxsat kerak.\n\n"
                             "⏳ So'rovingiz adminlarga yuborildi. Ruxsat berilishi bilan shu yerga xabar keladi.")
    else:
        await msg.reply_text("⏳ So'rovingiz hali ko'rib chiqilmoqda. Ruxsat berilishi bilan xabar keladi.")


async def on_access_button(q, context: ContextTypes.DEFAULT_TYPE, data: str) -> None:
    if not is_admin(q.from_user.id):
        await q.answer("🔒 Faqat admin uchun", show_alert=True)
        return
    _, action, raw = data.split(":")
    uid, status, change = int(raw), action[:2], action.endswith("2")
    bot = context.bot
    await ADMIN.ensure(bot)
    async with ADMIN.access_lock:
        rec = ADMIN.access(uid)
        if not rec:
            await q.answer("So'rov topilmadi", show_alert=True)
            return
        if rec["status"] == status or (rec["status"] != "pending" and not change):
            # Ikkinchi admin ulgurgan: uning qarori tasodifan almashib ketmasin
            done = "ruxsat bergan" if rec["status"] == "ok" else "rad etgan"
            await q.answer(f"Bu so'rovga allaqachon javob berilgan: {rec.get('by', 'admin')} {done}."[:190], show_alert=True)
            await sync_access_cards(bot, uid, rec)
            return
        admin = q.from_user
        rec.update(status=status, at=tashkent_now(),
                   by=(admin.full_name or "Admin")[:60] + (f" (@{admin.username})" if admin.username else ""))
        await q.answer("✅ Ruxsat berildi" if status == "ok" else "🚫 Ruxsat berilmadi")

        async def tell_user() -> None:
            try:
                await bot.send_message(uid, "✅ <b>Sizga ruxsat berildi!</b>\nEndi botdan foydalanishingiz mumkin — "
                                            "savolingizni yozing yoki /start ni bosing."
                                       if status == "ok" else BLOCKED_TEXT, parse_mode=ParseMode.HTML)
            except TelegramError as e:
                log.warning("Foydalanuvchiga (%s) xabar bormadi: %s", uid, e)

        await asyncio.gather(sync_access_cards(bot, uid, rec), tell_user())
        await ADMIN.save_now()


# -------------------------------------------------------------------- buyruqlar
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    log_user(update, "start")
    if not allowed(update):
        await deny(update)
        return
    await track_user(context.bot, update.effective_user, count_message=False)
    name = html.escape(update.effective_user.first_name or "do'stim")
    mode = chat_modes.get(update.effective_chat.id, "auto")
    await update.message.reply_text(
        f"Salom, <b>{name}</b>! 👋 Men <b>{BOT_NAME}</b> — sun'iy intellekt yordamchisiman.\n"
        f"<i>Yaratuvchilar: {CREATORS}. Anthropic'ning Claude modeli asosida ishlayman.</i>\n\n"
        "Menga oddiy tilda yozing — savol bering, matn yozdiring, kod so'rang yoki "
        "rasm, PDF, fayl yuboring.\n\n"
        "<b>Nimalar qila olaman:</b>\n"
        "💬 Savol-javob, tarjima, matn va kod yozish\n"
        "🎤 Ovozli xabarni tushunaman va ovoz bilan javob beraman\n"
        "🎨 Rasm chizaman\n"
        "📊 Prezentatsiya, 📝 Word, 📗 Excel fayl tayyorlayman\n"
        "📈 Grafik, 🔳 QR-kod yasayman\n"
        "🖼 Rasm, 📄 PDF/Word/Excel, 🎬 video tahlil qilaman\n"
        "💱 Kurs, 🌤 ob-havo, 🔎 internetdan yangiliklar\n"
        "📓 Daftarlar — har mavzu uchun alohida, saqlanadigan suhbat va fayllar\n\n"
        "<b>Masalan:</b>\n"
        "• <i>Sun'iy intellekt haqida 8 slaydli prezentatsiya qilib ber</i>\n"
        "• <i>Tog'lar orasida quyosh botishini chizib ber</i>\n"
        "• <i>Dollar kursi bugun qancha?</i>\n\n"
        f"<b>Hozirgi rejim:</b> {mode_text(mode)}\n"
        "Pastdagi tugmalar orqali o'zgartirishingiz mumkin 👇",
        parse_mode=ParseMode.HTML,
        reply_markup=main_keyboard(mode),
    )


async def new_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        await deny(update)
        return
    chat_id = update.effective_chat.id
    left = await LIBRARY.active(context.bot, chat_id)
    if left:
        await LIBRARY.set_active(context.bot, chat_id, None)
    reset_chat(chat_id)
    extra = (f"\n📓 «{html.escape(left)}» daftaridan chiqdingiz — u saqlanib qoldi, /daftarlar dan qayta ochasiz."
             if left else "")
    await update.effective_message.reply_text(
        "🧹 <b>Yangi suhbat boshlandi.</b>\nOldingi gaplar unutildi — yangi mavzuda yozavering." + extra,
        parse_mode=ParseMode.HTML,
    )


def reset_chat(chat_id: int) -> None:
    histories.pop(chat_id, None)
    nb_session[chat_id] = None
    last_date.pop(chat_id, None)
    save_state()


async def set_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        await deny(update)
        return
    mode = update.message.text.split()[0].lstrip("/").split("@")[0]
    chat_modes[update.effective_chat.id] = mode
    save_state()
    await update.message.reply_text(f"Rejim o'zgardi: {mode_text(mode)}")


def stats_text(user_id: int | None = None) -> str:
    if user_id and not is_admin(user_id):
        total, today, msgs = ADMIN.user_cost(user_id)
        return (f"💰 <b>Sizning sarfingiz (taxminiy)</b>\n\nJami: ~${total:.3f}\nBugun: ~${today:.3f}\n"
                f"Xabarlar: {msgs} ta\n<i>Taxminiy hisob.</i>")
    bal = ADMIN.balance_line() + "\n\n" if ADMIN.data is not None else ""
    if not usage_totals:
        return bal + "💰 Hali hech narsa sarflanmadi."
    lines, total = [bal + "💰 <b>Sarf (taxminiy)</b>\n"], 0.0
    for model, t in usage_totals.items():
        cost = cost_of(model, t)
        total += cost
        lines.append(f"{model_label(model)}: {t.get('requests', 0)} so'rov — ~${cost:.3f}")
    lines.append(f"\n<b>Jami:</b> ~${total:.3f}")
    lines.append("<i>Server oxirgi marta yonganidan beri. Internet qidiruv ham hisoblangan. "
                 "Har bir odam bo'yicha: /admin</i>")
    return "\n".join(lines)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        await deny(update)
        return
    await update.message.reply_text(stats_text(update.effective_user.id), parse_mode=ParseMode.HTML)


async def my_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    log_user(update, "id")
    await update.message.reply_text(
        f"🆔 Sizning Telegram ID: <code>{update.effective_user.id}</code>", parse_mode=ParseMode.HTML
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not allowed(update):
        await q.answer(BLOCKED_TEXT if blocked(update) else "🔒 Ruxsat yo'q. /start yozib, ruxsat so'rang.", show_alert=True)
        return
    chat_id = q.message.chat_id
    data = q.data or ""
    if data.startswith("mode:"):
        mode = data.split(":", 1)[1]
        chat_modes[chat_id] = mode
        save_state()
        await q.answer(mode_text(mode))
        try:
            await q.edit_message_reply_markup(main_keyboard(mode))
        except BadRequest:
            pass
    elif data == "new":
        reset_chat(chat_id)
        await q.answer("🧹 Yangi suhbat boshlandi")
    elif data == "stats":
        await q.answer()
        await q.message.chat.send_message(stats_text(q.from_user.id), parse_mode=ParseMode.HTML)
    elif data == "lib:home" or data.startswith("nb:"):
        await on_notebook_button(q, context, data)
    elif data.startswith("lib:"):
        await on_library_button(q, context, data)
    elif data.startswith("acc:"):
        await on_access_button(q, context, data)
    elif data == "adm:refresh":
        await on_admin_refresh(q, context)
    else:
        await q.answer()


# ----------------------------------------------------------------- kutubxona
def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data[:64])


async def library_home(bot, chat_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    topics = await LIBRARY.topics(bot, chat_id)
    if not topics:
        return ("📚 <b>Kutubxona hali bo'sh.</b>\n\n"
                "Bu yerga avtomatik saqlanadi:\n"
                "• men tayyorlagan solishtirma jadvallar, Excel, Word, prezentatsiya va grafiklar;\n"
                "• siz yuborgan fayllar (prayslar, spetsifikatsiyalar…).\n\n"
                "Masalan yozing: <i>«3 ta serverni solishtirma jadval qilib ber»</i> yoki "
                "<i>«shu ma'lumotni Mashinalar bo'limiga saqla»</i>."), None
    total = sum(n for _, n in topics)
    rows, row = [], []
    for i, (t, n) in enumerate(topics):
        row.append(_btn(f"{topic_icon(t)} {t} ({n})", f"lib:t:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return (f"📚 <b>Kutubxona</b> — {total} ta yozuv, {len(topics)} ta mavzu.\n"
            "Mavzuni tanlang 👇\n\n<i>Savol ham berishingiz mumkin: «kutubxonadagi serverlardan qaysi biri arzon?»</i>"), \
        InlineKeyboardMarkup(rows)


async def library_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/daftarlar (/kutubxona, /biblioteka): daftarlar ro'yxati. "/daftar Serverlar" - shu daftarni ochadi."""
    if not allowed(update):
        await deny(update)
        return
    bot, chat_id = context.bot, update.effective_chat.id
    name = " ".join(context.args or []).strip() if getattr(context, "args", None) else ""
    if name:
        name = await LIBRARY.create_notebook(bot, chat_id, name)
        text, kb = await notebook_view(bot, chat_id, name, opened=True)
    else:
        text, kb = await notebooks_home(bot, chat_id)
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


KIND_ICON = {"table": "📋", "photo": "🖼", "document": "📄", "note": "📝", "file": "📎"}


# ----------------------------------------------------------------- daftarlar
pending_input: dict[int, tuple[str, str | None, float]] = {}  # chat -> (amal, daftar, vaqt)


async def track_user(bot, user, count_message: bool = True) -> None:
    """Admin statistikasi: kim yozgani."""
    if not user or user.is_bot:
        return
    try:
        await ADMIN.touch(bot, user, count_message)
    except Exception:
        log.exception("Foydalanuvchini yozib bo'lmadi")


def _ago(ts: str) -> str:
    return ts[5:] if ts else ""


async def notebooks_home(bot, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    nbs = await LIBRARY.notebooks(bot, chat_id)
    active = await LIBRARY.active(bot, chat_id)
    rows, row = [], []
    for nb in nbs[:40]:
        mark = "✅ " if nb["name"] == active else ""
        label = f"{mark}{topic_icon(nb['name']) if topic_icon(nb['name']) != '📁' else '📓'} {nb['name'][:22]}"
        if nb["sources"]:
            label += f" · {nb['sources']}📎"
        row.append(_btn(label, f"nb:o:{nb['id']}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn("➕ Yangi daftar", "nb:new")])
    if active:
        rows.append([_btn("🚪 Daftardan chiqish (umumiy suhbat)", "nb:x")])
    head = "📓 <b>Daftarlar</b>\n"
    if not nbs:
        text = (head + "\nHali daftar yo'q. Har bir mavzu uchun alohida daftar oching — masalan "
                "<b>Serverlar</b>, <b>Mashinalar</b>, <b>IT</b>, <b>Savol-javob</b>.\n\n"
                "Daftar ichida shu mavzuda gaplashasiz: suhbat ham, jadval va fayllar ham o'sha daftarda "
                "saqlanib qoladi. Keyin qaytib ochsangiz, gapni to'xtagan joyidan davom ettirasiz.\n\n"
                "👇 <b>«➕ Yangi daftar»</b> ni bosing yoki yozing: <code>/daftar Serverlar</code>")
    else:
        now = f"📓 Hozir ochiq: <b>{html.escape(active)}</b>" if active else "💬 Hozir: umumiy suhbat (daftarsiz)"
        text = (head + f"{len(nbs)} ta daftar. {now}\n\n"
                "Daftarni bosing — o'sha mavzuda gaplashamiz, hammasi o'sha yerda saqlanadi 👇")
    return text, InlineKeyboardMarkup(rows)


async def notebook_view(bot, chat_id: int, name: str, opened: bool = False) -> tuple[str, InlineKeyboardMarkup]:
    nbs = {nb["name"]: nb for nb in await LIBRARY.notebooks(bot, chat_id)}
    nb = nbs.get(name) or {"id": await LIBRARY.nb_id(bot, chat_id, name), "sources": 0, "messages": 0, "updated": ""}
    nid = nb["id"]
    hist = await LIBRARY.history(bot, chat_id, name)
    lines = [f"📓 <b>{html.escape(name)}</b>" + (" — daftar ochildi ✅" if opened else "")]
    if opened:
        lines.append("Endi yozganlaringiz shu daftarda saqlanadi. Shu mavzuda savol bering, jadval yoki fayl so'rang, "
                     "fayl yuboring — hammasi shu yerga tushadi.")
    lines.append(f"\n📎 Manbalar: <b>{nb['sources']}</b> ta   💬 Saqlangan gaplar: <b>{len(hist) // 2}</b> ta")
    last_a = next((m["t"] for m in reversed(hist) if m["r"] == "a"), "")
    last_u = next((m["t"] for m in reversed(hist) if m["r"] == "u"), "")
    if last_u:
        lines.append(f"\n<i>Oxirgi savol:</i> {html.escape(last_u[:150])}")
    if last_a:
        snippet = last_a[:300].replace("**", "").replace("`", "")
        lines.append(f"<i>Oxirgi javob:</i> {html.escape(snippet)}{'…' if len(last_a) > 300 else ''}")
    if not hist and opened:
        lines.append("\n✍️ Birinchi savolingizni yozing.")
    kb = InlineKeyboardMarkup([
        [_btn(f"📎 Manbalar ({nb['sources']})", f"nb:s:{nid}"), _btn("✏️ Nomini o'zgartirish", f"nb:r:{nid}")],
        [_btn("🧹 Suhbatni tozalash", f"nb:c:{nid}"), _btn("🗑 Daftarni o'chirish", f"nb:d:{nid}")],
        [_btn("⬅️ Daftarlar", "nb:home"), _btn("🚪 Chiqish", "nb:x")],
    ])
    return "\n".join(lines), kb


async def open_notebook(bot, chat_id: int, name: str) -> None:
    await LIBRARY.set_active(bot, chat_id, name)
    nb_session.pop(chat_id, None)  # keyingi xabarda daftar suhbati yuklanadi


async def handle_pending_input(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> bool:
    """«Yangi daftar» / «Nomini o'zgartirish» tugmasidan keyin yozilgan nomni ushlaydi."""
    chat_id = update.effective_chat.id
    p = pending_input.get(chat_id)
    if not p:
        return False
    action, old, ts = p
    if time.time() - ts > 600:
        pending_input.pop(chat_id, None)
        return False
    pending_input.pop(chat_id, None)
    name = text.strip()
    if len(name) > 60 or "\n" in name:
        await update.message.reply_text("Nom juda uzun ekan — qisqa nom yozing (masalan: Serverlar). "
                                        "Qaytadan «➕ Yangi daftar» ni bosing.")
        return True
    bot = context.bot
    if action == "new":
        name = await LIBRARY.create_notebook(bot, chat_id, name)
        await open_notebook(bot, chat_id, name)
    elif action == "rename" and old:
        new = await LIBRARY.rename_notebook(bot, chat_id, old, name)
        if not new:
            await update.message.reply_text("Bunday nomli daftar bor yoki nom bo'sh. Boshqa nom tanlang.")
            return True
        if nb_session.get(chat_id) == old:
            nb_session[chat_id] = new
        name = new
    text_, kb = await notebook_view(bot, chat_id, name, opened=(action == "new"))
    await update.message.reply_text(text_, parse_mode=ParseMode.HTML, reply_markup=kb)
    return True


async def on_notebook_button(q, context: ContextTypes.DEFAULT_TYPE, data: str) -> None:
    bot, chat_id = context.bot, q.message.chat_id
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    nid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    name = await LIBRARY.name_by_id(bot, chat_id, nid) if nid is not None else None

    async def show(text, kb):
        try:
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                await q.message.chat.send_message(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    if action in ("home", "lib") or (data == "lib:home"):
        await q.answer()
        await show(*await notebooks_home(bot, chat_id))
        return
    if action == "new":
        pending_input[chat_id] = ("new", None, time.time())
        await q.answer()
        await q.message.chat.send_message("✍️ Yangi daftar nomini yozing.\nMasalan: <i>Serverlar</i>, <i>Mashinalar</i>, "
                                          "<i>IT</i>, <i>Prezentatsiyalar</i>", parse_mode=ParseMode.HTML)
        return
    if action == "x":
        await LIBRARY.set_active(bot, chat_id, None)
        histories[chat_id] = []
        nb_session[chat_id] = None
        save_state()
        await q.answer("💬 Umumiy suhbatga qaytdingiz")
        await show(*await notebooks_home(bot, chat_id))
        return
    if not name:
        await q.answer("Daftar topilmadi (o'chirilgan bo'lishi mumkin)")
        await show(*await notebooks_home(bot, chat_id))
        return
    if action == "o":
        await open_notebook(bot, chat_id, name)
        await q.answer(f"📓 {name} ochildi")
        await show(*await notebook_view(bot, chat_id, name, opened=True))
    elif action == "s":
        items = [it for it in await LIBRARY.items(bot, chat_id) if it["topic"] == name][-40:]
        kb = [[_btn(f"{KIND_ICON.get(it['kind'], '📎')} {it['title'][:48]}", f"lib:i:{it['id']}")] for it in reversed(items)]
        kb.append([_btn("⬅️ Daftarga", f"nb:o:{nid}")])
        await q.answer()
        if items:
            text = f"📎 <b>{html.escape(name)}</b> — {len(items)} ta manba.\nOchish uchun bosing 👇"
        else:
            text = (f"📎 <b>{html.escape(name)}</b> daftarida hali manba yo'q.\n\nDaftar ochiq turganda fayl yuboring "
                    "yoki jadval / Excel / Word so'rang — avtomatik shu yerga saqlanadi.")
        await show(text, InlineKeyboardMarkup(kb))
    elif action == "r":
        pending_input[chat_id] = ("rename", name, time.time())
        await q.answer()
        await q.message.chat.send_message(f"✏️ «{html.escape(name)}» daftarining yangi nomini yozing:",
                                          parse_mode=ParseMode.HTML)
    elif action == "c":
        await q.answer()
        await show(f"🧹 «{html.escape(name)}» daftaridagi suhbat tozalansinmi?\n<i>Manbalar (fayl, jadvallar) qoladi.</i>",
                   InlineKeyboardMarkup([[_btn("Ha, tozala", f"nb:C:{nid}"), _btn("Yo'q", f"nb:o:{nid}")]]))
    elif action == "C":
        await LIBRARY.clear_history(bot, chat_id, name)
        if nb_session.get(chat_id) == name:
            histories[chat_id] = []
        await q.answer("🧹 Suhbat tozalandi")
        await show(*await notebook_view(bot, chat_id, name))
    elif action == "d":
        n = len([it for it in await LIBRARY.items(bot, chat_id) if it["topic"] == name])
        await q.answer()
        await show(f"🗑 «{html.escape(name)}» daftari o'chirilsinmi?\nUndagi suhbat va {n} ta manba ham o'chadi. "
                   "Buni qaytarib bo'lmaydi.",
                   InlineKeyboardMarkup([[_btn("Ha, o'chir", f"nb:D:{nid}"), _btn("Yo'q", f"nb:o:{nid}")]]))
    elif action == "D":
        await LIBRARY.delete_notebook(bot, chat_id, name)
        if nb_session.get(chat_id) == name:
            histories[chat_id] = []
            nb_session[chat_id] = None
        await q.answer("🗑 Daftar o'chirildi")
        await show(*await notebooks_home(bot, chat_id))
    else:
        await q.answer()


# --------------------------------------------------------------------- admin
async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if not is_admin(uid):
        await update.effective_message.reply_text("🔒 Bu bo'lim faqat admin uchun.")
        return
    await ADMIN.ensure(context.bot)
    await update.effective_message.reply_text(
        ADMIN.report(), parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[_btn("🔄 Yangilash", "adm:refresh")]]))


BILLING_URL = "https://platform.claude.com/spending/billing"


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/balans 12.50 - Anthropic hisobidagi pulni kiritish (admin). /balans - qolganini ko'rish."""
    uid = update.effective_user.id if update.effective_user else None
    if not is_admin(uid):
        await update.effective_message.reply_text("🔒 Bu bo'lim faqat admin uchun.")
        return
    await ADMIN.ensure(context.bot)
    raw = " ".join(context.args or []) if getattr(context, "args", None) else ""
    raw = raw.replace("$", "").replace(",", ".").strip()
    if raw:
        try:
            amount = float(raw)
            if not 0 <= amount < 100000:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text("Summani raqam bilan yozing, masalan: <code>/balans 12.50</code>",
                                                      parse_mode=ParseMode.HTML)
            return
        ADMIN.set_balance(amount)
        await LIBRARY.persist(context.bot, ADMIN.chat)
        await update.effective_message.reply_text(
            f"✅ Balans saqlandi: <b>${amount:.2f}</b>\nEndi har bir javobdan keyin sarf ayirilib boradi. "
            "Qolganini /balans yoki /admin da ko'rasiz. $3 va $1 dan kam qolsa, ogohlantiraman.",
            parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(
        f"{ADMIN.balance_line()}\n\n"
        f"<b>Balansni kiritish yoki yangilash:</b>\n1) <a href=\"{BILLING_URL}\">console → Billing</a> sahifasini oching "
        "va «Credit balance» dagi summani ko'ring.\n2) Botga yozing: <code>/balans 12.50</code>\n\n"
        "<i>Hisobni to'ldirganingizda ham yangi summani shunday kiriting. Bot qolgan pulni taxminan hisoblaydi — "
        "vaqti-vaqti bilan Billing'dagi aniq summa bilan yangilab turing.</i>",
        parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)


async def maybe_alert_low_balance(bot) -> None:
    try:
        text = ADMIN.low_balance_alert()
    except Exception:
        return
    if not text:
        return
    for aid in ADMIN_IDS:
        try:
            await bot.send_message(aid, text, parse_mode=ParseMode.HTML)
        except Exception:
            pass


async def on_admin_refresh(q, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(q.from_user.id):
        await q.answer("🔒 Faqat admin uchun", show_alert=True)
        return
    await q.answer("Yangilandi")
    try:
        await q.edit_message_text(ADMIN.report(), parse_mode=ParseMode.HTML,
                                  reply_markup=InlineKeyboardMarkup([[_btn("🔄 Yangilash", "adm:refresh")]]))
    except BadRequest:
        pass


async def post_shutdown(app: Application) -> None:
    """Server to'xtayotganda (yangi deploy) - kechiktirilgan statistikani darhol saqlaymiz."""
    try:
        await LIBRARY.flush(app.bot)
    except Exception:
        log.exception("Yakuniy saqlash xatosi")




async def on_library_button(q, context: ContextTypes.DEFAULT_TYPE, data: str) -> None:
    bot, chat_id = context.bot, q.message.chat_id
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    topics = await LIBRARY.topics(bot, chat_id)

    async def show(text, kb):
        try:
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except BadRequest:
            await q.message.chat.send_message(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    if action == "home":
        await q.answer()
        await show(*await library_home(bot, chat_id))
    elif action == "t":
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else -1
        if not 0 <= idx < len(topics):
            await q.answer("Mavzu topilmadi")
            await show(*await library_home(bot, chat_id))
            return
        topic = topics[idx][0]
        items = [it for it in await LIBRARY.items(bot, chat_id) if it["topic"] == topic][-40:]
        kb = [[_btn(f"{KIND_ICON.get(it['kind'], '📎')} {it['title'][:48]}", f"lib:i:{it['id']}")] for it in reversed(items)]
        kb.append([_btn("⬅️ Mavzular", "lib:home")])
        await q.answer()
        await show(f"{topic_icon(topic)} <b>{html.escape(topic)}</b> — {len(items)} ta yozuv.\nOchish uchun bosing 👇",
                   InlineKeyboardMarkup(kb))
    elif action == "i":
        it = await LIBRARY.get(bot, chat_id, int(parts[2])) if len(parts) > 2 and parts[2].isdigit() else None
        if not it:
            await q.answer("Bu yozuv topilmadi (o'chirilgan bo'lishi mumkin)")
            return
        await q.answer()
        nbid = await LIBRARY.nb_id(bot, chat_id, it["topic"])
        kb = InlineKeyboardMarkup([[_btn("🗑 O'chirish", f"lib:d:{it['id']}"), _btn("⬅️ Orqaga", f"nb:s:{nbid}")]])
        caption = f"{KIND_ICON.get(it['kind'], '📎')} <b>{html.escape(it['title'])}</b>\n" \
                  f"{topic_icon(it['topic'])} {html.escape(it['topic'])} • {it['created']}"
        try:
            if it.get("file_id") and it["kind"] in ("photo", "table") and not it.get("filename"):
                await q.message.chat.send_photo(it["file_id"], caption=caption, parse_mode=ParseMode.HTML, reply_markup=kb)
            elif it.get("file_id"):
                await q.message.chat.send_document(it["file_id"], caption=caption, parse_mode=ParseMode.HTML, reply_markup=kb)
            else:
                body = it.get("text") or "(bo'sh)"
                await q.message.chat.send_message(caption, parse_mode=ParseMode.HTML)
                chunks = split_markdown(body)
                for i, ch in enumerate(chunks):
                    try:
                        await q.message.chat.send_message(md_to_html(ch) or "…", parse_mode=ParseMode.HTML,
                                                          reply_markup=kb if i == len(chunks) - 1 else None)
                    except BadRequest:
                        await q.message.chat.send_message(ch, reply_markup=kb if i == len(chunks) - 1 else None)
        except TelegramError:
            log.exception("Kutubxona faylini yuborib bo'lmadi")
            await q.message.chat.send_message("⚠️ Bu faylni ochib bo'lmadi. Uni o'chirib, qayta saqlab ko'ring.", reply_markup=kb)
    elif action == "d":
        it = await LIBRARY.get(bot, chat_id, int(parts[2])) if len(parts) > 2 and parts[2].isdigit() else None
        if not it:
            await q.answer("Topilmadi")
            return
        await q.answer()
        await q.message.chat.send_message(
            f"🗑 <b>{html.escape(it['title'])}</b> kutubxonadan o'chirilsinmi?", parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[_btn("Ha, o'chir", f"lib:D:{it['id']}"), _btn("Yo'q", "nb:home")]]))
    elif action == "D":
        ok = await LIBRARY.delete(bot, chat_id, int(parts[2])) if len(parts) > 2 and parts[2].isdigit() else False
        await q.answer("🗑 O'chirildi" if ok else "Topilmadi")
        await show(*await notebooks_home(bot, chat_id))
    else:
        await q.answer()


def _pdf_text(data: bytes) -> str:
    try:
        import io as _io

        from pypdf import PdfReader

        reader = PdfReader(_io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:60])
    except Exception:
        return ""


# ------------------------------------------------------------------- xabarlar
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = addressed_text(update, context, update.message.text or "")
    if text is None:
        return
    log_user(update, "xabar")
    if not allowed(update):
        await deny(update)
        return
    if await handle_pending_input(update, context, text):
        return
    await handle_turn(update.message, context, [{"type": "text", "text": text}], text, False)


def image_block(data: bytes, mime: str = "image/jpeg") -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": mime,
                                        "data": base64.standard_b64encode(data).decode()}}


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    caption = msg.caption or ""
    if msg.chat.type != ChatType.PRIVATE and addressed_text(update, context, caption) is None:
        return
    if not allowed(update):
        await deny(update)
        return
    log_user(update, "rasm")
    f = await msg.photo[-1].get_file()
    block = image_block(bytes(await f.download_as_bytearray()))

    if msg.media_group_id:
        # Albom: bir nechta rasm bir xabar bo'lib keladi - hammasini yig'ib, bitta javob
        key = f"{msg.chat_id}:{msg.media_group_id}"
        album = albums.get(key)
        if album is None:
            album = albums[key] = {"msg": msg, "blocks": [], "caption": ""}
            asyncio.create_task(flush_album(key, context))
        album["blocks"].append(block)
        if caption:
            album["caption"] = caption
        return

    caption = caption or "Bu rasmni ko'rib chiq."
    await handle_turn(msg, context, [block, {"type": "text", "text": caption}], caption, True)


async def flush_album(key: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    await asyncio.sleep(1.5)
    album = albums.pop(key, None)
    if not album:
        return
    caption = album["caption"] or f"Bu {len(album['blocks'])} ta rasmni ko'rib chiq."
    await handle_turn(album["msg"], context, album["blocks"] + [{"type": "text", "text": caption}],
                      caption, True)


TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".xml",
            ".yaml", ".yml", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".php", ".rb",
            ".sql", ".sh", ".bat", ".ps1", ".ini", ".log", ".kt", ".swift", ".rs", ".tsx", ".jsx",
            ".env.example", ".toml", ".srt", ".tex"}
IMAGE_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp"}


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if msg.chat.type != ChatType.PRIVATE and addressed_text(update, context, msg.caption or "") is None:
        return
    if not allowed(update):
        await deny(update)
        return
    log_user(update, "fayl")
    doc = msg.document
    name = doc.file_name or "fayl"
    ext = os.path.splitext(name)[1].lower()
    mime = doc.mime_type or ""
    if doc.file_size and doc.file_size > 20 * 1024 * 1024:
        await msg.reply_text("❌ Fayl juda katta. Telegram botlar 20 MB gacha fayl yuklay oladi.")
        return

    is_pdf = mime == "application/pdf" or ext == ".pdf"
    is_img = mime in IMAGE_MIME
    is_office = ext in OFFICE_EXTRACTORS
    is_text = ext in TEXT_EXT or mime.startswith("text/") or mime == "application/json"
    if not (is_pdf or is_img or is_text or is_office):
        hint = ""
        if ext in (".doc", ".xls", ".ppt"):
            hint = "\nEski formatdagi fayl ekan — uni .docx / .xlsx / .pptx yoki PDF qilib saqlab yuboring."
        await msg.reply_text(
            "📄 Bu fayl turini o'qiy olmayman.\n"
            "Men PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), rasm va matnli fayllarni "
            "(txt, py, csv, json…) tushunaman." + hint
        )
        return

    f = await doc.get_file()
    data = bytes(await f.download_as_bytearray())
    caption = msg.caption or f"{name} faylini ko'rib chiq."

    if is_pdf:
        block = {"type": "document", "title": name,
                 "source": {"type": "base64", "media_type": "application/pdf",
                            "data": base64.standard_b64encode(data).decode()}}
    elif is_img:
        block = image_block(data, mime)
    elif is_office:
        try:
            body = await asyncio.to_thread(OFFICE_EXTRACTORS[ext], data)
        except Exception:
            log.exception("Ofis faylini o'qib bo'lmadi")
            await msg.reply_text("❌ Faylni ochib bo'lmadi. U buzilgan yoki parol bilan himoyalangan bo'lishi mumkin.")
            return
        if not body.strip():
            await msg.reply_text("📄 Fayl ichida matn topilmadi (balki faqat rasmlardan iborat). PDF qilib yuboring.")
            return
        if len(body) > 400_000:
            body = body[:400_000] + "\n...(fayl juda uzun, qolgan qismi qisqartirildi)"
        block = {"type": "text", "text": f"<file name=\"{name}\">\n{body}\n</file>"}
    else:
        body = data.decode("utf-8", errors="replace")
        if len(body) > 400_000:
            await msg.reply_text("❌ Fayl juda uzun. Kichikroq qismini yuboring.")
            return
        block = {"type": "text", "text": f"<file name=\"{name}\">\n{body}\n</file>"}

    # Yuklangan faylni kutubxonaga saqlaymiz (matni bilan - keyin shundan javob berish uchun)
    content = [block, {"type": "text", "text": caption}]
    try:
        lib_text = body if not (is_pdf or is_img) else (await asyncio.to_thread(_pdf_text, data) if is_pdf else "")
        active = await LIBRARY.active(context.bot, msg.chat_id)
        it = await LIBRARY.add(context.bot, msg.chat_id, title=name, topic=active or "Yuklangan fayllar",
                               kind="photo" if is_img else "file", file_id=doc.file_id, filename=name, text=lib_text)
        if active:
            note = f"(This file was added as source #{it['id']} to the open notebook «{active}».)"
        else:
            note = (f"(This file was saved as #{it['id']} in the notebook 'Yuklangan fayllar'. If its content "
                    "clearly belongs to an existing notebook or a topic such as Serverlar or Mashinalar, move it "
                    "there with library_update and mention it in one short line.)")
        content.insert(0, {"type": "text", "text": note})
    except Exception:
        log.exception("Yuklangan faylni kutubxonaga saqlab bo'lmadi")

    await handle_turn(msg, context, content, caption, True)


async def on_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != ChatType.PRIVATE:
        return
    if not allowed(update):
        await deny(update)
        return
    emoji = update.message.sticker.emoji or "🙂"
    text = f"(The user sent a sticker: {emoji}. React naturally and briefly.)"
    await handle_turn(update.message, context, [{"type": "text", "text": text}], emoji, False)


async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ovozli xabar, audio fayl va dumaloq video: gapni matnga o'girib, javob beradi.
    Ovozli xabarga ovoz bilan ham javob qaytaradi."""
    msg = update.message
    if msg.chat.type != ChatType.PRIVATE:
        r = msg.reply_to_message
        if not (r and r.from_user and r.from_user.id == context.bot.id):
            return
    if not allowed(update):
        await deny(update)
        return
    log_user(update, "ovoz")
    media = msg.voice or msg.audio or msg.video_note
    if media.file_size and media.file_size > 20 * 1024 * 1024:
        await msg.reply_text("❌ Fayl juda katta (20 MB gacha).")
        return
    await context.bot.send_chat_action(msg.chat_id, ChatAction.TYPING)
    f = await media.get_file()
    data = bytes(await f.download_as_bytearray())
    suffix = ".ogg" if msg.voice else ".mp4" if msg.video_note else os.path.splitext(f.file_path or ".mp3")[1] or ".mp3"
    try:
        text = await transcribe(data, suffix)
    except Exception:
        log.exception("Ovozni matnga o'girishda xato")
        text = ""
    if not text:
        await msg.reply_text("🎤 Gapingizni tushuna olmadim. Aniqroq gapirib qayta yuboring yoki matn bilan yozing.")
        return
    await msg.reply_text(f"🎤 <i>{html.escape(text)}</i>", parse_mode=ParseMode.HTML)

    content = [{"type": "text", "text": "(The user sent a voice message; this is the automatic transcript.)"},
               {"type": "text", "text": text}]
    if msg.video_note:
        frames = await video_frames(data, msg.video_note.duration or 5, count=2)
        content = [image_block(fr) for fr in frames] + content
    if msg.caption:
        content.append({"type": "text", "text": msg.caption})
    await handle_turn(msg, context, content, text, bool(msg.video_note), voice_reply=bool(msg.voice))


async def on_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Video: bir nechta kadr + ichidagi gap -> Claude videoni tushunadi."""
    msg = update.message
    caption = msg.caption or ""
    if msg.chat.type != ChatType.PRIVATE and addressed_text(update, context, caption) is None:
        return
    if not allowed(update):
        await deny(update)
        return
    log_user(update, "video")
    v = msg.video or msg.animation
    if v.file_size and v.file_size > 20 * 1024 * 1024:
        await msg.reply_text("❌ Video juda katta. Telegram botlar 20 MB gacha yuklay oladi — qisqaroq video yuboring.")
        return
    await context.bot.send_chat_action(msg.chat_id, ChatAction.TYPING)
    f = await v.get_file()
    data = bytes(await f.download_as_bytearray())
    frames = await video_frames(data, v.duration or 5, count=5)
    speech = ""
    if msg.video:
        try:
            speech = await transcribe(data, ".mp4")
        except Exception:
            speech = ""
    if not frames and not speech:
        await msg.reply_text("❌ Videoni o'qib bo'lmadi. Boshqa formatda yuborib ko'ring.")
        return
    content = [image_block(fr) for fr in frames]
    note = f"(The user sent a video, {v.duration or '?'} s long. Above are {len(frames)} frames from it in order."
    note += f" Speech in the video (automatic transcript): «{speech}»)" if speech else " No speech was recognised.)"
    content.append({"type": "text", "text": note})
    content.append({"type": "text", "text": caption or "Bu videoda nima bor?"})
    await handle_turn(msg, context, content, caption or "video", True)


COMMAND_FUNCS = {}  # main() da to'ldiriladi: nom -> funksiya


async def on_unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Xato yozilgan buyruq (/nwe, /sonet, /stat...) - eng yaqin buyruqni bajaradi.
    Umuman o'xshamasa, matnni oddiy xabar sifatida Claude'ga beradi."""
    import difflib

    msg = update.message
    word = (msg.text or "").split()[0].lstrip("/").split("@")[0].lower()
    if msg.chat.type != ChatType.PRIVATE and "@" in (msg.text or "").split()[0]:
        target = (msg.text or "").split()[0].split("@", 1)[1].lower()
        if target != (context.bot.username or "").lower():
            return
    # Avval harflari o'rni almashganlarni tekshiramiz (/strat -> /start), keyin o'xshashlik bo'yicha
    match = [c for c in COMMAND_FUNCS if sorted(c) == sorted(word)][:1] or \
        difflib.get_close_matches(word, COMMAND_FUNCS.keys(), n=1, cutoff=0.6)
    if match:
        name = match[0]
        log.info("Buyruq tuzatildi: /%s -> /%s", word, name)
        if name in ("auto", "sonnet", "haiku"):
            if not allowed(update):
                await deny(update)
                return
            chat_modes[update.effective_chat.id] = name
            save_state()
            await msg.reply_text(f"Rejim o'zgardi: {mode_text(name)}")
            return
        await COMMAND_FUNCS[name](update, context)
        return
    # Buyruqqa o'xshamaydi - oddiy matn sifatida javob beramiz ("/salom qalesan" kabi)
    text = (msg.text or "").lstrip("/").strip()
    if not text or msg.chat.type != ChatType.PRIVATE:
        return
    if not allowed(update):
        await deny(update)
        return
    await handle_turn(msg, context, [{"type": "text", "text": text}], text, False)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Kutilmagan xato", exc_info=context.error)


# --------------------------------------------------------------------- ishga tushirish
BOT_COMMANDS = [
    ("new", "🧹 Yangi suhbat boshlash"),
    ("auto", "🤖 Modelni bot o'zi tanlaydi"),
    ("sonnet", "🧠 Doim Sonnet 5.5 (eng kuchli)"),
    ("haiku", "⚡ Doim Haiku 5.5 (eng tez)"),
    ("stats", "💰 Sarflangan pul (taxminiy)"),
    ("id", "🆔 Telegram ID ingiz"),
    ("daftarlar", "📓 Daftarlar — mavzular bo'yicha suhbat va fayllar"),
    ("start", "👋 Bosh menyu"),
]

BOT_DESCRIPTION = (
    f"Salom! Men {BOT_NAME} — {CREATORS} tomonidan yaratilgan sun'iy intellekt yordamchisiman 🤖\n"
    "Anthropic'ning Claude modeli asosida ishlayman.\n\n"
    "• Istalgan savolga javob beraman, tarjima qilaman, kod yozaman\n"
    "• Ovozli xabarni tushunaman va ovoz bilan javob beraman\n"
    "• Rasm chizaman, prezentatsiya, Word, Excel, grafik, QR-kod yasayman\n"
    "• Rasm, PDF, hujjat va videolarni tahlil qilaman\n"
    "• Kurs, ob-havo va yangiliklarni internetdan topaman\n\n"
    "Boshlash uchun pastdagi «Start» tugmasini bosing."
)
BOT_SHORT_DESCRIPTION = (
    f"Aqlli AI yordamchi: savol-javob, kod, tarjima, rasm va PDF tahlili. Yaratuvchilar: {CREATORS}."
)


async def post_init(app: Application) -> None:
    try:
        await app.bot.set_my_commands(BOT_COMMANDS)
        await app.bot.set_my_description(BOT_DESCRIPTION)
        await app.bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
        log.info("Menyu va tavsif o'rnatildi (@%s)", app.bot.username)
    except Exception:
        log.exception("Menyu o'rnatishda xato")
    for aid in ADMIN_IDS:  # adminlarga menyuda /admin ham ko'rinadi
        try:
            await app.bot.set_my_commands(BOT_COMMANDS + [("admin", "👑 Admin panel: kim kirgan, kim qancha sarflagan"),
                                                          ("balans", "💳 API hisobida qancha pul qolgani")],
                                          scope=BotCommandScopeChat(aid))
        except Exception as e:
            log.info("Admin menyusi o'rnatilmadi (%s): %s", aid, e)
    try:
        await ADMIN.ensure(app.bot)
    except Exception:
        log.exception("Admin statistikasi yuklanmadi")

    # Render tekin tarifida server 15 daqiqa so'rov kelmasa uxlaydi.
    # Bot har 10 daqiqada o'z manziliga murojaat qilib, serverni uyg'oq tutadi.
    public_url = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if os.getenv("PORT") and public_url and os.getenv("KEEP_ALIVE", "1") == "1":
        app.bot_data["keep_alive"] = asyncio.create_task(keep_alive(public_url))


async def keep_alive(url: str, every: int = 600) -> None:
    import urllib.error
    import urllib.request

    def ping():
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "keep-alive"}), timeout=30)
        except urllib.error.HTTPError:
            pass  # 404 ham bo'ladi - muhimi so'rov serverga yetib bordi

    while True:
        await asyncio.sleep(every)
        try:
            await asyncio.to_thread(ping)
        except Exception as e:
            log.warning("keep-alive xatosi: %s", e)


def main() -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN topilmadi. .env faylini to'ldiring.")
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY topilmadi. .env faylini to'ldiring.")
    load_state()

    app = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .concurrent_updates(True)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("new", new_chat))
    app.add_handler(CommandHandler(["auto", "sonnet", "haiku"], set_mode))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler(["daftarlar", "daftar", "kutubxona", "biblioteka", "library", "notebook"], library_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler(["balans", "balance", "pul"], balance_cmd))
    app.add_handler(CommandHandler("id", my_id))
    COMMAND_FUNCS.update({"start": start, "new": new_chat, "stats": stats, "id": my_id, "kutubxona": library_cmd,
                          "daftarlar": library_cmd, "daftar": library_cmd, "admin": admin_cmd, "balans": balance_cmd,
                          "auto": None, "sonnet": None, "haiku": None})
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    app.add_handler(MessageHandler(filters.Sticker.ALL, on_sticker))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.VIDEO_NOTE, on_voice))
    app.add_handler(MessageHandler(filters.VIDEO | filters.ANIMATION, on_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.COMMAND, on_unknown_command))
    app.add_error_handler(on_error)

    log.info("Bot ishga tushdi. Kuchli: %s, tez: %s. To'xtatish: Ctrl+C", SMART_MODEL, FAST_MODEL)

    # Serverda (Render va h.k.) - webhook: Telegram xabar kelganda serverni o'zi uyg'otadi.
    # Kompyuterda - oddiy polling.
    port = os.getenv("PORT")
    public_url = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if port and public_url:
        import hashlib

        secret = hashlib.sha256(TELEGRAM_BOT_TOKEN.encode()).hexdigest()[:40]
        path = f"tg/{secret[:24]}"
        log.info("Webhook rejimi: %s (port %s)", public_url, port)
        app.run_webhook(
            listen="0.0.0.0",
            port=int(port),
            url_path=path,
            webhook_url=f"{public_url.rstrip('/')}/{path}",
            secret_token=secret,
            allowed_updates=Update.ALL_TYPES,
        )
    else:
        app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
