# -*- coding: utf-8 -*-
"""ادمین هوشمند کانال ایتا
python bot.py poll   -> بررسی پیام‌های رسیده در بله، تحلیل با هوش مصنوعی، انتشار یا ارسال برای تأیید
python bot.py hadith -> حدیث روزانه
python bot.py news   -> خبر روزانه (از RSS)
"""
import os, sys, json, time, re, mimetypes, random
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
WINDOW = int(E.get("BUNDLE_WINDOW", "45"))   # ثانیه: پیام‌های پشت‌سرهم یک فرستنده در این فاصله یک پست حساب می‌شوند
IMAGE_AUTO = E.get("IMAGE_AUTO_PUBLISH", "false").lower() == "true"   # عکس‌ها پیش‌فرض با تأیید دستی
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
    return json.loads(STATE.read_text("utf-8")) if STATE.exists() else {"offset": 0, "used": [], "seen": [], "pending": {}}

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

def _eitaa(method, data, files=None):
    """فراخوانی ایتایار. خروجی: (موفق؟, پاسخ خام, شناسه پیام)"""
    try:
        r = requests.post(f"https://eitaayar.ir/api/{EITAA_TOKEN}/{method}", data=data, files=files, timeout=120)
        raw = f"HTTP {r.status_code}: {r.text[:300]}"
        try:
            j = r.json()
        except Exception:
            return False, raw, None
        flag = j.get("ok", j.get("status", j.get("success")))
        ok = r.ok and flag in (True, "ok", "OK", "success", 1, "true")
        res = j.get("result")
        return ok, raw, (res.get("message_id") if isinstance(res, dict) else None)
    except Exception as ex:
        return False, f"خطای اتصال: {ex}", None

def publish(text, reply_to=None):
    """ارسال متن به ایتا. خروجی: (موفق؟, پاسخ خام ایتایار)"""
    data = {"chat_id": EITAA_CHAT, "text": text, "title": text[:40]}
    if reply_to:
        data["reply_to_message_id"] = reply_to
    ok, raw, _ = _eitaa("sendMessage", data)
    if not ok and reply_to:      # اگر Reply پذیرفته نشد، بدون Reply
        data.pop("reply_to_message_id")
        ok, raw, _ = _eitaa("sendMessage", data)
    print("eitaa:", raw)
    return ok, raw

LAYOUT = {2: [2], 3: [1, 2], 4: [2, 2], 5: [2, 3], 6: [3, 3], 7: [3, 4], 8: [4, 4], 9: [3, 3, 3], 10: [3, 3, 4]}

def _pillow():
    try:
        from PIL import Image, ImageOps
    except ImportError:          # اگر روی سرور نصب نبود، خودش نصب می‌کند
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "pillow"])
        from PIL import Image, ImageOps
    return Image, ImageOps

def make_collage(imgs):
    """چند عکس (bytes, name, mime) را در یک عکس کولاژ شده‌ی تمیز ترکیب می‌کند."""
    import io
    Image, ImageOps = _pillow()
    pics = [ImageOps.exif_transpose(Image.open(io.BytesIO(c))).convert("RGB") for c, _, _ in imgs]
    W, G, MAXH = 1600, 12, 1100
    rows, i = [], 0
    for k in LAYOUT[len(pics)]:
        rows.append(pics[i:i + k]); i += k
    built = []
    for r in rows:
        ar = sum(p.width / p.height for p in r)
        h = min((W - G * (len(r) - 1)) / ar, MAXH)
        row = [p.resize((max(1, round(p.width / p.height * h)), max(1, round(h)))) for p in r]
        built.append((row, sum(p.width for p in row) + G * (len(row) - 1), max(1, round(h))))
    H = sum(h for _, _, h in built) + G * (len(built) - 1)
    canvas = Image.new("RGB", (W, H), "white")
    y = 0
    for row, rw, h in built:
        x = (W - rw) // 2
        for p in row:
            canvas.paste(p, (x, y)); x += p.width + G
        y += h + G
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=88)
    return out.getvalue(), "collage.jpg", "image/jpeg"

