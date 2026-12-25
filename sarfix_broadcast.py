# -*- coding: utf-8 -*-
"""SARFIX — پیام همگانی: ساخت با دکمه (bc:)، صف ارسال، توقف، پیشرفت و گزارش. فقط ربات مادر.
پیش‌نویس در ctx.user_data است و تا «تأیید و ارسال» چیزی در صف نمی‌رود.
فایل رسانه یک بار از ربات مادر دانلود و روی Volume نگه داشته می‌شود، چون file_id بین ربات‌ها معتبر نیست."""
import asyncio, os, re, secrets, time
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, InputFile
from telegram.error import RetryAfter, TelegramError

import reader_setup_bot as rs
import sarfix_bots as b
import sarfix_core as core
import sarfix_finance as fin
import sarfix_support as support

show, date, back, nav, ask = fin.show, fin.date, fin.back, fin.nav, fin.ask
PAGE = fin.PAGE
TARGETS = {"all": "همه", "active": "فعال (۷ روز)", "inactive": "غیرفعال (۳۰ روز)", "new": "جدید (۷ روز)",
           "subs": "دارای اشتراک", "nosubs": "بدون اشتراک", "expired": "منقضی‌شده", "agent": "نمایندگان",
           "owners": "مالکان ربات"}
DELAYS = {"0": "همین حالا", "60": "۱ ساعت بعد", "360": "۶ ساعت بعد", "1440": "۲۴ ساعت بعد"}
MAX_DELAY = 30 * 24 * 60


def media_path(broadcast_id):
    return os.path.join(b.CFG.data, "broadcasts", str(broadcast_id))


def target_title(target):
    if target.startswith("bot:"):
        row = b.STORE.bot(int(target[4:])) if target != "bot:0" else None
        return f"کاربران @{row['username']}" if row else "کاربران ربات مادر"
    return TARGETS[target]


def keyboard(text, url):
    return Markup([[Btn(text, url=url)]]) if text else None


def draft_of(ctx, nonce=None):
    draft = ctx.user_data.get("draft")
    if not draft or (nonce and draft["nonce"] != nonce):
        raise core.UserError("این پیش‌نویس منقضی شده؛ دوباره بساز.")
    return draft


# ---------------- نما ----------------
def home_view():
    return "📢 پیام همگانی", [[Btn("➕ پیام تازه", callback_data="bc:new")],
                             [Btn("📋 پیام‌ها و پیشرفت", callback_data="bc:l:0")], back("adm:home")]


def target_view():
    items = [Btn(title, callback_data=f"bc:t:{k}") for k, title in TARGETS.items()]
    items.append(Btn("یک ربات خاص", callback_data="bc:bots:0"))
    return "گیرنده‌ها را انتخاب کن:", [items[i:i + 2] for i in range(0, len(items), 2)] + [back("bc:home")]


def bots_view(page):
    total = b.STORE.one("SELECT COUNT(*) c FROM bots")["c"]
    rows = b.STORE.q("SELECT * FROM bots ORDER BY id LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn("ربات مادر", callback_data="bc:t:bot:0")]]
    buttons += [[Btn(f"@{r['username']}", callback_data=f"bc:t:bot:{r['id']}")] for r in rows]
    return "کاربران کدام ربات؟", buttons + nav("bc:bots", page, total) + [back("bc:new")]


def draft_view(draft):
    delay = draft["delay"]
    when = DELAYS.get(str(delay), f"{delay} دقیقه بعد")
    kind = support.MEDIA.get(draft["media"] and draft["media"][0], "متن")
    button = " → ".join(draft["button"]) if draft["button"] else "—"
    text = (f"پیش‌نویس\nگیرنده: {target_title(draft['target'])} · {b.STORE.audience_size(draft['target'])} نفر\n"
            f"نوع: {kind}\nزمان: {when}\nدکمه: {button}\n\n{draft['text'][:2500]}")
    n = draft["nonce"]
    buttons = [[Btn("✅ تأیید و ارسال", callback_data=f"bc:go:{n}")],
               [Btn("🔘 حذف دکمه" if draft["button"] else "🔘 افزودن دکمه", callback_data=f"bc:btn:{n}"),
                Btn("👁 پیش‌نمایش", callback_data=f"bc:pre:{n}")],
               [Btn(("• " if str(delay) == k else "") + t, callback_data=f"bc:d:{n}:{k}") for k, t in DELAYS.items()],
               [Btn("⏱ زمان دلخواه", callback_data=f"bc:when:{n}"), Btn("✖️ انصراف", callback_data="bc:drop")]]
    return text, buttons


def list_view(page):
    total = b.STORE.one("SELECT COUNT(*) c FROM broadcasts")["c"]
    rows = b.STORE.q("SELECT * FROM broadcasts ORDER BY id DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} · {state(r, b.STORE.broadcast_counts(r['id']))} · {r['text'][:20]}",
                    callback_data=f"bc:v:{r['id']}")] for r in rows]
    return f"📋 پیام‌ها: {total}", buttons + nav("bc:l", page, total) + [back("bc:home")]


