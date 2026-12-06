# -*- coding: utf-8 -*-
"""ادمین هوشمند کانال ایتا
python bot.py poll   -> بررسی پیام‌های رسیده در بله، تحلیل با هوش مصنوعی، انتشار یا ارسال برای تأیید
python bot.py hadith -> حدیث روزانه
python bot.py news   -> خبر روزانه (از RSS)
"""
import os, sys, json, time, re, mimetypes, random, base64, hashlib, subprocess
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
WINDOW = int(E.get("BUNDLE_WINDOW", "60"))   # ثانیه: پیام‌های پشت‌سرهم یک فرستنده در این فاصله یک پست حساب می‌شوند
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

def _wait_from(text):
    """از پیام خطای 429 مدت انتظار را می‌خواند (مثلاً «try again in 15.3s» یا «2m3.5s» یا «800ms»)."""
    m = re.search(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)(ms|s)", text)
    if not m:
        return 20.0
    sec = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1) + 60 * int(m.group(1) or 0)
    return min(sec + 2, 75.0)

def ai(prompt, js=False, model=None, temperature=0.4, effort=None, max_tokens=None):
    body = {"model": model or MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": temperature}
    if effort:
        body["reasoning_effort"] = effort       # مدل‌های gpt-oss: low | medium | high
    if max_tokens:
        body["max_completion_tokens"] = max_tokens
    def call():
        for attempt in range(5):               # سقف توکن در دقیقه (۸۰۰۰) پر شد: صبر و تلاش دوباره
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {GROQ}"}, json=body, timeout=180)
            if r.status_code == 429 and attempt < 4:
                w = _wait_from(r.text)
                print(f"429: waiting {w:.0f}s")
                time.sleep(w)
                continue
            return r
    r = call()
    if not r.ok and ("reasoning" in r.text.lower()) and "reasoning_effort" in body:
        body.pop("reasoning_effort")
        r = call()
    if not r.ok:
        raise RuntimeError(f"Groq {r.status_code}: {r.text[:300]}")
    ch = r.json()["choices"][0]
    t = (ch["message"].get("content") or "").strip()
    if (not t or ch.get("finish_reason") == "length") and not js:
        # فکر کردن طولانی بودجه‌ی پاسخ را خورده (پاسخ خالی یا نیمه‌کاره): با فکر کمتر و بودجه‌ی بیشتر دوباره
        body["reasoning_effort"] = "low"
        body["max_completion_tokens"] = int((max_tokens or 3000) * 1.6)
        r = call()
        if not r.ok:
            raise RuntimeError(f"Groq {r.status_code}: {r.text[:300]}")
        ch = r.json()["choices"][0]
        t = (ch["message"].get("content") or "").strip()
        if not t or ch.get("finish_reason") == "length":
            raise RuntimeError("پاسخ مدل خالی یا نیمه‌کاره بود (finish_reason=%s)" % ch.get("finish_reason"))
    if js:
        m = re.search(r"\{.*\}", t, re.S)   # استخراج JSON از میان متن
        if not m:
            raise RuntimeError("پاسخ مدل JSON نبود")
        return json.loads(m.group(0))
    return t

# ---------- ذخیره‌ی رمزنگاری‌شده‌ی متن پیش‌نویس در حالت ویرایش ----------
# فایل state.json در مخزن عمومی است؛ پس متن پیش‌نویس (نام خیر، مبلغ) هرگز به‌صورت خام در آن نوشته نمی‌شود.
def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "cryptography"], check=True)
        from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("eitaa-bot|" + BALE).encode()).digest()))

def enc(t):
    return _fernet().encrypt(t.encode()).decode()

def dec(t):
    return _fernet().decrypt(t.encode()).decode()

EDIT_TTL = 3600   # ثانیه: حالت ویرایش بعد از یک ساعت خودکار لغو می‌شود

DRAFT_BUTTONS = [{"text": "✅ انتشار", "callback_data": "ok"},
                 {"text": "✏️ ویرایش", "callback_data": "ed"},
                 {"text": "❌ رد", "callback_data": "no"}]

EDIT_PROMPT = ("✏️ متن جدید را همین حالا و در «یک پیام» بفرستید:\n"
               "• متن کامل جدید: همان‌طور که بفرستید جایگزین پیش‌نویس می‌شود (می‌توانید پیش‌نویس را کپی و اصلاح کنید).\n"
               "• یا با علامت # شروع کنید و دستور بدهید تا هوش مصنوعی ویرایش کند؛ مثلاً:\n"
               "# لحن رسمی‌تر شود\n# جمله‌ی آخر حذف شود\n"
               "برای لغو: /cancel")

