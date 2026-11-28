# -*- coding: utf-8 -*-
"""ادمین هوشمند کانال ایتا
python bot.py poll   -> بررسی پیام‌های رسیده در بله، تحلیل با هوش مصنوعی، انتشار یا ارسال برای تأیید
python bot.py hadith -> حدیث روزانه
python bot.py news   -> خبر روزانه (از RSS)
"""
import os, sys, json, time, re
import xml.etree.ElementTree as ET
from pathlib import Path
import requests

E = os.environ
BALE = E["BALE_TOKEN"]
OWNER = int(E["OWNER_ID"])                       # شناسه عددی شما در بله
ALLOWED = {int(x) for x in E.get("ALLOWED_IDS", "").split(",") if x.strip()} | {OWNER}
EITAA_TOKEN, EITAA_CHAT = E["EITAA_TOKEN"], E["EITAA_CHAT_ID"]
GROQ, MODEL = E["GROQ_API_KEY"], E.get("GROQ_MODEL", "openai/gpt-oss-120b")
HADITH_MODEL = E.get("HADITH_MODEL", MODEL)   # برای حدیث می‌توانید مدل دیگری بگذارید
AUTO = E.get("AUTO_PUBLISH", "true").lower() == "true"   # false = همیشه با تأیید شما
NEWS_FEEDS = [x for x in E.get("NEWS_FEEDS", "").split(",") if x.strip()]
NEWS_TOPIC = E.get("NEWS_TOPIC", "نیکوکاری و خیریه")
STATE = Path("state.json")

FOOTER = "🍀 مرکز نیکوکاری و گروه جهادی امام رضا علیه‌السلام بیرجند\n═✼🍃🌹🍃✼═\n🆔 @nikokari_emam_reza"

STYLE_SAMPLE = """✍️ به لطف خداوند و با همت خیر گرامی، مبلغ پنج میلیون تومان توسط آقای مهندس ....... از سجادشهر بیرجند در روز پنجشنبه، پنجم آذر ماه برای رفع مشکلات مددجویان مرکز نیکوکاری امام رضا علیه‌السلام واریز شد.

🕊 از خیرین گرامی و همراهان عزیز تقاضا داریم برای شادی روح پدر آقای مهندس ....... یک فاتحه قرائت فرمایند.

🌸 خدایا، به حرمتِ امام رضا علیه‌السلام و به حقِ اهل بیت علیهم‌السلام، این دستِ بخشنده را در پناه خودت نگه دار؛ برکت را مهمان خانه‌شان کن، بلا را از زندگی‌شان دور بگردان، رحمت و مغفرت را نصیب پدر مرحومشان فرمای و اجر این خدمت را در دنیا و آخرت مضاعف گردان. 🤲🌹

از محبت و همراهی همه خیرین گرامی صمیمانه سپاسگزاریم. 🌸"""

# ---------- ابزارها ----------
def load():
    return json.loads(STATE.read_text("utf-8")) if STATE.exists() else {"offset": 0, "used": [], "seen": []}

def save(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")

def bale(method, **p):
    r = requests.post(f"https://tapi.bale.ai/bot{BALE}/{method}", json=p, timeout=40)
    return r.json()

def tell_owner(text, buttons=None):
    p = {"chat_id": OWNER, "text": text}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": [buttons]}
    return bale("sendMessage", **p)

def publish(text):
    """ارسال به ایتا. خروجی: (موفق؟, پاسخ خام ایتایار)"""
    try:
        r = requests.post(f"https://eitaayar.ir/api/{EITAA_TOKEN}/sendMessage",
                          data={"chat_id": EITAA_CHAT, "text": text, "title": text[:40]}, timeout=40)
        raw = f"HTTP {r.status_code}: {r.text[:300]}"
        try:
            j = r.json()
            flag = j.get("ok", j.get("status", j.get("success")))
            ok = r.ok and flag in (True, "ok", "OK", "success", 1, "true")
        except Exception:
            ok = False
    except Exception as ex:
        ok, raw = False, f"خطای اتصال: {ex}"
    print("eitaa:", raw)
    return ok, raw

def ai(prompt, js=False, model=None):
    body = {"model": model or MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0.4}
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers={"Authorization": f"Bearer {GROQ}"}, json=body, timeout=120)
    if not r.ok:
        raise RuntimeError(f"Groq {r.status_code}: {r.text[:300]}")
    t = r.json()["choices"][0]["message"]["content"].strip()
    if js:
        m = re.search(r"\{.*\}", t, re.S)   # استخراج JSON از میان متن
        return json.loads(m.group(0))
    return t

