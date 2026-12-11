"""Kutubxona (biblioteka): mavzular bo'yicha saqlangan jadvallar, hujjatlar va fayllar.

Saqlash joyi - Telegram'ning o'zi (bepul, server qayta yonsa ham yo'qolmaydi):
- Fayllar Telegram serverlarida qoladi, biz faqat ularning file_id sini saqlaymiz.
- Har bir chatning kutubxona ro'yxati (indeks) "kutubxona.json" hujjati sifatida o'sha chatda
  qadalgan (pinned) xabarda turadi. O'zgarganda shu xabar yangilanadi - yangi xabar paydo bo'lmaydi.
"""

import asyncio
import io
import json
import logging
import time
from collections import defaultdict

from telegram import InputMediaDocument
from telegram.error import BadRequest, TelegramError

log = logging.getLogger("claude-bot.library")

INDEX_NAME = "kutubxona.json"
INDEX_CAPTION = "📚 Kutubxona ro'yxati — o'chirmang va qadalganligini (📌) olmang."
MAX_TEXT = 60_000      # bitta yozuv matni (bot uni o'qib javob beradi)
MAX_ITEMS = 300

TOPIC_ICONS = {
    "server": "🖥", "mashina": "🚗", "avto": "🚗", "telefon": "📱", "noutbuk": "💻", "kompyuter": "💻",
    "narx": "💰", "prays": "💰", "moliya": "💰", "byudjet": "💰", "hujjat": "📄", "yuklangan": "📥",
    "ta'lim": "🎓", "dastur": "👨‍💻", "kod": "👨‍💻", "tarmoq": "🌐", "qurilish": "🏗", "boshqa": "🗂",
}


def topic_icon(topic: str) -> str:
    t = topic.lower()
    for k, v in TOPIC_ICONS.items():
        if k in t:
            return v
    return "📁"


class Library:
    def __init__(self):
        self.data: dict[int, dict] = {}
        self.locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    # ---------------------------------------------------------------- yuklash
    async def ensure(self, bot, chat_id: int) -> dict:
        st = self.data.get(chat_id)
        if st and st.get("loaded"):
            return st
        st = {"items": [], "msg_id": None, "next": 1, "loaded": True}
        try:
            chat = await bot.get_chat(chat_id)
            pm = chat.pinned_message
            if pm and pm.document and pm.document.file_name == INDEX_NAME and pm.from_user and pm.from_user.id == bot.id:
                f = await pm.document.get_file()
                raw = bytes(await f.download_as_bytearray())
                saved = json.loads(raw.decode("utf-8"))
                st["items"] = saved.get("items", [])
                st["next"] = saved.get("next", len(st["items"]) + 1)
                st["msg_id"] = pm.message_id
                log.info("Kutubxona yuklandi: chat=%s, %d ta yozuv", chat_id, len(st["items"]))
        except (TelegramError, ValueError) as e:
            log.warning("Kutubxonani yuklab bo'lmadi (chat=%s): %s", chat_id, e)
        self.data[chat_id] = st
        return st

    async def _persist(self, bot, chat_id: int, st: dict) -> None:
        payload = json.dumps({"version": 1, "next": st["next"], "items": st["items"]}, ensure_ascii=False).encode("utf-8")
        if st["msg_id"]:
            try:
                await bot.edit_message_media(
                    chat_id=chat_id, message_id=st["msg_id"],
                    media=InputMediaDocument(io.BytesIO(payload), filename=INDEX_NAME, caption=INDEX_CAPTION),
                )
                return
            except BadRequest as e:
                if "not modified" in str(e).lower():
                    return
                log.warning("Indeks xabarini yangilab bo'lmadi, yangisi yuboriladi: %s", e)
                st["msg_id"] = None
        m = await bot.send_document(chat_id, io.BytesIO(payload), filename=INDEX_NAME,
                                    caption=INDEX_CAPTION, disable_notification=True)
        st["msg_id"] = m.message_id
        try:
            await bot.pin_chat_message(chat_id, m.message_id, disable_notification=True)
        except TelegramError as e:
            log.warning("Indeksni qadab bo'lmadi (chat=%s): %s", chat_id, e)

    # ------------------------------------------------------------- amallar
    async def add(self, bot, chat_id: int, *, title: str, topic: str, kind: str,
                  file_id: str | None = None, filename: str | None = None,
                  text: str | None = None, note: str = "") -> dict:
        async with self.locks[chat_id]:
            st = await self.ensure(bot, chat_id)
            item = {
                "id": st["next"],
                "title": (title or filename or "Nomsiz")[:120],
                "topic": (topic or "Boshqa").strip()[:40] or "Boshqa",
                "kind": kind,                     # table | document | photo | note | file
                "file_id": file_id,
                "filename": filename,
                "text": (text or "")[:MAX_TEXT],
                "note": note[:300],
                "created": time.strftime("%Y-%m-%d %H:%M"),
            }
            st["next"] += 1
            st["items"].append(item)
            if len(st["items"]) > MAX_ITEMS:
                st["items"] = st["items"][-MAX_ITEMS:]
            await self._persist(bot, chat_id, st)
            return item

    async def update(self, bot, chat_id: int, item_id: int, **fields) -> dict | None:
        async with self.locks[chat_id]:
            st = await self.ensure(bot, chat_id)
            for it in st["items"]:
                if it["id"] == item_id:
                    for k, v in fields.items():
                        if v:
                            it[k] = v[:120] if k == "title" else v[:40] if k == "topic" else v
                    await self._persist(bot, chat_id, st)
                    return it
        return None

    async def delete(self, bot, chat_id: int, item_id: int) -> bool:
        async with self.locks[chat_id]:
            st = await self.ensure(bot, chat_id)
            before = len(st["items"])
            st["items"] = [it for it in st["items"] if it["id"] != item_id]
            if len(st["items"]) != before:
                await self._persist(bot, chat_id, st)
                return True
        return False

    async def items(self, bot, chat_id: int) -> list[dict]:
        return (await self.ensure(bot, chat_id))["items"]

    async def get(self, bot, chat_id: int, item_id: int) -> dict | None:
        for it in await self.items(bot, chat_id):
            if it["id"] == item_id:
                return it
        return None

    async def topics(self, bot, chat_id: int) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for it in await self.items(bot, chat_id):
            counts[it["topic"]] = counts.get(it["topic"], 0) + 1
        return sorted(counts.items(), key=lambda x: x[0].lower())

    async def summary_note(self, bot, chat_id: int) -> str:
        """Har javobga qo'shiladigan qisqa eslatma (faqat mavzular va soni - arzon)."""
        tp = await self.topics(bot, chat_id)
        if not tp:
            return ""
        return "the user's library has " + ", ".join(f"{t}: {n}" for t, n in tp) + \
            " (use library_list / library_read when the question may relate to it)"