def edit_draft(st, old_mid, old_text, reply):
    """ویرایش دستی (متن کامل جدید) = تأیید و انتشار مستقیم؛
    ویرایش با دستور # (هوش مصنوعی) = نمایش نتیجه با دکمه‌ی انتشار، چون ممکن است مدل چیزی را خراب کند."""
    reply = reply.strip()
    if not reply:
        return
    if old_mid not in st["pending"]:
        tell_owner("ℹ️ آن پیش‌نویس قبلاً پردازش شده است؛ از آخرین پیش‌نویس استفاده کنید.")
        st.pop("editing", None)
        return
    ai_mode = reply.startswith("#")
    if ai_mode:
        if not old_text:
            tell_owner("⚠️ متن پیش‌نویس خوانده نشد. لطفاً متن کامل جدید را بفرستید.")
            return
        instr = reply.lstrip("#").strip()
        new = ai(f"""متن پست زیر برای کانال نیکوکاری است. آن را فقط طبق «دستور ویرایش» تغییر بده.
قوانین: هیچ مبلغ، نام، تاریخ، آدرس یا شماره‌ای را عوض نکن مگر خود دستور بخواهد. عنوان ابتدای پست و امضای انتهایی (آیدی کانال و ایموجی‌ها) را حفظ کن. بخش اطلاعات پرداخت (شماره حساب، شماره کارت، کد دستوری، تلفن، آدرس، آیدی) را کاراکتر‌به‌کاراکتر و بدون هیچ تغییر نگه دار؛ بین ارقام فاصله یا نویسه‌ی اضافه نگذار. فارسی درست بنویس. فقط متن کامل پست ویرایش‌شده را برگردان، بدون توضیح.

دستور ویرایش: {instr}

متن پست:
{old_text}""", temperature=0.5).strip()
    else:
        new = reply
    warns = []
    for needle, label in ((CARD, "شماره کارت"), (USSD, "کد دستوری")):
        if needle in old_text and needle not in new:
            warns.append(f"⚠️ توجه: {label} مرکز در متن جدید نیست یا تغییر کرده است. قبل از انتشار بررسی کنید.")
    files = st["pending"].pop(old_mid, [])
    if isinstance(files, str):
        files = [files]
    st.pop("editing", None)
    bale("editMessageReplyMarkup", chat_id=OWNER, message_id=int(old_mid), reply_markup={"inline_keyboard": []})
    if not ai_mode and not warns:                  # ویرایش دستی: مستقیم در ایتا
        try:
            ok, raw = publish_photo(new, [bale_download(f) for f in files], st) if files else publish(new)
        except Exception as ex:
            ok, raw = False, f"خطا: {ex}"
        if ok:
            tell_owner(f"✅ متن ویرایش‌شده در ایتا منتشر شد.\nپاسخ ایتایار:\n{raw}")
            return
        tell_owner(f"❌ انتشار در ایتا ناموفق بود؛ پیش‌نویس دوباره نمایش داده می‌شود تا دوباره تلاش کنید.\nپاسخ ایتایار:\n{raw}")
    for w in warns:
        tell_owner(w)
    res = tell_owner(new, DRAFT_BUTTONS)
    mid = res.get("result", {}).get("message_id")
    if mid:
        st["pending"][str(mid)] = files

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
        res = tell_owner(text, DRAFT_BUTTONS)
        if st is not None:
            mid = res.get("result", {}).get("message_id")
            if mid:
                st.setdefault("pending", {})[str(mid)] = list(file_ids or [])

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

def process_incoming_legacy(raw):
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

# ---------- الگوهای آماده‌ی مرکز (templates.json) ----------
CARD = "۶۰۳۷۹۹۷۹۵۰۱۲۹۸۲۶"     # شماره کارت مرکز؛ ارقام بدون فاصله و بدون هیچ نویسه‌ی دیگر
USSD = "*۸۸۷۷*۴۵۵۹#"          # کد دستوری: ستاره، ۸۸۷۷، ستاره، ۴۵۵۹، مربع (#)
_TPL = None

def _tpl_data():
    global _TPL
    if _TPL is None:
        p = Path("templates.json")
        d = json.loads(p.read_text("utf-8")) if p.exists() else {}
        _TPL = d if isinstance(d, dict) else {"templates": d, "default_extra": ""}
    return _TPL

def load_templates():
    return _tpl_data().get("templates", [])

def tpl_text(t):
    """متن الگو برای مدل (بدون بخش اطلاعات پرداخت)."""
    parts = [t["title"], t["body"], t["dua"]] + ([t["thanks"]] if t.get("thanks") else [])
    return "\n\n".join(parts)

