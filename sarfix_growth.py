# -*- coding: utf-8 -*-
"""SARFIX — سیستم رشد: دعوت دوستان، نمایندگی و کد هدیه برای کاربر (g:) و مدیریت کد، کمپین، نماینده و
تنظیمات دعوت (gr:). قواعد در sarfix_platform است. مجوز و مالکیت هر بار در سرور بررسی می‌شود."""
import time
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_core as core
import sarfix_finance as fin
import sarfix_platform as platform
import sarfix_settings as conf

show, date, back, nav, number, ask = fin.show, fin.date, fin.back, fin.nav, fin.number, fin.ask
PAGE, DAY = fin.PAGE, fin.DAY
KINDS = {"percent": "تخفیف درصدی", "amount": "تخفیف مبلغ ثابت", "credit": "اعتبار کیف پول",
         "volume": "حجم هدیه (گیگ)", "days": "روز هدیه"}
AGENT = {"pending": "در انتظار بررسی", "approved": "فعال", "rejected": "رد شده", "suspended": "تعلیق",
         "revoked": "لغو شده"}
REF_SETTINGS = ("referral_enabled", "ref_levels", "ref_fixed", "ref_min_purchase", "ref_max", "ref_first_only",
                "ref_plans", "ref_hold_days", "cost_percent", "min_withdraw")
# فیلد دکمه: (ستون، عنوان، نوع ورودی)
CODE_FIELDS = {"name": ("name", "نام", "text"), "value": ("value", "مقدار", "int"),
               "max": ("max_uses", "سقف کل", "int"), "per": ("per_user", "سقف هر کاربر", "int"),
               "start": ("starts_at", "شروع (چند روز دیگر)", "day"), "end": ("ends_at", "پایان (چند روز دیگر)", "day"),
               "min": ("min_amount", "حداقل خرید", "int"), "plans": ("plans", "پلن‌های مجاز (10g,20g)", "text"),
               "bots": ("bots", "ربات‌های مجاز (0,1)", "text"), "camp": ("campaign_id", "شماره کمپین", "int")}
STATS = ("دعوت‌ها: {invited} · خریدار: {buyers} · خرید: {purchases}\n")


def stats_text(bot_id, uid, since=0):
    s = b.STORE.referral_stats(bot_id, uid, since)
    return STATS.format(**s) + f"فروش زیرمجموعه: {b.money(s['sales'])}\nپورسانت: {b.money(s['commission'])} · " \
        f"تسویه‌شده: {b.money(s['paid'])}"


def money_lines(bot_id, uid):
    return (f"در انتظار تسویه: {b.money(b.STORE.held(bot_id, uid))}\n"
            f"قابل برداشت: {b.money(b.STORE.withdrawable(bot_id, uid))}")


# ---------------- کاربر ----------------
async def invite_view(bot, bot_id, uid):
    on = b.STORE.setting("referral_enabled") != "0"
    link = f"https://t.me/{(await bot.get_me()).username}?start=ref{uid}"
    lines = [f"🎁 لینک دعوت تو:\n{link}" if on else "سیستم دعوت فعلاً غیرفعال است.",
             stats_text(bot_id, uid), money_lines(bot_id, uid)]
    return "\n".join(lines), [[Btn("🏧 برداشت درآمد", callback_data="w:wd"), Btn("🎁 کد هدیه", callback_data="g:gift")],
                              [Btn("🤝 نمایندگی", callback_data="g:agency")]]


def agency_view(bot_id, uid):
    row = b.STORE.agent(bot_id, uid)
    status = row["status"] if row else None
    if status != "approved":
        text = "🤝 نمایندگی\n" + (f"وضعیت: {AGENT[status]}" if row else "هنوز درخواستی ثبت نکرده‌ای.")
        buttons = [[Btn("📝 درخواست نمایندگی", callback_data="g:apply")]] if status in (None, "rejected") else []
        return text, buttons + [[Btn("📖 راهنما", callback_data="g:guide"), Btn("🎁 دعوت دوستان", callback_data="g:invite")]]
    percent = f"\nدرصد اختصاصی: {row['percent']}٪" if row["percent"] is not None else ""
    text = f"🤝 پنل نمایندگی{percent}\n{stats_text(bot_id, uid)}\n{money_lines(bot_id, uid)}"
    return text, [[Btn("👥 کاربران من", callback_data="g:users:0"), Btn("🛍 فروش‌ها", callback_data="g:sales:0")],
                  [Btn("📈 گزارش عملکرد", callback_data="g:report"), Btn("🎟 کدهای من", callback_data="g:codes")],
                  [Btn("🏧 برداشت و تسویه", callback_data="w:wd"), Btn("📖 راهنما", callback_data="g:guide")],
                  [Btn("🎁 لینک دعوت", callback_data="g:invite")]]