def state(row, counts):
    if row["stopped"]:
        return "متوقف"
    if counts.get("pending") or counts.get("sending"):
        return "زمان‌بندی‌شده" if row["send_at"] > time.time() else "در حال ارسال"
    return "تمام"


def detail_view(bid):
    row = b.STORE.one("SELECT * FROM broadcasts WHERE id = ?", bid)
    if not row:
        raise core.UserError("پیام پیدا نشد.")
    c = b.STORE.broadcast_counts(bid)
    total = sum(c.values())
    lines = [f"📢 پیام #{bid} · {state(row, c)}",
             f"زمان ارسال: {time.strftime('%Y-%m-%d %H:%M', time.gmtime(row['send_at']))} UTC",
             f"گیرنده: {total} · موفق: {c.get('sent', 0)} · ناموفق: {c.get('failed', 0)} · "
             f"در صف: {c.get('pending', 0) + c.get('sending', 0)} · متوقف‌شده: {c.get('cancelled', 0)}",
             f"پیشرفت: {(total - c.get('pending', 0) - c.get('sending', 0)) * 100 // total if total else 100}٪"]
    errors = b.STORE.q("SELECT error, COUNT(*) c FROM deliveries WHERE broadcast_id = ? AND error IS NOT NULL "
                       "GROUP BY error ORDER BY c DESC LIMIT 5", bid)
    lines += ["خطاها:"] + [f"  {r['error']} × {r['c']}" for r in errors] if errors else []
    lines.append("\n" + row["text"][:1000])
    buttons = [[Btn("🔄 تازه‌سازی", callback_data=f"bc:v:{bid}")]]
    if c.get("pending"):
        buttons.append([Btn("⏹ توقف ارسال", callback_data=f"bc:stop:{bid}")])
    return "\n".join(lines), buttons + [back("bc:l:0")]


# ---------------- دکمه‌ها ----------------
async def confirm(ctx, actor, draft):
    ctx.user_data.pop("draft", None)  # پیش از هر await: دو بار زدن دکمه دو پیام نمی‌سازد
    media, data = draft["media"], None
    if media:
        try:
            data = bytes(await (await ctx.bot.get_file(media[1])).download_as_bytearray())
        except TelegramError:
            ctx.user_data["draft"] = draft
            raise core.UserError("دریافت فایل از تلگرام ممکن نشد؛ دوباره تأیید کن.")
    send_at = int(time.time()) + draft["delay"] * 60
    bid, n = b.STORE.create_broadcast(draft["target"], draft["text"], send_at, actor=actor,
                                      media_type=media and media[0], button=draft["button"])
    if media:  # بدون await بین ساخت صف و نوشتن فایل، تا ارسال بدون فایل شروع نشود
        os.makedirs(os.path.dirname(media_path(bid)), exist_ok=True)
        with open(media_path(bid), "wb") as f:
            f.write(data)
    b.STORE.audit(actor, "broadcast", f"#{bid} {draft['target']} n={n}")
    return bid