_DIG = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
def _nums(x):
    return set(re.findall(r"\d+", x.translate(_DIG)))
def _small_nums(x):
    return {n for n in _nums(x) if len(n) <= 2}

def _title_bad(p):
    first = p.strip().split("\n")[0].strip()
    return (not first) or len(first.split()) > 8 or not any(ord(c) >= 0x2600 for c in first)

def _strip_payment_lines(p):
    """اگر مدل خودش شماره بلند (کارت/حساب/تلفن) نوشته بود حذف شود؛ اطلاعات پرداخت را فقط برنامه به‌صورت ثابت اضافه می‌کند."""
    return "\n".join(l for l in p.split("\n") if not re.search(r"\d{9,}", l.translate(_DIG)) and "*۸۸۷۷*" not in l)

# ----- مناسبت‌ها: الگوی دارای کلمه‌ی مناسبتی فقط وقتی استفاده می‌شود که همان مناسبت در پیام باشد -----
OCCASIONS = {
    "رمضان": ["رمضان", "افطار", "سحری", "ماه مبارک"],
    "قربانی": ["قربان", "اضحی", "ذبح"],
    "یلدا": ["یلدا", "شب چله"],
    "محرم": ["محرم", "عاشورا", "تاسوعا", "عزادار", "سوگوار", "روضه"],
    "فاطمیه": ["فاطمیه", "شهادت حضرت زهرا", "شهادت حضرت فاطمه"],
    "اربعین": ["اربعین", "زائر", "موکب", "پیاده‌روی", "پیاده روی"],
    "شهادت": ["شهادت", "در سوگ"],
    "نوروز": ["نوروز", "عید", "بهار", "سال نو", "هفت‌سین", "خانه‌تکانی"],
    "غدیر": ["غدیر"],
    "میلاد": ["میلاد", "ولادت", "نیمه شعبان", "جشن", "اعیاد"],
    "زمستان": ["سرما", "زمستان", "یخبندان", "یخ‌بندان"],
    "تابستان": ["تابستان"],
}
def _nz(x):
    return x.replace("\u200c", "").replace("ي", "ی").replace("ك", "ک")
_KW_EXCEPT = {"سرما": "(?!یه)", "فرش": "(?!ت)"}   # «سرمایه»، «فرشته» و مانند آن‌ها مناسبت/کالا نیستند
def _kw(w):
    return "(?<![\u0600-\u06FF])" + re.escape(_nz(w)) + _KW_EXCEPT.get(w, "")
_OCC_RE = {k: re.compile("|".join(_kw(w) for w in ws)) for k, ws in OCCASIONS.items()}
def occasions_in(text):
    t = _nz(text)
    return {k for k, rx in _OCC_RE.items() if rx.search(t)}

# ----- فاتحه: جمله‌ی ثابت؛ فقط «برای چه کسی» را مدل از روی پیام تنظیم می‌کند -----
FATEHA_TMPL = "🕊 از همراهان و مخاطبان گرامی کانال تقاضا داریم برای شادی روح {who}، فاتحه‌ای به همراه سه مرتبه سوره مبارکه حمد و یک صلوات قرائت فرمایند."

def strip_fateha(p):
    """هر جمله‌ی فاتحه که مدل خودش نوشته حذف می‌شود؛ جمله‌ی استاندارد را برنامه می‌افزاید."""
    out = []
    for para in p.split("\n\n"):
        sents = re.split(r"(?<=[.؟!])\s+", para)
        keep = [x for x in sents if "فاتحه" not in x and "سوره حمد" not in x and "سوره مبارکه حمد" not in x]
        if keep:
            out.append(" ".join(keep))
    return "\n\n".join(out)

def insert_fateha(p, who):
    who = who.strip(" .،:؛")
    paras = p.split("\n\n")
    idx = next((i for i in range(len(paras) - 1, 0, -1) if "🤲" in paras[i]), None)
    if idx is None:
        idx = min(2, len(paras))
    paras.insert(idx, FATEHA_TMPL.format(who=who))
    return "\n\n".join(paras)

# ----- سناریوی پیام: «دریافت کمک از خیر» / «گزارش کار انجام‌شده» / «درخواست کمک» -----
RECEIVED_TOPICS = {"کمک مالی", "فاتحه برای درگذشتگان"}   # الگوهای «یک خیر کمک کرد»؛ بقیه‌ی تشکرها گزارش کارِ انجام‌شده‌اند
SCEN_LABEL = {"received": "دریافت کمک از خیر (پول یا کالا رسیده است)",
              "done": "گزارش کاری که انجام شده (توزیع، برگزاری، تعمیر ...)",
              "appeal": "درخواست کمک / فراخوان"}

