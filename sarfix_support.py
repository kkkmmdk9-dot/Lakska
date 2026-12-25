# -*- coding: utf-8 -*-
"""SARFIX — تیکت پشتیبانی: صفحه‌های کاربر (tk:) و پنل پشتیبانی (ta:، فقط ربات مادر).
کاربر فقط تیکت خودش را (در همان ربات) می‌بیند و یادداشت داخلی هرگز به او نشان داده نمی‌شود.
هر دکمه و ورودی مالکیت یا مجوز را دوباره در سرور بررسی می‌کند."""
import time
from telegram import InlineKeyboardButton as Btn, InputFile
from telegram.error import TelegramError

import sarfix_bots as b
import sarfix_core as core
import sarfix_finance as fin
import sarfix_platform as platform

show, date, back, nav, ask = fin.show, fin.date, fin.back, fin.nav, fin.ask
PAGE = fin.PAGE
CATEGORIES = platform.TICKET_CATEGORIES
STATUS = {"new": "🆕 تازه", "waiting": "⏳ منتظر پاسخ پشتیبانی", "answered": "✅ پاسخ داده شد", "closed": "🔒 بسته"}
USER_LISTS = {"all": ("تیکت‌های من", "1"), "open": ("باز", "status != 'closed'"), "closed": ("بسته", "status = 'closed'")}
STAFF_LISTS = {"new": ("جدید", "status = 'new'"), "open": ("باز", "status != 'closed'"),
               "waiting": ("منتظر پاسخ", "status IN ('new','waiting')"), "high": ("اولویت بالا",
               "priority = 1 AND status != 'closed'"), "closed": ("بسته", "status = 'closed'")}
MAX_FILE = 10 * 1024 ** 2
MEDIA = {"photo": "🖼 عکس", "video": "🎬 ویدئو", "document": "📎 فایل"}


# ---------------- پیوست ----------------
def media_of(message):
    """(نوع، file_id) یا None؛ حجم بیش از سقف رد می‌شود (انتقال بین ربات‌ها دانلود و بارگذاری دوباره است)."""
    kind, item = (("photo", message.photo[-1]) if message.photo else ("video", message.video) if message.video
                  else ("document", message.document) if message.document else (None, None))
    if not item:
        return None
    if (item.file_size or 0) > MAX_FILE:
        raise core.UserError("حجم پیوست بیشتر از ۱۰ مگابایت است.")
    return kind, item.file_id


async def send_file(bot, chat_id, m):
    """file_id فقط برای همان رباتی معتبر است که فایل را گرفته؛ برای ربات دیگر دوباره بارگذاری می‌شود."""
    source = b.CHILDREN.get(m["file_bot"])
    if not source:
        raise core.UserError("رباتی که پیوست را گرفته خاموش است.")
    item = m["file_id"]
    if source.bot.token != bot.token:
        data = bytes(await (await source.bot.get_file(item)).download_as_bytearray())
        name = {"photo": "photo.jpg", "video": "video.mp4", "document": "attachment"}[m["media_type"]]
        item = InputFile(data, filename=name)
    await getattr(bot, f"send_{m['media_type']}")(chat_id, item, caption=f"پیوست تیکت #{m['ticket_id']}")


# ---------------- نما ----------------
def row_label(t, staff):
    mark = "❗️" if t["priority"] else ""
    who = f" · {t['user_id']}" if staff else ""
    return f"{mark}#{t['id']} {CATEGORIES[t['category']]} · {STATUS[t['status']]}{who}"


def thread(t, staff, page):
    rows, total = b.STORE.ticket_messages(t["id"], internal=staff, page=page)
    lines, files = [], []
    for m in rows:
        who = "🔒 یادداشت داخلی" if m["internal"] else "پشتیبانی" if m["staff"] else ("کاربر" if staff else "تو")
        extra = f" [{MEDIA[m['media_type']]}]" if m["media_type"] else ""
        stamp = time.strftime("%m-%d %H:%M", time.gmtime(m["created_at"]))
        lines.append(f"— {who} · {stamp} UTC{extra}\n{m['text'][:450]}")
        if m["media_type"]:
            files.append(m["id"])
    older = []
    prefix = f"{'ta' if staff else 'tk'}:v:{t['id']}"
    if (page + 1) * 6 < total:
        older.append(Btn("◀️ پیام‌های قدیمی‌تر", callback_data=f"{prefix}:{page + 1}"))
    if page:
        older.append(Btn("پیام‌های تازه‌تر ▶️", callback_data=f"{prefix}:{page - 1}"))
    buttons = [[Btn(f"⬇️ پیوست {i + 1}", callback_data=f"{'ta' if staff else 'tk'}:f:{mid}")
                for i, mid in enumerate(files)][n:n + 3] for n in range(0, len(files), 3)]
    return "\n".join(lines), buttons + ([older] if older else [])