def agent_page(bot_id, uid, what, page):
    mine = "SELECT user_id FROM users WHERE bot_id = ? AND referrer_id = ?"
    if what == "users":
        sql, args = "FROM users WHERE bot_id = ? AND referrer_id = ?", (bot_id, uid)
        line = lambda r: f"{r['user_id']} · عضویت {date(r['created_at'])}"
        order, title = "created_at", "👥 کاربران معرفی‌شده"
    else:
        sql, args = f"FROM purchases WHERE bot_id = ? AND user_id IN ({mine})", (bot_id, bot_id, uid)
        line = lambda r: f"{date(r['created_at'])} · {r['user_id']} · {b.money(r['price'])} · {fin.STATUS[r['status']]}"
        order, title = "id", "🛍 فروش‌ها"
    total = b.STORE.one(f"SELECT COUNT(*) c {sql}", *args)["c"]
    rows = b.STORE.q(f"SELECT * {sql} ORDER BY {order} DESC LIMIT ? OFFSET ?", *args, PAGE, page * PAGE)
    return (f"{title}: {total}\n" + "\n".join(line(r) for r in rows),
            nav(f"g:{what}", page, total) + [back("g:agency")])


def my_codes(bot_id, uid):
    rows = b.STORE.q("SELECT * FROM codes WHERE agent_bot = ? AND agent_user = ? AND deleted = 0", bot_id, uid)
    lines = [f"{c['code']} · {KINDS[c['kind']]} {c['value']} · استفاده {b.STORE.code_used(c['code'])}/{c['max_uses']}"
             + ("" if c["active"] else " · غیرفعال") for c in rows]
    return "🎟 کدهای من\n" + ("\n".join(lines) or "کدی برایت ساخته نشده؛ مدیر می‌سازد."), [back("g:agency")]


@b.handler
async def invite_cmd(update, ctx):
    await show(update, *await invite_view(ctx.bot, b.tenant(ctx), update.effective_user.id))