def scenario_of(t):
    if t.get("scenario") in SCEN_LABEL:               # برچسب وضعیت در خود templates.json
        return t["scenario"]
    if t["kind"] == "appeal":
        return "appeal"
    return "received" if t["topic"] in RECEIVED_TOPICS else "done"

# ----- بازبینی خودکار ادعاهای بی‌پشتوانه (بدون هیچ تماس اضافه) -----
_DONE_ROOTS = ["توزیع", "برگزار", "تحویل", "تعمیر", "بازسازی", "اعزام", "بازدید", "پخته", "پخت"]
_ITEMS = ["برنج", "روغن", "قند", "چای", "ماکارونی", "حبوبات", "گوشت", "مرغ", "نان", "لباس", "کفش", "پتو", "بخاری",
          "کتاب", "دفتر", "لوازم تحریر", "کیف", "جهیزیه", "یخچال", "ویلچر", "پوشک", "شیرخشک", "دارو", "اسباب‌بازی",
          "مواد غذایی", "افطاری", "میوه", "شیرینی", "فرش", "وام", "اجاره"]
def _rx(words):
    return re.compile("|".join(_kw(w) for w in words))
_DONE_RX, _ITEM_RX = _rx(_DONE_ROOTS), _rx(_ITEMS)
def _hits(rx, text):
    return {m.group(0) for m in rx.finditer(_nz(text))}

def occasion_words(text):
    """کلمه‌ی مناسبتی که در پیام آمده (برای یادآوری به مدل)."""
    t = _nz(text)
    out = []
    for k, ws in OCCASIONS.items():
        for w in ws:
            if re.search(_kw(w), t):
                out.append(w)
                break
    return out

def parse_out(t):
    """خروجی مدل: بخش‌های ### FACTS / ### DROPPED / ### POST."""
    m = re.search(r"^[#*\s]*POST[\s:*#]*$", t, re.M | re.I) or re.search(r"###\s*POST[ \t:]*", t, re.I)
    if m:
        post = t[m.end():]
    else:                                          # سرتیتر POST نبود: سرتیترها و بخش‌های FACTS/DROPPED را کنار بگذار
        post = re.sub(r"###\s*FACTS.*?(?=###\s*DROPPED|\Z)", "", t, flags=re.S | re.I)
        post = re.sub(r"###\s*DROPPED.*?(\n\s*\n|\Z)", "", post, flags=re.S | re.I)
        post = "\n".join(l for l in post.split("\n") if not l.strip().startswith("###"))
    post = post.strip().strip("`").strip()
    post = re.sub(r"^(<<<|\"\"\")\s*|\s*(>>>|\"\"\")$", "", post).strip()
    d = re.search(r"###\s*DROPPED\s*\n(.*?)(?=###\s*POST|\Z)", t, re.S | re.I)
    dropped = d.group(1).strip() if d else ""
    return post, dropped