def home_view(bot_id, uid):
    info = b.STORE.setting("support")
    buttons = [[Btn("➕ ثبت تیکت", callback_data="tk:new")],
               [Btn("📋 تیکت‌های من", callback_data="tk:l:all:0")],
               [Btn("📂 باز", callback_data="tk:l:open:0"), Btn("🔒 بسته‌شده", callback_data="tk:l:closed:0")]]
    return "🆘 پشتیبانی" + (f"\n{info}" if info else ""), buttons


def list_view(where, args, kind, page, staff):
    total = b.STORE.one(f"SELECT COUNT(*) c FROM tickets WHERE {where}", *args)["c"]
    rows = b.STORE.q(f"SELECT * FROM tickets WHERE {where} ORDER BY priority DESC, updated_at DESC, id DESC "
                     "LIMIT ? OFFSET ?", *args, PAGE, page * PAGE)
    prefix = "ta" if staff else "tk"
    title = (STAFF_LISTS if staff else USER_LISTS)[kind][0]
    buttons = [[Btn(row_label(t, staff)[:60], callback_data=f"{prefix}:v:{t['id']}:0")] for t in rows]
    return (f"🎫 {title}: {total}", buttons + nav(f"{prefix}:l:{kind}", page, total)
            + [back("ta:home" if staff else "tk:home")])


def user_list(bot_id, uid, kind, page):
    return list_view(f"bot_id = ? AND user_id = ? AND {USER_LISTS[kind][1]}", (bot_id, uid), kind, page, False)


def own_ticket(bot_id, uid, ticket_id):
    t = b.STORE.ticket(ticket_id)
    if not t or (t["bot_id"], t["user_id"]) != (bot_id, uid):
        raise core.UserError("تیکت پیدا نشد.")
    return t


def user_view(t, page=0):
    body, buttons = thread(t, False, page)
    text = (f"🎫 تیکت #{t['id']} · {CATEGORIES[t['category']]}\n{STATUS[t['status']]}\n"
            f"ثبت: {date(t['created_at'])} · آخرین تغییر: {date(t['updated_at'])}\n\n{body}")
    if t["status"] != "closed":
        buttons.append([Btn("✍️ ارسال پیام", callback_data=f"tk:r:{t['id']}"),
                        Btn("🔒 بستن تیکت", callback_data=f"tk:c:{t['id']}")])
    return text, buttons + [back("tk:l:all:0")]