@b.handler
async def agency_cmd(update, ctx):
    await show(update, *agency_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def on_user(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    row = b.STORE.agent(bot_id, uid)
    approved = bool(row and row["status"] == "approved")
    if action == "gift":
        return await ask(update, ctx, ("g_gift",), "کد هدیه را بفرست.", "w:home")
    if action == "apply":
        if row and row["status"] != "rejected":
            return await q.answer("درخواست تو قبلاً ثبت شده است.", show_alert=True)
        return await ask(update, ctx, ("g_apply",), "کوتاه بنویس چطور می‌خواهی معرفی کنی.", "g:agency")
    if action == "invite":
        view = await invite_view(ctx.bot, bot_id, uid)
    elif action == "guide":
        view = ("📖 لینک دعوتت را بده. از خرید هر کاربری که با آن وارد شود پورسانت می‌گیری و پس از دوره‌ی تسویه "
                "قابل برداشت است. نمایندگی درصد اختصاصی و کد تخفیف دارد و با تأیید مدیر فعال می‌شود.",
                [back("g:agency")])
    elif action == "users" and approved:
        view = agent_page(bot_id, uid, "users", max(0, int(args[0])))
    elif action == "sales" and approved:
        view = agent_page(bot_id, uid, "sales", max(0, int(args[0])))
    elif action == "codes" and approved:
        view = my_codes(bot_id, uid)
    elif action == "report" and approved:
        now = int(time.time())
        view = ("\n\n".join(f"{t}:\n{stats_text(bot_id, uid, since)}" for t, since in
                            (("۷ روز", now - 7 * DAY), ("۳۰ روز", now - 30 * DAY), ("کل", 0))), [back("g:agency")])
    else:
        view = agency_view(bot_id, uid)
    await show(update, *view)


# ---------------- مدیر ----------------
def may_code(uid, kind=None):
    """کد اعتبار پول می‌سازد، پس مجوز مالی می‌خواهد؛ بقیه مجوز پلن و تخفیف."""
    return b.can(uid, "finance.approve" if kind == "credit" else "plans.manage")


def admin_home(actor):
    buttons = []
    if may_code(actor) or may_code(actor, "credit"):
        buttons.append([Btn("🎟 کدهای تخفیف و هدیه", callback_data="gr:codes:0")])
    if may_code(actor):
        buttons.append([Btn("📣 کمپین‌ها", callback_data="gr:camps")])
    if b.can(actor, "agents.manage"):
        n = b.STORE.one("SELECT COUNT(*) c FROM agents WHERE status = 'pending'")["c"]
        buttons.append([Btn(f"🤝 درخواست‌ها ({n})", callback_data="gr:ags:pending:0"),
                        Btn("نمایندگان فعال", callback_data="gr:ags:approved:0")])
        buttons.append([Btn("نمایندگان غیرفعال", callback_data="gr:ags:off:0")])
    if b.can(actor, "settings.manage"):
        buttons.append([Btn("⚙️ تنظیمات دعوت و پورسانت", callback_data="gr:set")])
    return "🌱 رشد", buttons + [back("adm:home")]


def codes_view(actor, page):
    total = b.STORE.one("SELECT COUNT(*) c FROM codes WHERE deleted = 0")["c"]
    rows = b.STORE.q("SELECT * FROM codes WHERE deleted = 0 ORDER BY rowid DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn(f"{'🟢' if c['active'] else '⚪️'} {c['code']} · {KINDS[c['kind']]}",
                    callback_data=f"gr:c:{c['code']}")] for c in rows if may_code(actor, c["kind"])]
    new = [Btn(f"➕ {title}", callback_data=f"gr:new:{k}") for k, title in KINDS.items() if may_code(actor, k)]
    buttons += [new[i:i + 2] for i in range(0, len(new), 2)]
    return f"🎟 کدها: {total}", buttons + nav("gr:codes", page, total) + [back("gr:home")]


def code_row(actor, code):
    c = b.STORE.code(code)
    if not c:
        raise core.UserError("کد پیدا نشد.")
    if not may_code(actor, c["kind"]):
        raise core.UserError("مجوز این کار را نداری.")
    return c


def code_view(actor, code):
    c = code_row(actor, code)
    lines = [f"🎟 {c['code']} — {KINDS[c['kind']]} {c['value']} — {'فعال' if c['active'] else 'غیرفعال'}"]
    for column, title, kind in CODE_FIELDS.values():
        value = c[column]
        lines.append(f"{title}: {'—' if value is None else date(value) if kind == 'day' else value}")
    lines.append(f"استفاده: {c['legacy_uses'] + b.STORE.code_used(code)}")
    if c["agent_user"]:
        lines.append(f"نماینده: {c['agent_user']} (ربات {c['agent_bot']})")
    fields = [Btn(f"✏️ {title.split(' (')[0]}", callback_data=f"gr:cf:{code}:{key}")
              for key, (_, title, _) in CODE_FIELDS.items()]
    buttons = [fields[i:i + 2] for i in range(0, len(fields), 2)]
    buttons.append([Btn("غیرفعال‌کردن" if c["active"] else "فعال‌کردن",
                        callback_data=f"gr:cact:{code}:{int(not c['active'])}"),
                    Btn("🗑 حذف", callback_data=f"gr:cdel:{code}")])
    buttons.append([Btn("📋 استفاده‌ها", callback_data=f"gr:cu:{code}:0")])
    return "\n".join(lines), buttons + [back("gr:codes:0")]


def uses_view(actor, code, page):
    code_row(actor, code)
    total = b.STORE.one("SELECT COUNT(*) c FROM code_uses WHERE code = ?", code)["c"]
    rows = b.STORE.q("SELECT * FROM code_uses WHERE code = ? ORDER BY id DESC LIMIT ? OFFSET ?",
                     code, PAGE, page * PAGE)
    lines = [f"{date(r['created_at'])} · {r['user_id']} (ربات {r['bot_id']}) · {r['benefit']:,}"
             + (" · برگشت" if r["status"] == "returned" else "") for r in rows]
    return f"استفاده‌های {code}: {total}\n" + "\n".join(lines), nav(f"gr:cu:{code}", page, total) + [back(f"gr:c:{code}")]