def publish_photo(text, imgs, st=None):
    """عکس(ها) + متن. چند عکس → یک کولاژ، قبل از متن؛ متن به‌صورت کپشن به آن چسبیده است.
    اگر ایتایار کپشن را نپذیرفت: اول عکس و سپس متن به‌صورت Reply روی عکس. هیچ عکسی بعد از متن نمی‌آید."""
    if isinstance(imgs, tuple):
        imgs = [imgs]
    title = text[:40]
    def send(img, cap):
        content, name, mime = img
        data = {"chat_id": EITAA_CHAT, "title": title}
        if cap:
            data["caption"] = cap
        return _eitaa("sendFile", data, {"file": (name, content, mime)})
    if len(imgs) > 1:
        try:
            imgs = [make_collage(imgs)]
        except Exception as ex:      # اگر کولاژ ساخته نشد: همه‌ی عکس‌ها اول، متن آخر
            print("collage failed:", ex)
            for img in imgs:
                ok, raw, _ = send(img, None)
                if not ok:
                    return False, raw
                time.sleep(1.5)
            ok, raw = publish(text)
            return ok, "کولاژ ساخته نشد؛ عکس‌ها و بعد متن ارسال شد.\n" + raw
    used = False
    long_ok = True if st is None else st.get("eitaa_long", True)
    if len(text) <= 1024 or long_ok:
        ok, raw, mid = send(imgs[0], text)
        print("eitaa file:", raw)
        if ok:
            if len(text) > 1024 and st is not None:
                st["eitaa_long"] = True
            return True, raw
        if "caption" not in raw.lower():
            return False, raw
        if len(text) > 1024 and st is not None:
            st["eitaa_long"] = False
    ok, raw, mid = send(imgs[0], None)
    if not ok:
        return False, raw
    time.sleep(1.5)
    ok2, raw2 = publish(text, reply_to=mid)
    return ok2, "عکس و متن جدا ارسال شد (متن به‌صورت پاسخ به عکس).\n" + raw2

def bale_download(file_id):
    r = bale("getFile", file_id=file_id)
    path = r["result"]["file_path"]
    content = requests.get(f"https://tapi.bale.ai/file/bot{BALE}/{path}", timeout=90).content
    name = os.path.basename(path) or "photo.jpg"
    return content, name, (mimetypes.guess_type(name)[0] or "image/jpeg")

def ai(prompt, js=False, model=None, temperature=0.4):
    body = {"model": model or MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": temperature}
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers={"Authorization": f"Bearer {GROQ}"}, json=body, timeout=120)
    if not r.ok:
        raise RuntimeError(f"Groq {r.status_code}: {r.text[:300]}")
    t = r.json()["choices"][0]["message"]["content"].strip()
    if js:
        m = re.search(r"\{.*\}", t, re.S)   # استخراج JSON از میان متن
        return json.loads(m.group(0))
    return t

def deliver(text, force_review=False, note=None, file_ids=None, st=None):
    """خودکار منتشر کن، یا برای تأیید به مالک بفرست. اگر file_ids باشد، عکس‌ها هم همراه‌اند."""
    if note:
        tell_owner(note)
    if file_ids and not IMAGE_AUTO:
        force_review = True          # عکس‌ها (حریم خصوصی) پیش‌فرض با تأیید شما منتشر می‌شوند
    if AUTO and not force_review:
        if file_ids:
            ok, raw = publish_photo(text, [bale_download(f) for f in file_ids], st)
        else:
            ok, raw = publish(text)
        tell_owner(("✅ ایتایار تأیید کرد." if ok else "❌ انتشار در ایتا ناموفق بود.") + f"\nپاسخ ایتایار:\n{raw}")
    else:
        if file_ids and len(file_ids) > 1:
            try:      # پیش‌نمایش همان کولاژی که منتشر می‌شود
                c, n, mt = make_collage([bale_download(f) for f in file_ids])
                requests.post(f"https://tapi.bale.ai/bot{BALE}/sendPhoto", data={"chat_id": OWNER},
                              files={"photo": (n, c, mt)}, timeout=90).raise_for_status()
            except Exception as ex:
                print("preview failed:", ex)
                for f in file_ids:
                    bale("sendPhoto", chat_id=OWNER, photo=f)
        else:
            for f in (file_ids or []):
                bale("sendPhoto", chat_id=OWNER, photo=f)
        res = tell_owner(text, [{"text": "✅ انتشار", "callback_data": "ok"},
                                {"text": "❌ رد", "callback_data": "no"}])
        if file_ids and st is not None:
            mid = res.get("result", {}).get("message_id")
            if mid:
                st.setdefault("pending", {})[str(mid)] = list(file_ids)

