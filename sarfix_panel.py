# -*- coding: utf-8 -*-
"""SARFIX — پنل مدیریت (p:): داشبورد، ربات‌ها، کانال‌ها، گزارش‌ها، هزینه‌ها، تنظیمات، منابع و عملیات کاربر.
فقط ربات مادر. مجوز هر دکمه و هر ورودی متنی دوباره در سرور بررسی می‌شود."""
import os, shutil, time
from telegram import InlineKeyboardButton as Btn
from telegram.error import TelegramError

import reader_setup_bot as rs
import sarfix_bots as b
import sarfix_core as core
import sarfix_downloads as dl
import sarfix_finance as fin
import sarfix_settings as conf

show, date, back, nav, number, ask = fin.show, fin.date, fin.back, fin.nav, fin.number, fin.ask
PAGE, DAY, GB = fin.PAGE, fin.DAY, 1024 ** 3
PERIODS = {"1": "امروز", "7": "۷ روز", "30": "۳۰ روز", "365": "۳۶۵ روز"}
REPORTS = {"users": ("👥 کاربران", "reports.view"), "dl": ("📥 دانلود", "reports.view"),
           "fin": ("💰 مالی", "finance.view"), "agents": ("🏢 نمایندگی", "finance.view"),
           "tech": ("🛠 فنی", "reports.view")}
HOME = back("adm:home")


def val(sql, *args):
    return b.STORE.one(sql, *args)[0]


def since_of(days):
    """امروز = از ابتدای روز UTC؛ بقیه = همان تعداد روز گذشته."""
    now = int(time.time())
    return now - now % DAY if days == 1 else now - days * DAY


def files_size():
    return sum(e.stat().st_size for e in os.scandir(b.CFG.files_dir) if e.is_file())


# ---------------- منوی اصلی ----------------
def home_buttons(uid):
    owner = uid == b.rs.OWNER_ID
    may = lambda *ps: any(b.can(uid, p) for p in ps)
    items = [
        (may("reports.view"), "📊 داشبورد", "p:dash"),
        (may("users.view"), "👥 کاربران", "adm:users:all:0"),
        (may("tickets.manage"), "🎫 تیکت‌ها", "ta:home"),
        (may("broadcast.send"), "📢 پیام همگانی", "bc:home"),
        (may("settings.manage"), "🔔 اعلان‌ها", "nt:home"),
        (may("bots.view", "bots.manage"), "🤖 ربات‌ها", "p:bots:0"),
        (may("finance.view", "plans.manage"), "💳 مالی و اشتراک", "fin:home"),
        (may("plans.manage", "agents.manage", "settings.manage", "finance.approve"), "🌱 کد و نمایندگان", "gr:home"),
        (may("downloads.manage"), "📥 دانلودها", "adm:dl:active:0"),
        (owner, "🧩 Readerها", "adm:rd"),
        (may("channels.manage"), "🔐 کانال‌های مجاز", "p:ch:0"),
        (may("reports.view", "finance.view"), "📈 گزارش‌ها", "p:reps"),
        (may("reports.view"), "🚦 منابع و سلامت", "p:res"),
        (may("settings.manage"), "⚙️ تنظیمات", "p:set:0"),
        (owner, "🛡 مدیران و مجوزها", "adm:staff"),
        (may("audit.view"), "🧾 گزارش عملیات", "adm:audit:0"),
        (may("system.backup"), "💾 پشتیبان‌گیری", "p:bk"),
        (True, "📖 دستورهای متنی", "p:help"),
    ]
    buttons = [Btn(title, callback_data=data) for ok, title, data in items if ok]
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