def staff_home():
    counts = {k: b.STORE.one(f"SELECT COUNT(*) c FROM tickets WHERE {w}")["c"] for k, (_, w) in STAFF_LISTS.items()}
    buttons = [Btn(f"{title} ({counts[k]})", callback_data=f"ta:l:{k}:0") for k, (title, _) in STAFF_LISTS.items()]
    return "🎫 پنل پشتیبانی", [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [
        [Btn("🔎 جستجو", callback_data="ta:find")], back("adm:home")]


def staff_view(actor, ticket_id, page=0):
    t = b.STORE.ticket(ticket_id)
    if not t:
        raise core.UserError("تیکت پیدا نشد.")
    body, buttons = thread(t, True, page)
    u = b.STORE.user(t["bot_id"], t["user_id"])
    name = (u and (u["username"] and "@" + u["username"] or u["first_name"])) or ""
    text = (f"🎫 تیکت #{t['id']} · {CATEGORIES[t['category']]}\n{STATUS[t['status']]} · اولویت "
            f"{'بالا' if t['priority'] else 'عادی'}\nکاربر: {t['user_id']} {name} · ربات {t['bot_id']}\n"
            f"مسئول: {t['assignee'] or '—'}\nثبت: {date(t['created_at'])} · آخرین تغییر: {date(t['updated_at'])}\n\n{body}")
    tid = t["id"]
    if t["status"] == "closed":
        buttons.append([Btn("🔓 بازگشایی", callback_data=f"ta:o:{tid}")])
    else:
        buttons.append([Btn("✍️ پاسخ", callback_data=f"ta:r:{tid}"), Btn("🔒 بستن", callback_data=f"ta:c:{tid}")])
    buttons.append([Btn("📝 یادداشت داخلی", callback_data=f"ta:n:{tid}"),
                    Btn("اولویت عادی" if t["priority"] else "❗️ اولویت بالا",
                        callback_data=f"ta:p:{tid}:{int(not t['priority'])}")])
    row = [Btn("👮 ارجاع", callback_data=f"ta:as:{tid}")]
    if b.can(actor, "users.view") and u:
        row.append(Btn("👤 کاربر", callback_data=f"adm:u:{t['bot_id']}:{t['user_id']}"))
    return text, buttons + [row, back("ta:home")]


def handlers_of_tickets():
    ids = [b.rs.OWNER_ID] + [r["user_id"] for r in b.STORE.q("SELECT user_id FROM admins")]
    return [i for i in ids if b.can(i, "tickets.manage")]


async def alert_staff(t, text):
    """به مسئول تیکت، و اگر ندارد به همه‌ی پشتیبان‌ها."""
    if not b.enabled("ticket_new"):
        return
    staff = handlers_of_tickets()
    for uid in [t["assignee"]] if t["assignee"] in staff else staff:
        await b.notify(0, uid, f"🎫 {text}\nپنل: /admin ← تیکت‌ها")


# ---------------- دکمه‌ها ----------------
async def deliver_file(update, ctx, message_id, staff):
    q = update.callback_query
    m = b.STORE.one("SELECT * FROM ticket_messages WHERE id = ?", message_id)
    t = m and b.STORE.ticket(m["ticket_id"])
    mine = t and (t["bot_id"], t["user_id"]) == (b.tenant(ctx), update.effective_user.id)
    if not m or not m["media_type"] or not (staff or (mine and not m["internal"])):
        return await q.answer("پیوست پیدا نشد.", show_alert=True)
    await q.answer()
    try:
        await send_file(ctx.bot, update.effective_user.id, m)
    except TelegramError:
        raise core.UserError("ارسال پیوست ممکن نشد.")


@b.handler
async def support_cmd(update, ctx):
    await show(update, *home_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def on_user(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    try:
        if action == "new":
            items = [Btn(title, callback_data=f"tk:cat:{k}") for k, title in CATEGORIES.items()]
            view = ("موضوع تیکت را انتخاب کن:", [items[i:i + 2] for i in range(0, len(items), 2)] + [back("tk:home")])
        elif action == "cat":
            if args[0] not in CATEGORIES:
                raise core.UserError("دسته‌بندی نامعتبر است.")
            return await ask(update, ctx, ("t_new", args[0]),
                             "مشکل را بنویس؛ می‌توانی عکس، ویدئو یا فایل (تا ۱۰ مگابایت) با توضیح بفرستی.", "tk:home")
        elif action == "l":
            view = user_list(bot_id, uid, args[0], max(0, int(args[1])))
        elif action == "v":
            view = user_view(own_ticket(bot_id, uid, int(args[0])), max(0, int(args[1])))
        elif action == "r":
            t = own_ticket(bot_id, uid, int(args[0]))
            return await ask(update, ctx, ("t_reply", t["id"]), "پیامت را بفرست (متن یا پیوست).", f"tk:v:{t['id']}:0")
        elif action == "c":
            t = own_ticket(bot_id, uid, int(args[0]))
            view = (f"تیکت #{t['id']} بسته شود؟", [[Btn("بله، بسته شود", callback_data=f"tk:cy:{t['id']}")],
                                                  back(f"tk:v:{t['id']}:0")])
        elif action == "cy":
            t = own_ticket(bot_id, uid, int(args[0]))
            b.STORE.close_ticket(t["id"])
            view = user_view(b.STORE.ticket(t["id"]))
        elif action == "f":
            return await deliver_file(update, ctx, int(args[0]), False)
        else:
            view = home_view(bot_id, uid)
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


@b.need("tickets.manage")
async def on_staff(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    try:
        if action == "l":
            view = list_view(STAFF_LISTS[args[0]][1], (), args[0], max(0, int(args[1])), True)
        elif action == "v":
            view = staff_view(actor, int(args[0]), max(0, int(args[1])))
        elif action == "f":
            return await deliver_file(update, ctx, int(args[0]), True)
        elif action == "find":
            return await ask(update, ctx, ("t_find",), "شماره‌ی تیکت (با #) یا شناسه‌ی عددی کاربر را بفرست.", "ta:home")
        elif action in ("r", "n"):
            staff_view(actor, int(args[0]))
            prompt = "پاسخ را بفرست (متن یا پیوست)." if action == "r" else "یادداشت داخلی را بفرست؛ کاربر نمی‌بیند."
            return await ask(update, ctx, ("t_staff" if action == "r" else "t_note", int(args[0])), prompt,
                             f"ta:v:{int(args[0])}:0")
        elif action == "c":
            view = (f"تیکت #{int(args[0])} بسته شود؟", [[Btn("بله، بسته شود", callback_data=f"ta:cy:{int(args[0])}")],
                                                       back(f"ta:v:{int(args[0])}:0")])
        elif action == "cy":
            tid = int(args[0])
            b.STORE.close_ticket(tid)
            b.STORE.audit(actor, "ticket_close", tid)
            t = b.STORE.ticket(tid)
            await b.alert("ticket_reply", t["bot_id"], t["user_id"], f"🔒 تیکت #{tid} توسط پشتیبانی بسته شد.")
            view = staff_view(actor, tid)
        elif action == "o":
            b.STORE.reopen_ticket(int(args[0]))
            b.STORE.audit(actor, "ticket_reopen", args[0])
            view = staff_view(actor, int(args[0]))
        elif action == "p":
            b.STORE.set_ticket(int(args[0]), "priority", int(args[1] == "1"), actor)
            view = staff_view(actor, int(args[0]))
        elif action == "as":
            staff_view(actor, int(args[0]))
            buttons = [[Btn(f"{uid}" + (" (مالک)" if uid == b.rs.OWNER_ID else ""),
                            callback_data=f"ta:asy:{int(args[0])}:{uid}")] for uid in handlers_of_tickets()]
            view = (f"تیکت #{int(args[0])} به چه کسی ارجاع شود؟", buttons + [back(f"ta:v:{int(args[0])}:0")])
        elif action == "asy":
            tid, who = int(args[0]), int(args[1])
            if who not in handlers_of_tickets():
                raise core.UserError("این مدیر مجوز پشتیبانی ندارد.")
            b.STORE.set_ticket(tid, "assignee", who, actor)
            if who != actor:
                await b.notify(0, who, f"👮 تیکت #{tid} به تو ارجاع شد.")
            view = staff_view(actor, tid)
        else:
            view = staff_home()
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


# ---------------- ورودی متنی و پیوست ----------------
async def on_input(update, ctx, state):
    """از on_link و on_media صدا زده می‌شود. خطا = همان سؤال باز می‌ماند."""
    kind, message = state[0], update.message
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    if kind in ("t_staff", "t_note", "t_find") and (bot_id != 0 or not b.can(uid, "tickets.manage")):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        text = (message.text or message.caption or "").strip()
        found = media_of(message)
        media = found and (*found, bot_id)
        if kind == "t_new":
            tid = b.STORE.open_ticket(bot_id, uid, state[1], text, media)
            await show(update, *user_view(b.STORE.ticket(tid)))
            await alert_staff(b.STORE.ticket(tid), f"تیکت تازه #{tid} · {CATEGORIES[state[1]]} · کاربر {uid}")
        elif kind == "t_reply":
            own_ticket(bot_id, uid, state[1])
            t = b.STORE.ticket_reply(state[1], uid, text, media)
            await show(update, *user_view(t))
            await alert_staff(t, f"پیام تازه در تیکت #{t['id']} از کاربر {uid}")
        elif kind == "t_note":
            b.STORE.ticket_reply(state[1], uid, text, media, staff=True, internal=True)
            await show(update, *staff_view(uid, state[1]))
        elif kind == "t_staff":
            t = b.STORE.ticket_reply(state[1], uid, text, media, staff=True)
            b.STORE.audit(uid, "ticket_reply", t["id"])
            await show(update, *staff_view(uid, t["id"]))
            await b.alert("ticket_reply", t["bot_id"], t["user_id"],
                          f"💬 پاسخ تیکت #{t['id']}:\n{text[:1500] or MEDIA[media[0]]}\n\nمشاهده: /support")
        else:  # t_find
            number = fin.number(text.lstrip("#"))
            where, args = ("id = ?", (number,)) if text.startswith("#") else ("(id = ? OR user_id = ?)",
                                                                             (number, number))
            rows = b.STORE.q(f"SELECT * FROM tickets WHERE {where} ORDER BY id DESC LIMIT 10", *args)
            buttons = [[Btn(row_label(t, True)[:60], callback_data=f"ta:v:{t['id']}:0")] for t in rows]
            await show(update, f"نتیجه: {len(rows)}", buttons + [back("ta:home")])
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
