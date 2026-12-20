"""Admin panel: botga kim kirgani va har bir foydalanuvchiga qancha pul sarflangani.

Ma'lumot birinchi adminning shaxsiy chatidagi qadalgan ro'yxat (kutubxona.json) ichida saqlanadi -
Render qayta yonsa ham yo'qolmaydi. Tez-tez yozmaslik uchun o'zgarishlar 1 daqiqada bir saqlanadi.
"""

import logging
import os
import time

from library import LIBRARY

log = logging.getLogger("claude-bot.admin")

ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_IDS", "268294903,7266157927").replace(" ", "").split(",") if x.strip()]


def is_admin(user_id: int | None) -> bool:
    return bool(user_id) and user_id in ADMIN_IDS


class AdminStats:
    def __init__(self):
        self.data: dict | None = None
        self.bot = None
        self._buf: dict[int, float] = {}   # yuklanmasdan oldin kelgan xarajatlar

    @property
    def chat(self) -> int | None:
        return ADMIN_IDS[0] if ADMIN_IDS else None

    async def ensure(self, bot) -> dict:
        self.bot = bot
        if self.data is None and self.chat:
            st = await LIBRARY.ensure(bot, self.chat)
            self.data = st.setdefault("admin", {"users": {}, "since": time.strftime("%Y-%m-%d")})
            for uid, cost in self._buf.items():
                self._user(uid)["cost"] += cost
            self._buf.clear()
        return self.data or {"users": {}}

    def _user(self, uid: int) -> dict:
        users = self.data["users"]
        u = users.get(str(uid))
        if u is None:
            now = time.strftime("%Y-%m-%d %H:%M")
            u = users[str(uid)] = {"name": "", "username": "", "first": now, "last": now,
                                   "msgs": 0, "cost": 0.0, "day": "", "day_msgs": 0, "day_cost": 0.0}
        today = time.strftime("%Y-%m-%d")
        if u.get("day") != today:
            u["day"], u["day_msgs"], u["day_cost"] = today, 0, 0.0
        return u

    def _save_soon(self) -> None:
        if self.bot and self.chat:
            LIBRARY.persist_later(self.bot, self.chat, 60)

    async def touch(self, bot, user, count_message: bool = True) -> bool:
        """Foydalanuvchi faolligini yozadi. Yangi foydalanuvchi bo'lsa True qaytaradi."""
        if not user or not self.chat:
            return False
        try:
            data = await self.ensure(bot)
        except Exception:
            log.exception("Admin statistikasi yuklanmadi")
            return False
        if not data.get("users") and data is not self.data:
            return False
        new = str(user.id) not in self.data["users"]
        u = self._user(user.id)
        u["name"] = (user.full_name or "")[:60]
        u["username"] = user.username or ""
        u["last"] = time.strftime("%Y-%m-%d %H:%M")
        if count_message:
            u["msgs"] += 1
            u["day_msgs"] += 1
        self._save_soon()
        return new

    def add_cost(self, uid: int | None, cost: float) -> None:
        if not uid or cost <= 0:
            return
        if self.data is None:
            self._buf[uid] = self._buf.get(uid, 0.0) + cost
            return
        u = self._user(uid)
        u["cost"] += cost
        u["day_cost"] += cost
        self._save_soon()

    def user_cost(self, uid: int) -> tuple[float, float, int]:
        if self.data is None or str(uid) not in self.data["users"]:
            return self._buf.get(uid, 0.0), 0.0, 0
        u = self._user(uid)
        return u["cost"], u["day_cost"], u["msgs"]

    def report(self) -> str:
        import html

        if not self.data or not self.data.get("users"):
            return "👑 <b>Admin panel</b>\n\nHali hech kim yozmagan."
        users = [(int(k), self._user(int(k))) for k in self.data["users"]]
        users.sort(key=lambda x: x[1]["last"], reverse=True)
        today = time.strftime("%Y-%m-%d")
        total = sum(u["cost"] for _, u in users)
        total_today = sum(u["day_cost"] for _, u in users)
        active_today = sum(1 for _, u in users if u["last"].startswith(today))
        lines = [
            "👑 <b>Admin panel</b>",
            f"👥 Foydalanuvchilar: <b>{len(users)}</b> (bugun faol: {active_today})",
            f"💰 Jami sarf: <b>~${total:.2f}</b> (bugun: ~${total_today:.2f})",
            f"<i>Hisob {self.data.get('since', '?')} dan beri</i>",
            "",
        ]
        for i, (uid, u) in enumerate(users[:20], 1):
            name = html.escape(u["name"] or "Nomsiz")
            uname = f" @{html.escape(u['username'])}" if u["username"] else ""
            badge = " 👑" if is_admin(uid) else ""
            lines.append(
                f"{i}. <b>{name}</b>{uname}{badge}\n"
                f"    🆔 <code>{uid}</code> · 💬 {u['msgs']} ta · 💰 ~${u['cost']:.3f}"
                + (f" (bugun {u['day_msgs']} ta, ~${u['day_cost']:.3f})" if u["day_msgs"] else "")
                + f"\n    🕒 oxirgi: {u['last']}"
            )
        if len(users) > 20:
            lines.append(f"\n…va yana {len(users) - 20} kishi")
        lines.append("\n<i>Narx taxminiy (internet qidiruv kirmaydi). Aniq hisob: console.anthropic.com</i>")
        return "\n".join(lines)


ADMIN = AdminStats()