# ---------- تحلیل پیام‌های دریافتی ----------
# سبک‌های متنوع برای پیام‌های «کمک مالی/کالایی خیر»؛ هر بار یکی تصادفی انتخاب می‌شود تا پست‌ها شبیه هم نشوند
OPENERS = [
    "شروع مستقیم با خبر: نام خیر (اگر هست) و کار نیکی که انجام داده، بدون هیچ مقدمه‌ی کلیشه‌ای",
    "شروع با تصویرسازی کوتاه و شاعرانه (مثلاً دست‌های نیکی که دوباره گشوده شد)، سپس خبر",
    "شروع با تاریخ/روز (اگر در پیام هست) و همان‌جا خبر را بگو",
    "شروع با نام امام رضا علیه‌السلام یا مرکز نیکوکاری و بعد خبر",
    "شروع با یک جمله‌ی کوتاه و گرم خطاب به همراهان کانال (مثلاً «همراهان عزیز،») و بعد خبر",
    "شروع با هدف مصرف کمک (اگر در پیام آمده) و بعد گفتن اینکه چه کسی و چقدر کمک کرده",
    "شروع با «بسم‌الله» یا یک ذکر کوتاه و بعد خبر",
]
DUA_THEMES = ["برکت در روزی و زندگی", "سلامتی و آرامش خانواده", "گشایش در کار خیرین", "عاقبت‌به‌خیری",
              "دور شدن بلا و گرفتاری", "توفیق ادامه‌ی راه نیکوکاری", "شادی دل مددجویان", "قبولی عمل و اجر دنیا و آخرت"]
LENGTHS = ["کوتاه و صمیمی (۳ تا ۴ جمله)", "متوسط", "کمی ادبی‌تر و بلندتر"]

APPEAL_SAMPLE = """🧥 فراخوان جمع‌آوری لباس

با نزدیک شدن روزهای سرد، خانواده‌های تحت پوشش مرکز به لباس گرم نیاز دارند. اگر در خانه‌تان لباس سالم و تمیزی هست که دیگر به کارتان نمی‌آید، می‌تواند گرمای یک زمستان برای خانواده‌ای باشد.

📍 محل تحویل: ......
⏰ زمان: ......

🌸 خدا قبول کند و هر قدمی که برای دل دیگران برمی‌دارید، گره‌ای از کار خودتان باز کند."""

PHRASE = "به لطف خداوند و با همت خیر گرامی"