def process_incoming(raw):
    """خروجی: None (نامرتبط) یا (متن پست، (هشدار یا None، توضیح منبع))."""
    T0 = load_templates()
    if not T0:
        post = process_incoming_legacy(raw)
        return (post, None) if post else None
    occ_req = occasions_in(raw)                       # مناسبت‌هایی که پیام گفته و باید در پست بیایند
    occ_msg = set(occ_req)
    if occ_req & {"فاطمیه", "محرم"}:                   # این مناسبت‌ها «ایام شهادت معصومین» را هم مجاز می‌کنند
        occ_msg.add("شهادت")
    by_topic = {}
    for t in T0:
        by_topic.setdefault((t["topic"], scenario_of(t)), []).append(t)
    T = []
    for k, vs in by_topic.items():
        if occasions_in(k[0]) - occ_msg:              # خودِ موضوع مناسبتی است و مناسبتش در پیام نیست
            continue
        ok = [v for v in vs if occasions_in(v["title"] + " " + v["body"]) <= occ_msg]
        if not ok:                                    # همه‌ی نسخه‌ها اشاره‌ای مناسبتی دارند: کم‌مناسبت‌ترین نسخه می‌ماند
            ok = [min(vs, key=lambda v: len(occasions_in(v["title"] + " " + v["body"]) - occ_msg))]
        T += ok
    T = T or list(T0)
    groups = {}
    for t in T:
        groups.setdefault((t["topic"], scenario_of(t)), []).append(t)
    keys = list(groups)
    catalog = "\n".join(f"{n}. {k[0]} — {SCEN_LABEL[k[1]]}" for n, k in enumerate(keys, 1))
    res = ai(f"""تو دستیار ادمین کانال «مرکز نیکوکاری و گروه جهادی امام رضا علیه‌السلام بیرجند» هستی. یک همکار پیام زیر را فرستاده است.
موضوع‌های آماده‌ی مرکز (شماره. موضوع — وضعیت):
{catalog}

پیام دریافتی:
\"\"\"{raw}\"\"\"

فقط JSON بده: {{"relevant": true/false, "scenario": "received یا done یا appeal", "match": شماره‌ی موضوع یا null, "similar": [حداکثر ۳ شماره‌ی موضوع نزدیک‌تر], "memorial": null یا رشته}}
قواعد:
- relevant: آیا پیام درباره‌ی نیکوکاری و کار مرکز است.
- scenario (وضعیت پیام را با دقت تشخیص بده):
  • "received": کسی (خیر مشخص یا گمنام) پول یا کالایی داده یا واریز کرده و فقط «دریافت کمک» اعلام می‌شود؛ حتی اگر هدفش مثلاً تهیه‌ی بسته‌ی معیشتی باشد (واریز برای تهیه ≠ توزیع انجام‌شده).
  • "done": پیام می‌گوید کاری انجام یا توزیع یا برگزار شده است.
  • "appeal": فراخوان یا درخواست کمک است.
- match: شماره‌ی موضوعی که هم موضوع و هم «وضعیت»‌اش با پیام یکی است. اگر پیام «received» است و موضوع اختصاصی نیست، موضوع «کمک مالی» (received) را انتخاب کن. در غیر این صورت null.
- similar: موضوع‌های هم‌وضعیت که به پیام نزدیک‌ترند.
- memorial: اگر پیام می‌گوید کمک به نیت شادی روح فرد درگذشته‌ای است یا فاتحه خواسته، یک عبارت کوتاه فارسی بنویس که جای خالی جمله‌ی «برای شادی روح ____، فاتحه‌ای ... قرائت فرمایند» را پر کند و فقط از اطلاعات پیام بسازد؛ در غیر این صورت null.
  نمونه‌ها: «پدر مرحوم خیر گرامی»، «مادر مرحومه‌ی خیر گرامی»، «همسر مرحوم خیر گرامی»، «مرحوم آقای محمد احمدی، پدر خیر گرامی» (نام فقط اگر در پیام آمده). اگر نام خیر در پیام آمده می‌توانی به‌جای «خیر گرامی» بنویسی «آقای ...». نسبت و جنسیت (مرحوم/مرحومه) را دقیقاً از پیام بگیر.""", js=True, temperature=0.1, effort="low", max_tokens=900)
    if not res.get("relevant"):
        return None
    scen = res.get("scenario") if res.get("scenario") in SCEN_LABEL else ("appeal" if res.get("kind") == "appeal" else "received")
    kind = "appeal" if scen == "appeal" else "thanks"
    who = res.get("memorial")
    who = who.strip() if isinstance(who, str) and who.strip().lower() not in ("", "null", "none") and len(who.strip()) <= 90 else None

    def key_of(v):
        try:
            return keys[int(v) - 1]
        except Exception:
            return None
    mk = key_of(res.get("match")) if res.get("match") is not None else None
    match = random.choice(groups[mk]) if mk and mk[1] == scen else None   # چند نسخه برای یک موضوع: یکی تصادفی
    base_nums = _nums(raw)
    occ_hint = ""
    if occ_req:
        occ_hint = "\nپیام به مناسبت «" + "»، «".join(occasion_words(raw)) + "» اشاره دارد؛ حتماً آن را در عنوان یا بند اصلی بیاور (با همان تعبیر پیام)."
    memo_hint = f"\nدر پیام برای «{who}» فاتحه خواسته شده است." if who else ""

    COMMON = f"""قانون اصلی (از همه‌ی قوانین مهم‌تر):
«پیام جدید» تنها منبع حقیقت است. هر ادعای واقعی در پست (چه کسی، چه چیزی، چقدر، کجا، کی، توزیع یا برگزار شده یا نه، چه اقلامی، چند خانواده، چند خیر) باید در پیام جدید باشد. نمونه‌ها فقط برای «سبک، ساختار و لحن» هستند؛ واقعیت‌هایشان (مثلاً «بسته‌ها توزیع شد»، «شامل برنج و روغن»، «بین خانواده‌ها»، نام ماه یا مناسبت، جمع بودن خیرین) به پیام جدید ربطی ندارند مگر پیام جدید همان را بگوید.
وضعیت پیام جدید: {SCEN_LABEL[scen]}. پست باید دقیقاً همین وضعیت را بگوید؛ مثلاً اگر وضعیت «دریافت کمک» است، ننویس که چیزی توزیع یا برگزار شده است.
مثال ایراد رایج: پیام «واریز ۵۰۰ هزار تومان از طرف خیر گمنام جهت تهیه بسته معیشتی».
 ✗ نادرست: «بسته‌های معیشتی شامل برنج و روغن بین خانواده‌ها توزیع شد.» (توزیع و اقلام در پیام نیست)
 ✓ درست: «خیری گمنام مبلغ پانصد هزار تومان را برای تهیه‌ی بسته‌ی معیشتی به مرکز اهدا کرد.»
تعداد خیر را مثل پیام بنویس (یک نفر یا گمنام: «خیری»؛ چند نفر یا نامعلوم: «خیرین»). مبلغ را به حروف فارسی بنویس. هیچ مبلغ، نام، تاریخ، مکان یا شماره‌ای از خودت اضافه نکن.
اشاره به مناسبت یا زمان خاص (رمضان، قربانی، محرم، نوروز، یلدا، سرما و زمستان و مانند آن) که در پیام جدید نیست را ننویس.{occ_hint}
درباره‌ی فاطمه و فاتحه: هیچ جمله‌ای درباره‌ی «خواندن فاتحه» ننویس؛ برنامه جمله‌ی استاندارد را می‌افزاید (در بند دعا می‌توانی برای آمرزش درگذشته دعا کنی).{memo_hint}
شماره حساب، شماره کارت، کد دستوری، تلفن و آدرس را ننویس؛ برنامه خودش اضافه می‌کند. حدیث و آیه از خودت نیاور.

شکل خروجی (دقیقاً با همین سرتیترها):
### FACTS
(هر اطلاعاتی از پیام جدید که در پست می‌آورم؛ هر مورد یک خط)
### DROPPED
(جمله‌ها یا ادعاهای نمونه که چون در پیام جدید تأیید نشدند حذف یا عمومی کردم؛ اگر نبود بنویس: ندارد)
### POST
(فقط متن نهایی پست؛ بدون امضای انتهایی. بین بندها یک خط خالی)"""

    def write(extra=""):
        if match:                                  # پیام مشابه الگو: متن الگو، با جایگزینی اطلاعات پیام
            allowed = base_nums | _small_nums(tpl_text(match))
            prompt = f"""الگوی زیر برای موضوع «{match['topic']}» نوشته شده است. آن را برای «پیام جدید» آماده کن.
هدف: ساختار و عبارت‌های ادبی الگو تا جای ممکن دست‌نخورده بماند؛ فقط اطلاعات پیام جدید در آن بنشیند و هر ادعای بی‌پشتوانه حذف شود.
{COMMON}
ساختار پست: عنوان کوتاه (۲ تا ۵ کلمه) با ایموجی؛ بند اصلی؛ بند دعا{'؛ جمله‌ی قدردانی پایانی مثل الگو' if match.get('thanks') else ' (بدون جمله‌ی قدردانی)'}. اگر در الگو «.....» هست از پیام پر کن یا بدون آن بازنویسی کن. هر عدد الگو که در پیام جدید نیست حذف شود.

--- الگو ---
{tpl_text(match)}
--- پایان الگو ---

پیام جدید:
\"\"\"{raw}\"\"\"{extra}"""
            return ai(prompt, temperature=0.3, effort="medium", max_tokens=3000), allowed
        # پیام متفاوت از الگوها: نوشتن پست تازه با الگوگیری از نمونه‌های نزدیک (هم‌وضعیت)
        sims = []
        for v in (res.get("similar") or []):
            k = key_of(v)
            if k and k[1] == scen and k not in sims:
                sims.append(k)
        sims = sims[:3]
        pool = [k for k in keys if k[1] == scen and k not in sims]
        sims += random.sample(pool, min(3 - len(sims), len(pool)))
        ex = [random.choice(groups[k]) for k in sims]
        examples = "\n\n=====\n\n".join(f"[نمونه — {t['topic']}]\n{tpl_text(t)}" for t in ex)
        allowed = base_nums | _small_nums(examples)
        prompt = f"""یک پست تازه برای کانال مرکز نیکوکاری بنویس. نمونه‌های زیر را خود مرکز نوشته است؛ سبک، ساختار، لحن و کیفیت ادبی پست تو باید دقیقاً مثل آن‌ها باشد، ولی جمله‌های آن‌ها را کپی نکن.
{COMMON}
ساختار پست: عنوان کوتاه (۲ تا ۵ کلمه) با ایموجی مناسب؛ بند اصلی با طول و لحن مشابه نمونه‌ها؛ بند دعا که با ایموجی شروع و با 🤲 تمام می‌شود{'؛ و جمله‌ی قدردانی پایانی مثل نمونه‌ها' if kind == 'thanks' else ' (بدون جمله‌ی قدردانی)'}. در بند دعا «به حرمتِ ...» را با موضوع متناسب انتخاب کن.

{examples}

پیام جدید:
\"\"\"{raw}\"\"\"{extra}"""
        return ai(prompt, temperature=0.7, effort="medium", max_tokens=3000), allowed

    def clean_post(p):
        return strip_fateha(_strip_payment_lines(p.strip()))

    def find_problems(p, allowed):
        pr = []
        if _title_bad(p):
            pr.append("خط اول پست باید عنوان کوتاه (حداکثر ۵ کلمه) همراه ایموجی باشد.")
        if _nums(p) - allowed:
            pr.append("عددهای " + "، ".join(sorted(_nums(p) - allowed)) + " در پیام نبود؛ حذف شوند.")
        if occasions_in(p) - occ_msg:
            pr.append("اشاره‌ی مناسبتی (" + "، ".join(sorted(occasions_in(p) - occ_msg)) + ") در پیام نبود؛ حذف شود.")
        if [o for o in occ_req if o not in occasions_in(p)]:
            pr.append("مناسبتی که در پیام آمده (" + "، ".join(occasion_words(raw)) + ") در پست نیامده؛ حتماً بیاید.")
        claims = _hits(_DONE_RX, p) - _hits(_DONE_RX, raw)
        if claims:
            pr.append("ادعای انجام کار (" + "، ".join(sorted(claims)) + ") در پیام نبود؛ حذف شود.")
        items = _hits(_ITEM_RX, p) - _hits(_ITEM_RX, raw)
        if items:
            pr.append("اقلام یا کالاهای (" + "، ".join(sorted(items)) + ") در پیام نبود؛ حذف شوند.")
        return pr

    out, allowed = write()
    post, dropped = parse_out(out)
    post = clean_post(post)
    problems = find_problems(post, allowed)
    if problems:                                   # فقط در صورت وجود ایراد، یک بار دیگر (در حالت عادی هیچ تماس اضافه‌ای نیست)
        out2, allowed2 = write("\n\nتذکر: در تلاش قبلی این ایرادها بود: " + " ".join(problems) + " همین حالا درستش کن.")
        post2, dropped2 = parse_out(out2)
        post2 = clean_post(post2)
        if len(find_problems(post2, allowed2)) <= len(problems):
            post, allowed, dropped = post2, allowed2, dropped2
    if len(post.strip()) < 80 or len(post.split("\n\n")) < 2:
        raise RuntimeError("مدل متن کاملی تولید نکرد (پست خالی یا بسیار کوتاه بود).")
    left = find_problems(post, allowed)
    warns = ["⚠️ " + x for x in left]
    if who:                                        # جمله‌ی ثابت فاتحه، قبل از بند دعا
        post = insert_fateha(post, who)
    final = post
    if kind == "appeal":                           # اطلاعات پرداخت: ثابت و بدون دخالت مدل
        extra_block = match["extra"] if match else _tpl_data().get("default_extra", "")
        if extra_block:
            final += "\n\n" + extra_block
        if "💳" in extra_block and not (CARD in final and USSD in final):
            warns.append("⚠️ شماره کارت یا کد دستوری در پست کامل نیست؛ حتماً بررسی کنید.")
    final += "\n\n" + FOOTER
    src = f"الگوی «{match['topic']}»" if match else "پست تازه با الگوگیری از نمونه‌ها"
    src += f" | وضعیت: {SCEN_LABEL[scen].split(' (')[0]}"
    if who:
        src += f" | فاتحه برای «{who}»"
    if dropped and dropped.strip() not in ("ندارد", "-", "ندارم"):
        src += "\n🧹 حذف‌شده از الگو: " + " ".join(dropped.split())[:280]
    return final, ("\n".join(warns) or None, src)