LIBRARY = Library()


# ======================================================== Claude uchun asboblar
LIBRARY_TOOLS = [
    {
        "name": "library_list",
        "description": (
            "List items in the user's personal library (kutubxona / biblioteka): saved comparison tables, "
            "documents, spreadsheets, presentations and files they uploaded, grouped by topic (e.g. Serverlar, "
            "Mashinalar). Use it when the user mentions the library or saved/their own data, or when their "
            "question may be answered from it. Optional topic filter and keyword search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Topic name to filter by, or empty for all"},
                "query": {"type": "string", "description": "Keyword to search in titles and text, or empty"},
            },
            "required": ["topic", "query"],
        },
    },
    {
        "name": "library_read",
        "description": "Read the full saved content (text/table) of one library item by its id, to answer from it.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
    {
        "name": "library_save_note",
        "description": (
            "Save text into the user's library under a topic: a comparison as a Markdown table, specs, a price "
            "list, notes. Use when the user asks to save / keep / add something to the library (kutubxonaga saqla)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "topic": {"type": "string", "description": "Short topic in the user's language, e.g. Serverlar, Mashinalar"},
                "content": {"type": "string", "description": "Markdown content to store"},
            },
            "required": ["title", "topic", "content"],
        },
    },
    {
        "name": "library_update",
        "description": "Rename a library item or move it to another topic.",
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "title": {"type": "string", "description": "New title, or empty to keep"},
                "topic": {"type": "string", "description": "New topic, or empty to keep"},
            },
            "required": ["id", "title", "topic"],
        },
    },
    {
        "name": "library_delete",
        "description": "Delete an item from the user's library. Only when the user clearly asks to delete it.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
]

LIBRARY_STATUS = {
    "library_list": "📚 Kutubxonani ko'ryapman…",
    "library_read": "📚 Kutubxonadan o'qiyapman…",
    "library_save_note": "📚 Kutubxonaga saqlayapman…",
    "library_update": "📚 Kutubxonani yangilayapman…",
    "library_delete": "📚 Kutubxonadan o'chiryapman…",
}


async def run_library_tool(bot, chat_id: int, name: str, args: dict) -> tuple[str, bool]:
    try:
        if not isinstance(args, dict):
            raise ValueError("invalid input")
        if name == "library_list":
            items = await LIBRARY.items(bot, chat_id)
            topic = str(args.get("topic") or "").strip().lower()
            query = str(args.get("query") or "").strip().lower()
            if topic:
                items = [it for it in items if topic in it["topic"].lower()]
            if query:
                items = [it for it in items if query in it["title"].lower() or query in (it.get("text") or "").lower()
                         or query in (it.get("filename") or "").lower()]
            if not items:
                return "The library has no matching items." if (topic or query) else "The library is empty.", False
            rows = [{"id": it["id"], "title": it["title"], "topic": it["topic"], "kind": it["kind"],
                     "date": it["created"], "has_text": bool(it.get("text"))} for it in items[-80:]]
            return json.dumps(rows, ensure_ascii=False), False
        if name == "library_read":
            it = await LIBRARY.get(bot, chat_id, int(args.get("id", 0)))
            if not it:
                return "No item with that id.", True
            body = it.get("text") or "(No stored text for this item - it is a picture/file only. The user can open it from /kutubxona.)"
            return json.dumps({"id": it["id"], "title": it["title"], "topic": it["topic"], "kind": it["kind"],
                               "date": it["created"], "content": body}, ensure_ascii=False), False
        if name == "library_save_note":
            content = str(args.get("content") or "")
            if not content.strip():
                raise ValueError("content is required")
            it = await LIBRARY.add(bot, chat_id, title=str(args.get("title") or "Eslatma"),
                                   topic=str(args.get("topic") or "Boshqa"), kind="note", text=content)
            return f"Saved to the library as #{it['id']} in topic '{it['topic']}'.", False
        if name == "library_update":
            it = await LIBRARY.update(bot, chat_id, int(args.get("id", 0)),
                                      title=str(args.get("title") or ""), topic=str(args.get("topic") or ""))
            return (f"Updated #{it['id']}: '{it['title']}' in '{it['topic']}'." if it else "No item with that id."), not it
        if name == "library_delete":
            ok = await LIBRARY.delete(bot, chat_id, int(args.get("id", 0)))
            return ("Deleted." if ok else "No item with that id."), not ok
        return f"Unknown tool: {name}", True
    except Exception as e:
        return f"Tool error: {e}", True
