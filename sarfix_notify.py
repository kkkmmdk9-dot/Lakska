# -*- coding: utf-8 -*-
"""SARFIX — اعلان‌ها: رسید خرید، هشدار اشتراک (زمان‌بند) و صفحه‌ی روشن/خاموش (nt:).
هر هشدار زمان‌بند با STORE.once فقط یک بار فرستاده می‌شود و عملیات مالی ندارد."""
import asyncio, logging, time
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_finance as fin
import sarfix_settings as conf

log = logging.getLogger("sarfix.notify")
DAY = 86400
SOON = 3 * DAY


async def receipt(purchase_id):
    p = b.STORE.one("SELECT x.*, s.expires_at, pl.title FROM purchases x JOIN subscriptions s ON s.id = x.sub_id "
                    "JOIN plans pl ON pl.id = x.plan_id WHERE x.id = ?", purchase_id)
    renewal = b.STORE.one("SELECT 1 FROM purchases WHERE bot_id = ? AND user_id = ? AND plan_id = ? AND id < ? "
                          "AND status = 'paid'", p["bot_id"], p["user_id"], p["plan_id"], p["id"])
    await b.alert("renewal" if renewal else "purchase", p["bot_id"], p["user_id"],
                  f"🧾 رسید {'تمدید' if renewal else 'خرید'} #{p['id']}\n{p['title']} · {b.money(p['price'])}\n"
                  f"اعتبار تا {fin.date(p['expires_at'])}")


async def scan(now=None):
    now = int(now or time.time())
    base = ("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id "
            "WHERE s.status = 'active' AND ")
    # «پایان» فقط برای سه روز اخیر، تا پس از اولین استقرار اشتراک‌های قدیمی پیام نگیرند
    checks = (
        ("sub_expiring", base + "s.expires_at > ? AND s.expires_at <= ?", (now, now + SOON),
         lambda s: f"⏰ اشتراک {s['title']} تا {fin.date(s['expires_at'])} تمام می‌شود. تمدید: /plans"),
        ("sub_expired", base + "s.expires_at <= ? AND s.expires_at > ?", (now, now - SOON),
         lambda s: f"⌛️ اشتراک {s['title']} تمام شد. تمدید: /plans"),
        ("quota", base + "s.expires_at > ? AND s.used_bytes >= s.volume_bytes", (now,),
         lambda s: f"📉 حجم اشتراک {s['title']} تمام شد. خرید دوباره: /plans"),
    )
    for event, sql, args, text in checks:
        for s in b.STORE.q(sql, *args):
            stamp = s["volume_bytes"] if event == "quota" else s["expires_at"]
            # ربات خاموش: بعداً دوباره بررسی می‌شود. اعلان خاموش: ثبت می‌شود تا روشن‌کردن سیل پیام نسازد
            if s["bot_id"] in b.CHILDREN and b.STORE.once(f"{event}:{s['id']}:{stamp}") \
                    and not b.STORE.is_blocked(s["bot_id"], s["user_id"]):
                await b.alert(event, s["bot_id"], s["user_id"], text(s))


async def scan_loop():
    while True:
        try:
            await scan()
        except Exception:
            log.exception("notification scan failed")
        await asyncio.sleep(600)


def view():
    buttons = [[Btn(f"{'✅' if b.enabled(k) else '▫️'} {title}", callback_data=f"nt:set:{k}:{int(not b.enabled(k))}")]
               for k, (title, _) in conf.EVENTS.items()]
    return "🔔 اعلان‌ها (با لمس روشن یا خاموش می‌شود)", buttons + [fin.back("adm:home")]


@b.need("settings.manage")
async def on_notices(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    if action == "set" and args[0] in conf.EVENTS:
        actor = update.effective_user.id
        b.STORE.set_setting(f"notif_{args[0]}", "1" if args[1] == "1" else "0", actor)
        b.STORE.audit(actor, "set", f"notif_{args[0]}={args[1]}")
    await fin.show(update, *view())
