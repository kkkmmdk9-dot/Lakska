# -*- coding: utf-8 -*-
"""SARFIX — لایه‌ی داده و قواعد کسب‌وکار (بدون تلگرام): Tenant، پلن، دفترکل، اشتراک، معرف،
کانال تأییدشده، تاریخچه، پیام همگانی، Migration و پشتیبان. همه‌ی مبالغ عدد صحیح‌اند.
bot_id=0 ربات مادر است؛ ربات‌های فرزند شناسه‌ی مثبت دارند."""
import os, re, time, shutil, sqlite3
from contextlib import contextmanager
import sarfix_core as core
import sarfix_migrations as migrations
import sarfix_roles as roles
import sarfix_settings as conf

ALL_BOTS = -1
DAY = 86400
MAX_OPEN_TICKETS = 5
TICKET_CATEGORIES = {"download": "مشکل دانلود", "payment": "مشکل پرداخت", "sub": "مشکل اشتراک",
                     "wallet": "مشکل کیف پول", "account": "مشکل حساب", "idea": "پیشنهاد", "bug": "گزارش خطا",
                     "other": "سایر"}

PLAN_FIELDS = {"title", "volume_bytes", "days", "price", "max_downloads", "max_file_bytes", "concurrency", "active",
               "description", "sort"}
MAX_AMOUNT = 10 ** 12
CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DISCOUNT_KINDS = ("percent", "amount")
# بیشینه‌ی مقدار هر نوع کد؛ volume بر حسب گیگابایت و days بر حسب روز
CODE_KINDS = {"percent": 100, "amount": MAX_AMOUNT, "credit": MAX_AMOUNT, "volume": 10000, "days": 3650}
CODE_FIELDS = {"name", "value", "max_uses", "per_user", "starts_at", "ends_at", "min_amount", "plans", "bots",
               "active", "campaign_id"}
AGENT_STATUS = {"approved": ("pending", "rejected", "suspended", "revoked"), "rejected": ("pending",),
                "suspended": ("approved",), "revoked": ("approved", "suspended")}  # مقصد: مبدأهای مجاز

class Usage:
    """سهمیه‌ی رزروشده برای یک دانلود؛ دقیقاً یک بار commit یا release شود."""

    def __init__(self, commit, release):
        self.commit, self.release = commit, release