def process_incoming(raw):
    if random.random() < 0.3:
        opener = f"شروع با همان جمله‌ی «{PHRASE}،» و ادامه‌ی خبر"
    else:
        opener = random.choice(OPENERS)
    duas = "، ".join(random.sample(DUA_THEMES, 2))
    length = random.choice(LENGTHS)
    prompt = f"""تو نویسنده‌ی حرفه‌ای و ادیب پست‌های کانال «مرکز نیکوکاری و گروه جهادی امام رضا علیه‌السلام بیرجند» هستی.
یک همکار پیام زیر را فرستاده است. اگر مربوط به نیکوکاری است آن را به یک پست زیبا و فارسی تبدیل کن؛ در غیر این صورت relevant=false بگذار.

اول نوع پیام را تشخیص بده (فیلد type):
- "donation": گزارش کمک مالی یا کالایی که یک خیر انجام داده یا واریز کرده است.
- "appeal": فراخوان یا اطلاعیه؛ مثلاً جمع‌آوری لباس/غذا/وسایل، اعلام نیاز، دعوت به مشارکت، اطلاع‌رسانی برنامه.
- "report": گزارش خدمات و فعالیت‌های مرکز (توزیع بسته، دیدار، کمک به مددجو) بدون اینکه خیر مشخصی کمک کرده باشد.

دستور هر نوع:

■ donation:
- سبک شروع این پست: {opener}.
- جمله‌ی «به لطف خداوند و با همت خیر گرامی» همیشگی نیست: فقط وقتی «سبک شروع» بالا آن را خواسته بیاور؛ در غیر این صورت از آن استفاده نکن و شروع تازه‌ای بنویس.
- اگر در پیام آمده کمک به نیت شادی روح فرد درگذشته‌ای است، بندی با 🕊 بنویس و از خیرین برای او فاتحه بخواه؛ وگرنه این بند را نیاور.
- یک دعای ادبی برای خیر و خانواده‌اش با 🌸 یا 🤲 بنویس. محورهای دعا برای این پست: {duas}. دعا را با تعبیر تازه بنویس و عبارت‌های قالبی و تکراری نیاور.
- قدردانی کوتاه فقط اگر طبیعی بود؛ آن را هم هر بار با جمله‌ی متفاوت بنویس (یا نیاور). جمله‌ی «صمیمانه سپاسگزاریم» تکرار نشود.
- طول پست: {length}.

■ appeal:
- این پست فراخوان است، نه گزارش کمک. هیچ قدردانی، تشکر، «با همت خیر»، «به لطف خیرین»، دعا برای خیر یا فاتحه ننویس و فرض نکن کسی کمکی کرده است.
- با یک تیتر کوتاه و جذاب با ایموجی مناسب شروع کن، سپس توضیح روشن و گرم، سپس جزئیات (چه چیزی، کجا، چه زمانی، چطور تماس بگیرند) فقط اگر در پیام هست.
- با یک دعوت صمیمی برای مشارکت تمام کن. می‌توانی یک جمله‌ی کوتاه دعایی مثل «خدا قبول کند» بیاوری، ولی نه تشکر.
- نمونه‌ی ساختار (فقط برای فرم؛ جمله‌ها را کپی نکن):
{APPEAL_SAMPLE}

■ report:
- گزارش گرم و روشن از کاری که انجام شده؛ هیچ خیر یا مبلغی را از خودت اضافه نکن.
- قدردانی از خیرین فقط اگر در پیام به آن‌ها اشاره شده؛ وگرنه نیاور.
- یک دعای کوتاه و تازه برای مددجویان یا مجموعه کافی است.

عنوان (برای همه‌ی نوع‌ها، اجباری):
- خط اول پست باید یک عنوان کوتاه (۲ تا ۵ کلمه) با یک ایموجی مناسب موضوع در ابتدای همان خط باشد، سپس یک خط خالی و بعد متن پست.
- عنوان کلی و جذاب باشد و نام شخص، مبلغ یا شماره نداشته باشد (مثلاً «🧥 فراخوان جمع‌آوری لباس»، «🤲 دست‌های بخشنده»، «🌱 نیکی در سجادشهر»). هر بار عنوان و ایموجی متفاوت انتخاب کن.

قوانین سخت برای همه‌ی نوع‌ها:
- هیچ مبلغ، نام، تاریخ، آدرس، شماره تلفن یا مکانی را از خودت اضافه یا عوض نکن. فقط آنچه در پیام هست.
- اگر در پیام کمک مالی هست و نام خیر ذکر نشده، «خیر گرامی» بنویس و چیزی نساز.
- مبلغ را به حروف فارسی بنویس (مثلاً «پنج میلیون تومان»).
- حدیث، آیه یا روایت از خودت نیاور.
- املا و نگارش فارسی کاملاً درست؛ «علیه‌السلام» را به همین شکل بنویس.
- ایموجی‌ها را متناسب با موضوع انتخاب کن و هر بار الزاماً یکسان نباشند.
- فقط متن پست را بنویس، بدون توضیح اضافه و بدون امضای انتهایی.

نمونه‌ای از پست «donation» فقط برای آشنایی با لحن و ایموجی (ساختار و جمله‌هایش را تکرار نکن):
--- نمونه ---
🤲 دست‌های بخشنده

{STYLE_SAMPLE}
--- پایان نمونه ---

پیام دریافتی:
\"\"\"{raw}\"\"\"

فقط JSON بده: {{"relevant": true/false, "type": "donation|appeal|report", "post": "عنوان + متن نهایی پست"}}"""
    def bad(r):     # بررسی خودکار تخلف از قوانین؛ در صورت تخلف یک بار دوباره تلاش می‌شود
        p = r.get("post", "").strip()
        first = p.split("\n")[0].strip()
        if not first or len(first.split()) > 8 or not any(ord(c) >= 0x2600 for c in first):
            return "خط اول پست عنوان کوتاه (حداکثر ۵ کلمه) همراه ایموجی نبود."
        if r.get("type") == "appeal" and any(w in p for w in ("سپاس", "تشکر", "قدردان", "همت خیر", "فاتحه")):
            return "این پیام فراخوان است و نباید تشکر، قدردانی، فاتحه یا اشاره به همت خیرین داشته باشد."
        return None
    res = ai(prompt, js=True, temperature=0.9)
    if not res.get("relevant"):
        return None
    why = bad(res)
    if why:
        res2 = ai(prompt + f"\n\nتذکر: در تلاش قبلی {why} پست را دوباره و درست بنویس.", js=True, temperature=0.9)
        if res2.get("relevant") and not bad(res2):
            res = res2
    return res["post"].strip() + "\n\n" + FOOTER

