# -*- coding: utf-8 -*-
"""SARFIX — تعریف مرکزی تنظیمات: پیش‌فرض، بازه‌ی مجاز و توضیح. مقدار فعلی در جدول settings است."""
from typing import NamedTuple, Optional
import sarfix_core as core


class Spec(NamedTuple):
    description: str
    default: str = ""               # خالی = پیش‌فرض از متغیر محیطی یا «تنظیم‌نشده»
    low: Optional[int] = None       # اگر low داشته باشد عددی است
    high: Optional[int] = None
    env: str = ""                   # نام ویژگی Cfg برای محدودیت‌هایی که پیش‌فرض‌شان از محیط می‌آید
    unit: int = 1                   # ضریب تبدیل مقدار پنل به واحد پایه


MB = 1024 ** 2

SPECS = {
    "open_public": Spec("باز بودن ربات برای عموم (0/1)؛ خالی = متغیر OPEN_TO_PUBLIC"),
    "cost_percent": Spec("درصد هزینه پیش از محاسبه‌ی پورسانت", "0", 0, 100),
    "ref_levels": Spec("درصد پورسانت سطح‌ها، مثل 10,5؛ خالی = بدون پورسانت"),
    "referral_enabled": Spec("سیستم دعوت و پورسانت (0/1)", "1", 0, 1),
    "ref_fixed": Spec("مبلغ ثابت پورسانت سطح اول برای هر خرید (علاوه بر درصد)", "0", 0, 10 ** 12),
    "ref_min_purchase": Spec("حداقل مبلغ خرید برای پورسانت", "0", 0, 10 ** 12),
    "ref_max": Spec("سقف پورسانت هر خرید برای هر نفر (0 = بدون سقف)", "0", 0, 10 ** 12),
    "ref_first_only": Spec("پورسانت فقط برای اولین خرید هر کاربر (0/1)", "0", 0, 1),
    "ref_plans": Spec("کد پلن‌های مشمول پورسانت، مثل 10g,20g؛ خالی = همه"),
    "ref_hold_days": Spec("روز انتظار تا پورسانت قابل برداشت شود", "0", 0, 365),
    "max_bots_per_user": Spec("سقف ربات فرزند هر کاربر", "3", 0, 1000),
    "min_withdraw": Spec("حداقل برداشت", "0", 0, 10 ** 12),
    "rate_per_minute": Spec("سقف درخواست هر کاربر در دقیقه", "20", 0, 1000),
    "payment_info": Spec("راهنمای واریز؛ تا خالی است شارژ کیف پول غیرفعال است"),
    "support": Spec("متن پشتیبانی"),
    "currency": Spec("واحد پول", "تومان"),
    "free_daily_mb": Spec("سهمیه‌ی رایگان روزانه (مگابایت)؛ volume پلن free مقدم است",
                          low=0, high=1024 * 1024, env="free_daily", unit=MB),
    "max_file_mb": Spec("سقف حجم هر فایل (مگابایت)؛ max_file_mb پلن مقدم است",
                        low=1, high=4096, env="max_file", unit=MB),
    "public_ttl_hours": Spec("اعتبار لینک عمومی (ساعت)", low=1, high=720, env="public_ttl", unit=3600),
    "private_ttl_minutes": Spec("اعتبار لینک خصوصی (دقیقه)", low=1, high=1440, env="private_ttl", unit=60),
    "private_max_downloads": Spec("دفعات دانلود لینک خصوصی", low=1, high=100, env="private_max"),
    "max_queue_jobs": Spec("سقف کل دانلودهای در صف و در حال اجرا؛ بیشتر از آن «سرور شلوغ است»", "20", 1, 500),
    "download_timeout_minutes": Spec("مهلت هر تلاش دانلود (دقیقه)", "30", 1, 600),
    "retry_count": Spec("تلاش دوباره پس از خطای گذرا", "2", 0, 5),
    "max_active_links": Spec("سقف لینک فعال و دانلود جاری هر کاربر", "20", 1, 1000),
    "max_concurrent": Spec("دانلود هم‌زمان کل سرویس", low=1, high=10, env="max_concurrent"),
}


# اعلان‌ها: کلید = (عنوان، پیش‌فرض). هر کدام یک تنظیم notif_<کلید> است.
EVENTS = {
    "purchase": ("خرید موفق (رسید)", "1"), "renewal": ("تمدید موفق (رسید)", "1"),
    "sub_expiring": ("نزدیک شدن به پایان اشتراک", "1"), "sub_expired": ("پایان اشتراک", "1"),
    "quota": ("اتمام حجم اشتراک", "1"), "topup_ok": ("تأیید پرداخت و افزایش کیف پول", "1"),
    "topup_no": ("رد پرداخت", "1"), "wallet": ("اصلاح کیف پول و بازپرداخت", "1"),
    "withdraw_new": ("ثبت درخواست برداشت (به مدیران)", "1"), "withdraw_done": ("نتیجه‌ی برداشت (به کاربر)", "1"),
    "ticket_new": ("ثبت تیکت و پیام کاربر (به مدیران)", "1"), "ticket_reply": ("پاسخ تیکت (به کاربر)", "1"),
    "download_done": ("اتمام دانلود (پیام جدا)", "0"), "download_error": ("خطای دانلود (پیام جدا)", "0"),
}
SPECS.update({f"notif_{k}": Spec(f"اعلان {title} (0/1)", default, 0, 1) for k, (title, default) in EVENTS.items()})


def levels(text):
    try:
        return [int(x) for x in text.split(",") if x.strip()]
    except ValueError:
        raise core.UserError("مثال درست: 10,5")


def validate(key, value):
    """مقدار تمیزشده، یا UserError."""
    spec = SPECS.get(key)
    if not spec:
        raise core.UserError("تنظیم ناشناخته")
    value = str(value).strip()
    if not value:
        return ""
    if key == "open_public" and value not in ("0", "1"):
        raise core.UserError("فقط 0 یا 1")
    if key == "ref_levels":
        parts = levels(value)
        if any(p < 0 for p in parts) or sum(parts) > 100:
            raise core.UserError("مجموع درصدها باید بین ۰ و ۱۰۰ باشد.")
    if spec.low is not None:
        if not value.isdecimal() or not spec.low <= int(value) <= spec.high:
            raise core.UserError(f"عدد نامعتبر؛ بازه‌ی مجاز {spec.low} تا {spec.high}")
        value = str(int(value))
    return value
