# 🤖 ربات جاب‌یاب اروپا (Job Hunter Bot)

هر روز صبح خودش تو **Indeed** (۲۱ کشور اروپایی) و **LinkedIn** (اتحادیه اروپا، بریتانیا، سوئیس) می‌گرده و هر کارآموزی یا کار جدیدِ مرتبط رو با یک قالب ثابت و دکمه **✅ اپلای** تو تلگرام برات می‌فرسته.

**حوزه‌ها (بر اساس رزومه‌ت):** LCA و پایداری (EPD، GHG، CSRD، ESG) · مهندسی محیط زیست · مهندسی عمران · HSE · رمدیشن و آب زیرزمینی

**ترتیب ارسال:** اول کارآموزی‌ها ← بعد کار ← بعد PhD؛ داخل هرکدوم اول ایتالیا و آلمان.

---

## نمونه پیام

```
🎓 کارآموزی  |  🌱 LCA و پایداری
━━━━━━━━━━━━━━━
📌 عنوان: Werkstudent Produktnachhaltigkeit und Life Cycle Assessment
🏢 شرکت: BMW Group
📍 محل: Munich, Bavaria, Germany  🇩🇪 آلمان
🗣 زبان آگهی: انگلیسی
⚠️ زبان لازم (احتمالی): آلمانی
📅 تاریخ انتشار: 2026-12-19
🔎 منبع: LinkedIn
🔗 لینک اپلای: باز کردن
[ ✅ اپلای ]  [ 🔎 آگهی در LinkedIn ]
```

هر روز اول یک **گزارش خلاصه** میاد (تعداد کل، به تفکیک حوزه و کشور). اگه بیشتر از ۴۰ مورد باشه، لیست کامل به‌صورت فایل CSV هم میاد.

---

## راه‌اندازی (۱۵ دقیقه، رایگان)

### ۱) ساخت ربات تلگرام
1. تو تلگرام به **@BotFather** پیام بده ← `/newbot`
2. یه اسم و یه یوزرنیم (آخرش `bot`) بده
3. **توکن** رو کپی کن (شبیه `7123456789:AAH...`)

### ۲) گرفتن Chat ID
1. ربات خودت رو باز کن و `/start` بزن
2. تو مرورگر این آدرس رو باز کن (توکن خودت رو بذار):
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
3. عدد جلوی `"chat":{"id":` همون **Chat ID** توئه
   (یا با پایتون: `python get_chat_id.py <TOKEN>`)

### ۳) گذاشتن کد روی GitHub
1. تو github.com یه ریپوی جدید **Private** بساز (مثلاً `job-hunter-bot`)
2. **Add file ← Upload files** ← همه فایل‌های این پوشه رو بکش و رها کن
3. ⚠️ پوشه `.github` مخفیه و ممکنه آپلود نشه. اگه نشد:
   **Add file ← Create new file** ← اسمش رو بنویس `.github/workflows/daily.yml` ← محتوای فایل `daily.yml` رو paste کن ← Commit

### ۴) گذاشتن توکن و Chat ID (Secrets)
ریپو ← **Settings ← Secrets and variables ← Actions ← New repository secret**

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | توکن مرحله ۱ |
| `TELEGRAM_CHAT_ID` | عدد مرحله ۲ |

### ۵) تست و روشن کردن
تب **Actions** ← **Daily job hunt** ← **Run workflow**
چند دقیقه بعد پیام‌ها میاد. از اینجا به بعد **هر روز ساعت ۷:۱۳ صبح (به وقت ایتالیا)** خودکار اجرا میشه.

---

## تنظیمات (`config.yaml`)

| چی می‌خوای عوض کنی | کجا |
|---|---|
| کلمات جستجو | `queries` |
| کشورها | `indeed_countries` / `linkedin.locations` |
| کلمات عنوانی که هر حوزه رو مشخص می‌کنه | `categories` |
| حذف عنوان‌های سینیور/مدیر و … | `exclude_title_keywords` (اگه سینیور هم می‌خوای `senior` رو پاک کن) |
| آگهی‌های آلمانی‌زبان هم بیاد | `allowed_posting_languages` ← `de` اضافه کن |
| حداکثر پیام در روز | `max_messages` |
| ساعت اجرا | فایل `.github/workflows/daily.yml` ← خط `cron` (به وقت UTC) |

⚠️ آگهی‌هایی که متنشون **آلمانی، فرانسوی، هلندی و …** نوشته شده فعلاً حذف میشن (چون معمولاً اون زبان رو لازم دارن). انگلیسی و ایتالیایی میاد.

---

## نکته‌ها
- **تکراری نمیاد:** آگهی‌های ارسال‌شده تو `data/seen.json` ذخیره میشن.
- **لینکدین** گاهی محدودیت (429) میده؛ ربات صبر می‌کنه و دوباره امتحان می‌کنه، و اگه نشد تو گزارش روزانه می‌نویسه. ایندید پایدارتره.
  اگه لینکدین زیاد بلاک شد، می‌تونی پراکسی بذاری: Secret به اسم `JOBSPY_PROXIES` با فرمت `user:pass@host:port`
- **هزینه:** هر اجرا حداکثر حدود ۱۵ دقیقه‌ست؛ ریپوی Private ماهی ۲۰۰۰ دقیقه رایگان داره — کافیه.

## اجرا روی سرور (به‌جای GitHub)
```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=xxx TELEGRAM_CHAT_ID=123
python main.py --test-telegram        # تست اتصال
python main.py --dry-run --hours 72   # فقط نمایش، بدون ارسال
python main.py                        # اجرای واقعی
# cron روزانه:
# 13 7 * * * cd /path/job-hunter-bot && /usr/bin/python3 main.py >> bot.log 2>&1
```