def dashboard(actor):
    today, week, month = since_of(1), since_of(7), since_of(30)
    lines = ["📊 داشبورد",
             f"کاربران: {val('SELECT COUNT(DISTINCT user_id) FROM users')} · تازه امروز: "
             f"{val('SELECT COUNT(*) FROM users WHERE created_at >= ?', today)} · فعال ۷ روز: "
             f"{val('SELECT COUNT(DISTINCT user_id) FROM users WHERE last_seen >= ?', week)}",
             f"ربات‌ها: {val('SELECT COUNT(*) FROM bots WHERE active = 1 AND banned = 0')} فعال از "
             f"{val('SELECT COUNT(*) FROM bots')}",
             f"اشتراک فعال: {val('SELECT COUNT(*) FROM subscriptions WHERE status = ? AND expires_at > ?', 'active', int(time.time()))}",
             f"دانلود امروز: {val('SELECT COUNT(*) FROM jobs WHERE status = ? AND created_at >= ?', 'done', today)} موفق · "
             f"{val('SELECT COUNT(*) FROM jobs WHERE status IN (?, ?) AND created_at >= ?', 'failed', 'interrupted', today)} ناموفق",
             f"در صف و در حال دانلود: {b.STORE.active_jobs()} · فضای آزاد: "
             f"{core.human_bytes(shutil.disk_usage(b.CFG.files_dir).free)}"]
    if b.can(actor, "finance.view"):
        lines.append(f"فروش امروز: {b.money(b.STORE.sales_between(today, 2 ** 40)[1])} · ۳۰ روز: "
                     f"{b.money(b.STORE.sales_between(month, 2 ** 40)[1])}")
        lines.append(f"در انتظار: {val('SELECT COUNT(*) FROM topups WHERE status = ?', 'pending')} واریز · "
                     f"{val('SELECT COUNT(*) FROM withdrawals WHERE status = ?', 'pending')} برداشت")
    if b.can(actor, "tickets.manage"):
        lines.append(f"تیکت باز: {val('SELECT COUNT(*) FROM tickets WHERE status != ?', 'closed')}")
    if b.can(actor, "agents.manage"):
        lines.append(f"درخواست نمایندگی: {val('SELECT COUNT(*) FROM agents WHERE status = ?', 'pending')}")
    return "\n".join(lines), [[Btn("🔄 تازه‌سازی", callback_data="p:dash")], HOME]


# ---------------- ربات‌ها ----------------
def bot_state(row):
    return "مسدود" if row["banned"] else "فعال" if row["active"] else "خاموش"


def bots_view(page):
    total = val("SELECT COUNT(*) FROM bots")
    rows = b.STORE.q("SELECT * FROM bots ORDER BY id DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} @{r['username']} · {bot_state(r)}", callback_data=f"p:bot:{r['id']}")] for r in rows]
    return f"🤖 ربات‌های فرزند: {total}", buttons + nav("p:bots", page, total) + [HOME]


def bot_view(actor, bot_id):
    r = b.STORE.bot(bot_id)
    if not r:
        raise core.UserError("ربات پیدا نشد.")
    st = b.STORE.bot_stats(bot_id)
    text = (f"🤖 #{bot_id} @{r['username']} — {bot_state(r)}\nمالک: {r['owner_id']} · ساخت: {date(r['created_at'])}\n"
            f"در حال اجرا: {'بله' if bot_id in b.CHILDREN else 'خیر'}\nکاربران: {st['users']} · دانلود: "
            f"{st['downloads']} · مصرف: {core.human_bytes(st['bytes'])}")
    if b.can(actor, "finance.view"):
        text += f"\nفروش: {b.money(st['sales'])}"
    buttons = []
    if b.can(actor, "bots.manage"):
        buttons.append([Btn("رفع مسدودی" if r["banned"] else "⛔ مسدودکردن",
                            callback_data=f"p:ban:{bot_id}:{int(not r['banned'])}")])
    return text, buttons + [back("p:bots:0")]


# ---------------- کانال‌ها ----------------
def channels_view(page):
    total = val("SELECT COUNT(*) FROM grants")
    rows = b.STORE.q("SELECT * FROM grants ORDER BY created_at DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    lines = [f"{g['chat_id']} · ربات {'همه' if g['bot_id'] == -1 else g['bot_id']} · {date(g['created_at'])}"
             for g in rows]
    buttons = [[Btn(f"🗑 {g['chat_id']}", callback_data=f"p:chdel:{g['chat_id']}")] for g in rows]
    buttons += nav("p:ch", page, total) + [[Btn("➕ افزودن کانال", callback_data="p:chadd")], HOME]
    return f"🔐 کانال‌های مجاز: {total}\n" + "\n".join(lines), buttons


# ---------------- گزارش‌ها ----------------
def reports_menu(actor):
    rows = [[Btn(title, callback_data=f"p:rep:{k}:30")] for k, (title, need) in REPORTS.items() if b.can(actor, need)]
    return "📈 گزارش‌ها", rows + [HOME]


