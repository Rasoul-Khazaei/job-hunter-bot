# 👷 Engineering Jobs — ربات کانال تلگرام

هر روز آگهی‌های **کار، کارآموزی و دکترا** در همه رشته‌های مهندسی (ایتالیا اول، بعد اروپا) رو از **Indeed**، **LinkedIn** و ایمیل‌های Job Alert لینکدین پیدا می‌کنه و تو کانال تلگرام پست می‌کنه — انگلیسی، با قالب ثابت و دکمه **Apply**.

## چطور کار می‌کنه
| کی | چی |
|---|---|
| هر روز صبح (~۶:۱۳ به وقت ایتالیا) | جستجوی کامل ← آگهی‌های جدید میرن تو صف ← ۶۰ تای اول پست میشن |
| هر ۲ ساعت از ۸:۳۷ تا ۲۲:۳۷ | ایمیل‌ها چک میشن ← ۶۰ پست بعدی از صف |

- پست‌ها بین رشته‌ها **قاطی** میشن (نه ۲۰ تا نرم‌افزار پشت سر هم)؛ کارآموزی‌ها و ایتالیا اول.
- هیچ آگهی‌ای دو بار پست نمیشه (`data/posted.json`). صف: `data/queue.json`.
- گیت‌هاب گاهی اجرای زمان‌بندی‌شده رو دیر شروع می‌کنه؛ طبیعیه.

## رشته‌ها (۱۸ تا)
🏗 Civil · 🌍 Environmental · 🌱 Sustainability & LCA · 🦺 HSE · ⚙️ Mechanical · 🚗 Automotive · ✈️ Aerospace · ⚡ Energy & Electrical · 📡 Electronics & Telecom · 💻 Software · 📊 Data & AI · 🧪 Chemical & Food · 🔩 Materials · 🧬 Biomedical · 🏭 Industrial & Management · 📐 Math & Physics · 🏛 Architecture & Design · 🔬 Research & PhD

## Secrets گیت‌هاب
| اسم | لازمه؟ |
|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ |
| `GMAIL_ADDRESS`، `GMAIL_APP_PASSWORD` | اختیاری (ایمیل‌های لینکدین) |
| `TELEGRAM_CHANNEL_ID` | اختیاری — اگه نذاری از `channel.id` تو `config.yaml` استفاده میشه |

## تنظیمات (`config.yaml`)
| چی | کجا |
|---|---|
| تعداد پست در هر نوبت | `channel.posts_per_run` |
| ساعت‌ها | `.github/workflows/post.yml` و `search.yml` (به وقت UTC) |
| کلمات جستجو | `queries` و `extra_queries` |
| رشته‌ها، ایموجی، هشتگ | `fields` |
| عنوان‌هایی که نیاد | `exclude_title_keywords` |
| زبان آگهی‌ها | `allowed_posting_languages` |

## دستورها (روی کامپیوتر/سرور)
```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=xxx
python main.py search --dry-run --countries italy --sites indeed   # فقط نمایش
python main.py intro      # پیام معرفی رو پست و پین می‌کنه
python main.py status     # وضعیت صف
```

## اگه دقیقه‌های رایگان گیت‌هاب تموم شد
ریپوی Private ماهی ۲۰۰۰ دقیقه رایگان داره و این ربات حدود ۱۷۰۰ دقیقه مصرف می‌کنه. اگه کم اومد: یا `posts_per_run` / تعداد نوبت‌ها رو کم کن، یا ریپو رو Public کن (Secretها مخفی می‌مونن).