class Platform(core.Store):
    def __init__(self, path=":memory:"):
        super().__init__(path)
        migrations.migrate(self.db, path)

    def q(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def audit(self, actor, action, detail=""):
        self.db.execute("INSERT INTO audit (actor, action, detail, created_at) VALUES (?,?,?,?)",
                        (actor, action, str(detail), int(time.time())))

    # ---------- تنظیمات، کاربران، مسدودی ----------
    def setting(self, key):
        row = self.one("SELECT value FROM settings WHERE key = ?", key)
        return row["value"] if row else conf.SPECS[key].default

    def set_setting(self, key, value, actor=0):
        """مقدار خالی = برگشت به پیش‌فرض. هر تغییر با مقدار قبلی و تغییردهنده ثبت می‌شود."""
        value = conf.validate(key, value)
        with self.tx():
            row = self.one("SELECT value FROM settings WHERE key = ?", key)
            if value:
                self.db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
            else:
                self.db.execute("DELETE FROM settings WHERE key = ?", (key,))
            self.db.execute("INSERT INTO settings_log (key, old_value, new_value, actor, created_at) VALUES (?,?,?,?,?)",
                            (key, row["value"] if row else None, value, actor, int(time.time())))

    def limit(self, key, cfg):
        """محدودیت مؤثر در واحد پایه (بایت/ثانیه/تعداد): مقدار پنل، وگرنه متغیر محیطی."""
        spec = conf.SPECS[key]
        value = self.setting(key)
        return int(value) * spec.unit if value else getattr(cfg, spec.env)

    @staticmethod
    def _levels(text):
        return conf.levels(text)

    def seen(self, bot_id, user_id, referrer_id=None):
        """معرف فقط در اولین ورود ثبت می‌شود؛ خود-معرفی و معرفِ ناشناس پذیرفته نیست."""
        if referrer_id == user_id or not (referrer_id and self.one(
                "SELECT 1 FROM users WHERE bot_id = ? AND user_id = ?", bot_id, referrer_id)):
            referrer_id = None
        self.db.execute("INSERT OR IGNORE INTO users (bot_id, user_id, referrer_id, created_at) VALUES (?,?,?,?)",
                        (bot_id, user_id, referrer_id, int(time.time())))

    # ---------- حساب کاربر ----------
    def touch(self, bot_id, user_id, first_name, username):
        self.db.execute("UPDATE users SET first_name = ?, username = ?, last_seen = ? "
                        "WHERE bot_id = ? AND user_id = ?",
                        ((first_name or "")[:64], username, int(time.time()), bot_id, user_id))

    def user(self, bot_id, user_id):
        return self.one("SELECT * FROM users WHERE bot_id = ? AND user_id = ?", bot_id, user_id)

    def set_notify(self, bot_id, user_id, value):
        self.db.execute("UPDATE users SET notify = ? WHERE bot_id = ? AND user_id = ?",
                        (int(value), bot_id, user_id))

    def set_note(self, bot_id, user_id, note, actor):
        if not self.db.execute("UPDATE users SET note = ? WHERE bot_id = ? AND user_id = ?",
                               (note[:500] or None, bot_id, user_id)).rowcount:
            raise core.UserError("چنین کاربری ثبت نشده است.")
        self.audit(actor, "note", f"{bot_id}:{user_id}")

    def list_users(self, kind="all", page=0, size=8, now=None):
        """خروجی: (ردیف‌های صفحه، تعداد کل). kind: all | active | new (۷ روز) | subs | nosubs | expired | blocked | heavy | pending"""
        now = int(now or time.time())
        mine = "s.bot_id = u.bot_id AND s.user_id = u.user_id"
        live = f"EXISTS (SELECT 1 FROM subscriptions s WHERE {mine} AND s.status = 'active' AND s.expires_at > ?)"
        used = "(SELECT COALESCE(SUM(s.bytes),0) FROM jobs s WHERE s.bot_id = u.bot_id AND s.user_id = u.user_id)"
        order = f"{used} DESC, u.user_id" if kind == "heavy" else "u.created_at DESC, u.user_id DESC"
        where, args = {
            "all": ("1", ()),
            "active": ("u.last_seen > ?", (now - 7 * DAY,)),
            "nosubs": (f"NOT {live}", (now,)),
            "expired": (f"NOT {live} AND EXISTS (SELECT 1 FROM subscriptions s WHERE {mine} AND s.expires_at <= ?)",
                        (now, now)),
            "heavy": (f"{used} > 0", ()),
            "pending": (" OR ".join(f"EXISTS (SELECT 1 FROM {t} s WHERE {mine} AND s.status = 'pending')"
                                    for t in ("topups", "withdrawals")), ()),
            "new": ("u.created_at > ?", (now - 7 * DAY,)),
            "subs": ("EXISTS (SELECT 1 FROM subscriptions s WHERE s.bot_id = u.bot_id AND s.user_id = u.user_id "
                     "AND s.status = 'active' AND s.expires_at > ?)", (now,)),
            "tickets": ("EXISTS (SELECT 1 FROM tickets s WHERE s.bot_id = u.bot_id AND s.user_id = u.user_id "
                        "AND s.status != 'closed')", ()),
            "blocked": ("EXISTS (SELECT 1 FROM blocks b WHERE b.user_id = u.user_id AND b.bot_id IN (u.bot_id, -1))",
                        ()),
        }[kind]
        total = self.one(f"SELECT COUNT(*) c FROM users u WHERE {where}", *args)["c"]
        return self.q(f"SELECT * FROM users u WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", *args, size, page * size), total

    def find_users(self, text):
        text = text.strip().lstrip("@")
        if text.isdecimal():
            return self.q("SELECT * FROM users WHERE user_id = ? LIMIT 20", int(text))
        return self.q("SELECT * FROM users WHERE username = ? COLLATE NOCASE LIMIT 20", text)

    # ---------- مدیران و مجوزها (مالک در این جدول نیست) ----------
    def admin_row(self, user_id):
        return self.one("SELECT * FROM admins WHERE user_id = ?", user_id)

    def permissions(self, user_id):
        row = self.admin_row(user_id)
        return set(row["permissions"].split(",")) & set(roles.PERMISSIONS) if row else set()

    def set_role(self, user_id, role, actor):
        """نقش تازه مجوزها را به پیش‌فرض همان نقش برمی‌گرداند."""
        if role not in roles.ROLES or user_id <= 0:
            raise core.UserError("نقش یا شناسه نامعتبر است.")
        now = int(time.time())
        self.db.execute(
            "INSERT INTO admins (user_id, role, permissions, added_by, created_at, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET role = excluded.role, permissions = excluded.permissions, "
            "updated_at = excluded.updated_at", (user_id, role, ",".join(roles.ROLES[role][1]), actor, now, now))
        self.audit(actor, "role", f"{user_id}={role}")

    def toggle_permission(self, user_id, permission, actor):
        if permission not in roles.PERMISSIONS or not self.admin_row(user_id):
            raise core.UserError("مدیر یا مجوز پیدا نشد.")
        have = self.permissions(user_id) ^ {permission}
        self.db.execute("UPDATE admins SET permissions = ?, updated_at = ? WHERE user_id = ?",
                        (",".join(p for p in roles.PERMISSIONS if p in have), int(time.time()), user_id))
        self.audit(actor, "permission", f"{user_id} {permission}={permission in have}")

    def remove_admin(self, user_id, actor):
        if self.db.execute("DELETE FROM admins WHERE user_id = ?", (user_id,)).rowcount:
            self.audit(actor, "role_removed", user_id)

    def is_blocked(self, bot_id, user_id):
        return bool(self.one("SELECT 1 FROM blocks WHERE user_id = ? AND bot_id IN (?, ?)", user_id, bot_id, ALL_BOTS))

    def block(self, user_id, bot_id=ALL_BOTS, blocked=True):
        sql = "INSERT OR IGNORE INTO blocks (bot_id, user_id) VALUES (?, ?)" if blocked else \
            "DELETE FROM blocks WHERE bot_id = ? AND user_id = ?"
        self.db.execute(sql, (bot_id, user_id))

    # ---------- ربات‌های فرزند ----------
    def add_bot(self, owner_id, tg_id, username, token_enc):
        with self.tx():
            if self.one("SELECT 1 FROM bots WHERE tg_id = ?", tg_id):
                raise core.UserError("این ربات قبلاً ثبت شده است.")
            count = self.one("SELECT COUNT(*) c FROM bots WHERE owner_id = ?", owner_id)["c"]
            if count >= int(self.setting("max_bots_per_user")):
                raise core.UserError("به سقف تعداد ربات رسیده‌ای.")
            return self.db.execute(
                "INSERT INTO bots (owner_id, tg_id, username, token_enc, created_at) VALUES (?,?,?,?,?)",
                (owner_id, tg_id, username, token_enc, int(time.time()))).lastrowid

    def bot(self, bot_id):
        return self.one("SELECT * FROM bots WHERE id = ?", bot_id)

    def own_bot(self, bot_id, owner_id):
        row = self.one("SELECT * FROM bots WHERE id = ? AND owner_id = ?", bot_id, owner_id)
        if not row:
            raise core.UserError("چنین رباتی در حساب تو نیست.")
        return row

    def set_bot(self, bot_id, owner_id, field, value):
        self.own_bot(bot_id, owner_id)
        if field not in ("active", "welcome"):
            raise ValueError(field)
        self.db.execute(f"UPDATE bots SET {field} = ? WHERE id = ?", (value, bot_id))

    def bot_stats(self, bot_id):
        return {
            "users": self.one("SELECT COUNT(*) c FROM users WHERE bot_id = ?", bot_id)["c"],
            "downloads": self.one("SELECT COUNT(*) c FROM jobs WHERE bot_id = ? AND status = 'done'", bot_id)["c"],
            "bytes": self.one("SELECT COALESCE(SUM(bytes),0) s FROM jobs WHERE bot_id = ?", bot_id)["s"],
            "sales": self.one("SELECT COALESCE(SUM(price),0) s FROM purchases WHERE bot_id = ? AND status = 'paid'",
                              bot_id)["s"],
        }

    # ---------- کانال‌های تأییدشده ----------
    def grant(self, chat_id, bot_id, approved_by):
        self.db.execute("INSERT OR REPLACE INTO grants VALUES (?,?,?,?)",
                        (chat_id, bot_id, approved_by, int(time.time())))
        self.audit(approved_by, "grant", f"{chat_id} bot={bot_id}")

    def ungrant(self, chat_id, actor, keep_user=None):
        """مجوز را برمی‌دارد و لینک‌های صادرشده از آن کانال را (جز لینک‌های keep_user، پیش‌فرض: خود actor) باطل می‌کند."""
        self.db.execute("DELETE FROM grants WHERE chat_id = ?", (chat_id,))
        self.db.execute("UPDATE links SET revoked = 1 WHERE chat_id = ? AND user_id != ?", (chat_id, keep_user or actor))
        self.audit(actor, "ungrant", chat_id)

    def is_granted(self, chat_id, bot_id):
        return bool(self.one("SELECT 1 FROM grants WHERE chat_id = ? AND bot_id IN (?, ?)", chat_id, bot_id, ALL_BOTS))

    # ---------- پلن‌ها ----------
    def plan(self, code_or_id):
        column = "id" if isinstance(code_or_id, int) else "code"
        return self.one(f"SELECT * FROM plans WHERE {column} = ?", code_or_id)

    def add_plan(self, code, title):
        row = self.plan(code)
        if row and row["deleted"]:
            raise core.UserError("این کد متعلق به پلنی حذف‌شده است؛ کد دیگری بده.")
        self.db.execute("INSERT OR IGNORE INTO plans (code, title) VALUES (?, ?)", (code, title))

    def delete_plan(self, code, actor):
        """حذف منطقی: ردیف می‌ماند تا خریدها و اشتراک‌های قبلی سالم بمانند."""
        if code == "free" or not self.db.execute(
                "UPDATE plans SET deleted = 1, active = 0 WHERE code = ? AND deleted = 0", (code,)).rowcount:
            raise core.UserError("این پلن حذف‌شدنی نیست.")
        self.audit(actor, "plan_deleted", code)

    def set_plan(self, code, field, value):
        """value = None یعنی «بدون مقدار/نامحدود»."""
        row = self.plan(code)
        if field not in PLAN_FIELDS or not row or row["deleted"]:
            raise core.UserError("پلن یا فیلد ناشناخته")
        if field in ("title", "description"):
            value = (value or "").strip()[:200] or None
            if field == "title" and not value:
                raise core.UserError("عنوان خالی است.")
        elif value is None:
            if field in ("sort", "active", "concurrency"):
                raise core.UserError("این فیلد مقدار لازم دارد.")
        else:
            value = int(value)
            top = {"price": MAX_AMOUNT, "days": 3650}.get(field, 2 ** 62)
            if not 0 <= value <= top or (field == "concurrency" and value < 1):
                raise core.UserError("عدد نامعتبر")
        self.db.execute(f"UPDATE plans SET {field} = ? WHERE code = ?", (value, code))

    def sellable_plans(self):
        return self.q("SELECT * FROM plans WHERE active = 1 AND code != 'free' AND price IS NOT NULL "
                      "AND days IS NOT NULL AND volume_bytes IS NOT NULL AND deleted = 0 ORDER BY sort, volume_bytes")

    def price_for(self, bot_id, plan):
        row = self.one("SELECT price FROM bot_prices WHERE bot_id = ? AND plan_id = ?", bot_id, plan["id"])
        return max(row["price"], plan["price"]) if row else plan["price"]

    def set_bot_price(self, bot_id, owner_id, code, price):
        self.own_bot(bot_id, owner_id)
        plan = self.plan(code)
        if not plan or plan["price"] is None or code == "free":
            raise core.UserError("این پلن هنوز قیمت پایه ندارد.")
        if price > MAX_AMOUNT:
            raise core.UserError("قیمت بیش از حد است.")
        if price < plan["price"]:
            raise core.UserError(f"قیمت نباید کمتر از قیمت پایه ({plan['price']}) باشد.")
        self.db.execute("INSERT OR REPLACE INTO bot_prices VALUES (?,?,?)", (bot_id, plan["id"], price))

    # ---------- دفترکل و کیف پول ----------
    def post(self, bot_id, user_id, account, amount, kind, ref, idem, note=None, actor=None, related_id=None):
        return self.db.execute(
            "INSERT OR IGNORE INTO ledger (bot_id, user_id, account, amount, kind, ref, idem, created_at, "
            "note, actor, related_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (bot_id, user_id, account, amount, kind, ref, idem, int(time.time()), note, actor,
             related_id)).rowcount == 1

    def ledger_page(self, bot_id, user_id, page=0, size=8):
        total = self.one("SELECT COUNT(*) c FROM ledger WHERE bot_id = ? AND user_id = ?", bot_id, user_id)["c"]
        return self.q("SELECT * FROM ledger WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
                      bot_id, user_id, size, page * size), total

    def adjust(self, bot_id, user_id, amount, reason, actor, idem):
        """اصلاح دستی کیف پول؛ دلیل اجباری است و موجودی منفی نمی‌شود."""
        reason = reason.strip()[:200]
        if not amount or abs(amount) > MAX_AMOUNT or not reason:
            raise core.UserError("مبلغ غیرصفر و دلیل لازم است.")
        with self.tx():
            if not self.user(bot_id, user_id):
                raise core.UserError("چنین کاربری ثبت نشده است.")
            if self.balance(bot_id, user_id) + amount < 0:
                raise core.UserError("موجودی کاربر منفی می‌شود.")
            if not self.post(bot_id, user_id, "wallet", amount, "adjust", f"adjust:{idem}", f"adjust:{idem}",
                             note=reason, actor=actor):
                raise core.UserError("این اصلاح قبلاً ثبت شده است.")
            self.audit(actor, "adjust", f"{bot_id}:{user_id} {amount:+}")

    def balance(self, bot_id, user_id, account="wallet"):
        return self.one("SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE bot_id = ? AND user_id = ? AND account = ?",
                        bot_id, user_id, account)["s"]

    def request_topup(self, bot_id, user_id, amount, note=""):
        if not 0 < amount <= MAX_AMOUNT:
            raise core.UserError("مبلغ نامعتبر")
        note = note.strip()[:200]
        if note and self.one("SELECT 1 FROM topups WHERE note = ? AND status IN ('pending','approved')", note):
            raise core.UserError("این کد پیگیری قبلاً ثبت شده است.")
        if self.one("SELECT COUNT(*) c FROM topups WHERE bot_id = ? AND user_id = ? AND status = 'pending'",
                    bot_id, user_id)["c"] >= 3:
            raise core.UserError("چند درخواست در انتظار داری؛ صبر کن بررسی شوند.")
        return self.db.execute("INSERT INTO topups (bot_id, user_id, amount, note, created_at) VALUES (?,?,?,?,?)",
                               (bot_id, user_id, amount, note, int(time.time()))).lastrowid

    def decide_topup(self, topup_id, approve, admin):
        with self.tx():
            row = self.one("SELECT * FROM topups WHERE id = ? AND status = 'pending'", topup_id)
            if not row:
                raise core.UserError("درخواست در انتظاری با این شماره نیست.")
            self.db.execute("UPDATE topups SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                            ("approved" if approve else "rejected", admin, int(time.time()), topup_id))
            if approve:
                self.post(row["bot_id"], row["user_id"], "wallet", row["amount"], "topup",
                          f"topup:{topup_id}", f"topup:{topup_id}", note=row["note"], actor=admin)
            self.audit(admin, "topup", f"{topup_id} approve={approve}")
        return row

    def cancel_topup(self, topup_id, bot_id, user_id):
        if not self.db.execute("UPDATE topups SET status = 'cancelled', decided_at = ? WHERE id = ? AND bot_id = ? "
                               "AND user_id = ? AND status = 'pending'",
                               (int(time.time()), topup_id, bot_id, user_id)).rowcount:
            raise core.UserError("درخواست در انتظاری با این شماره نیست.")

    # ---------- خرید، بازپرداخت ----------
    def quote(self, bot_id, plan, code=None, user_id=None, now=None):
        price = self.price_for(bot_id, plan)
        if not code:
            return price
        c = self.check_code(code, bot_id, user_id, now)
        if c["kind"] not in DISCOUNT_KINDS:
            raise core.UserError("این کد هدیه است؛ از دکمه‌ی «🎁 کد هدیه» استفاده کن.")
        if c["plans"] and plan["code"] not in c["plans"].split(","):
            raise core.UserError("این کد برای این پلن نیست.")
        if c["min_amount"] and price < c["min_amount"]:
            raise core.UserError("مبلغ خرید کمتر از حداقلِ این کد است.")
        return max(0, price - (price * c["value"] // 100 if c["kind"] == "percent" else c["value"]))

    def buy(self, bot_id, user_id, plan_id, idem, code=None, expected=None, now=None):
        """idem کلید یکتای درخواست است (دو بار زدن دکمه = یک خرید). expected قیمتی است که کاربر دیده."""
        now = int(now or time.time())
        with self.tx():
            if self.one("SELECT 1 FROM purchases WHERE idem = ?", idem):
                raise core.UserError("این خرید قبلاً انجام شده است.")
            plan = self.plan(int(plan_id))
            if not plan or plan["id"] not in [p["id"] for p in self.sellable_plans()]:
                raise core.UserError("این پلن فروخته نمی‌شود.")
            price = self.quote(bot_id, plan, code, user_id, now)
            if expected is not None and price != expected:
                raise core.UserError("قیمت تغییر کرده؛ دوباره پلن‌ها را باز کن.")
            if self.balance(bot_id, user_id) < price:
                raise core.UserError("موجودی کیف پول کافی نیست.")
            last = self.one("SELECT MAX(expires_at) e FROM subscriptions WHERE bot_id = ? AND user_id = ? "
                            "AND plan_id = ? AND status = 'active'", bot_id, user_id, plan["id"])["e"]
            sub = self.db.execute(
                "INSERT INTO subscriptions (bot_id, user_id, plan_id, volume_bytes, max_downloads, max_file_bytes, "
                "concurrency, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                (bot_id, user_id, plan["id"], plan["volume_bytes"], plan["max_downloads"], plan["max_file_bytes"],
                 plan["concurrency"], max(now, last or 0) + plan["days"] * DAY)).lastrowid
            pid = self.db.execute(
                "INSERT INTO purchases (bot_id, user_id, plan_id, price, discount_code, sub_id, idem, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (bot_id, user_id, plan["id"], price, code, sub, idem, now)).lastrowid
            if code:
                self._use_code(code, bot_id, user_id, self.price_for(bot_id, plan) - price, now, pid)
            ref = f"purchase:{pid}"
            self.post(bot_id, user_id, "wallet", -price, "purchase", ref, f"{ref}:wallet")
            self._share(bot_id, user_id, plan, price, ref, pid)
        return pid

    def _share(self, bot_id, user_id, plan, price, ref, pid):
        owner_share = 0
        child = self.bot(bot_id) if bot_id else None
        if child:
            owner_share = min(price, self.price_for(bot_id, plan) - plan["price"])
            if owner_share:
                self.post(bot_id, child["owner_id"], "earnings", owner_share, "markup", ref, f"{ref}:markup")
        if self.setting("referral_enabled") == "0" or price < int(self.setting("ref_min_purchase")):
            return
        allowed = [x.strip() for x in self.setting("ref_plans").split(",") if x.strip()]
        if allowed and plan["code"] not in allowed:
            return
        if self.setting("ref_first_only") == "1" and self.one(
                "SELECT 1 FROM purchases WHERE bot_id = ? AND user_id = ? AND id != ?", bot_id, user_id, pid):
            return
        net = max(0, price - owner_share - price * int(self.setting("cost_percent")) // 100)
        levels, fixed, cap = self._levels(self.setting("ref_levels")), int(self.setting("ref_fixed")), \
            int(self.setting("ref_max"))
        current, visited, left = user_id, {user_id}, net
        for level in range(1, max(1, len(levels)) + 1):
            row = self.one("SELECT referrer_id FROM users WHERE bot_id = ? AND user_id = ?", bot_id, current)
            current = row["referrer_id"] if row else None
            if not current or current in visited:
                break
            visited.add(current)
            percent = levels[level - 1] if level <= len(levels) else 0
            if level == 1:  # درصد اختصاصی نماینده‌ی تأییدشده جای درصد سطح اول را می‌گیرد
                agent = self.agent(bot_id, current)
                if agent and agent["status"] == "approved" and agent["percent"] is not None:
                    percent = agent["percent"]
            amount = net * percent // 100 + (fixed if level == 1 else 0)
            amount = min(amount, left, cap or amount)  # مجموع پورسانت‌ها هرگز از خالص بیشتر نمی‌شود
            if amount > 0:
                left -= amount
                self.post(bot_id, current, "earnings", amount, f"referral{level}", ref, f"{ref}:ref{level}")

    def refund(self, purchase_id, admin):
        with self.tx():
            row = self.one("SELECT * FROM purchases WHERE id = ? AND status = 'paid'", purchase_id)
            if not row:
                raise core.UserError("خرید قابل بازپرداختی با این شماره نیست.")
            self.db.execute("UPDATE purchases SET status = 'refunded', refunded_by = ?, refunded_at = ? WHERE id = ?",
                            (admin, int(time.time()), purchase_id))
            if row["discount_code"] and not self.db.execute(
                    "UPDATE code_uses SET status = 'returned' WHERE purchase_id = ? AND status = 'used'",
                    (purchase_id,)).rowcount:  # خرید پیش از نسخه‌ی ۶
                self.db.execute("UPDATE codes SET legacy_uses = MAX(legacy_uses - 1, 0) WHERE code = ?",
                                (row["discount_code"],))
            self.db.execute("UPDATE subscriptions SET status = 'refunded' WHERE id = ?", (row["sub_id"],))
            for e in self.q("SELECT * FROM ledger WHERE ref = ?", f"purchase:{purchase_id}"):
                self.post(e["bot_id"], e["user_id"], e["account"], -e["amount"], "refund", e["ref"], f"refund:{e['id']}",
                          actor=admin, related_id=e["id"])
            self.audit(admin, "refund", purchase_id)
        return row

    # ---------- کد تخفیف و هدیه ----------
    def code(self, code):
        return self.one("SELECT * FROM codes WHERE code = ? AND deleted = 0", code)

    def code_used(self, code, bot_id=None, user_id=None):
        sql, args = "SELECT COUNT(*) c FROM code_uses WHERE code = ? AND status = 'used'", [code]
        if user_id is not None:
            sql, args = sql + " AND bot_id = ? AND user_id = ?", args + [bot_id, user_id]
        return self.one(sql, *args)["c"]

    def create_code(self, code, kind, value, max_uses, actor, per_user=1, agent=None):
        if not CODE_RE.fullmatch(code):
            raise core.UserError("کد: حروف لاتین، عدد، _ و - (حداکثر ۳۲)")
        if kind not in CODE_KINDS or not 0 < value <= CODE_KINDS[kind] or not 0 < max_uses <= MAX_AMOUNT:
            raise core.UserError("مقدار یا تعداد استفاده نامعتبر است.")
        with self.tx():
            if self.one("SELECT 1 FROM codes WHERE code = ?", code):
                raise core.UserError("این کد قبلاً ساخته شده است.")
            self.db.execute(
                "INSERT INTO codes (code, kind, value, max_uses, per_user, agent_bot, agent_user, created_by, "
                "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (code, kind, value, max_uses, per_user, *(agent or (None, None)), actor, int(time.time())))
            self.audit(actor, "code_new", f"{code} {kind}={value} x{max_uses}")

    def set_code(self, code, field, value, actor):
        row = self.code(code)
        if not row or field not in CODE_FIELDS:
            raise core.UserError("کد پیدا نشد.")
        if value is None and field in ("value", "max_uses", "active"):
            raise core.UserError("این فیلد مقدار لازم دارد.")
        if field in ("name", "plans", "bots"):
            value = (value or "").replace(" ", "" if field != "name" else " ")[:200] or None
        elif value is not None:
            value = int(value)
            top = CODE_KINDS[row["kind"]] if field == "value" else 2 ** 40
            if not (1 if field in ("value", "max_uses", "per_user") else 0) <= value <= top:
                raise core.UserError("عدد نامعتبر")
        if field == "campaign_id" and value is not None and not self.campaign(value):
            raise core.UserError("کمپین پیدا نشد.")
        self.db.execute(f"UPDATE codes SET {field} = ? WHERE code = ?", (value, code))
        self.audit(actor, "code_set", f"{code} {field}={value}")

    def delete_code(self, code, actor):
        """حذف منطقی؛ سابقه‌ی استفاده می‌ماند."""
        if not self.db.execute("UPDATE codes SET deleted = 1, active = 0 WHERE code = ? AND deleted = 0",
                               (code,)).rowcount:
            raise core.UserError("کد پیدا نشد.")
        self.audit(actor, "code_deleted", code)

    def check_code(self, code, bot_id, user_id=None, now=None):
        now = int(now or time.time())
        c = self.code(code)
        campaign = self.campaign(c["campaign_id"]) if c and c["campaign_id"] else None
        if (not c or not c["active"] or (c["starts_at"] and now < c["starts_at"])
                or (c["ends_at"] and now >= c["ends_at"])
                or (campaign and not (campaign["active"] and campaign["starts_at"] <= now < campaign["ends_at"]))
                or (c["bots"] and str(bot_id) not in c["bots"].split(","))
                or c["legacy_uses"] + self.code_used(code) >= c["max_uses"]):
            raise core.UserError("کد تخفیف یا هدیه نامعتبر یا تمام شده است.")
        if user_id is not None and c["per_user"] and self.code_used(code, bot_id, user_id) >= c["per_user"]:
            raise core.UserError("سقف استفاده‌ی تو از این کد پر شده است.")
        return c

    def _use_code(self, code, bot_id, user_id, benefit, now, purchase_id=None):
        return self.db.execute(
            "INSERT INTO code_uses (code, bot_id, user_id, purchase_id, benefit, created_at) VALUES (?,?,?,?,?,?)",
            (code, bot_id, user_id, purchase_id, benefit, now)).lastrowid

    def redeem(self, bot_id, user_id, code, now=None):
        """کد هدیه (اعتبار، حجم، روز). بررسی و ثبت در یک تراکنش است تا هم‌زمانی دو بار مصرف نکند."""
        now = int(now or time.time())
        with self.tx():
            c = self.check_code(code, bot_id, user_id, now)
            if c["kind"] in DISCOUNT_KINDS:
                raise core.UserError("این کد تخفیف خرید است؛ هنگام خرید پلن وارد کن.")
            if c["kind"] != "credit":
                subs = [s for s in self.active_subs(bot_id, user_id, now)
                        if not c["plans"] or self.plan(s["plan_id"])["code"] in c["plans"].split(",")]
                if not subs:
                    raise core.UserError("برای این هدیه اشتراک فعال (از پلن مجاز) لازم است.")
            use = self._use_code(code, bot_id, user_id, c["value"], now)
            if c["kind"] == "credit":
                self.post(bot_id, user_id, "wallet", c["value"], "gift", f"code:{code}", f"gift:{use}", note=code)
            elif c["kind"] == "volume":
                self.db.execute("UPDATE subscriptions SET volume_bytes = volume_bytes + ? WHERE id = ?",
                                (c["value"] * 1024 ** 3, subs[0]["id"]))
            else:
                self.db.execute("UPDATE subscriptions SET expires_at = expires_at + ? WHERE id = ?",
                                (c["value"] * DAY, subs[0]["id"]))
        return c

    # ---------- کمپین ----------
    def campaign(self, campaign_id):
        return self.one("SELECT * FROM campaigns WHERE id = ?", campaign_id)

    def add_campaign(self, name, days, actor, delay_days=0, now=None):
        name = name.strip()[:100]
        if not name or not 0 < days <= 3650 or not 0 <= delay_days <= 3650:
            raise core.UserError("نام، مدت (۱ تا ۳۶۵۰ روز) و تأخیر شروع را درست بده.")
        now = int(now or time.time())
        start = now + delay_days * DAY
        cid = self.db.execute("INSERT INTO campaigns (name, starts_at, ends_at, created_by, created_at) "
                              "VALUES (?,?,?,?,?)", (name, start, start + days * DAY, actor, now)).lastrowid
        self.audit(actor, "campaign", f"{cid} {name}")
        return cid

    def set_campaign(self, campaign_id, active, actor):
        self.db.execute("UPDATE campaigns SET active = ? WHERE id = ?", (int(active), campaign_id))
        self.audit(actor, "campaign", f"{campaign_id} active={int(active)}")

    def campaign_report(self, campaign_id):
        """استفاده‌های برگشت‌نخورده: تعداد، کاربران، خرید، فروش خالص و تخفیف داده‌شده، اعتبار هدیه."""
        return self.one(
            "SELECT COUNT(*) uses, COUNT(DISTINCT u.bot_id || ':' || u.user_id) users, COUNT(p.id) purchases, "
            "COALESCE(SUM(p.price),0) sales, "
            "COALESCE(SUM(CASE WHEN c.kind IN ('percent','amount') THEN u.benefit END),0) discount, "
            "COALESCE(SUM(CASE WHEN c.kind = 'credit' THEN u.benefit END),0) credit "
            "FROM code_uses u JOIN codes c ON c.code = u.code LEFT JOIN purchases p ON p.id = u.purchase_id "
            "WHERE c.campaign_id = ? AND u.status = 'used'", campaign_id)

    # ---------- دعوت و نمایندگی ----------
    def held(self, bot_id, user_id, now=None):
        """پورسانتی که هنوز در دوره‌ی انتظار است (بازپرداخت‌شده‌ها حساب نمی‌شوند)."""
        days = int(self.setting("ref_hold_days"))
        if not days:
            return 0
        return self.one(
            "SELECT COALESCE(SUM(l.amount),0) s FROM ledger l WHERE l.bot_id = ? AND l.user_id = ? "
            "AND l.account = 'earnings' AND l.kind LIKE 'referral%' AND l.created_at > ? "
            "AND NOT EXISTS (SELECT 1 FROM ledger r WHERE r.idem = 'refund:' || l.id)",
            bot_id, user_id, int(now or time.time()) - days * DAY)["s"]

    def withdrawable(self, bot_id, user_id, now=None):
        return max(0, self.balance(bot_id, user_id, "earnings") - self.held(bot_id, user_id, now))

    def referral_stats(self, bot_id, user_id, since=0):
        mine = "SELECT user_id FROM users WHERE bot_id = ? AND referrer_id = ?"
        sales = self.one(f"SELECT COUNT(*) c, COUNT(DISTINCT user_id) u, COALESCE(SUM(price),0) s FROM purchases "
                         f"WHERE bot_id = ? AND status = 'paid' AND created_at >= ? AND user_id IN ({mine})",
                         bot_id, since, bot_id, user_id)
        total = lambda sql: self.one("SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE bot_id = ? AND user_id = ? "
                                     "AND account = 'earnings' AND created_at >= ? AND " + sql,
                                     bot_id, user_id, since)["s"]
        return {
            "invited": self.one(f"SELECT COUNT(*) c FROM users WHERE bot_id = ? AND referrer_id = ? "
                                "AND created_at >= ?", bot_id, user_id, since)["c"],
            "buyers": sales["u"], "purchases": sales["c"], "sales": sales["s"],
            "commission": total("(kind LIKE 'referral%' OR (kind = 'refund' AND related_id IN "
                                "(SELECT id FROM ledger WHERE kind LIKE 'referral%')))"),
            "paid": self.one("SELECT COALESCE(SUM(amount),0) s FROM withdrawals WHERE bot_id = ? AND user_id = ? "
                             "AND status = 'paid' AND created_at >= ?", bot_id, user_id, since)["s"],
        }

    def agent(self, bot_id, user_id):
        return self.one("SELECT * FROM agents WHERE bot_id = ? AND user_id = ?", bot_id, user_id)

    def request_agency(self, bot_id, user_id, message=""):
        with self.tx():
            row = self.agent(bot_id, user_id)
            if row and row["status"] != "rejected":
                raise core.UserError("درخواست یا نمایندگی تو قبلاً ثبت شده است.")
            self.db.execute("DELETE FROM agents WHERE bot_id = ? AND user_id = ?", (bot_id, user_id))
            self.db.execute("INSERT INTO agents (bot_id, user_id, message, requested_at) VALUES (?,?,?,?)",
                            (bot_id, user_id, message.strip()[:300], int(time.time())))

    def set_agent(self, bot_id, user_id, status, actor):
        with self.tx():
            row = self.agent(bot_id, user_id)
            if not row or row["status"] not in AGENT_STATUS.get(status, ()):
                raise core.UserError("این تغییر برای وضعیت فعلی ممکن نیست.")
            self.db.execute("UPDATE agents SET status = ?, decided_by = ?, decided_at = ? WHERE bot_id = ? "
                            "AND user_id = ?", (status, actor, int(time.time()), bot_id, user_id))
            if status in ("suspended", "revoked"):  # کدهای اختصاصی هم از کار می‌افتند
                self.db.execute("UPDATE codes SET active = 0 WHERE agent_bot = ? AND agent_user = ?",
                                (bot_id, user_id))
            self.audit(actor, "agent", f"{bot_id}:{user_id}={status}")

    def set_agent_percent(self, bot_id, user_id, percent, actor):
        if percent is not None and not 0 <= percent <= 100:
            raise core.UserError("درصد بین ۰ و ۱۰۰")
        if not self.db.execute("UPDATE agents SET percent = ? WHERE bot_id = ? AND user_id = ?",
                               (percent, bot_id, user_id)).rowcount:
            raise core.UserError("نماینده پیدا نشد.")
        self.audit(actor, "agent_percent", f"{bot_id}:{user_id}={percent}")

    # ---------- برداشت ----------
    def request_withdrawal(self, bot_id, user_id, amount, destination):
        with self.tx():
            if not 0 < amount <= MAX_AMOUNT or amount < int(self.setting("min_withdraw")):
                raise core.UserError("مبلغ کمتر از حداقل برداشت است.")
            if amount > self.withdrawable(bot_id, user_id):
                raise core.UserError("درآمد قابل برداشت کافی نیست.")
            wid = self.db.execute(
                "INSERT INTO withdrawals (bot_id, user_id, amount, destination, created_at) VALUES (?,?,?,?,?)",
                (bot_id, user_id, amount, destination[:100], int(time.time()))).lastrowid
            self.post(bot_id, user_id, "earnings", -amount, "withdraw", f"wd:{wid}", f"wd:{wid}")
        return wid

    def decide_withdrawal(self, wid, approve, admin):
        with self.tx():
            row = self.one("SELECT * FROM withdrawals WHERE id = ? AND status = 'pending'", wid)
            if not row:
                raise core.UserError("درخواست در انتظاری با این شماره نیست.")
            self.db.execute("UPDATE withdrawals SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                            ("paid" if approve else "rejected", admin, int(time.time()), wid))
            if not approve:
                self.post(row["bot_id"], row["user_id"], "earnings", row["amount"], "withdraw_rejected",
                          f"wd:{wid}", f"wd:{wid}:reject")
            self.audit(admin, "withdrawal", f"{wid} approve={approve}")
        return row

    # ---------- اشتراک (مدیریت) و گزارش ----------
    def extend_sub(self, sub_id, days, actor, now=None):
        now = int(now or time.time())
        if not self.db.execute("UPDATE subscriptions SET expires_at = MAX(expires_at, ?) + ? "
                               "WHERE id = ? AND status = 'active'", (now, days * DAY, sub_id)).rowcount:
            raise core.UserError("اشتراک فعالی با این شماره نیست.")
        self.audit(actor, "sub_extend", f"{sub_id} +{days}d")

    def cancel_sub(self, sub_id, actor):
        """لغو بدون برگشت پول؛ برای برگشت پول از بازپرداخت خرید استفاده شود."""
        if not self.db.execute("UPDATE subscriptions SET status = 'cancelled' WHERE id = ? AND status = 'active'",
                               (sub_id,)).rowcount:
            raise core.UserError("اشتراک فعالی با این شماره نیست.")
        self.audit(actor, "sub_cancel", sub_id)

    def add_quota(self, sub_id, gigabytes, actor):
        """حجم اشتراک فعال را کم یا زیاد می‌کند؛ هرگز کمتر از مصرف‌شده و رزرو نمی‌شود."""
        if not 0 < abs(gigabytes) <= 10000:
            raise core.UserError("عددی غیرصفر تا ۱۰۰۰۰ بفرست.")
        if not self.db.execute(
                "UPDATE subscriptions SET volume_bytes = MAX(used_bytes + reserved_bytes, volume_bytes + ?) "
                "WHERE id = ? AND status = 'active'", (gigabytes * 1024 ** 3, sub_id)).rowcount:
            raise core.UserError("اشتراک فعالی با این شماره نیست.")
        self.audit(actor, "sub_quota", f"{sub_id} {gigabytes:+}GB")

    def change_plan(self, sub_id, plan_id, actor):
        """محدودیت‌های پلن تازه؛ مصرف و تاریخ پایان می‌ماند و پولی جابه‌جا نمی‌شود."""
        with self.tx():
            plan = self.plan(plan_id)
            if not plan or plan["id"] not in [p["id"] for p in self.sellable_plans()]:
                raise core.UserError("این پلن فروخته نمی‌شود.")
            if not self.db.execute(
                    "UPDATE subscriptions SET plan_id = ?, volume_bytes = ?, max_downloads = ?, max_file_bytes = ?, "
                    "concurrency = ? WHERE id = ? AND status = 'active'",
                    (plan["id"], plan["volume_bytes"], plan["max_downloads"], plan["max_file_bytes"],
                     plan["concurrency"], sub_id)).rowcount:
                raise core.UserError("اشتراک فعالی با این شماره نیست.")
            self.audit(actor, "sub_plan", f"{sub_id} -> {plan['code']}")

    # ---------- هزینه‌ها ----------
    def add_expense(self, title, amount, actor):
        title = title.strip()[:200]
        if not title or not 0 < amount <= MAX_AMOUNT:
            raise core.UserError("مبلغ مثبت و عنوان لازم است.")
        eid = self.db.execute("INSERT INTO expenses (title, amount, actor, created_at) VALUES (?,?,?,?)",
                              (title, amount, actor, int(time.time()))).lastrowid
        self.audit(actor, "expense", f"{eid} {amount}")
        return eid

    def delete_expense(self, expense_id, actor):
        if not self.db.execute("UPDATE expenses SET deleted = 1 WHERE id = ? AND deleted = 0",
                               (expense_id,)).rowcount:
            raise core.UserError("هزینه پیدا نشد.")
        self.audit(actor, "expense_deleted", expense_id)

    def sales_between(self, start, end):
        """(تعداد و مبلغ فروش، تعداد و مبلغ بازپرداخت) بر اساس زمان همان رویداد."""
        sql = "SELECT COUNT(*) c, COALESCE(SUM(price),0) s FROM purchases WHERE {0} >= ? AND {0} < ?"
        sold = self.one(sql.format("created_at"), start, end)
        back = self.one(sql.format("refunded_at"), start, end)
        return sold["c"], sold["s"], back["c"], back["s"]

    # ---------- سهمیه و دانلود ----------
    def active_subs(self, bot_id, user_id, now=None):
        return self.q("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id "
                      "WHERE s.bot_id = ? AND s.user_id = ? AND s.status = 'active' AND s.expires_at > ? "
                      "ORDER BY s.expires_at, s.id", bot_id, user_id, int(now or time.time()))

    def concurrency(self, bot_id, user_id):
        return max([s["concurrency"] for s in self.active_subs(bot_id, user_id)] + [self.plan("free")["concurrency"]])

    def free_limits(self, cfg):
        p = self.plan("free")
        return (p["volume_bytes"] if p["volume_bytes"] is not None else self.limit("free_daily_mb", cfg),
                p["max_file_bytes"] or self.limit("max_file_mb", cfg), p["max_downloads"])

    def new_job(self, bot_id, user_id, day):
        return self.db.execute("INSERT INTO jobs (bot_id, user_id, day, created_at) VALUES (?,?,?,?)",
                               (bot_id, user_id, day, int(time.time()))).lastrowid

    def finish_job(self, job_id, status, size=0, filename=None, error=None):
        self.db.execute("UPDATE jobs SET status = ?, bytes = ?, filename = ?, error = ?, finished_at = ?, "
                        "phase = NULL WHERE id = ?", (status, size, filename, error, int(time.time()), job_id))

    # ---------- صف دانلود ----------
    JOB_FIELDS = {"chat", "msg_id", "private", "link_id", "error", "received", "total", "attempts",
                  "started_at", "status_msg", "phase"}

    def job(self, job_id):
        return self.one("SELECT * FROM jobs WHERE id = ?", job_id)

    def set_job(self, job_id, **fields):
        if set(fields) - self.JOB_FIELDS:
            raise ValueError(fields)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))

    def active_jobs(self, bot_id=None, user_id=None):
        """تعداد دانلودهای در صف یا در حال اجرا."""
        if bot_id is None:
            return self.one("SELECT COUNT(*) c FROM jobs WHERE status = 'running'")["c"]
        return self.one("SELECT COUNT(*) c FROM jobs WHERE status = 'running' AND bot_id = ? AND user_id = ?",
                        bot_id, user_id)["c"]

    def jobs_page(self, where="1", args=(), page=0, size=8):
        """where فقط متن ثابت داخل کد است؛ مقدارها در args. خروجی: (ردیف‌ها، تعداد کل)."""
        total = self.one(f"SELECT COUNT(*) c FROM jobs WHERE {where}", *args)["c"]
        return self.q(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                      *args, size, page * size), total

    def live_link(self, link_id):
        return self.one("SELECT * FROM links WHERE id = ? AND deleted = 0 AND revoked = 0 AND expires_at > ?",
                        link_id, int(time.time()))

    def live_links(self, bot_id, user_id):
        return self.one("SELECT COUNT(*) c FROM links WHERE bot_id = ? AND user_id = ? AND deleted = 0 "
                        "AND revoked = 0 AND expires_at > ?", bot_id, user_id, int(time.time()))["c"]

    def set_link_token(self, link_id, token_hash):
        """توکن تازه برای همان فایل؛ آدرس قبلی از کار می‌افتد و شمارنده‌ی دریافت‌ها حفظ می‌شود."""
        self.db.execute("UPDATE links SET token_hash = ? WHERE id = ?", (token_hash, link_id))

    # ---------- وضعیت Readerها (نشست‌ها در readers.json می‌مانند) ----------
    def reader_state(self, label):
        return self.one("SELECT * FROM reader_state WHERE label = ?", label)

    def _reader_set(self, label, **fields):
        self.db.execute("INSERT OR IGNORE INTO reader_state (label) VALUES (?)", (label,))
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE reader_state SET {sets} WHERE label = ?", (*fields.values(), label))

    def reader_used(self, label):
        self._reader_set(label, last_used=int(time.time()))

    def reader_ok(self, label):
        self._reader_set(label, last_ok=int(time.time()))

    def reader_failed(self, label, error):
        self._reader_set(label, last_error=error[:100], error_at=int(time.time()))

    def reader_disabled(self, label):
        row = self.reader_state(label)
        return bool(row and row["disabled"])

    def set_reader_disabled(self, label, disabled):
        self._reader_set(label, disabled=int(disabled))

    def forget_reader(self, label):
        self.db.execute("DELETE FROM reader_state WHERE label = ?", (label,))

    def history(self, bot_id, user_id, limit=10):
        return self.q("SELECT * FROM jobs WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
                      bot_id, user_id, limit)

    def begin_usage(self, bot_id, user_id, size, cfg, job_id=None):
        """اول اشتراک‌ها (نزدیک‌ترین انقضا)، وگرنه سهمیه‌ی رایگان روزانه (مشترک بین همه‌ی ربات‌ها،
        تا ساختن ربات فرزند سهمیه‌ی رایگان را تکثیر نکند). رزرو اتمیک است."""
        for s in self.active_subs(bot_id, user_id):
            if size > (s["max_file_bytes"] or self.limit("max_file_mb", cfg)):
                continue
            if self.db.execute(
                    "UPDATE subscriptions SET reserved_bytes = reserved_bytes + :n, reserved_count = reserved_count + 1 "
                    "WHERE id = :i AND used_bytes + reserved_bytes + :n <= volume_bytes "
                    "AND (max_downloads IS NULL OR downloads + reserved_count < max_downloads)",
                    {"n": size, "i": s["id"]}).rowcount:
                def settle(actual, sid=s["id"], done=True):
                    self.db.execute(
                        "UPDATE subscriptions SET reserved_bytes = MAX(reserved_bytes - ?, 0), "
                        "reserved_count = MAX(reserved_count - 1, 0), used_bytes = used_bytes + ?, "
                        "downloads = downloads + ? WHERE id = ?", (size, actual, int(done), sid))
                return Usage(settle, lambda settle=settle: settle(0, done=False))
        daily, max_file, max_count = self.free_limits(cfg)
        if size > max_file:
            raise core.UserError(f"حجم فایل ({core.human_bytes(size)}) بیشتر از سقف مجاز ({core.human_bytes(max_file)}) است.")
        now = time.time()
        day = core.quota_day(now, cfg.reset_hour, cfg.tz_min)
        if max_count is not None and self.one(
                "SELECT COUNT(*) c FROM jobs WHERE user_id = ? AND day = ? AND free = 1 "
                "AND status IN ('running','done') AND id != ?", user_id, day, job_id or 0)["c"] >= max_count:
            raise core.UserError("تعداد دانلود رایگان امروز تمام شده است.")
        if not self.reserve(user_id, day, size, daily):
            left = self.remaining(user_id, day, daily)
            hours = core.seconds_to_reset(now, cfg.reset_hour, cfg.tz_min) // 3600
            raise core.UserError(f"سهمیه‌ی امروزت کافی نیست. باقی‌مانده: {core.human_bytes(left)}؛ "
                                 f"حجم این فایل: {core.human_bytes(size)}. تمدید حدود {hours} ساعت دیگر.")
        if job_id:
            self.db.execute("UPDATE jobs SET free = 1, day = ? WHERE id = ?", (day, job_id))
        return Usage(lambda actual: self.commit(user_id, day, size, actual),
                     lambda: self.release(user_id, day, size))

    def recover(self, files_dir):
        super().recover(files_dir)
        self.db.execute("UPDATE subscriptions SET reserved_bytes = 0, reserved_count = 0")
        # کارهایی که لینک پیامشان ثبت شده دوباره وارد صف می‌شوند؛ بقیه (نسخه‌ی قبل) قطع‌شده‌اند
        self.db.execute("UPDATE jobs SET status = 'interrupted' WHERE status = 'running' AND chat IS NULL")
        self.db.execute("UPDATE jobs SET phase = 'queued', free = CASE WHEN link_id IS NULL THEN 0 ELSE free END "
                        "WHERE status = 'running'")

    # ---------- تیکت ----------
    def ticket(self, ticket_id):
        return self.one("SELECT * FROM tickets WHERE id = ?", ticket_id)

    def open_ticket(self, bot_id, user_id, category, text, media=None):
        with self.tx():
            if category not in TICKET_CATEGORIES:
                raise core.UserError("دسته‌بندی نامعتبر است.")
            if self.one("SELECT COUNT(*) c FROM tickets WHERE bot_id = ? AND user_id = ? AND status != 'closed'",
                        bot_id, user_id)["c"] >= MAX_OPEN_TICKETS:
                raise core.UserError("چند تیکت باز داری؛ اول یکی را ببند یا همان را ادامه بده.")
            now = int(time.time())
            tid = self.db.execute("INSERT INTO tickets (bot_id, user_id, category, created_at, updated_at) "
                                  "VALUES (?,?,?,?,?)", (bot_id, user_id, category, now, now)).lastrowid
            self._ticket_message(tid, user_id, text, media)
        return tid

    def _ticket_message(self, ticket_id, author, text, media=None, staff=False, internal=False):
        """media: (نوع، file_id، شماره‌ی رباتی که فایل را گرفته)."""
        text = (text or "").strip()[:2000]
        if not text and not media:
            raise core.UserError("متن پیام خالی است.")
        self.db.execute("INSERT INTO ticket_messages (ticket_id, author, staff, internal, text, media_type, file_id, "
                        "file_bot, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (ticket_id, author, int(staff), int(internal), text, *(media or (None, None, None)),
                         int(time.time())))

    def ticket_reply(self, ticket_id, author, text, media=None, staff=False, internal=False):
        """یادداشت داخلی وضعیت را تغییر نمی‌دهد. روی تیکت بسته پیامی ثبت نمی‌شود."""
        with self.tx():
            t = self.ticket(ticket_id)
            if not t or (t["status"] == "closed" and not internal):
                raise core.UserError("تیکت بسته است یا پیدا نشد.")
            self._ticket_message(ticket_id, author, text, media, staff, internal)
            if internal:
                return t
            # تیکتی که هنوز پاسخی نگرفته «تازه» می‌ماند
            status = "answered" if staff else ("new" if t["status"] == "new" else "waiting")
            self.db.execute("UPDATE tickets SET status = ?, updated_at = ?, assignee = COALESCE(assignee, ?) "
                            "WHERE id = ?", (status, int(time.time()), author if staff else None, ticket_id))
        return self.ticket(ticket_id)

    def ticket_messages(self, ticket_id, internal=False, page=0, size=6):
        """صفحه‌ی ۰ تازه‌ترین پیام‌ها؛ ترتیب داخل صفحه زمانی است."""
        where = "ticket_id = ?" + ("" if internal else " AND internal = 0")
        total = self.one(f"SELECT COUNT(*) c FROM ticket_messages WHERE {where}", ticket_id)["c"]
        rows = self.q(f"SELECT * FROM ticket_messages WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                      ticket_id, size, page * size)
        return rows[::-1], total

    def close_ticket(self, ticket_id):
        if not self.db.execute("UPDATE tickets SET status = 'closed', closed_at = ?, updated_at = ? WHERE id = ? "
                               "AND status != 'closed'", (int(time.time()), int(time.time()), ticket_id)).rowcount:
            raise core.UserError("تیکت قبلاً بسته شده یا پیدا نشد.")

    def reopen_ticket(self, ticket_id):
        if not self.db.execute("UPDATE tickets SET status = 'waiting', closed_at = NULL, updated_at = ? WHERE id = ? "
                               "AND status = 'closed'", (int(time.time()), ticket_id)).rowcount:
            raise core.UserError("تیکت بسته‌ای با این شماره نیست.")

    def set_ticket(self, ticket_id, field, value, actor):
        if field not in ("priority", "assignee") or not self.db.execute(
                f"UPDATE tickets SET {field} = ?, updated_at = ? WHERE id = ?",
                (value, int(time.time()), ticket_id)).rowcount:
            raise core.UserError("تیکت پیدا نشد.")
        self.audit(actor, f"ticket_{field}", f"{ticket_id}={value}")

    # ---------- اعلان‌ها ----------
    def once(self, key):
        """True فقط بار اول؛ جلوی اعلان تکراری پس از Restart را می‌گیرد."""
        return self.db.execute("INSERT OR IGNORE INTO notices (key, created_at) VALUES (?, ?)",
                               (key, int(time.time()))).rowcount == 1

    # ---------- پیام همگانی ----------
    def audience(self, target, now=None):
        """SQL گیرنده‌ها (bot_id, user_id).
        target: all | active | inactive | new | subs | nosubs | expired | agent | bot:ID | owners | agents (معرف‌ها)
        | subscribers | plan:CODE"""
        kind, _, arg = target.partition(":")
        now = int(now or time.time())
        live = "FROM subscriptions s JOIN plans p ON p.id = s.plan_id WHERE s.status = 'active' AND s.expires_at > ?"
        mine = "s.bot_id = u.bot_id AND s.user_id = u.user_id"
        has = f"EXISTS (SELECT 1 FROM subscriptions s WHERE {mine} AND s.status = 'active' AND s.expires_at > ?)"
        users = "SELECT u.bot_id, u.user_id FROM users u WHERE "
        fixed = {
            "all": (users + "1", ()),
            "active": (users + "u.last_seen > ?", (now - 7 * DAY,)),
            "inactive": (users + "COALESCE(u.last_seen, u.created_at) <= ?", (now - 30 * DAY,)),
            "new": (users + "u.created_at > ?", (now - 7 * DAY,)),
            "subs": (f"SELECT DISTINCT s.bot_id, s.user_id {live}", (now,)),
            "subscribers": (f"SELECT DISTINCT s.bot_id, s.user_id {live}", (now,)),
            "nosubs": (users + f"NOT {has}", (now,)),
            "expired": (users + f"NOT {has} AND EXISTS (SELECT 1 FROM subscriptions s WHERE {mine} "
                        "AND s.expires_at <= ?)", (now, now)),
            "agent": ("SELECT bot_id, user_id FROM agents WHERE status = 'approved'", ()),
            "owners": ("SELECT DISTINCT 0, owner_id FROM bots", ()),
            "agents": ("SELECT DISTINCT bot_id, referrer_id FROM users WHERE referrer_id IS NOT NULL", ()),
        }
        if kind in fixed:
            return fixed[kind]
        if kind == "bot" and arg.isdigit():
            return users + "u.bot_id = ?", (int(arg),)
        if kind == "plan" and arg:
            return f"SELECT DISTINCT s.bot_id, s.user_id {live} AND p.code = ?", (now, arg)
        raise core.UserError("مقصد: all | bot:ID | owners | agents | subscribers | plan:CODE")

    # کاربرانی که دریافت پیام همگانی را خاموش کرده‌اند کنار گذاشته می‌شوند
    _WANTED = ("FROM t WHERE NOT EXISTS (SELECT 1 FROM users WHERE users.bot_id = t.b AND users.user_id = t.u "
               "AND users.notify = 0)")

    def audience_size(self, target):
        sql, args = self.audience(target)
        return self.one(f"WITH t(b, u) AS ({sql}) SELECT COUNT(*) c {self._WANTED}", *args)["c"]

    def create_broadcast(self, target, text, send_at=None, actor=None, media_type=None, button=None):
        sql, args = self.audience(target)
        now = int(time.time())
        with self.tx():
            bid = self.db.execute(
                "INSERT INTO broadcasts (text, send_at, media_type, button_text, button_url, created_by, created_at) "
                "VALUES (?,?,?,?,?,?,?)", (text, send_at or now, media_type, *(button or (None, None)), actor,
                                           now)).lastrowid
            n = self.db.execute(f"INSERT INTO deliveries (broadcast_id, bot_id, user_id) WITH t(b, u) AS ({sql}) "
                                f"SELECT {int(bid)}, b, u {self._WANTED}", args).rowcount
        return bid, n

    def due_deliveries(self, limit=20):
        return self.q("SELECT d.*, b.text, b.media_type, b.button_text, b.button_url FROM deliveries d "
                      "JOIN broadcasts b ON b.id = d.broadcast_id "
                      "WHERE d.status = 'pending' AND b.send_at <= ? LIMIT ?", int(time.time()), limit)

    def mark_delivery(self, row, status, error=None):
        self.db.execute("UPDATE deliveries SET status = ?, error = ? WHERE broadcast_id = ? AND bot_id = ? "
                        "AND user_id = ?", (status, error, row["broadcast_id"], row["bot_id"], row["user_id"]))

    def stop_broadcast(self, broadcast_id, actor):
        """ارسال‌نشده‌ها «cancelled» می‌شوند تا کد نسخه‌ی قبل هم آن‌ها را نفرستد."""
        with self.tx():
            if not self.db.execute("UPDATE deliveries SET status = 'cancelled' WHERE broadcast_id = ? "
                                   "AND status = 'pending'", (broadcast_id,)).rowcount:
                raise core.UserError("چیزی برای توقف نمانده است.")
            self.db.execute("UPDATE broadcasts SET stopped = 1 WHERE id = ?", (broadcast_id,))
            self.audit(actor, "broadcast_stop", broadcast_id)

    def broadcast_counts(self, broadcast_id):
        return {r["status"]: r["c"] for r in self.q(
            "SELECT status, COUNT(*) c FROM deliveries WHERE broadcast_id = ? GROUP BY status", broadcast_id)}

    def finished_broadcasts(self):
        rows = self.q("SELECT b.id, b.created_by, SUM(d.status = 'sent') sent, SUM(d.status = 'failed') failed, "
                      "SUM(d.status = 'cancelled') cancelled FROM broadcasts b "
                      "JOIN deliveries d ON d.broadcast_id = b.id WHERE b.reported = 0 GROUP BY b.id "
                      "HAVING SUM(d.status IN ('pending','sending')) = 0")
        for r in rows:
            self.db.execute("UPDATE broadcasts SET reported = 1 WHERE id = ?", (r["id"],))
        return rows

    def recover_deliveries(self):
        """ارسالی که وسطش سرویس قطع شده معلوم نیست رسیده یا نه؛ دوباره فرستاده نمی‌شود."""
        self.db.execute("UPDATE deliveries SET status = 'failed', error = 'interrupted' WHERE status = 'sending'")

    # ---------- پشتیبان ----------
    def backup(self, directory, keep=3, extra_files=()):
        os.makedirs(directory, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        path = os.path.join(directory, f"sarfix-{stamp}.db")
        copy = sqlite3.connect(path)
        self.db.backup(copy)
        copy.close()
        for f in extra_files:
            if os.path.exists(f):
                shutil.copy2(f, os.path.join(directory, os.path.basename(f) + ".bak"))
        for old in sorted(n for n in os.listdir(directory) if n.startswith("sarfix-"))[:-keep]:
            os.remove(os.path.join(directory, old))
        return path