def report_users(since):
    total = val("SELECT COUNT(DISTINCT user_id) FROM users")
    buyers = val("SELECT COUNT(DISTINCT user_id) FROM purchases WHERE status = 'paid'")
    return [f"کاربران تازه: {val('SELECT COUNT(*) FROM users WHERE created_at >= ?', since)}",
            f"کاربران فعال: {val('SELECT COUNT(DISTINCT user_id) FROM users WHERE last_seen >= ?', since)}",
            "بازگشتی (عضو قبلی و فعال در بازه): "
            f"{val('SELECT COUNT(DISTINCT user_id) FROM users WHERE last_seen >= ? AND created_at < ?', since, since)}",
            f"تبدیل به خریدار (کل): {buyers} از {total} ({buyers * 100 // total if total else 0}٪)"]


def report_downloads(since):
    r = b.STORE.one("SELECT COUNT(*) c, COALESCE(SUM(status = 'done'),0) ok, "
                    "COALESCE(SUM(status IN ('failed','interrupted')),0) bad, COALESCE(SUM(bytes),0) s, "
                    "AVG(CASE WHEN status = 'done' THEN finished_at - started_at END) t "
                    "FROM jobs WHERE created_at >= ?", since)
    lines = [f"تعداد: {r['c']} · موفق: {r['ok']} · ناموفق: {r['bad']}", f"حجم: {core.human_bytes(r['s'])}",
             f"میانگین زمان موفق: " + ("—" if r["t"] is None else f"{r['t']:.0f} ثانیه")]
    top = b.STORE.q("SELECT user_id, SUM(bytes) s FROM jobs WHERE created_at >= ? GROUP BY user_id "
                    "HAVING s > 0 ORDER BY s DESC LIMIT 5", since)
    lines += ["پرمصرف‌ها:"] + [f"  {x['user_id']} · {core.human_bytes(x['s'])}" for x in top]
    top = b.STORE.q("SELECT chat, COUNT(*) c FROM jobs WHERE created_at >= ? AND chat IS NOT NULL "
                    "AND COALESCE(private, 0) = 0 GROUP BY chat ORDER BY c DESC LIMIT 5", since)
    return lines + ["منابع عمومی پرتکرار:"] + [f"  {x['chat']} · {x['c']}" for x in top]


def report_finance(since):
    n, sales, rn, refunds = b.STORE.sales_between(since, 2 ** 40)
    commission = val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE account = 'earnings' AND created_at >= ? "
                     "AND (kind LIKE 'referral%' OR kind = 'markup' OR (kind = 'refund' AND related_id IN "
                     "(SELECT id FROM ledger WHERE kind LIKE 'referral%' OR kind = 'markup')))", since)
    spent = val("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE deleted = 0 AND created_at >= ?", since)
    lines = [f"فروش: {n} · {b.money(sales)}", f"بازپرداخت: {rn} · {b.money(refunds)}",
             f"پورسانت و سهم ربات‌ها: {b.money(commission)}",
             "واریز تأییدشده: " + b.money(val("SELECT COALESCE(SUM(amount),0) FROM topups WHERE status = 'approved' "
                                              "AND decided_at >= ?", since)),
             f"هزینه‌های ثبت‌شده: {b.money(spent)}",
             f"سود تخمینی: {b.money(sales - refunds - commission - spent)}", "فروش پلن‌ها:"]
    rows = b.STORE.q("SELECT p.title, COUNT(*) c, SUM(x.price) s FROM purchases x JOIN plans p ON p.id = x.plan_id "
                     "WHERE x.status = 'paid' AND x.created_at >= ? GROUP BY p.id ORDER BY s DESC LIMIT 10", since)
    return lines + [f"  {r['title']}: {r['c']} · {b.money(r['s'])}" for r in rows]


def report_agents(since):
    rows = b.STORE.q("SELECT * FROM agents WHERE status = 'approved' ORDER BY requested_at DESC LIMIT 15")
    lines = []
    for r in rows:
        s = b.STORE.referral_stats(r["bot_id"], r["user_id"], since)
        lines.append(f"{r['user_id']} (ربات {r['bot_id']}): کاربر {s['invited']} · فروش {b.money(s['sales'])} · "
                     f"پورسانت {b.money(s['commission'])} · برداشت {b.money(s['paid'])}")
    return lines or ["نماینده‌ی فعالی نیست."]


