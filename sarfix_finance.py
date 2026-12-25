# -*- coding: utf-8 -*-
"""SARFIX — صفحه‌های مالی: خرید با تأیید، کیف پول کاربر (w:) و پنل مالی مدیر (fin:).
قواعد پول در sarfix_platform است. داده‌ی Callback قابل اعتماد نیست: مالکیت و مجوز هر بار بررسی می‌شود.
ورودی متنی (مبلغ و …) در ctx.user_data["ask"] نگه داشته می‌شود و با Restart از بین می‌رود."""
import re, secrets, time
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_core as core
import sarfix_users as users

PAGE = 8
DAY = 86400
show, date = users.show, users.date
KINDS = {"topup": "افزایش کیف پول", "purchase": "خرید اشتراک", "refund": "بازپرداخت", "adjust": "اصلاح حساب",
         "markup": "درآمد فروش ربات", "gift": "کد هدیه", "withdraw": "برداشت", "withdraw_rejected": "برگشت برداشت"}
STATUS = {"pending": "در انتظار", "approved": "تأیید شد", "rejected": "رد شد", "cancelled": "لغو شد",
          "paid": "پرداخت شد", "refunded": "بازپرداخت شد", "active": "فعال"}
# مجوز لازم هر صفحه‌ی مدیر
NEEDS = {**{a: "finance.view" for a in ("tq", "t", "wq", "w", "sales", "p", "report", "ux")},
         **{a: "finance.approve" for a in ("tc", "ty", "wc", "wy", "adj", "adjy")},
         **{a: "finance.refund" for a in ("rf", "rfy")},
         **{a: "plans.manage" for a in ("plans", "pl", "pf", "pact", "pdel", "pdely", "pnew",
                                        "s", "sx", "sc", "scy")}}
# فیلدهای قابل ویرایش پلن: نام فیلد دیتابیس، عنوان، ضریب واحد
FIELDS = {"title": ("title", "عنوان", 1), "desc": ("description", "توضیح", 1),
          "price": ("price", "قیمت", 1), "days": ("days", "مدت (روز)", 1),
          "gb": ("volume_bytes", "حجم (گیگابایت)", 1024 ** 3), "count": ("max_downloads", "تعداد دانلود", 1),
          "file": ("max_file_bytes", "سقف هر فایل (مگابایت)", 1024 ** 2),
          "conc": ("concurrency", "دانلود هم‌زمان", 1), "sort": ("sort", "ترتیب نمایش", 1)}


def number(text):
    """عدد صحیح؛ رقم فارسی و جداکننده‌ی هزارگان پذیرفته می‌شود."""
    text = re.sub(r"[,٬\s]", "", text or "")
    if not re.fullmatch(r"-?\d{1,13}", text):
        raise core.UserError("یک عدد صحیح بفرست.")
    return int(text)


def back(data, title="↩️ بازگشت"):
    return [Btn(title, callback_data=data)]