def handle_bundle(b, st):
    """چند پیام پشت‌سرهم یک فرستنده (متن‌ها و عکس‌ها، به هر ترتیب) = یک پست."""
    text = "\n".join(x["text"] for x in b if x["text"])
    fids = [x["fid"] for x in b if x["fid"]][:10]
    if not text:
        tell_owner("ℹ️ عکس بدون توضیح دریافت شد و منتشر نشد. لطفاً عکس را همراه متن (پیش از آن یا بعد از آن، با فاصله‌ی کمتر از چند دقیقه) بفرستید.")
        return
    post = process_incoming(text)
    if post:
        deliver(post, file_ids=fids or None, st=st)
    else:
        tell_owner("ℹ️ این پیام مرتبط با نیکوکاری تشخیص داده نشد و منتشر نشد.")

def poll():
    st = load()
    st.setdefault("pending", {})
    st.setdefault("done", [])
    updates = bale("getUpdates", offset=st["offset"], timeout=0).get("result", [])
    done = set(st["done"])
    now = time.time()
    msgs = {}
    for u in updates:
        uid = u["update_id"]
        if uid in done:
            continue
        try:
            if "callback_query" in u:
                done.add(uid)
                cq = u["callback_query"]
                if cq["from"]["id"] != OWNER:
                    continue
                draft = cq["message"].get("text", "")
                fid = st["pending"].pop(str(cq["message"].get("message_id")), None)
                if isinstance(fid, str):
                    fid = [fid]
                bale("answerCallbackQuery", callback_query_id=cq["id"])
                if cq["data"] == "ok" and draft:
                    ok, raw = publish_photo(draft, [bale_download(f) for f in fid], st) if fid else publish(draft)
                    tell_owner(("✅ ایتایار تأیید کرد." if ok else "❌ انتشار در ایتا ناموفق بود.") + f"\nپاسخ ایتایار:\n{raw}")
                else:
                    tell_owner("🗑 رد شد.")
            elif "message" in u:
                m = u["message"]
                if m["from"]["id"] not in ALLOWED:
                    done.add(uid)
                    continue
                text = m.get("text") or m.get("caption")
                fid = None
                if m.get("photo"):
                    fid = m["photo"][-1]["file_id"]
                elif (m.get("document") or {}).get("mime_type", "").startswith("image/"):
                    fid = m["document"]["file_id"]
                if text and text.startswith("/"):
                    text = None
                if not text and not fid:
                    done.add(uid)
                    continue
                msgs.setdefault(m["from"]["id"], []).append(
                    {"uid": uid, "date": m.get("date") or (now - WINDOW - 1), "text": text, "fid": fid})
            else:
                done.add(uid)
        except Exception as ex:
            print("error:", ex)
            done.add(uid)
            tell_owner(f"⚠️ خطا در پردازش یک پیام: {ex}")
    # گروه‌بندی: پیام‌های هر فرستنده که فاصله‌شان ≤ WINDOW است یک پست‌اند
    for sender, lst in msgs.items():
        lst.sort(key=lambda x: (x["date"], x["uid"]))
        bundles = []
        for x in lst:
            if bundles and x["date"] - bundles[-1][-1]["date"] <= WINDOW:
                bundles[-1].append(x)
            else:
                bundles.append([x])
        for b in bundles:
            if now - b[-1]["date"] < WINDOW:
                continue            # هنوز ممکن است پیام بعدی (عکس یا متن) برسد؛ در اجرای بعدی بررسی می‌شود
            try:
                handle_bundle(b, st)
            except Exception as ex:
                print("error:", ex)
                tell_owner(f"⚠️ خطا در پردازش پیام: {ex}")
            done.update(x["uid"] for x in b)
    # جلو بردن offset فقط تا اولین پیام پردازش‌نشده
    off = st["offset"]
    for uid in sorted(u["update_id"] for u in updates):
        if uid in done:
            off = uid + 1
        else:
            break
    st["offset"] = off
    st["done"] = sorted(i for i in done if i >= off)
    save(st)