def camps_view():
    rows = b.STORE.q("SELECT * FROM campaigns ORDER BY id DESC LIMIT 10")
    buttons = [[Btn(f"{'🟢' if c['active'] else '⚪️'} #{c['id']} {c['name']}", callback_data=f"gr:cm:{c['id']}")]
               for c in rows]
    return ("📣 کمپین‌ها\nکد را با «شماره کمپین» در صفحه‌ی کد به کمپین وصل کن.",
            buttons + [[Btn("➕ کمپین تازه", callback_data="gr:cmnew")], back("gr:home")])


def camp_view(cid):
    c = b.STORE.campaign(cid)
    if not c:
        raise core.UserError("کمپین پیدا نشد.")
    r = b.STORE.campaign_report(cid)
    codes = [x["code"] for x in b.STORE.q("SELECT code FROM codes WHERE campaign_id = ? AND deleted = 0", cid)]
    text = (f"📣 #{cid} {c['name']} — {'فعال' if c['active'] else 'متوقف'}\n{date(c['starts_at'])} تا {date(c['ends_at'])}\n"
            f"کدها: {', '.join(codes) or '—'}\nاستفاده: {r['uses']} · کاربر: {r['users']}\nخرید: {r['purchases']} · "
            f"فروش: {b.money(r['sales'])}\nتخفیف: {b.money(r['discount'])} · اعتبار هدیه: {b.money(r['credit'])}")
    return text, [[Btn("توقف" if c["active"] else "ادامه", callback_data=f"gr:cmact:{cid}:{int(not c['active'])}")],
                  back("gr:camps")]


def agents_view(status, page):
    where = "status IN ('suspended','revoked','rejected')" if status == "off" else "status = ?"
    args = () if status == "off" else (status,)
    total = b.STORE.one(f"SELECT COUNT(*) c FROM agents WHERE {where}", *args)["c"]
    rows = b.STORE.q(f"SELECT * FROM agents WHERE {where} ORDER BY requested_at DESC LIMIT ? OFFSET ?",
                     *args, PAGE, page * PAGE)
    buttons = [[Btn(f"{r['user_id']} · ربات {r['bot_id']} · {AGENT[r['status']]}",
                    callback_data=f"gr:a:{r['bot_id']}:{r['user_id']}")] for r in rows]
    return f"🤝 نمایندگان: {total}", buttons + nav(f"gr:ags:{status}", page, total) + [back("gr:home")]


def agent_view(actor, bot_id, uid):
    r = b.STORE.agent(bot_id, uid)
    if not r:
        raise core.UserError("نماینده پیدا نشد.")
    text = (f"🤝 کاربر {uid} · ربات {bot_id}\nوضعیت: {AGENT[r['status']]}\nدرخواست: {date(r['requested_at'])}\n"
            f"{r['message'] or ''}\nدرصد اختصاصی: {'—' if r['percent'] is None else r['percent']}\n"
            f"{stats_text(bot_id, uid)}\n{money_lines(bot_id, uid)}")
    act = lambda title, status: Btn(title, callback_data=f"gr:as:{bot_id}:{uid}:{status}")
    row = {"pending": [act("✅ تأیید", "approved"), act("❌ رد", "rejected")],
           "approved": [act("⏸ تعلیق", "suspended"), act("لغو نمایندگی", "revoked")],
           "suspended": [act("✅ فعال‌سازی", "approved"), act("لغو نمایندگی", "revoked")]}.get(
        r["status"], [act("✅ فعال‌سازی", "approved")])
    buttons = [row, [Btn("✏️ درصد پورسانت", callback_data=f"gr:ap:{bot_id}:{uid}")]]
    if r["status"] == "approved" and may_code(actor):
        buttons.append([Btn("🎟 کد تخفیف اختصاصی", callback_data=f"gr:ac:{bot_id}:{uid}")])
    if b.can(actor, "finance.view"):
        buttons.append([Btn("💳 حساب مالی", callback_data=f"fin:u:{bot_id}:{uid}"),
                        Btn("🏧 برداشت‌ها", callback_data="fin:wq:0")])
    return text, buttons + [back("gr:ags:approved:0")]