def nav(prefix, page, total):
    row = []
    if page > 0:
        row.append(Btn("◀️ جدیدتر", callback_data=f"{prefix}:{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(Btn("قدیمی‌تر ▶️", callback_data=f"{prefix}:{page + 1}"))
    return [row] if row else []


def ledger_lines(rows):
    return [f"{date(r['created_at'])} · {r['amount']:+,} · {KINDS.get(r['kind'], 'پورسانت' if r['kind'].startswith('referral') else r['kind'])}"
            + (" (درآمد)" if r["account"] == "earnings" else "") + f" · #{r['id']}" for r in rows]


async def ask(update, ctx, state, text, cancel):
    ctx.user_data["ask"] = state
    await show(update, text, [back(cancel, "انصراف")])


# ---------------- خرید با تأیید ----------------
def confirm_view(bot_id, uid, plan_id, code=None):
    plan = b.STORE.plan(plan_id)
    if not plan or plan_id not in [p["id"] for p in b.STORE.sellable_plans()]:
        raise core.UserError("این پلن فروخته نمی‌شود.")
    price = b.STORE.quote(bot_id, plan, code, uid)
    lines = [f"🛒 {plan['title']}", plan["description"] or "",
             f"{core.human_bytes(plan['volume_bytes'])} · {plan['days']} روز",
             f"قیمت: {b.money(price)}" + (f" (کد {code})" if code else ""),
             f"موجودی کیف پول: {b.money(b.STORE.balance(bot_id, uid))}"]
    buttons = [[Btn("✅ تأیید و پرداخت از کیف پول", callback_data=f"pay:{plan_id}:{price}:{code or ''}:{secrets.token_hex(4)}")]]
    if not code:
        buttons.append([Btn("🎟 کد تخفیف دارم", callback_data=f"code:{plan_id}")])
    if b.STORE.balance(bot_id, uid) < price:
        buttons.append(back("w:home", "👛 کیف پول"))
    return "\n".join(x for x in lines if x), buttons + [back("plans")]


@b.handler
async def on_purchase(update, ctx):
    q = update.callback_query
    action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    try:
        plan_id = int(args[0])
        if action == "buy":
            return await show(update, *confirm_view(bot_id, uid, plan_id))
        if action == "code":
            return await ask(update, ctx, ("code", plan_id), "کد تخفیف را بفرست.", f"buy:{plan_id}")
        # کلید یکتا = همان صفحه‌ی تأیید؛ دو بار زدن دکمه دو بار پول کم نمی‌کند
        pid = b.STORE.buy(bot_id, uid, plan_id, f"btn:{bot_id}:{uid}:{args[3]}",
                    code=args[2] or None, expected=int(args[1]))
    except core.UserError:
        await q.answer()
        raise
    await show(update, "✅ پلن فعال شد.", [back("w:subs", "📦 اشتراک‌های من"), back("w:home", "👛 کیف پول")])
    import sarfix_notify as notices
    await notices.receipt(pid)


# ---------------- کیف پول کاربر ----------------
def wallet_view(bot_id, uid):
    info = b.STORE.setting("payment_info")
    lines = [f"👛 موجودی: {b.money(b.STORE.balance(bot_id, uid))}",
             f"درآمد قابل برداشت: {b.money(b.STORE.balance(bot_id, uid, 'earnings'))}",
             f"\nافزایش موجودی (واریز دستی):\n{info}" if info else "\nافزایش موجودی هنوز فعال نیست."]
    buttons = [[Btn("➕ ثبت واریز", callback_data="w:top")]] if info else []
    buttons += [[Btn("🧾 تراکنش‌ها", callback_data="w:tx:0"), Btn("💳 واریزهای من", callback_data="w:pays")],
                [Btn("📦 اشتراک‌های من", callback_data="w:subs"), Btn("🛒 پلن‌ها", callback_data="plans")],
                [Btn("🏧 برداشت درآمد", callback_data="w:wd"), Btn("🎁 کد هدیه", callback_data="g:gift")]]
    return "\n".join(lines), buttons


def payments_view(bot_id, uid):
    rows = b.STORE.q("SELECT * FROM topups WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 8", bot_id, uid)
    lines = [f"#{r['id']} · {b.money(r['amount'])} · {STATUS[r['status']]} · {date(r['created_at'])}" for r in rows]
    buttons = [[Btn(f"لغو درخواست #{r['id']}", callback_data=f"w:cx:{r['id']}")]
               for r in rows if r["status"] == "pending"]
    return "💳 واریزهای من\n" + ("\n".join(lines) or "موردی نیست."), buttons + [back("w:home")]


def subs_view(bot_id, uid):
    rows = b.STORE.q("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id "
                     "WHERE s.bot_id = ? AND s.user_id = ? ORDER BY s.id DESC LIMIT 8", bot_id, uid)
    sellable = {p["id"]: p for p in b.STORE.sellable_plans()}
    lines, renew = [], {}
    for s in rows:
        state = "تمام‌شده" if s["status"] == "active" and s["expires_at"] <= time.time() else STATUS.get(s["status"], "لغو شد")
        left = max(0, s["volume_bytes"] - s["used_bytes"] - s["reserved_bytes"])
        lines.append(f"{s['title']} · {state} · تا {date(s['expires_at'])} · باقی‌مانده {core.human_bytes(left)}")
        if s["plan_id"] in sellable:
            renew[s["plan_id"]] = [Btn(f"🔁 تمدید {s['title']}", callback_data=f"buy:{s['plan_id']}")]
    return "📦 اشتراک‌های من\n" + ("\n".join(lines) or "اشتراکی نداری."), \
        list(renew.values()) + [back("plans", "🛒 پلن‌ها"), back("w:home")]


@b.handler
async def wallet_cmd(update, ctx):
    await show(update, *wallet_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def on_wallet(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    if action == "top":
        if not b.STORE.setting("payment_info"):
            return await q.answer("افزایش موجودی هنوز فعال نیست.", show_alert=True)
        return await ask(update, ctx, ("top",), "مبلغ واریزشده را بفرست (عدد).", "w:home")
    if action == "wd":
        earned = b.STORE.withdrawable(bot_id, uid)
        if earned <= 0 or earned < int(b.STORE.setting("min_withdraw")):
            rows = b.STORE.q("SELECT * FROM withdrawals WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 5",
                             bot_id, uid)
            past = "".join(f"\n#{r['id']} · {b.money(r['amount'])} · {STATUS[r['status']]}" for r in rows)
            return await show(update, f"درآمد قابل برداشت کافی نیست: {b.money(earned)}{past}", [back("w:home")])
        return await ask(update, ctx, ("wd",), f"درآمد قابل برداشت: {b.money(earned)}\nمبلغ برداشت را بفرست.", "w:home")
    if action == "cx":
        try:
            b.STORE.cancel_topup(int(args[0]), bot_id, uid)
        except core.UserError:
            await q.answer()
            raise
        view = payments_view(bot_id, uid)
    elif action == "tx":
        page = max(0, int(args[0]))
        rows, total = b.STORE.ledger_page(bot_id, uid, page, PAGE)
        view = ("🧾 تراکنش‌ها\n" + ("\n".join(ledger_lines(rows)) or "موردی نیست."),
                nav("w:tx", page, total) + [back("w:home")])
    else:
        view = {"pays": payments_view, "subs": subs_view}.get(action, wallet_view)(bot_id, uid)
    await show(update, *view)


# ---------------- پنل مالی ----------------
def home_view(actor):
    buttons, lines = [], ["💳 مالی"]
    if b.can(actor, "finance.view"):
        pending = {t: b.STORE.one(f"SELECT COUNT(*) FROM {t} WHERE status = 'pending'")[0]
                   for t in ("topups", "withdrawals")}
        lines.append(f"واریز در انتظار: {pending['topups']} · برداشت در انتظار: {pending['withdrawals']}")
        buttons += [[Btn("📥 واریزها", callback_data="fin:tq:0"), Btn("🏧 برداشت‌ها", callback_data="fin:wq:0")],
                    [Btn("🛍 خریدها", callback_data="fin:sales:0"), Btn("📈 گزارش فروش", callback_data="fin:report")]]
    if b.can(actor, "plans.manage"):
        buttons.append([Btn("💎 پلن‌ها", callback_data="fin:plans")])
    lines.append("کیف پول و اشتراک هر کاربر از پروفایل او در «👥 کاربران» باز می‌شود.")
    return "\n".join(lines), buttons + [back("adm:home")]


def queue_view(table, action, detail, title, page):
    total = b.STORE.one(f"SELECT COUNT(*) FROM {table} WHERE status = 'pending'")[0]
    rows = b.STORE.q(f"SELECT * FROM {table} WHERE status = 'pending' ORDER BY id DESC LIMIT ? OFFSET ?",
                     PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} · {b.money(r['amount'])} · {r['user_id']}", callback_data=f"fin:{detail}:{r['id']}")]
               for r in rows]
    return f"{title} در انتظار: {total}", buttons + nav(f"fin:{action}", page, total) + [back("fin:home")]


def request_view(actor, table, rid, confirm=None):
    """جزئیات واریز یا برداشت؛ confirm = "1"/"0" صفحه‌ی تأیید نهایی است."""
    r = b.STORE.one(f"SELECT * FROM {table} WHERE id = ?", rid)
    if not r:
        raise core.UserError("درخواست پیدا نشد.")
    top = table == "topups"
    d, c, y, q = ("t", "tc", "ty", "tq") if top else ("w", "wc", "wy", "wq")
    text = (f"{'واریز' if top else 'برداشت'} #{rid}\n{b.money(r['amount'])} · ربات {r['bot_id']} · کاربر {r['user_id']}\n"
            f"{'کد پیگیری: ' + (r['note'] or '—') if top else 'مقصد: ' + r['destination']}\n"
            f"ثبت: {date(r['created_at'])} · {STATUS[r['status']]}")
    if r["decided_by"]:
        text += f" توسط {r['decided_by']} در {date(r['decided_at'])}"
    buttons = []
    if r["status"] == "pending" and b.can(actor, "finance.approve"):
        if confirm is None:
            buttons = [[Btn("✅ تأیید" if top else "✅ واریز کردم", callback_data=f"fin:{c}:{rid}:1"),
                        Btn("❌ رد", callback_data=f"fin:{c}:{rid}:0")]]
        else:
            text += f"\n\n{'تأیید' if confirm == '1' else 'رد'} نهایی؟"
            buttons = [[Btn("بله", callback_data=f"fin:{y}:{rid}:{confirm}")]]
    return text, buttons + [back(f"fin:{q}:0" if confirm is None else f"fin:{d}:{rid}")]


async def decide(actor, table, rid, approve):
    r = b.STORE.one(f"SELECT user_id FROM {table} WHERE id = ?", rid)
    if r:
        b.not_own_money(actor, r["user_id"])
    fn = b.STORE.decide_topup if table == "topups" else b.STORE.decide_withdrawal
    r = fn(rid, approve, actor)
    event = ("topup_ok" if approve else "topup_no") if table == "topups" else "withdraw_done"
    await b.alert(event, r["bot_id"], r["user_id"], f"{'شارژ کیف پول' if table == 'topups' else 'برداشت'} "
                                             f"{b.money(r['amount'])} {'تأیید' if approve else 'رد'} شد.")


def sales_view(page):
    total = b.STORE.one("SELECT COUNT(*) FROM purchases")[0]
    rows = b.STORE.q("SELECT x.*, p.title FROM purchases x JOIN plans p ON p.id = x.plan_id "
                     "ORDER BY x.id DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} · {r['title']} · {b.money(r['price'])} · {STATUS[r['status']]}",
                    callback_data=f"fin:p:{r['id']}")] for r in rows]
    return f"🛍 خریدها: {total}", buttons + nav("fin:sales", page, total) + [back("fin:home")]


def purchase_view(actor, pid, confirm=False):
    r = b.STORE.one("SELECT x.*, p.title, s.used_bytes, s.volume_bytes, s.downloads, s.expires_at "
                    "FROM purchases x JOIN plans p ON p.id = x.plan_id "
                    "LEFT JOIN subscriptions s ON s.id = x.sub_id WHERE x.id = ?", pid)
    if not r:
        raise core.UserError("خرید پیدا نشد.")
    text = (f"خرید #{pid} · {r['title']}\n{b.money(r['price'])} · ربات {r['bot_id']} · کاربر {r['user_id']}\n"
            f"{date(r['created_at'])} · {STATUS[r['status']]}" + (f" · کد {r['discount_code']}" if r["discount_code"] else "")
            + f"\nمصرف: {core.human_bytes(r['used_bytes'] or 0)} از {core.human_bytes(r['volume_bytes'] or 0)} · "
              f"دانلود: {r['downloads'] or 0}")
    buttons = []
    if r["status"] == "paid" and b.can(actor, "finance.refund"):
        if not confirm:
            buttons = [[Btn("↩️ بازپرداخت", callback_data=f"fin:rf:{pid}")]]
        else:
            text += ("\n\nبازپرداخت کامل است (مصرف کسر نمی‌شود)، اشتراک لغو و پورسانت‌ها برمی‌گردد.")
            short = [e["user_id"] for e in b.STORE.q(
                "SELECT bot_id, user_id, SUM(amount) a FROM ledger WHERE ref = ? AND account = 'earnings' "
                "GROUP BY bot_id, user_id", f"purchase:{pid}")
                if b.STORE.balance(e["bot_id"], e["user_id"], "earnings") < e["a"]]
            if short:
                text += f"\n⚠️ پورسانت قبلاً برداشت شده؛ درآمد این کاربران منفی می‌شود: {', '.join(map(str, short))}"
            buttons = [[Btn("بله، بازپرداخت شود", callback_data=f"fin:rfy:{pid}")]]
    return text, buttons + [back(f"fin:p:{pid}" if confirm else "fin:sales:0")]


def report_view():
    offset = b.CFG.tz_min * 60
    now = int(time.time())
    today = (now + offset) // DAY * DAY - offset
    lines = ["📈 فروش از کیف پول (بازپرداخت در روز خودش کم می‌شود)"]
    for title, start, end in (("امروز", today, now + 1), ("دیروز", today - DAY, today),
                              ("۷ روز", today - 6 * DAY, now + 1), ("۳۰ روز", today - 29 * DAY, now + 1),
                              ("۳۶۵ روز", today - 364 * DAY, now + 1)):
        n, sold, rn, refunded = b.STORE.sales_between(start, end)
        lines.append(f"{title}: {n} فروش {b.money(sold)} · {rn} بازپرداخت {b.money(refunded)} · خالص {b.money(sold - refunded)}")
    unknown = b.STORE.one("SELECT COUNT(*) FROM purchases WHERE status = 'refunded' AND refunded_at IS NULL")[0]
    if unknown:
        lines.append(f"بازپرداخت قدیمی بدون تاریخ (در اعداد بالا نیست): {unknown}")
    lines.append("هزینه‌ی سرور و سود: اطلاعات موجود نیست.")
    return "\n".join(lines), [back("fin:home")]


def plans_view():
    rows = b.STORE.q("SELECT * FROM plans WHERE deleted = 0 ORDER BY sort, id")
    buttons = [[Btn(f"{'🟢' if p['active'] else '⚪️'} {p['title']} ({p['code']})", callback_data=f"fin:pl:{p['id']}")]
               for p in rows]
    return "💎 پلن‌ها (⚪️ = غیرفعال)", buttons + [[Btn("➕ پلن تازه", callback_data="fin:pnew")], back("fin:home")]


def live_plan(plan_id):
    p = b.STORE.plan(int(plan_id))
    if not p or p["deleted"]:
        raise core.UserError("پلن پیدا نشد.")
    return p


def plan_view(plan_id):
    p = live_plan(plan_id)
    stats = b.STORE.one("SELECT COUNT(*) c, COALESCE(SUM(price),0) s FROM purchases WHERE plan_id = ? "
                        "AND status = 'paid'", p["id"])
    holders = b.STORE.one("SELECT COUNT(DISTINCT bot_id || ':' || user_id) FROM subscriptions WHERE plan_id = ? "
                          "AND status = 'active' AND expires_at > ?", p["id"], int(time.time()))[0]
    lines = [f"💎 {p['title']} ({p['code']}) — {'فعال' if p['active'] else 'غیرفعال'}"]
    for field, title, unit in FIELDS.values():
        value = p[field]
        lines.append(f"{title}: {'—' if value is None else f'{value / unit:g}' if unit > 1 else value}")
    lines.append(f"فروش: {stats['c']} · {b.money(stats['s'])}\nکاربران فعال: {holders}")
    if p["code"] != "free" and p["id"] not in [x["id"] for x in b.STORE.sellable_plans()]:
        lines.append("برای فروش: فعال، با قیمت، مدت و حجم.")
    buttons = [Btn(f"✏️ {title}", callback_data=f"fin:pf:{p['id']}:{key}") for key, (_, title, _) in FIELDS.items()]
    buttons = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if p["code"] != "free":
        buttons.append([Btn("غیرفعال‌کردن" if p["active"] else "فعال‌کردن",
                            callback_data=f"fin:pact:{p['id']}:{int(not p['active'])}"),
                        Btn("🗑 حذف", callback_data=f"fin:pdel:{p['id']}")])
    return "\n".join(lines), buttons + [back("fin:plans")]


def user_view(actor, bot_id, uid):
    if not b.STORE.user(bot_id, uid):
        raise core.UserError("چنین کاربری ثبت نشده است.")
    lines, buttons = [f"کاربر {uid} · ربات {bot_id}"], []
    if b.can(actor, "finance.view"):
        lines.append(f"کیف پول: {b.money(b.STORE.balance(bot_id, uid))} · درآمد: "
                     f"{b.money(b.STORE.balance(bot_id, uid, 'earnings'))}")
        buttons.append([Btn("🧾 تراکنش‌ها", callback_data=f"fin:ux:{bot_id}:{uid}:0")])
    if b.can(actor, "finance.approve"):
        buttons.append([Btn("± اصلاح کیف پول", callback_data=f"fin:adj:{bot_id}:{uid}")])
    for s in b.STORE.active_subs(bot_id, uid):
        lines.append(f"اشتراک #{s['id']}: {s['title']} تا {date(s['expires_at'])}")
        if b.can(actor, "plans.manage"):
            buttons.append([Btn(f"⚙️ اشتراک #{s['id']}", callback_data=f"fin:s:{s['id']}")])
    return "\n".join(lines), buttons + [back(f"adm:u:{bot_id}:{uid}")]


def sub_view(sid, confirm=False):
    s = b.STORE.one("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id WHERE s.id = ?", sid)
    if not s:
        raise core.UserError("اشتراک پیدا نشد.")
    text = (f"اشتراک #{sid} · {s['title']}\nکاربر {s['user_id']} · ربات {s['bot_id']}\n"
            f"{STATUS.get(s['status'], 'لغو شد')} · تا {date(s['expires_at'])} · مصرف {core.human_bytes(s['used_bytes'])}")
    buttons = []
    if s["status"] == "active":
        if confirm:
            text += "\n\nلغو بدون برگشت پول است (برای برگشت پول از بازپرداخت خرید استفاده کن)."
            buttons = [[Btn("بله، لغو شود", callback_data=f"fin:scy:{sid}")]]
        else:
            buttons = [[Btn("+۷ روز", callback_data=f"fin:sx:{sid}:7"), Btn("+۳۰ روز", callback_data=f"fin:sx:{sid}:30")],
                       [Btn("➕➖ حجم", callback_data=f"p:q:{sid}"), Btn("🔄 تغییر پلن", callback_data=f"p:cpl:{sid}")],
                       [Btn("لغو اشتراک", callback_data=f"fin:sc:{sid}")]]
    return text, buttons + [back(f"fin:s:{sid}" if confirm else f"fin:u:{s['bot_id']}:{s['user_id']}")]


@b.need()
async def on_finance(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    seeing = b.can(actor, "finance.view") or b.can(actor, "plans.manage")
    if not (seeing if action in ("home", "u") else action in NEEDS and b.can(actor, NEEDS[action])):
        return await q.answer("مجوز این کار را نداری.", show_alert=True)
    ints = [int(x) for x in args if x.lstrip("-").isdigit()]
    try:
        if action == "tq":
            view = queue_view("topups", "tq", "t", "📥 واریز", max(0, ints[0]))
        elif action == "wq":
            view = queue_view("withdrawals", "wq", "w", "🏧 برداشت", max(0, ints[0]))
        elif action in ("t", "tc", "w", "wc"):
            view = request_view(actor, "topups" if action[0] == "t" else "withdrawals", ints[0],
                                args[1] if len(action) == 2 else None)
        elif action in ("ty", "wy"):
            table = "topups" if action == "ty" else "withdrawals"
            await decide(actor, table, ints[0], args[1] == "1")
            view = request_view(actor, table, ints[0])
        elif action == "sales":
            view = sales_view(max(0, ints[0]))
        elif action in ("p", "rf"):
            view = purchase_view(actor, ints[0], action == "rf")
        elif action == "rfy":
            r = b.STORE.one("SELECT user_id FROM purchases WHERE id = ?", ints[0])
            if r:
                b.not_own_money(actor, r["user_id"])
            r = b.STORE.refund(ints[0], actor)
            await b.alert("wallet", r["bot_id"], r["user_id"], f"خرید شما بازپرداخت شد: {b.money(r['price'])}")
            view = purchase_view(actor, ints[0])
        elif action == "report":
            view = report_view()
        elif action == "plans":
            view = plans_view()
        elif action == "pl":
            view = plan_view(ints[0])
        elif action == "pnew":
            return await ask(update, ctx, ("pnew",), "کد و عنوان پلن را بفرست. مثال: 5g پنج گیگابایت", "fin:plans")
        elif action == "pf":
            p = live_plan(ints[0])
            _, title, _ = FIELDS[args[1]]
            return await ask(update, ctx, ("pf", p["id"], args[1]),
                             f"مقدار تازه‌ی «{title}» برای {p['title']} را بفرست (- یعنی خالی).", f"fin:pl:{p['id']}")
        elif action == "pact":
            p = live_plan(ints[0])
            b.STORE.set_plan(p["code"], "active", ints[1])
            b.STORE.audit(actor, "setplan", f"{p['code']} active={ints[1]}")
            view = plan_view(p["id"])
        elif action == "pdel":
            p = live_plan(ints[0])
            view = (f"پلن «{p['title']}» حذف شود؟ اشتراک‌های خریداری‌شده باقی می‌مانند.",
                    [[Btn("بله، حذف شود", callback_data=f"fin:pdely:{p['id']}")], back(f"fin:pl:{p['id']}")])
        elif action == "pdely":
            b.STORE.delete_plan(live_plan(ints[0])["code"], actor)
            view = plans_view()
        elif action == "u":
            view = user_view(actor, ints[0], ints[1])
        elif action == "ux":
            rows, total = b.STORE.ledger_page(ints[0], ints[1], max(0, ints[2]), PAGE)
            lines = [line + (f" · {r['note']}" if r["note"] else "") for line, r in zip(ledger_lines(rows), rows)]
            view = (f"🧾 تراکنش‌های {ints[1]}\n" + ("\n".join(lines) or "موردی نیست."),
                    nav(f"fin:ux:{ints[0]}:{ints[1]}", ints[2], total) + [back(f"fin:u:{ints[0]}:{ints[1]}")])
        elif action == "adj":
            return await ask(update, ctx, ("adj", ints[0], ints[1]),
                             "مبلغ و دلیل را بفرست؛ منفی یعنی کسر. مثال: -5000 واریز اشتباه",
                             f"fin:u:{ints[0]}:{ints[1]}")
        elif action == "adjy":
            pending = ctx.user_data.pop("adjust", None)
            if not pending or pending[0] != args[0]:
                return await q.answer("این تأیید منقضی شده؛ دوباره شروع کن.", show_alert=True)
            nonce, bot_id, uid, amount, reason = pending
            b.not_own_money(actor, uid)
            b.STORE.adjust(bot_id, uid, amount, reason, actor, nonce)
            await b.alert("wallet", bot_id, uid, f"کیف پول شما اصلاح شد: {amount:+,}\nدلیل: {reason}")
            view = user_view(actor, bot_id, uid)
        elif action == "s":
            view = sub_view(ints[0])
        elif action == "sc":
            view = sub_view(ints[0], confirm=True)
        elif action == "sx":
            if ints[1] not in (7, 30):
                raise core.UserError("مقدار نامعتبر")
            b.STORE.extend_sub(ints[0], ints[1], actor)
            view = sub_view(ints[0])
        elif action == "scy":
            b.STORE.cancel_sub(ints[0], actor)
            view = sub_view(ints[0])
        else:
            view = home_view(actor)
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


# ---------------- ورودی متنی ----------------
async def on_input(update, ctx, state):
    """از on_link صدا زده می‌شود (پس از بررسی مسدودی و سقف درخواست). خطا = همان سؤال باز می‌ماند."""
    kind, text = state[0], update.message.text.strip()
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    staff = {"pnew": "plans.manage", "pf": "plans.manage", "adj": "finance.approve"}
    if kind in staff and (bot_id != 0 or not b.can(uid, staff[kind])):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        if kind == "code":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", text):
                raise core.UserError("کد تخفیف نامعتبر است.")
            await show(update, *confirm_view(bot_id, uid, state[1], text))
        elif kind == "top":
            amount = number(text)
            if amount <= 0:
                raise core.UserError("مبلغ نامعتبر")
            ctx.user_data["ask"] = ("note", amount)
            await update.message.reply_text("کد پیگیری واریز را بفرست.")
        elif kind == "note":
            if not b.STORE.setting("payment_info"):
                raise core.UserError("افزایش موجودی هنوز فعال نیست.")
            await b.submit_topup(update, bot_id, uid, state[1], text)
        elif kind == "wd":
            amount = number(text)
            if not 0 < amount <= b.STORE.withdrawable(bot_id, uid):
                raise core.UserError("مبلغ نامعتبر یا بیشتر از درآمد است.")
            ctx.user_data["ask"] = ("dest", amount)
            await update.message.reply_text("شماره کارت مقصد را بفرست.")
        elif kind == "dest":
            await b.submit_withdrawal(update, bot_id, uid, state[1], text)
        elif kind == "pnew":
            code, _, title = text.partition(" ")
            if not re.fullmatch(r"[a-z0-9_-]{1,20}", code) or b.STORE.plan(code):
                raise core.UserError("کد باید تازه و لاتین باشد (حروف کوچک و عدد).")
            b.STORE.add_plan(code, title.strip()[:100] or code)
            b.STORE.audit(uid, "addplan", code)
            await show(update, *plan_view(b.STORE.plan(code)["id"]))
        elif kind == "pf":
            p = live_plan(state[1])
            field, _, unit = FIELDS[state[2]]
            value = None if text == "-" else text
            if value is not None and field not in ("title", "description"):
                value = number(value) * unit
            b.STORE.set_plan(p["code"], field, value)
            b.STORE.audit(uid, "setplan", f"{p['code']} {field}={value}")
            await show(update, *plan_view(p["id"]))
        elif kind == "adj":
            raw, _, reason = text.partition(" ")
            amount, reason = number(raw), reason.strip()[:200]
            if not amount or not reason:
                raise core.UserError("مبلغ غیرصفر و دلیل لازم است.")
            nonce = secrets.token_hex(6)
            ctx.user_data["adjust"] = (nonce, state[1], state[2], amount, reason)
            await show(update, f"اصلاح کیف پول کاربر {state[2]}: {amount:+,}\nدلیل: {reason}",
                       [[Btn("✅ ثبت شود", callback_data=f"fin:adjy:{nonce}")],
                        back(f"fin:u:{state[1]}:{state[2]}", "انصراف")])
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