def report_tech(since):
    errors = b.STORE.q("SELECT error, COUNT(*) c FROM jobs WHERE error IS NOT NULL AND created_at >= ? "
                       "GROUP BY error ORDER BY c DESC LIMIT 6", since)
    lines = [f"در صف و در حال دانلود: {b.STORE.active_jobs()}",
             f"ربات‌های در حال اجرا: {len(b.CHILDREN)}", "خطاهای دانلود:"]
    lines += [f"  {(r['error'] or '')[:60]} × {r['c']}" for r in errors] or ["  موردی نیست."]
    lines.append("Readerها:")
    for label in rs.load():
        row = b.STORE.reader_state(label)
        lines.append(f"  {label}: {'غیرفعال' if row and row['disabled'] else 'فعال'}"
                     + (f" · آخرین خطا {row['last_error']}" if row and row["last_error"] else ""))
    return lines


def report_view(actor, kind, days):
    title, need = REPORTS[kind]
    if str(days) not in PERIODS or not b.can(actor, need):
        raise core.UserError("گزارش در دسترس نیست.")
    build = {"users": report_users, "dl": report_downloads, "fin": report_finance, "agents": report_agents,
             "tech": report_tech}[kind]
    buttons = [[Btn(("• " if k == str(days) else "") + t, callback_data=f"p:rep:{kind}:{k}")
                for k, t in PERIODS.items()]]
    if kind == "fin":
        buttons.append([Btn("🧮 هزینه‌ها", callback_data="p:ex:0")])
    return f"{title} — {PERIODS[str(days)]}\n" + "\n".join(build(since_of(int(days)))), buttons + [back("p:reps")]


def expenses_view(actor, page):
    total = val("SELECT COUNT(*) FROM expenses WHERE deleted = 0")
    rows = b.STORE.q("SELECT * FROM expenses WHERE deleted = 0 ORDER BY id DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    lines = [f"#{r['id']} · {date(r['created_at'])} · {b.money(r['amount'])} · {r['title']}" for r in rows]
    buttons = []
    if b.can(actor, "finance.approve"):
        buttons = [[Btn(f"🗑 حذف #{r['id']}", callback_data=f"p:exdel:{r['id']}")] for r in rows]
        buttons.append([Btn("➕ ثبت هزینه", callback_data="p:exadd")])
    return f"🧮 هزینه‌ها: {total}\n" + "\n".join(lines), buttons + nav("p:ex", page, total) + [back("p:rep:fin:30")]


# ---------------- منابع، تنظیمات، پشتیبان ----------------
def resources_view():
    disk = shutil.disk_usage(b.CFG.files_dir)
    try:
        with open("/proc/self/status") as f:
            memory = next(int(line.split()[1]) * 1024 for line in f if line.startswith("VmRSS:"))
    except (OSError, StopIteration):
        memory = None
    try:
        latest = max(os.path.getmtime(os.path.join(b.BACKUP_DIR, n))
                     for n in os.listdir(b.BACKUP_DIR) if n.startswith("sarfix-"))
    except (OSError, ValueError):
        latest = None
    path = b.STORE.one("PRAGMA database_list")["file"]
    lines = ["🚦 منابع و سلامت",
             f"دیسک آزاد: {core.human_bytes(disk.free)} از {core.human_bytes(disk.total)}",
             f"فایل‌های دانلود: {core.human_bytes(files_size())}",
             f"دیتابیس: {core.human_bytes(os.path.getsize(path)) if path else '—'} · سلامت: "
             f"{b.STORE.one('PRAGMA quick_check')[0]}",
             f"حافظه‌ی برنامه: {core.human_bytes(memory) if memory else '—'}",
             f"دانلود جاری و صف: {b.STORE.active_jobs()} از {b.STORE.setting('max_queue_jobs')}",
             f"ربات‌های در حال اجرا: {len(b.CHILDREN)} · Readerها: {len(rs.load())}",
             f"پیام در صف ارسال: {val('SELECT COUNT(*) FROM deliveries WHERE status = ?', 'pending')}",
             "آخرین پشتیبان: " + (time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(latest)) if latest else "—")]
    return "\n".join(lines), [[Btn("🔄 تازه‌سازی", callback_data="p:res")], HOME]