def settings_view():
    lines, buttons = ["⚙️ دعوت و پورسانت"], []
    for key in REF_SETTINGS:
        lines.append(f"{conf.SPECS[key].description}: {b.STORE.setting(key) or '—'}")
        buttons.append(Btn(f"✏️ {key}", callback_data=f"gr:sv:{key}"))
    return "\n".join(lines), [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [back("gr:home")]


def allowed(actor, action, args):
    if action in ("home", "codes"):
        return any(b.can(actor, p) for p in ("plans.manage", "finance.approve", "agents.manage", "settings.manage"))
    if action in ("new",):
        return may_code(actor, args[0])
    if action in ("c", "cf", "cact", "cdel", "cdely", "cu"):
        c = b.STORE.code(args[0])
        return may_code(actor, c["kind"] if c else None)
    if action in ("camps", "cm", "cmnew", "cmact"):
        return may_code(actor)
    if action in ("ags", "a", "as", "asy", "ap"):
        return b.can(actor, "agents.manage")
    if action == "ac":
        return b.can(actor, "agents.manage") and may_code(actor)
    return action in ("set", "sv") and b.can(actor, "settings.manage")


@b.need()
async def on_admin(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    if not allowed(actor, action, args):
        return await q.answer("مجوز این کار را نداری.", show_alert=True)
    try:
        if action == "codes":
            view = codes_view(actor, max(0, int(args[0])))
        elif action == "new":
            return await ask(update, ctx, ("g_new", args[0]),
                             f"{KINDS[args[0]]}: «کد مقدار تعداد» را بفرست. مثال: YALDA 20 100", "gr:codes:0")
        elif action == "c":
            view = code_view(actor, args[0])
        elif action == "cf":
            code_row(actor, args[0])
            title = CODE_FIELDS[args[1]][1]
            return await ask(update, ctx, ("g_cf", args[0], args[1]),
                             f"{title} را بفرست (- یعنی بدون مقدار).", f"gr:c:{args[0]}")
        elif action == "cact":
            b.STORE.set_code(args[0], "active", int(args[1] == "1"), actor)
            view = code_view(actor, args[0])
        elif action == "cdel":
            view = (f"کد {args[0]} حذف شود؟", [[Btn("بله، حذف شود", callback_data=f"gr:cdely:{args[0]}")],
                                              back(f"gr:c:{args[0]}")])
        elif action == "cdely":
            b.STORE.delete_code(args[0], actor)
            view = codes_view(actor, 0)
        elif action == "cu":
            view = uses_view(actor, args[0], max(0, int(args[1])))
        elif action == "camps":
            view = camps_view()
        elif action == "cm":
            view = camp_view(int(args[0]))
        elif action == "cmnew":
            return await ask(update, ctx, ("g_camp",), "«نام | مدت به روز | چند روز دیگر شروع» را بفرست. "
                             "مثال: یلدا | 7 | 0", "gr:camps")
        elif action == "cmact":
            b.STORE.set_campaign(int(args[0]), args[1] == "1", actor)
            view = camp_view(int(args[0]))
        elif action == "ags":
            view = agents_view(args[0], max(0, int(args[1])))
        elif action == "a":
            view = agent_view(actor, int(args[0]), int(args[1]))
        elif action == "as":  # تأیید نهایی پیش از تغییر وضعیت
            view = (f"وضعیت نماینده {int(args[1])}: {AGENT[args[2]]}؟",
                    [[Btn("بله", callback_data=f"gr:asy:{args[0]}:{args[1]}:{args[2]}")],
                     back(f"gr:a:{args[0]}:{args[1]}")])
        elif action == "asy":
            bot_id, uid = int(args[0]), int(args[1])
            b.not_own_money(actor, uid)
            b.STORE.set_agent(bot_id, uid, args[2], actor)
            await b.notify(bot_id, uid, f"وضعیت نمایندگی تو: {AGENT[args[2]]}")
            view = agent_view(actor, bot_id, uid)
        elif action == "ap":
            return await ask(update, ctx, ("g_percent", int(args[0]), int(args[1])),
                             "درصد پورسانت این نماینده را بفرست (- یعنی درصد عمومی).", f"gr:a:{args[0]}:{args[1]}")
        elif action == "ac":
            return await ask(update, ctx, ("g_acode", int(args[0]), int(args[1])),
                             "«کد درصد تعداد» را بفرست. مثال: ALI10 10 50", f"gr:a:{args[0]}:{args[1]}")
        elif action == "set":
            view = settings_view()
        elif action == "sv":
            if args[0] not in REF_SETTINGS:
                raise core.UserError("تنظیم ناشناخته")
            return await ask(update, ctx, ("g_set", args[0]),
                             f"{conf.SPECS[args[0]].description}\nمقدار تازه (- یعنی پیش‌فرض):", "gr:set")
        else:
            view = admin_home(actor)
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


# ---------------- ورودی متنی ----------------
def three(text):
    parts = text.split()
    if len(parts) != 3:
        raise core.UserError("سه بخش لازم است: کد، مقدار، تعداد.")
    return parts[0], number(parts[1]), number(parts[2])


async def on_input(update, ctx, state):
    """از on_link صدا زده می‌شود. مجوز دوباره بررسی می‌شود؛ خطا = همان سؤال باز می‌ماند."""
    kind, text = state[0], update.message.text.strip()
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    staff = {"g_new": lambda: may_code(uid, state[1]), "g_cf": lambda: bool(code_row(uid, state[1])),
             "g_camp": lambda: may_code(uid), "g_percent": lambda: b.can(uid, "agents.manage"),
             "g_acode": lambda: b.can(uid, "agents.manage") and may_code(uid),
             "g_set": lambda: b.can(uid, "settings.manage")}
    if kind in staff and (bot_id != 0 or not staff[kind]()):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        if kind == "g_gift":
            c = b.STORE.redeem(bot_id, uid, text)
            await show(update, f"✅ هدیه ثبت شد: {KINDS[c['kind']]} {c['value']:,}", [back("w:home", "👛 کیف پول")])
        elif kind == "g_apply":
            b.STORE.request_agency(bot_id, uid, text)
            await show(update, "درخواست نمایندگی ثبت شد.", [back("g:agency")])
            await b.notify_staff("agents.manage", f"🤝 درخواست نمایندگی: کاربر {uid} ربات {bot_id}\n{text[:200]}")
        elif kind == "g_new":
            code, value, uses = three(text)
            b.STORE.create_code(code, state[1], value, uses, uid)
            await show(update, *code_view(uid, code))
        elif kind == "g_cf":
            column, _, input_kind = CODE_FIELDS[state[2]]
            value = None if text == "-" else text
            if value is not None and input_kind != "text":
                value = number(value)
                if input_kind == "day":
                    if not 0 <= value <= 3650:
                        raise core.UserError("بین ۰ تا ۳۶۵۰ روز")
                    value = int(time.time()) + value * DAY
            b.STORE.set_code(state[1], column, value, uid)
            await show(update, *code_view(uid, state[1]))
        elif kind == "g_camp":
            parts = [p.strip() for p in text.split("|")]
            if len(parts) not in (2, 3):
                raise core.UserError("مثال: یلدا | 7 | 0")
            cid = b.STORE.add_campaign(parts[0], number(parts[1]), uid, number(parts[2]) if len(parts) == 3 else 0)
            await show(update, *camp_view(cid))
        elif kind == "g_percent":
            b.not_own_money(uid, state[2])
            b.STORE.set_agent_percent(state[1], state[2], None if text == "-" else number(text), uid)
            await show(update, *agent_view(uid, state[1], state[2]))
        elif kind == "g_acode":
            code, percent, uses = three(text)
            row = b.STORE.agent(state[1], state[2])
            if not row or row["status"] != "approved":
                raise core.UserError("نماینده فعال نیست.")
            b.STORE.create_code(code, "percent", percent, uses, uid, agent=(state[1], state[2]))
            b.STORE.set_code(code, "bots", str(state[1]), uid)
            await show(update, *code_view(uid, code))
        elif kind == "g_set":
            b.STORE.set_setting(state[1], "" if text == "-" else text, uid)
            b.STORE.audit(uid, "set", state[1])
            await show(update, *settings_view())
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