def handle_bundle(b, st):
    """چند پیام پشت‌سرهم یک فرستنده (متن‌ها و عکس‌ها، به هر ترتیب) = یک پست."""
    text = "\n".join(x["text"] for x in b if x["text"])
    fids = [x["fid"] for x in b if x["fid"]][:10]
    if not text:
        tell_owner("ℹ️ عکس بدون توضیح دریافت شد و منتشر نشد. لطفاً عکس را همراه متن (پیش از آن یا بعد از آن، با فاصله‌ی کمتر از چند دقیقه) بفرستید.")
        return
    out = process_incoming(text)
    if out:
        post, extra = out if isinstance(out, tuple) else (out, None)
        warn, src = (extra if isinstance(extra, tuple) else (extra, None))
        note = "\n".join(x for x in [f"🧩 منبع پست: {src}" if src else "", warn or ""] if x) or None
        deliver(post, force_review=bool(warn), note=note, file_ids=fids or None, st=st)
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
                mid = str(cq["message"].get("message_id"))
                bale("answerCallbackQuery", callback_query_id=cq["id"])
                if mid not in st["pending"]:
                    tell_owner("ℹ️ این پیش‌نویس قبلاً پردازش یا ویرایش شده است (یا مربوط به نسخه‌ی قدیمی است). از آخرین پیش‌نویس استفاده کنید.")
                    continue
                if cq["data"] == "ed":     # ورود به حالت ویرایش: پیام بعدی مالک، ویرایش همین پیش‌نویس است
                    st["editing"] = {"mid": mid, "ts": int(time.time()), "enc": enc(draft)}
                    tell_owner(EDIT_PROMPT)
                    continue
                fid = st["pending"].pop(mid)
                if (st.get("editing") or {}).get("mid") == mid:
                    st.pop("editing", None)
                if isinstance(fid, str):
                    fid = [fid]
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
                if m["from"]["id"] == OWNER:
                    rt = m.get("reply_to_message") or {}
                    ed = st.get("editing")
                    if ed and now - ed.get("ts", 0) > EDIT_TTL:
                        st.pop("editing", None)
                        ed = None
                    plain = m.get("text") and not m.get("photo") and not m.get("document")
                    if str(rt.get("message_id")) in st["pending"]:         # روش Reply هم همچنان کار می‌کند
                        done.add(uid)
                        edit_draft(st, str(rt["message_id"]), rt.get("text") or rt.get("caption") or "", m.get("text") or m.get("caption") or "")
                        continue
                    if ed and plain:
                        t = m["text"].strip()
                        if t.lower() in ("/cancel", "لغو"):
                            done.add(uid)
                            st.pop("editing", None)
                            tell_owner("↩️ ویرایش لغو شد؛ پیش‌نویس همان‌طور که بود باقی ماند.")
                            continue
                        if not t.startswith("/"):
                            done.add(uid)
                            try:
                                old_text = dec(ed["enc"])
                            except Exception:
                                old_text = ""
                            edit_draft(st, ed["mid"], old_text, t)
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
                has_text = any(y["text"] for y in bundles[-1])
                if (not x["text"]) or (not has_text):      # عکسِ بدون متن، یا اولین متنِ گروهی که فقط عکس دارد
                    bundles[-1].append(x)
                    continue
            bundles.append([x])                           # متنِ تازه = پست تازه
        for b in bundles:
            if now - b[-1]["date"] < WINDOW:
                continue            # هنوز ممکن است پیام بعدی (عکس یا متن) برسد؛ در اجرای بعدی بررسی می‌شود
            key = str(b[0]["uid"])
            try:
                handle_bundle(b, st)
                st.setdefault("fails", {}).pop(key, None)
            except Exception as ex:
                print("error:", ex)
                n = st.setdefault("fails", {}).get(key, 0) + 1
                st["fails"][key] = n
                if n < 3:                                  # در اجرای بعدی (۵ دقیقه‌ی دیگر) دوباره تلاش می‌شود
                    tell_owner(f"⚠️ خطای موقت در پردازش پیام ({n} از ۳): {ex}\nربات در اجرای بعدی دوباره تلاش می‌کند.")
                    continue
                st["fails"].pop(key, None)
                tell_owner(f"❌ پردازش این پیام ۳ بار ناموفق بود و رها شد: {ex}\nلطفاً پیام را دوباره بفرستید.")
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
        deliver(text, st=st)
        save(st)                    # شناسه‌ی پیش‌نویس ثبت شود تا دکمه‌ی «انتشار» کار کند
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
        deliver(text, force_review=True, st=st,
                note="⚠️ فهرست حدیث‌های تأییدشده خالی است. این حدیث را هوش مصنوعی پیشنهاد داده؛ حتماً منبعش را بررسی کنید.")
        save(st)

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
    deliver(f"📰 خبر روز\n\n{res['summary']}\n\n🔗 منبع: {it['link']}\n\n{FOOTER}", st=st)
    save(st)

if __name__ == "__main__":
    {"poll": poll, "hadith": hadith, "news": news}[sys.argv[1]]()