def settings_view(page):
    keys = list(conf.SPECS)
    lines, buttons = ["⚙️ تنظیمات (خالی = پیش‌فرض)"], []
    for key in keys[page * PAGE:(page + 1) * PAGE]:
        lines.append(f"{key} = {(b.STORE.setting(key) or '—')[:100]}\n  {conf.SPECS[key].description}")
        buttons.append(Btn(f"✏️ {key}", callback_data=f"p:sv:{key}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + nav("p:set", page, len(keys))
    return "\n".join(lines), rows + [[Btn("🧾 تاریخچه‌ی تغییرات", callback_data="p:slog")], HOME]


def may_set(actor, key):
    if key not in conf.SPECS:
        raise core.UserError("تنظیم ناشناخته")
    if key == "payment_info" and actor != b.rs.OWNER_ID:  # مقصد پول کاربران
        raise core.UserError("راهنمای واریز را فقط مالک تغییر می‌دهد.")


def settings_log():
    rows = b.STORE.q("SELECT * FROM settings_log ORDER BY id DESC LIMIT 15")
    return "\n".join(f"{date(r['created_at'])} · {r['key']}: {(r['old_value'] or 'پیش‌فرض')[:40]} ← "
                     f"{(r['new_value'] or 'پیش‌فرض')[:40]} · {r['actor']}" for r in rows) or "تغییری ثبت نشده.", \
        [back("p:set:0")]


# ---------------- عملیات روی کاربر و اشتراک ----------------
def profile_back(bot_id, uid):
    return back(f"adm:u:{bot_id}:{uid}", "↩️ پروفایل")


def user_downloads(bot_id, uid, page):
    rows, total = b.STORE.jobs_page("bot_id = ? AND user_id = ?", (bot_id, uid), page, PAGE)
    lines = [dl.job_line(j)[:80] for j in rows]
    return (f"📥 دانلودهای {uid}: {total}\n" + "\n".join(lines),
            nav(f"p:ud:{bot_id}:{uid}", page, total) + [profile_back(bot_id, uid)])


def user_activity(bot_id, uid):
    events = [(r["created_at"], f"دانلود #{r['id']} · {r['status']}") for r in b.STORE.q(
        "SELECT * FROM jobs WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 8", bot_id, uid)]
    events += [(r["created_at"], f"خرید #{r['id']} · {fin.STATUS[r['status']]}") for r in b.STORE.q(
        "SELECT * FROM purchases WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 8", bot_id, uid)]
    events += [(r["created_at"], f"واریز #{r['id']} · {fin.STATUS[r['status']]}") for r in b.STORE.q(
        "SELECT * FROM topups WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 8", bot_id, uid)]
    u = b.STORE.user(bot_id, uid)
    lines = [f"{date(t)} · {line}" for t, line in sorted(events, reverse=True)[:15]]
    return (f"📜 فعالیت {uid}\nآخرین حضور: {date(u and u['last_seen'])}\n" + ("\n".join(lines) or "موردی نیست."),
            [profile_back(bot_id, uid)])


def plan_choices(sub_id):
    s = sub_row(sub_id)
    rows = [[Btn(p["title"], callback_data=f"p:cp:{sub_id}:{p['id']}")]
            for p in b.STORE.sellable_plans() if p["id"] != s["plan_id"]]
    return ("🔄 پلن تازه را انتخاب کن. پولی جابه‌جا نمی‌شود؛ تاریخ پایان و مصرف می‌ماند.",
            rows + [back(f"fin:s:{sub_id}")])


def sub_row(sub_id):
    s = b.STORE.one("SELECT * FROM subscriptions WHERE id = ?", sub_id)
    if not s or s["status"] != "active":
        raise core.UserError("اشتراک فعالی با این شماره نیست.")
    return s


# مجوز لازم هر دکمه؛ مقدار تاپل یعنی «یکی از این‌ها»
NEEDS = {"dash": "reports.view", "bots": ("bots.view", "bots.manage"), "bot": ("bots.view", "bots.manage"),
         "ban": "bots.manage", "bany": "bots.manage",
         "ch": "channels.manage", "chadd": "channels.manage", "chdel": "channels.manage", "chdely": "channels.manage",
         "reps": ("reports.view", "finance.view"), "rep": ("reports.view", "finance.view"),
         "ex": "finance.view", "exadd": "finance.approve", "exdel": "finance.approve", "exdely": "finance.approve",
         "res": "reports.view", "set": "settings.manage", "sv": "settings.manage", "slog": "settings.manage",
         "bk": "system.backup", "bky": "system.backup", "find": "users.view", "job": "downloads.manage", "ud": "users.view",
         "act": "users.view", "note": "users.note", "msg": "broadcast.send",
         "q": "plans.manage", "cpl": "plans.manage", "cp": "plans.manage", "cpy": "plans.manage"}


@b.need()
async def on_panel(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    needs = NEEDS.get(action, ())
    needs = (needs,) if isinstance(needs, str) else needs
    if action != "help" and not any(b.can(actor, p) for p in needs):
        return await q.answer("مجوز این کار را نداری.", show_alert=True)
    try:
        if action == "help":
            lines = [text for permission, text in b.ADMIN_HELP if b.can(actor, permission)]
            view = ("📖 دستورهای متنی\n" + "\n".join(lines), [HOME])
        elif action == "dash":
            view = dashboard(actor)
        elif action == "bots":
            view = bots_view(max(0, int(args[0])))
        elif action == "bot":
            view = bot_view(actor, int(args[0]))
        elif action == "ban":
            bot_view(actor, int(args[0]))
            view = (f"ربات #{int(args[0])} {'مسدود' if args[1] == '1' else 'آزاد'} شود؟",
                    [[Btn("بله", callback_data=f"p:bany:{args[0]}:{args[1]}")], back(f"p:bot:{args[0]}")])
        elif action == "bany":
            bot_id, value = int(args[0]), int(args[1] == "1")
            bot_view(actor, bot_id)
            await q.answer()
            await b.set_ban(actor, bot_id, value)
            view = bot_view(actor, bot_id)
        elif action == "ch":
            view = channels_view(max(0, int(args[0])))
        elif action == "chadd":
            return await ask(update, ctx, ("p_ch",), "لینک یا شناسه‌ی کانال و در صورت نیاز شماره‌ی ربات را بفرست.\n"
                             "فقط کانالی که صاحبش اجازه‌ی استفاده‌ی مشترک داده.", "p:ch:0")
        elif action == "chdel":
            view = (f"مجوز کانال {int(args[0])} برداشته شود؟ لینک‌های دیگران باطل می‌شوند.",
                    [[Btn("بله، برداشته شود", callback_data=f"p:chdely:{args[0]}")], back("p:ch:0")])
        elif action == "chdely":
            b.STORE.ungrant(int(args[0]), actor, keep_user=b.rs.OWNER_ID)
            view = channels_view(0)
        elif action == "reps":
            view = reports_menu(actor)
        elif action == "rep":
            view = report_view(actor, args[0], int(args[1]))
        elif action == "ex":
            view = expenses_view(actor, max(0, int(args[0])))
        elif action == "exadd":
            return await ask(update, ctx, ("p_ex",), "مبلغ و عنوان هزینه را بفرست. مثال: 500000 هزینه سرور", "p:ex:0")
        elif action == "exdel":
            view = (f"هزینه #{int(args[0])} حذف شود؟",
                    [[Btn("بله، حذف شود", callback_data=f"p:exdely:{args[0]}")], back("p:ex:0")])
        elif action == "exdely":
            b.STORE.delete_expense(int(args[0]), actor)
            view = expenses_view(actor, 0)
        elif action == "res":
            view = resources_view()
        elif action == "set":
            view = settings_view(max(0, int(args[0])))
        elif action == "sv":
            may_set(actor, args[0])
            return await ask(update, ctx, ("p_set", args[0]),
                             f"{conf.SPECS[args[0]].description}\nمقدار تازه (- یعنی پیش‌فرض):", "p:set:0")
        elif action == "slog":
            view = settings_log()
        elif action == "bk":
            view = ("از دیتابیس و Readerها پشتیبان گرفته شود؟",
                    [[Btn("بله", callback_data="p:bky")], HOME])
        elif action == "bky":
            name = os.path.basename(b.backup())
            b.STORE.audit(actor, "backup", name)
            view = (f"✅ {name}", [HOME])
        elif action == "find":
            return await ask(update, ctx, ("p_find",), "شناسه‌ی عددی یا @نام کاربر را بفرست.", "adm:users:all:0")
        elif action == "job":
            return await ask(update, ctx, ("p_job",), "شماره‌ی Job را بفرست.", "adm:dl:active:0")
        elif action == "ud":
            view = user_downloads(int(args[0]), int(args[1]), max(0, int(args[2])))
        elif action == "act":
            view = user_activity(int(args[0]), int(args[1]))
        elif action in ("note", "msg"):
            title = "یادداشت (- یعنی پاک شود)" if action == "note" else "متن پیام به کاربر"
            return await ask(update, ctx, (f"p_{action}", int(args[0]), int(args[1])), f"{title} را بفرست.",
                             f"adm:u:{int(args[0])}:{int(args[1])}")
        elif action == "q":
            sub_row(int(args[0]))
            return await ask(update, ctx, ("p_quota", int(args[0])),
                             "چند گیگابایت به حجم اضافه شود؟ منفی یعنی کم شود.", f"fin:s:{int(args[0])}")
        elif action == "cpl":
            view = plan_choices(int(args[0]))
        elif action == "cp":
            sub_row(int(args[0]))
            plan = b.STORE.plan(int(args[1]))
            view = (f"پلن اشتراک #{int(args[0])} به «{plan['title']}» تغییر کند؟",
                    [[Btn("بله، تغییر کند", callback_data=f"p:cpy:{args[0]}:{args[1]}")], back(f"fin:s:{args[0]}")])
        else:  # cpy
            b.STORE.change_plan(int(args[0]), int(args[1]), actor)
            view = fin.sub_view(int(args[0]))
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


INPUT_NEEDS = {"p_ch": "channels.manage", "p_ex": "finance.approve", "p_set": "settings.manage",
               "p_find": "users.view", "p_job": "downloads.manage", "p_note": "users.note", "p_msg": "broadcast.send", "p_quota": "plans.manage"}


async def on_input(update, ctx, state):
    """از on_link صدا زده می‌شود. خطا = همان سؤال باز می‌ماند."""
    kind, text = state[0], update.message.text.strip()
    uid = update.effective_user.id
    if b.tenant(ctx) != 0 or not b.can(uid, INPUT_NEEDS[kind]):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        if kind == "p_ch":
            parts = text.split()
            try:
                chat = b.chat_id_of(parts[0])
                bot_id = int(parts[1]) if len(parts) > 1 else -1
            except (ValueError, IndexError):
                raise core.UserError("لینک خصوصی یا شناسه‌ی عددی کانال را بفرست.")
            if bot_id not in (-1, 0) and not b.STORE.bot(bot_id):
                raise core.UserError("ربات پیدا نشد.")
            b.STORE.grant(chat, bot_id, uid)
            view = channels_view(0)
        elif kind == "p_ex":
            amount, _, title = text.partition(" ")
            b.STORE.add_expense(title, number(amount), uid)
            view = expenses_view(uid, 0)
        elif kind == "p_set":
            may_set(uid, state[1])
            b.STORE.set_setting(state[1], "" if text == "-" else text, uid)
            b.STORE.audit(uid, "set", state[1])
            view = settings_view(list(conf.SPECS).index(state[1]) // PAGE)
        elif kind == "p_find":
            from sarfix_users import user_button
            rows = b.STORE.find_users(text)
            view = (f"نتیجه: {len(rows)}" if rows else "کاربری پیدا نشد.",
                    [[user_button(u)] for u in rows] + [back("adm:users:all:0")])
        elif kind == "p_job":
            view = dl.admin_job(number(text.lstrip("#")))
        elif kind == "p_note":
            b.STORE.set_note(state[1], state[2], "" if text == "-" else text, uid)
            view = ("✅ یادداشت ذخیره شد.", [profile_back(state[1], state[2])])
        elif kind == "p_msg":
            application = b.CHILDREN.get(state[1])
            if not b.STORE.user(state[1], state[2]) or not application:
                raise core.UserError("کاربر پیدا نشد یا ربات خاموش است.")
            try:
                await application.bot.send_message(state[2], f"📨 پیام مدیریت:\n{text[:3500]}")
                result = "✅ پیام فرستاده شد."
            except TelegramError:
                result = "❌ ارسال نشد (شاید کاربر ربات را بسته)."
            b.STORE.audit(uid, "message", f"{state[1]}:{state[2]}")
            view = (result, [profile_back(state[1], state[2])])
        else:  # p_quota
            b.STORE.add_quota(state[1], number(text), uid)
            view = fin.sub_view(state[1])
        await show(update, *view)
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