# ---------- حدیث روزانه ----------
def hadith():
    st = load()
    items = json.loads(Path("hadiths.json").read_text("utf-8"))
    fresh = [h for h in items if h["id"] not in st["used"]]
    new_round = False
    if items and not fresh:     # فهرست تمام شد: دور جدید از حدیث اول
        st["used"], fresh, new_round = [], list(items), True
        st["hadith_round"] = st.get("hadith_round", 1) + 1
    if fresh:   # از فهرست تأییدشده‌ی خودتان: متن دقیقاً همان است که نوشته‌اید
        h = fresh[0]
        who = f"🗣 {h['narrator']}\n" if h.get("narrator") else ""
        text = f"📖 {h.get('title', 'حدیث امروز')}\n\n{who}«{h['text']}»\n\n📚 منبع: {h['source']}\n\n{FOOTER}"
        st["used"].append(h["id"]); save(st)
        if new_round:
            tell_owner(f"🔄 همه‌ی حدیث‌های فهرست منتشر شد و دور {st['hadith_round']} از حدیث اول شروع شد.")
        deliver(text)
        left = len(fresh) - 1
        if left == 0:
            tell_owner("ℹ️ این آخرین حدیث فهرست بود؛ از فردا دوباره از حدیث اول شروع می‌شود. اگر حدیث تازه دارید به hadiths.json اضافه کنید.")
        elif left <= 10:
            tell_owner(f"ℹ️ {left} حدیث دیگر تا پایان این دور باقی مانده است؛ بعد از آن دوباره از حدیث اول شروع می‌شود.")
    elif E.get("HADITH_AI_FALLBACK", "false").lower() != "true":
        tell_owner("ℹ️ فهرست حدیث‌ها (hadiths.json) خالی است و چیزی منتشر نشد. لطفاً حدیث به فهرست اضافه کنید.")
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
