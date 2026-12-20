# 👷 Engineering Jobs — ربات کانال تلگرام

هر روز آگهی‌های **کار، کارآموزی و دکترا** در همه رشته‌های مهندسی (ایتالیا اول، بعد اروپا) و **کارهای عمومی ایتالیا** رو از **Indeed** پیدا می‌کنه و تو کانال تلگرام پست می‌کنه — انگلیسی، با قالب ثابت و دکمه **Apply**.

## چطور کار می‌کنه
- هر روز ساعت **۰۰:۰۰، ۰۶:۰۰، ۱۵:۰۰ و ۲۱:۰۰** (به وقت ایتالیا): حدود ۱۵ دقیقه قبلش تو Indeed جستجو می‌کنه و سر ساعت **همه** آگهی‌های جدید رو پست می‌کنه.
- سرعت پست: حدود ۱۸ پست در دقیقه (سقف تلگرام برای کانال).
- پست‌ها **رشته به رشته** میان: اول یه پیام سرتیتر برای هر رشته (مثلاً 🏗 CIVIL ENGINEERING — ۱۲ آگهی)، بعد آگهی‌هاش؛ داخل هر رشته ایتالیا اول.
- آخر هر نوبت یه **فهرست** پست و پین میشه: لیست رشته‌ها با تعداد و لینک پرش به هر بخش، و تعداد بر اساس کشور. هشتگ‌ها: رشته، کشور، نوع (#Internship/#Job/#PhD) و زبان آگهی.
- هیچ آگهی‌ای دو بار پست نمیشه (`data/posted.json`).
- گیت‌هاب گاهی اجرای زمان‌بندی‌شده رو دیر شروع می‌کنه؛ ربات تا ۴ ساعت دیرتر هم اون نوبت رو انجام میده.
- دکمه **Run workflow** تو تب Actions = اجرای فوری.

## رشته‌ها (۱۸ تا + کارهای عمومی)
🏗 Civil · 🌍 Environmental · 🌱 Sustainability & LCA · 🦺 HSE · ⚙️ Mechanical · 🚗 Automotive · ✈️ Aerospace · ⚡ Energy & Electrical · 📡 Electronics & Telecom · 💻 Software · 📊 Data & AI · 🧪 Chemical & Food · 🔩 Materials · 🧬 Biomedical · 🏭 Industrial & Management · 📐 Math & Physics · 🏛 Architecture & Design · 🔬 Research & PhD
+ 🧰 General Jobs (ایتالیا: پاره‌وقت، رستوران و هتل، فروشگاه، انبار، پیک، خدمات مشتری…)

## Secrets گیت‌هاب
| اسم | لازمه؟ |
|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ |

## تنظیمات (`config.yaml`)
| چی | کجا |
|---|---|
| تعداد پست در هر نوبت (۰ = نامحدود) | `channel.posts_per_run` |
| ساعت‌ها | `schedule.slots` (به وقت ایتالیا) |
| کارهای عمومی | `general_jobs` |
| کلمات جستجو | `queries` و `extra_queries` |
| رشته‌ها، ایموجی، هشتگ | `fields` |
| عنوان‌هایی که نیاد | `exclude_title_keywords` |
| زبان آگهی‌ها | `allowed_posting_languages` |

## دستورها (روی کامپیوتر/سرور)
```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=xxx
python main.py search --dry-run --countries italy --sites indeed   # فقط نمایش
python main.py run --force   # همین الان جستجو و پست
python main.py intro      # پیام معرفی رو پست و پین می‌کنه
python main.py status     # وضعیت صف
```

## اگه دقیقه‌های رایگان گیت‌هاب تموم شد
ریپوی Private ماهی ۲۰۰۰ دقیقه رایگان داره. با پست نامحدود و ۴ نوبت در روز احتمالاً بیشتر از این لازمه. راه‌حل: ریپو رو **Public** کن (Settings ← General ← Danger Zone ← Change visibility) — برای ریپوهای Public دقیقه‌ها نامحدود و رایگانه و Secretها همچنان مخفی می‌مونن.
