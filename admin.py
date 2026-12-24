"""Admin panel: botga kim kirgani va har bir foydalanuvchiga qancha pul sarflangani.

Ma'lumot birinchi adminning shaxsiy chatidagi qadalgan ro'yxat (kutubxona.json) ichida saqlanadi -
Render qayta yonsa ham yo'qolmaydi. Tez-tez yozmaslik uchun o'zgarishlar 1 daqiqada bir saqlanadi.
"""

import asyncio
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
        self.access_lock = asyncio.Lock()
        self._buf: dict[int, float] = {}   # yuklanmasdan oldin kelgan xarajatlar

    @property
    def chat(self) -> int | None:
        return ADMIN_IDS[0] if ADMIN_IDS else None

    async def ensure(self, bot) -> dict:
        self.bot = bot
        if self.data is None and self.chat:
            st = await LIBRARY.ensure(bot, self.chat)
            self.data = st.setdefault("admin", {"users": {}, "since": time.strftime("%Y-%m-%d")})
            buf, self._buf = self._buf, {}
            for uid, cost in buf.items():
                self.add_cost(uid, cost)
            self._access()  # ruxsatlar ro'yxati bot yonishi bilan tayyor bo'lsin
        return self.data or {"users": {}}

    # ---------------------------------------------------------------- ruxsatlar
    # data["access"][uid] = {status: pending|ok|no, name, username, msgs: {admin: xabar_id}, by, at}
    def _access(self) -> dict:
        acc = self.data.get("access")
        if acc is None:
            # Birinchi ishga tushish: avvaldan ishlatayotganlarga ruxsat saqlanib qoladi
            acc = self.data["access"] = {
                k: {"status": "ok", "name": u.get("name", ""), "username": u.get("username", ""), "msgs": {}}
                for k, u in self.data["users"].items()}
            self._save_soon()
        return acc

    def access(self, uid: int) -> dict | None:
        return self._access().get(str(uid)) if self.data is not None else None

    def access_status(self, uid: int) -> str | None:
        return (self.access(uid) or {}).get("status")

    def add_request(self, user) -> dict:
        rec = self._access()[str(user.id)] = {
            "status": "pending", "name": (user.full_name or "Nomsiz")[:60],
            "username": user.username or "", "msgs": {}}
        return rec

    async def save_now(self) -> None:
        try:
            await LIBRARY.persist(self.bot, self.chat)
        except Exception:
            log.exception("Ruxsatlar darhol saqlanmadi - keyinroq qayta uriniladi")
            self._save_soon()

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
        if cost <= 0:
            return
        uid = uid or 0
        if self.data is None:
            self._buf[uid] = self._buf.get(uid, 0.0) + cost
            return
        self.data["spent"] = self.data.get("spent", 0.0) + cost   # hamma sarf (balans hisobi uchun)
        if uid:
            u = self._user(uid)
            u["cost"] += cost
            u["day_cost"] += cost
        self._save_soon()

    # ------------------------------------------------------------------ balans
    def set_balance(self, amount: float) -> None:
        self.data["balance"] = {"amount": round(amount, 2), "spent_at": self.data.get("spent", 0.0),
                                "set": time.strftime("%Y-%m-%d %H:%M"), "warned": []}
        self._save_soon()

    def remaining(self) -> float | None:
        b = (self.data or {}).get("balance")
        if not b:
            return None
        return b["amount"] - (self.data.get("spent", 0.0) - b["spent_at"])

    def balance_line(self) -> str:
        rem = self.remaining()
        if rem is None:
            return "💳 Balans: kiritilmagan — <code>/balans 12.50</code> deb yozing"
        b = self.data["balance"]
        icon = "🔴" if rem < 1 else "🟡" if rem < 3 else "🟢"
        return (f"{icon} Qolgan balans: <b>~${max(rem, 0):.2f}</b> "
                f"(<i>{b['set']} da ${b['amount']:.2f} kiritilgan, shundan ~${b['amount'] - rem:.2f} sarflandi</i>)")

    def low_balance_alert(self) -> str | None:
        """Balans $3 va $1 dan tushganda bir marta ogohlantirish matnini qaytaradi."""
        rem = self.remaining()
        if rem is None:
            return None
        b = self.data["balance"]
        for level in (3, 1):
            if rem < level and level not in b["warned"]:
                b["warned"].append(level)
                self._save_soon()
                return (f"⚠️ <b>API balansi kam qoldi: ~${max(rem, 0):.2f}</b>\n"
                        "console.anthropic.com → Billing bo'limida to'ldiring, keyin botga "
                        "<code>/balans YANGI_SUMMA</code> deb yozing.")
        return None

    def user_cost(self, uid: int) -> tuple[float, float, int]:
        if self.data is None or str(uid) not in self.data["users"]:
            return self._buf.get(uid, 0.0), 0.0, 0
        u = self._user(uid)
        return u["cost"], u["day_cost"], u["msgs"]

    def report(self) -> str:
        import html

        if not self.data or not self.data.get("users"):
            return "👑 <b>Admin panel</b>\n" + (self.balance_line() + "\n\n" if self.data else "\n") + "Hali hech kim yozmagan."
        users = [(int(k), self._user(int(k))) for k in self.data["users"]]
        users.sort(key=lambda x: x[1]["last"], reverse=True)
        today = time.strftime("%Y-%m-%d")
        total = sum(u["cost"] for _, u in users)
        total_today = sum(u["day_cost"] for _, u in users)
        active_today = sum(1 for _, u in users if u["last"].startswith(today))
        lines = [
            "👑 <b>Admin panel</b>",
            f"👥 Foydalanuvchilar: <b>{len(users)}</b> (bugun faol: {active_today})",
            self.balance_line(),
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
        lines.append("\n<i>Narx taxminiy (internet qidiruv ham hisoblanadi). Aniq qoldiq: console.anthropic.com → Billing</i>")
        return "\n".join(lines)


ADMIN = AdminStats()