@b.need("broadcast.send")
async def on_broadcast(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    try:
        if action == "new":
            view = target_view()
        elif action == "bots":
            view = bots_view(max(0, int(args[0])))
        elif action == "t":
            target = ":".join(args)
            if target not in TARGETS and not re.fullmatch(r"bot:\d+", target):
                raise core.UserError("مقصد نامعتبر است.")
            return await ask(update, ctx, ("bc_body", target),
                             "متن پیام را بفرست، یا عکس/ویدئو/فایل (تا ۱۰ مگابایت) با توضیح.", "bc:home")
        elif action == "btn":
            draft = draft_of(ctx, args[0])
            if not draft["button"]:
                return await ask(update, ctx, ("bc_button", args[0]),
                                 "«عنوان دکمه | آدرس» را بفرست. مثال: کانال ما | https://t.me/name",
                                 f"bc:show:{args[0]}")
            draft["button"] = None
            view = draft_view(draft)
        elif action == "when":
            draft_of(ctx, args[0])
            return await ask(update, ctx, ("bc_when", args[0]), "چند دقیقه‌ی دیگر ارسال شود؟", f"bc:show:{args[0]}")
        elif action == "show":
            ctx.user_data.pop("ask", None)
            view = draft_view(draft_of(ctx, args[0]))
        elif action == "d":
            draft = draft_of(ctx, args[0])
            if args[1] not in DELAYS:
                raise core.UserError("زمان نامعتبر")
            draft["delay"] = int(args[1])
            view = draft_view(draft)
        elif action == "pre":
            draft = draft_of(ctx, args[0])
            await q.answer()
            kb = keyboard(*(draft["button"] or (None, None)))
            if draft["media"]:
                kind, file_id = draft["media"]
                return await getattr(ctx.bot, f"send_{kind}")(actor, file_id, caption=draft["text"] or None,
                                                              reply_markup=kb)
            return await ctx.bot.send_message(actor, draft["text"], reply_markup=kb)
        elif action == "drop":
            ctx.user_data.pop("draft", None)
            view = home_view()
        elif action == "go":
            view = detail_view(await confirm(ctx, actor, draft_of(ctx, args[0])))
        elif action == "l":
            view = list_view(max(0, int(args[0])))
        elif action == "v":
            view = detail_view(int(args[0]))
        elif action == "stop":
            view = (f"ارسال پیام #{int(args[0])} متوقف شود؟ ارسال‌شده‌ها پس گرفته نمی‌شوند.",
                    [[Btn("بله، متوقف شود", callback_data=f"bc:stopy:{int(args[0])}")], back(f"bc:v:{int(args[0])}")])
        elif action == "stopy":
            b.STORE.stop_broadcast(int(args[0]), actor)
            view = detail_view(int(args[0]))
        else:
            view = home_view()
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


async def on_input(update, ctx, state):
    kind, message = state[0], update.message
    uid = update.effective_user.id
    if b.tenant(ctx) != 0 or not b.can(uid, "broadcast.send"):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        if kind == "bc_body":
            media = support.media_of(message)
            text = (message.text or message.caption or "").strip()
            if not text and not media:
                raise core.UserError("پیام خالی است.")
            if media and len(text) > 1024:
                raise core.UserError("توضیح رسانه حداکثر ۱۰۲۴ نویسه است.")
            draft = ctx.user_data["draft"] = {"nonce": secrets.token_hex(4), "target": state[1], "text": text[:4000],
                                             "media": media, "button": None, "delay": 0}
        else:
            draft = draft_of(ctx, state[1])
            text = (message.text or "").strip()
            if kind == "bc_button":
                title, _, url = (p.strip() for p in text.partition("|"))
                if not title or len(title) > 40 or not re.fullmatch(r"(https?|tg)://\S{3,500}", url):
                    raise core.UserError("مثال درست: کانال ما | https://t.me/name")
                draft["button"] = (title, url)
            else:  # bc_when
                minutes = fin.number(text)
                if not 0 <= minutes <= MAX_DELAY:
                    raise core.UserError("بین ۰ تا ۴۳۲۰۰ دقیقه")
                draft["delay"] = minutes
        await show(update, *draft_view(draft))
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise


# ---------------- صف ارسال ----------------
async def send_one(application, row):
    kb = keyboard(row["button_text"], row["button_url"])
    if not row["media_type"]:
        return await application.bot.send_message(row["user_id"], row["text"], reply_markup=kb)
    bid, bot_id = row["broadcast_id"], row["bot_id"]
    cached = b.STORE.one("SELECT file_id FROM broadcast_files WHERE broadcast_id = ? AND bot_id = ?", bid, bot_id)
    if cached:
        item = cached["file_id"]
    else:
        with open(media_path(bid), "rb") as f:
            name = {"photo": "photo.jpg", "video": "video.mp4", "document": "file"}[row["media_type"]]
            item = InputFile(f.read(), filename=name)
    message = await getattr(application.bot, f"send_{row['media_type']}")(
        row["user_id"], item, caption=row["text"] or None, reply_markup=kb)
    if not cached:
        sent = message.photo[-1] if message.photo else message.video or message.document
        if sent:
            b.STORE.db.execute("INSERT OR IGNORE INTO broadcast_files VALUES (?,?,?)", (bid, bot_id, sent.file_id))


async def send_due(limit=20):
    for row in b.STORE.due_deliveries(limit):
        # توقف ممکن است وسط همین دسته زده شده باشد
        if not b.STORE.one("SELECT 1 FROM deliveries WHERE broadcast_id = ? AND bot_id = ? AND user_id = ? "
                           "AND status = 'pending'", row["broadcast_id"], row["bot_id"], row["user_id"]):
            continue
        application = b.CHILDREN.get(row["bot_id"])
        if not application or b.STORE.is_blocked(row["bot_id"], row["user_id"]):
            b.STORE.mark_delivery(row, "failed", "ربات خاموش" if not application else "کاربر مسدود")
            continue
        b.STORE.mark_delivery(row, "sending")
        try:
            await send_one(application, row)
        except RetryAfter as e:
            b.STORE.mark_delivery(row, "pending")
            await asyncio.sleep(float(getattr(e.retry_after, "total_seconds", lambda: e.retry_after)()))
            return
        except (TelegramError, OSError) as e:
            b.STORE.mark_delivery(row, "failed", type(e).__name__)
        else:
            b.STORE.mark_delivery(row, "sent")
    for r in b.STORE.finished_broadcasts():
        if os.path.exists(media_path(r["id"])):
            os.remove(media_path(r["id"]))
        text = f"پیام #{r['id']}: موفق {r['sent']}، ناموفق {r['failed']}" + \
               (f"، متوقف‌شده {r['cancelled']}" if r["cancelled"] else "")
        for uid in {rs.OWNER_ID, r["created_by"] or rs.OWNER_ID}:
            await b.notify(0, uid, text)