def deliver(text, force_review=False, note=None):
    """خودکار منتشر کن، یا برای تأیید به مالک بفرست."""
    if note:
        tell_owner(note)
    if AUTO and not force_review:
        ok, raw = publish(text)
        tell_owner(("✅ ایتایار تأیید کرد." if ok else "❌ انتشار در ایتا ناموفق بود.") + f"\nپاسخ ایتایار:\n{raw}")
    else:
        tell_owner(text, [{"text": "✅ انتشار", "callback_data": "ok"},
                          {"text": "❌ رد", "callback_data": "no"}])

# ---------- تحلیل پیام‌های دریافتی ----------
def process_incoming(raw):
    prompt = f"""تو نویسنده‌ی حرفه‌ای و ادیب پست‌های کانال «مرکز نیکوکاری و گروه جهادی امام رضا علیه‌السلام بیرجند» هستی.
یک همکار پیام زیر را فرستاده است. اگر پیام مربوط به نیکوکاری است (واریز کمک، گزارش خدمات، نیاز مددجو، اطلاع‌رسانی خیریه و...) آن را به یک پست کامل، گرم و ادبیِ فارسی تبدیل کن؛ در غیر این صورت relevant=false بگذار.

ساختار پست (مثل نمونه):
۱) بند اول با ✍️: گزارش خبر به فارسی روان و رسمی، با تمام اطلاعات پیام (مبلغ، نام، تاریخ، مکان، هدف) بدون کم و زیاد.
۲) بند 🕊: فقط اگر در پیام آمده که کمک به نیت شادی روح فرد درگذشته خاصی است، از خیرین برای آن فرد خاص درخواست فاتحه کن؛ وگرنه این بند را حذف کن.
۳) بند 🌸: یک دعای زیبا، ادبی و بلند برای خیر، خانواده و (در صورت وجود) متوفی بنویس؛ با واژگان دعایی و عبارت‌های «به حرمت اهل بیت علیهم‌السلام». دعا را کلیشه‌ای و کوتاه ننویس و هر بار متفاوت و خلاقانه بنویس.
۴) یک جمله‌ی قدردانی کوتاه با 🌸.

قوانین سخت:
- هیچ مبلغ، نام، تاریخ یا مکانی را از خودت اضافه یا عوض نکن. اگر نام خیر ذکر نشده، بنویس «خیر گرامی» و چیزی نساز.
- مبلغ را به حروف فارسی بنویس (مثلاً «پنج میلیون تومان»).
- املا و نگارش فارسی کاملاً درست؛ علامت «علیه‌السلام» را به همین شکل بنویس.
- فقط متن پست را بنویس، بدون توضیح اضافه.

--- نمونه‌ی کامل و مطلوب ---
{STYLE_SAMPLE}
--- پایان نمونه ---

پیام دریافتی:
\"\"\"{raw}\"\"\"

فقط JSON بده: {{"relevant": true/false, "post": "متن نهایی پست بدون امضای انتهایی"}}"""
    res = ai(prompt, js=True)
    if not res.get("relevant"):
        return None
    return res["post"].strip() + "\n\n" + FOOTER

def poll():
    st = load()
    data = bale("getUpdates", offset=st["offset"], timeout=0)
    for u in data.get("result", []):
        st["offset"] = u["update_id"] + 1
        try:
            if "callback_query" in u:
                cq = u["callback_query"]
                if cq["from"]["id"] != OWNER:
                    continue
                draft = cq["message"].get("text", "")
                bale("answerCallbackQuery", callback_query_id=cq["id"])
                if cq["data"] == "ok" and draft:
                    ok, raw = publish(draft)
                    tell_owner(("✅ ایتایار تأیید کرد." if ok else "❌ انتشار در ایتا ناموفق بود.") + f"\nپاسخ ایتایار:\n{raw}")
                else:
                    tell_owner("🗑 رد شد.")
            elif "message" in u:
                m = u["message"]
                text = m.get("text") or m.get("caption")
                if m["from"]["id"] in ALLOWED and text and not text.startswith("/"):
                    post = process_incoming(text)
                    if post:
                        deliver(post)
                    else:
                        tell_owner("ℹ️ این پیام مرتبط با نیکوکاری تشخیص داده نشد و منتشر نشد.")
        except Exception as ex:
            print("error:", ex)
            tell_owner(f"⚠️ خطا در پردازش یک پیام: {ex}")
    save(st)

# ---------- حدیث روزانه ----------
def hadith():
    st = load()
    items = json.loads(Path("hadiths.json").read_text("utf-8"))
    fresh = [h for h in items if h["id"] not in st["used"]]
    if fresh:   # از فهرست تأییدشده‌ی خودتان: متن دقیقاً همان است که نوشته‌اید
        h = fresh[0]
        who = f"🗣 {h['narrator']}\n" if h.get("narrator") else ""
        text = f"📖 {h.get('title', 'حدیث امروز')}\n\n{who}«{h['text']}»\n\n📚 منبع: {h['source']}\n\n{FOOTER}"
        st["used"].append(h["id"]); save(st)
        deliver(text)
        if len(fresh) <= 5:
            tell_owner(f"ℹ️ فقط {len(fresh) - 1} حدیث دیگر در فهرست باقی مانده است. لطفاً حدیث جدید اضافه کنید.")
    elif E.get("HADITH_AI_FALLBACK", "false").lower() != "true":
        tell_owner("ℹ️ فهرست حدیث‌های تأییدشده (hadiths.json) خالی یا تمام شده است. برای جلوگیری از انتشار حدیث نادرست، چیزی منتشر نشد. لطفاً حدیث جدید به فهرست اضافه کنید.")
    else:       # پیشنهاد هوش مصنوعی: همیشه با تأیید دستی
        prompt = """یک حدیث معتبر و مشهور از معصومین علیهم‌السلام درباره نیکوکاری، انفاق، کمک به دیگران یا شاد کردن دل مؤمن سرچ کن و پیشنهاد بده.
فقط حدیثی بیاور که مطمئنی صحیح و مشهور است. متن عربی (اختیاری)، ترجمه فارسی، و منبع دقیق (کتاب، جلد، صفحه/باب) بنویس. اگر مطمئن نیستی، نیاور.
فقط JSON: {"text":"ترجمه فارسی","source":"منبع دقیق","narrator":"معصوم گوینده"}"""
        h = ai(prompt, js=True, model=HADITH_MODEL)
        text = f"📖 حدیث امروز\n\n«{h['text']}»\n\n🗣 {h.get('narrator','')}\n📚 منبع: {h['source']}\n\n{FOOTER}"
        deliver(text, force_review=True,
                note="⚠️ فهرست حدیث‌های تأییدشده خالی است. این حدیث را هوش مصنوعی پیشنهاد داده؛ حتماً منبعش را بررسی کنید.")

# ---------- خبر روزانه ----------
def news():
    st = load()
    items = []
    for url in NEWS_FEEDS:
        try:
            root = ET.fromstring(requests.get(url, timeout=30).content)
            for it in root.iter("item"):
                link = (it.findtext("link") or "").strip()
                if link and link not in st["seen"]:
                    items.append({"title": it.findtext("title"), "desc": re.sub("<[^>]+>", "", it.findtext("description") or "")[:400], "link": link})
        except Exception as ex:
            print("feed error", url, ex)
    if not items:
        return
    items = items[:15]
    prompt = f"""از فهرست خبرهای زیر، مرتبط‌ترین را برای کانالی با موضوع «{NEWS_TOPIC}» انتخاب کن و آن را در ۳ تا ۵ خط فارسی روان خلاصه کن، بدون افزودن اطلاعاتی که در خبر نیست.
{json.dumps(items, ensure_ascii=False)}
فقط JSON: {{"index": عدد, "summary": "متن"}} ؛ اگر هیچ‌کدام مرتبط نیست {{"index": -1}}"""
    res = ai(prompt, js=True)
    if res.get("index", -1) < 0:
        return
    it = items[res["index"]]
    st["seen"] = (st["seen"] + [it["link"]])[-300:]; save(st)
    deliver(f"📰 خبر روز\n\n{res['summary']}\n\n🔗 منبع: {it['link']}\n\n{FOOTER}")

if __name__ == "__main__":
    {"poll": poll, "hadith": hadith, "news": news}[sys.argv[1]]()
