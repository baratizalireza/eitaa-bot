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

# ---------- مدل‌های هوش مصنوعی: اول OpenRouter، بعد Groq (خودکار؛ اگر یکی خطا داد، بعدی) ----------
OR_KEY = E.get("OPENROUTER_API_KEY", "").strip()
GROQ_KEY = E.get("GROQ_API_KEY", "").strip()
_DEFAULT_OR = ("google/gemma-4-31b-it:free,nvidia/nemotron-3-ultra-550b-a55b:free,google/gemma-4-26b-a4b-it:free,"
               "nvidia/nemotron-3.5-lightning:free,openrouter/free")
# فهرست مدل‌های رایگان OpenRouter هر ماه عوض می‌شود؛ پس هر بار از فهرست زنده‌ی خود OpenRouter انتخاب می‌کنیم.
# اولویت (برای نوشتن فارسی): هر چه زودتر در این فهرست، بهتر. مدل‌های کوچک/کدنویسی/تصویری کنار گذاشته می‌شوند.
_OR_PREF = ["gemma-4-31b", "nemotron-3-ultra", "gemma-4-26b", "deepseek", "qwen", "kimi", "glm", "llama-3.3-70b",
            "gpt-oss-120b", "mistral", "nemotron-3.5-lightning", "xing", "dots"]
_OR_SKIP = re.compile(r"code|coder|1\.7b|2\.6b|1\.2b|3b-|guard|safety|-vl|omni|lyria|embed|whisper|audio|image|flint|stealth|nano|lfm|toolcall|tool-call|router|moderation", re.I)
OR_PINNED = [m.strip() for m in (E.get("OPENROUTER_MODELS") or "").split(",") if m.strip()]
_OR_CACHE = None

def _or_models():
    """اگر OPENROUTER_MODELS را دستی تنظیم کرده باشید همان؛ وگرنه از فهرست زنده‌ی OpenRouter، وگرنه پیش‌فرض."""
    global _OR_CACHE
    if OR_PINNED:
        return OR_PINNED
    if _OR_CACHE is None:
        found = []
        try:
            data = requests.get("https://openrouter.ai/api/v1/models", timeout=25).json()["data"]
            cand = []
            for m in data:
                p = m.get("pricing") or {}
                try:
                    free = float(p.get("prompt", 1)) == 0 and float(p.get("completion", 1)) == 0
                except Exception:
                    free = False
                arch = m.get("architecture") or {}
                if (not free or not str(m["id"]).endswith(":free") or _OR_SKIP.search(m["id"])
                        or "text" not in (arch.get("output_modalities") or ["text"]) or (m.get("context_length") or 0) < 30000):
                    continue
                rank = next((i for i, k in enumerate(_OR_PREF) if k in m["id"]), 99)
                cand.append((rank, -(m.get("context_length") or 0), m["id"]))
            found = [c[2] for c in sorted(cand)[:3]]
        except Exception as ex:
            print("openrouter model discovery failed:", ex)
        _OR_CACHE = found or [m.strip() for m in _DEFAULT_OR.split(",") if m.strip() and m.strip() != "openrouter/free"][:3]
    return _OR_CACHE

GROQ_MODELS = [m.strip() for m in (E.get("GROQ_MODELS") or "openai/gpt-oss-120b").split(",") if m.strip()]
LAST_MODEL = ""
_BAD = set()

def _chain():
    return ([("openrouter", m) for m in _or_models()] if OR_KEY else []) + ([("groq", m) for m in GROQ_MODELS] if GROQ_KEY else [])

def _wait_from(text):
    """از پیام خطای 429 مدت انتظار را می‌خواند (مثلاً «try again in 15.3s»)."""
    m = re.search(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)(ms|s)", text)
    if not m:
        return 20.0
    return min(float(m.group(2)) / (1000 if m.group(3) == "ms" else 1) + 60 * int(m.group(1) or 0) + 2, 60.0)

def _call_one(prov, model, prompt, temperature, effort, max_tokens):
    msgs = [{"role": "user", "content": prompt}]
    if prov == "openrouter":
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {"Authorization": f"Bearer {OR_KEY}", "HTTP-Referer": "https://github.com", "X-Title": "eitaa-admin-bot"}
        body = {"model": model, "messages": msgs, "temperature": temperature, "max_tokens": max_tokens * 2,
                "reasoning": {"effort": "low"}}
    else:
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {GROQ_KEY}"}
        body = {"model": model, "messages": msgs, "temperature": temperature, "max_completion_tokens": max_tokens}
        if effort and "gpt-oss" in model:
            body["reasoning_effort"] = effort
    r = None
    for attempt in range(4):
        r = requests.post(url, headers=headers, json=body, timeout=(60 if prov == "openrouter" else 150))
        if r.status_code == 429 and prov == "groq" and attempt < 3:     # سقف توکن در دقیقه: صبر و تلاش دوباره
            time.sleep(_wait_from(r.text))
            continue
        if r.status_code == 400 and "reasoning" in body and "reasoning" in r.text.lower():
            body.pop("reasoning")                                       # این مدل پارامتر reasoning را نمی‌پذیرد
            continue
        break
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    j = r.json()
    if "choices" not in j:
        raise RuntimeError(str(j.get("error") or j)[:200])
    ch = j["choices"][0]
    t = (ch["message"].get("content") or "").strip()
    if not t:
        raise RuntimeError("پاسخ خالی بود")
    if ch.get("finish_reason") == "length":
        raise RuntimeError("پاسخ نیمه‌کاره بود (length)")
    return t

def ai(prompt, js=False, temperature=0.4, effort="low", max_tokens=2500, model=None):
    """به ترتیب فهرست مدل‌ها (OpenRouter سپس Groq) امتحان می‌کند تا پاسخ سالم بگیرد."""
    global LAST_MODEL
    chain = _chain()
    if not chain:
        raise RuntimeError("هیچ کلید هوش مصنوعی تنظیم نشده است (OPENROUTER_API_KEY یا GROQ_API_KEY).")
    errs = []
    live = [c for c in chain if c not in _BAD] or chain       # مدل‌های ناسالمِ همین اجرا کنار گذاشته می‌شوند
    for prov, mdl in live:
        try:
            t = _call_one(prov, mdl, prompt, temperature, effort, max_tokens)
            if js:
                m = re.search(r"\{.*\}", t, re.S)
                if not m:
                    raise RuntimeError("پاسخ JSON نبود")
                out = json.loads(m.group(0))
            else:
                out = t
            LAST_MODEL = f"{prov}/{mdl}"
            return out
        except Exception as ex:
            msg = str(ex)[:150]
            _BAD.add((prov, mdl))
            print(f"ai fail {prov}/{mdl}: {msg}")
            if "data policy" in msg.lower():
                msg += " (در تنظیمات حریم خصوصی OpenRouter استفاده از مدل‌های رایگان را فعال کنید)"
            errs.append(f"{prov}/{mdl}: {msg}")
    raise RuntimeError("همه‌ی مدل‌ها ناموفق بودند:\n" + "\n".join(errs[-4:]))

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
    parts = [t["title"], t["body"], t["dua"]] + ([t["thanks"]] if t.get("thanks") else [])
    return "\n\n".join(parts)

SCEN_LABEL = {"received": "دریافت کمک از خیر", "done": "گزارش کار انجام‌شده", "appeal": "درخواست کمک / فراخوان"}
RECEIVED_TOPICS = {"کمک مالی", "فاتحه برای درگذشتگان"}

def scenario_of(t):
    if t.get("scenario") in SCEN_LABEL:
        return t["scenario"]
    if t["kind"] == "appeal":
        return "appeal"
    return "received" if t["topic"] in RECEIVED_TOPICS else "done"

# ---------- ابزارهای متن ----------
_DIG = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
def _nums(x):
    return set(re.findall(r"\d+", x.translate(_DIG)))

def _nz(x):
    x = x.replace("\u200c", "").replace("ي", "ی").replace("ك", "ک")
    return re.sub("[\u064B-\u065F\u0670]", "", x)          # حرکات (مثل ٔ در «بستهٔ») حذف می‌شود

def _title_bad(p):
    first = p.strip().split("\n")[0].strip()
    return (not first) or len(first.split()) > 8 or not any(ord(c) >= 0x2600 for c in first)

def _strip_payment_lines(p):
    """شماره بلند (کارت/حساب/تلفن) در متنِ مدل حذف می‌شود؛ اطلاعات پرداخت را فقط برنامه به‌صورت ثابت می‌افزاید."""
    return "\n".join(l for l in p.split("\n") if not re.search(r"\d{9,}", l.translate(_DIG)) and "*۸۸۷۷*" not in l)

# --- عدد به حروف فارسی (۵۰۰ → پانصد) ---
_ONES = ["", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه", "ده", "یازده", "دوازده", "سیزده", "چهارده",
         "پانزده", "شانزده", "هفده", "هجده", "نوزده"]
_TENS = ["", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود"]
_HUND = ["", "صد", "دویست", "سیصد", "چهارصد", "پانصد", "ششصد", "هفتصد", "هشتصد", "نهصد"]

def _below_1000(n):
    parts = []
    h, r = divmod(n, 100)
    if h:
        parts.append(_HUND[h])
    if r:
        if r < 20:
            parts.append(_ONES[r])
        else:
            t, o = divmod(r, 10)
            parts.append(_TENS[t])
            if o:
                parts.append(_ONES[o])
    return " و ".join(parts)

def fa_words(n):
    if n == 0:
        return "صفر"
    if n >= 10 ** 12:
        return str(n)
    parts = []
    for v, name in ((10 ** 9, "میلیارد"), (10 ** 6, "میلیون"), (10 ** 3, "هزار")):
        q, n = divmod(n, v)
        if q:
            parts.append(name if (q == 1 and v == 1000) else _below_1000(q) + " " + name)
    if n:
        parts.append(_below_1000(n))
    return " و ".join(parts)

def digits_to_words(text):
    """هر عدد در متن به حروف فارسی تبدیل می‌شود (۵۰۰ هزار → پانصد هزار؛ ۲٫۵ → دو و نیم)."""
    t = text.translate(_DIG)
    t = re.sub(r"(\d+)[.٫]5(?!\d)", lambda m: fa_words(int(m.group(1))) + " و نیم" if int(m.group(1)) else "نیم", t)
    def rep(m):
        s = re.sub(r"[,٬،]", "", m.group(0))
        return fa_words(int(s)) if s.isdigit() and len(s) < 13 else m.group(0)
    return re.sub(r"\d[\d,٬،]*", rep, t)

# ----- مناسبت‌ها: الگوی مناسبتی فقط وقتی استفاده می‌شود که همان مناسبت در پیام باشد -----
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
_KW_EXCEPT = {"سرما": "(?!یه)", "فرش": "(?!ت)"}   # «سرمایه»، «فرشته» مناسبت/کالا نیستند
def _kw(w):
    return "(?<![\u0600-\u06FF])" + re.escape(_nz(w)) + _KW_EXCEPT.get(w, "")
_OCC_RE = {k: re.compile("|".join(_kw(w) for w in ws)) for k, ws in OCCASIONS.items()}
def occasions_in(text):
    t = _nz(text)
    return {k for k, rx in _OCC_RE.items() if rx.search(t)}

_OCC_PHRASE = {"فاطمیه": "ایام فاطمیه", "محرم": "ایام محرم", "رمضان": "ماه رمضان", "قربانی": "عید قربان", "غدیر": "عید غدیر"}
def occasion_phrase(raw):
    for k in OCCASIONS:
        if k in occasions_in(raw):
            return _OCC_PHRASE.get(k, k)
    return None

# ----- فاتحه: جمله‌ی ثابت؛ فقط «برای چه کسی» از روی پیام ساخته می‌شود -----
FATEHA_TMPL = "🕊 از همراهان و مخاطبان گرامی کانال تقاضا داریم برای شادی روح {who}، فاتحه‌ای به همراه سه مرتبه سوره مبارکه حمد و یک صلوات قرائت فرمایند."
_RELATIONS = {"پدر", "مادر", "همسر", "فرزند", "پسر", "دختر", "برادر", "خواهر", "پدربزرگ", "مادربزرگ", "عمو", "دایی", "عمه", "خاله", "نوه"}

def strip_fateha(p):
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

def memorial_who(mem):
    """از {relation, female, name} عبارت «پدر مرحوم خیر گرامی» می‌سازد؛ اگر معتبر نبود None."""
    if not isinstance(mem, dict):
        return None
    rel = str(mem.get("relation") or "").strip()
    if rel not in _RELATIONS:
        return None
    mr = "مرحومه" if mem.get("female") else "مرحوم"
    name = str(mem.get("name") or "").strip()
    return f"{mr} {name}، {rel} خیر گرامی" if name else f"{rel} {mr} خیر گرامی"

# ----- بازبینی ادعاهای بی‌پشتوانه در متن‌هایی که مدل می‌نویسد (بدون تماس اضافه) -----
_DONE_ROOTS = ["توزیع", "برگزار", "تحویل", "تعمیر", "بازسازی", "اعزام", "بازدید", "پخته", "پخت"]
_ITEMS = ["برنج", "روغن", "قند", "چای", "ماکارونی", "حبوبات", "گوشت", "مرغ", "نان", "لباس", "کفش", "پتو", "بخاری",
          "کتاب", "دفتر", "لوازم تحریر", "کیف", "جهیزیه", "یخچال", "ویلچر", "پوشک", "شیرخشک", "دارو", "اسباب‌بازی",
          "مواد غذایی", "افطاری", "میوه", "شیرینی", "فرش", "وام", "اجاره"]
def _rx(words):
    return re.compile("|".join(_kw(w) for w in words))
_DONE_RX, _ITEM_RX = _rx(_DONE_ROOTS), _rx(_ITEMS)
def _hits(rx, text):
    return {m.group(0) for m in rx.finditer(_nz(text))}

# ----- انتخاب الگو (در خود برنامه، بدون مدل) -----
_STOP = {"اهدای", "اهدا", "کمک", "به", "برای", "از", "و", "در", "با", "جمع", "آوری", "جمعآوری", "هزینه", "مددجویان",
         "نیازمند", "نیازمندان", "مرکز", "یک", "این", "آن", "که", "را", "تهیه", "خرید", "خانواده", "تحت", "پوشش", "عزیز",
         "مردم", "شهر", "وسایل", "لوازم"}
def _stem(w):
    for suf in ("های", "ها", "ان", "ات", "ی", "ه"):
        if len(w) > 4 and w.endswith(suf):
            return w[:-len(suf)]
    return w
def _words(s):
    return [_stem(w) for w in re.findall(r"[\u0600-\u06FF]+", _nz(s)) if len(w) >= 2]
_STOPS = {_stem(_nz(w)) for w in _STOP}
def _wmatch(a, b):
    return a == b or (min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 3 and (a.startswith(b) or b.startswith(a)))

def usable_templates(raw):
    """الگوهای مناسبتی که مناسبتشان در پیام نیست از فهرست حذف می‌شوند."""
    occ = occasions_in(raw)
    if occ & {"فاطمیه", "محرم"}:
        occ = occ | {"شهادت"}
    by_topic = {}
    for t in load_templates():
        by_topic.setdefault((t["topic"], scenario_of(t)), []).append(t)
    out = []
    for k, vs in by_topic.items():
        if occasions_in(k[0]) - occ:
            continue
        ok = [v for v in vs if occasions_in(v["title"] + " " + v["body"]) <= occ]
        if not ok:
            ok = [min(vs, key=lambda v: len(occasions_in(v["title"] + " " + v["body"]) - occ))]
        out += ok
    return out, occ

def pick_template(scen, T, query):
    """بهترین موضوع (بر اساس کلمه‌های مشترک) و یک نسخه‌ی تصادفی از آن؛ اگر موضوعی نخورد None."""
    qw = set(_words(query))
    groups = {}
    for t in T:
        if scenario_of(t) == scen:
            groups.setdefault(t["topic"], []).append(t)
    best, bs = [], 0.0
    for topic, vs in groups.items():
        tw = [w for w in _words(topic) if w not in _STOPS]
        if not tw:
            continue
        hit = sum(1 for w in tw if any(_wmatch(w, x) for x in qw))
        sc = hit + hit / len(tw) if hit and hit / len(tw) >= 0.5 else 0      # حداقل نیمی از کلمه‌های موضوع باید در پیام باشد
        if sc > bs + 1e-9:
            best, bs = [vs], sc
        elif sc and abs(sc - bs) < 1e-9:
            best.append(vs)
    return random.choice(random.choice(best)) if best else None

def fallback_template(scen, T, topic):
    c = [t for t in T if scenario_of(t) == scen and t["topic"] == topic]
    return random.choice(c) if c else None

# ----- استخراج اطلاعات پیام (تنها کارِ مدل در پیام‌های «دریافت کمک») -----
EXTRACT_PROMPT = """پیام زیر را برای ادمین کانال یک مرکز نیکوکاری بررسی کن و فقط یک JSON بده. هر مقدار را عیناً از پیام کپی کن؛ چیزی از خودت اضافه نکن؛ اگر در پیام نیست null بگذار.
{
 "relevant": true یا false,   // آیا پیام درباره‌ی نیکوکاری و کار مرکز است
 "scenario": "received" یا "done" یا "appeal",
 "topic": "موضوع در ۱ تا ۳ کلمه، مثل: بسته معیشتی، نان، لباس، جهیزیه، کمک مالی",
 "donor": "نام یا توصیف خیر مثل پیام (مثلاً: آقای احمدی، سید بزرگوار) یا null",
 "anonymous": true یا false,   // خیر گمنام است؟
 "place": "محل یا منطقه‌ی خیر مثل پیام (مثلاً: منطقه سجادشهر) یا null",
 "gift": "آنچه داده یا واریز شده مثل پیام (مثلاً: ۵۰۰ هزار تومان، ۱۰ بسته نان) یا null",
 "purpose": "هدف کمک مثل پیام (مثلاً: تهیه بسته معیشتی) یا null",
 "date": "روز یا تاریخ مثل پیام یا null",
 "occasion": "مناسبت مثل پیام (مثلاً: ایام فاطمیه) یا null",
 "memorial": null یا {"relation": "پدر یا مادر یا همسر یا فرزند یا برادر یا ...", "female": true یا false, "name": "نام درگذشته اگر در پیام هست، وگرنه null"}
}
تعریف scenario:
- received: کسی پول یا کالا داده یا واریز کرده و فقط «دریافت کمک» اعلام می‌شود (حتی اگر هدفش تهیه‌ی چیزی باشد).
- done: پیام می‌گوید کاری انجام یا توزیع یا برگزار شده است.
- appeal: فراخوان یا درخواست کمک است.
memorial فقط وقتی پر شود که پیام برای فرد درگذشته‌ای شادی روح یا فاتحه می‌خواهد.

پیام:
\"\"\"@@MSG@@\"\"\""""

_OK_EXTRA = {"مبلغ", "مقدار", "به", "برای", "از", "را", "و", "در", "یک", "ایام"}
def _c(s):
    return re.sub(r"\s+", "", _nz(s)).translate(_DIG)

def _supported(field, raw):
    """فیلد استخراج‌شده فقط وقتی پذیرفته می‌شود که واقعاً در پیام باشد (جلوگیری از ساختن اطلاعات)."""
    if not isinstance(field, str) or not field.strip() or field.strip().lower() in ("null", "none"):
        return None
    f = field.strip()
    if _nums(f) - _nums(raw):
        return None
    if _c(f) in _c(raw):
        return f
    rw = set(_words(raw))
    ws = [w for w in _words(f) if w not in _OK_EXTRA]
    return f if ws and all(any(_wmatch(w, x) for x in rw) for w in ws) else None

def extract(raw):
    j = ai(EXTRACT_PROMPT.replace("@@MSG@@", raw), js=True, temperature=0.1, effort="low", max_tokens=700)
    f = {"relevant": bool(j.get("relevant")),
         "scenario": j.get("scenario") if j.get("scenario") in SCEN_LABEL else "received",
         "topic": str(j.get("topic") or "")[:60],
         "anonymous": bool(j.get("anonymous"))}
    for k in ("donor", "place", "gift", "purpose", "date", "occasion"):
        f[k] = _supported(j.get(k), raw)
    mem = j.get("memorial")
    if isinstance(mem, dict):
        nm = _supported(mem.get("name"), raw)
        f["memorial"] = {"relation": str(mem.get("relation") or "").strip(), "female": bool(mem.get("female")), "name": nm}
    else:
        f["memorial"] = None
    if not f["gift"]:                                  # مبلغ را در صورت نیاز با الگوی ثابت از خود پیام بردار
        m = re.search(r"[\d۰-۹][\d۰-۹,٬.]*\s*(?:هزار|میلیون|میلیارد)?\s*(?:تومان|ریال)", raw)
        f["gift"] = m.group(0).strip() if m else None
    if not f["occasion"]:
        f["occasion"] = occasion_phrase(raw)
    return f

# ----- ساخت جمله‌ی خبر برای «دریافت کمک»: کاملاً قالب ثابت، بدون مدل -----
def news_sentence(f, raw):
    anon = f["anonymous"] and not f["donor"]
    D = f["donor"] or (random.choice(["خیری گمنام", "خیری بی‌نام و نشان"]) if anon else random.choice(["خیری بزرگوار", "خیری نیک‌اندیش"]))
    if f["place"]:
        D += " از " + f["place"]
    g = f["gift"]
    if g:
        g = digits_to_words(g)
        if re.search(r"تومان|ریال", g) and not g.startswith("مبلغ"):
            g = "مبلغ " + g
    else:
        g = "کمکی"
    P = ("برای " + digits_to_words(f["purpose"])) if f["purpose"] else ""
    O = ("به مناسبت " + f["occasion"]) if f["occasion"] else ""
    T = ("در " + digits_to_words(f["date"])) if f["date"] else ""
    money = bool(re.search(r"تومان|ریال", g))
    V = "واریز کرد" if ("واریز" in raw and money) else random.choice(["اهدا کرد", "تقدیم کرد"] if not money else ["اهدا کرد", "تقدیم کرد", "واریز کرد"])
    dest = "به مرکز نیکوکاری امام رضا علیه‌السلام"
    obj = f"{g} را"
    orders = [
        [O + "،" if O else "", D, T, obj, P, dest, V],
        [D, O, T, obj, P, dest, V],
        [T + "،" if T else "", D, O, obj, P, dest, V],
    ]
    s = " ".join(x for x in random.choice(orders) if x).replace(" ،", "،")
    return re.sub(r"\s+", " ", s).strip() + "."

def reflection(body):
    """بند اصلی الگو بدون جمله‌ی اولِ آن (جمله‌ی اول خبر است و از روی پیام ساخته می‌شود)."""
    sents = re.split(r"(?<=[.؟!])\s+", body.strip())
    return " ".join(sents[1:]).strip()

# ----- نوشتن بند اصلی با مدل (فقط برای «گزارش کار» و «درخواست») با پرامپت کوتاه -----
RULES = """قوانین:
۱. فقط اطلاعاتی را بنویس که در «پیام جدید» هست. هر ادعا یا جزئیات الگو که در پیام نیست (اقلام، تعداد، محل، زمان، مناسبت، توزیع‌شدن) حذف یا کلی شود.
۲. لحن ادبی و طول مثل الگو. نام، مبلغ، تاریخ و مکان را دقیقاً مثل پیام بیاور و عددها را به حروف بنویس.
۳. اشاره به مناسبت یا فصل (رمضان، نوروز، محرم، سرما و ...) که در پیام نیست ننویس.
۴. درباره‌ی فاتحه، شماره حساب، کارت، تلفن و آدرس چیزی ننویس."""

def adapt_body(t, raw, extra=""):
    p = f"""بند اصلی الگوی زیر را برای «پیام جدید» بازنویسی کن. فقط همان یک بند را بنویس (بدون عنوان، دعا و امضا).
{RULES}

--- بند الگو ---
{t['body']}

--- پیام جدید ---
{raw}{extra}"""
    return ai(p, temperature=0.3, effort="low", max_tokens=1200)

def write_new(examples, scen, raw, extra=""):
    ex = "\n\n=====\n\n".join(tpl_text(t) for t in examples)
    thanks = "؛ " if scen != "appeal" else ""
    p = f"""یک پست تازه برای کانال مرکز نیکوکاری بنویس؛ سبک و لحن ادبی نمونه‌ها را داشته باش ولی جمله‌هایشان را کپی نکن.
خروجی: سه بند جدا با یک خط خالی: (۱) عنوان کوتاه ۲ تا ۵ کلمه با ایموجی (۲) بند اصلی (۳) بند دعا که با 🌹 شروع و با 🤲 تمام شود.
{RULES}

--- نمونه‌ها ---
{ex}

--- پیام جدید ---
{raw}{extra}"""
    return ai(p, temperature=0.6, effort="low", max_tokens=1800)

def _problems(text, raw, occ_msg, occ_req):
    pr = []
    if _nums(text) - _nums(raw):
        pr.append("عددهای " + "، ".join(sorted(_nums(text) - _nums(raw))) + " در پیام نبود")
    if occasions_in(text) - occ_msg:
        pr.append("اشاره‌ی مناسبتی (" + "، ".join(sorted(occasions_in(text) - occ_msg)) + ") در پیام نبود")
    if [o for o in occ_req if o not in occasions_in(text)]:
        pr.append("مناسبتی که در پیام آمده در متن نیامده")
    c = _hits(_DONE_RX, text) - _hits(_DONE_RX, raw)
    if c:
        pr.append("ادعای انجام کار (" + "، ".join(sorted(c)) + ") در پیام نبود")
    i = _hits(_ITEM_RX, text) - _hits(_ITEM_RX, raw)
    if i:
        pr.append("اقلام (" + "، ".join(sorted(i)) + ") در پیام نبود")
    return pr

def facts_line(f):
    parts = []
    for k, lab in (("donor", "خیر"), ("place", "محل"), ("gift", "کمک"), ("purpose", "هدف"), ("date", "زمان"), ("occasion", "مناسبت")):
        if f.get(k):
            parts.append(f"{lab}: {f[k]}")
    if f.get("anonymous"):
        parts.append("خیر گمنام")
    if f.get("memorial"):
        parts.append("فاتحه: " + (memorial_who(f["memorial"]) or "؟"))
    return " | ".join(parts) or "—"

def process_incoming(raw):
    """خروجی: None (نامرتبط) یا (متن پست، (هشدار یا None، توضیح منبع))."""
    if not load_templates():
        raise RuntimeError("فایل templates.json پیدا نشد.")
    f = extract(raw)
    if not f["relevant"]:
        return None
    scen = f["scenario"]
    T, occ_msg = usable_templates(raw)
    occ_req = occasions_in(raw)
    query = " ".join([raw, f["topic"], f["purpose"] or ""])
    who = memorial_who(f["memorial"])
    warns = []
    t = pick_template(scen, T, query)
    matched = t is not None
    extra_block = ""
    if scen == "received":
        if not t:
            t = fallback_template("received", T, "فاتحه برای درگذشتگان" if who else "کمک مالی") or fallback_template("received", T, "کمک مالی")
        if not t:
            raise RuntimeError("الگوی دریافت کمک پیدا نشد.")
        if not f["gift"] and not f["purpose"]:
            warns.append("⚠️ در پیام مبلغ یا کالا پیدا نشد؛ جمله‌ی خبر را بررسی کنید.")
        title = t["title"]
        body = (news_sentence(f, raw) + " " + reflection(t["body"])).strip()
        dua = t["dua"]
        thanks = (t.get("thanks") or "").replace("خیرین گرامی", "خیر گرامی")
        parts = [title, body] + ([FATEHA_TMPL.format(who=who.strip(" .،:؛"))] if who else []) + [dua] + ([thanks] if thanks else [])
        final = "\n\n".join(parts)
    else:
        extra = ""
        out_t = out_b = out_d = None
        for attempt in range(2):
            if matched:
                body = adapt_body(t, raw, extra)
                text_check = body
            else:
                ex = [x for x in T if scenario_of(x) == scen]
                ex = random.sample(ex, min(3, len(ex)))
                if not ex:
                    raise RuntimeError("نمونه‌ی مناسب برای این نوع پیام پیدا نشد.")
                raw_out = write_new(ex, scen, raw, extra)
                paras = [p.strip() for p in re.split(r"\n\s*\n", raw_out.strip()) if p.strip()]
                if len(paras) < 3:
                    raise RuntimeError("مدل سه بندِ عنوان، متن و دعا را تحویل نداد.")
                out_t, body, out_d = paras[0], paras[1], paras[2]
                text_check = "\n".join(paras)
            probs = _problems(text_check, raw, occ_msg, occ_req)
            if not probs or attempt == 1:
                break
            extra = "\n\nتذکر: در تلاش قبلی این ایرادها بود: " + "؛ ".join(probs) + ". درستش کن."
        left = _problems(text_check, raw, occ_msg, occ_req)
        warns += ["⚠️ " + x + "؛ قبل از انتشار بررسی کنید." for x in left]
        body = strip_fateha(_strip_payment_lines(digits_to_words(body.strip())))
        if matched:
            title, dua, thanks = t["title"], t["dua"], (t.get("thanks") or "")
        else:
            title, dua = digits_to_words(out_t), digits_to_words(out_d)
            thanks = next((x.get("thanks") for x in ex if x.get("thanks")), "") if scen != "appeal" else ""
            if _title_bad(title):
                warns.append("⚠️ عنوان پست شکل استاندارد ندارد؛ بررسی کنید.")
        parts = [title, body] + ([FATEHA_TMPL.format(who=who.strip(" .،:؛"))] if who else []) + [dua] + ([thanks] if thanks else [])
        final = "\n\n".join(parts)
        if scen == "appeal":                           # اطلاعات پرداخت: ثابت و بدون دخالت مدل
            extra_block = t["extra"] if matched else _tpl_data().get("default_extra", "")
            if extra_block:
                final += "\n\n" + extra_block
    if "💳" in extra_block and not (CARD in final and USSD in final):
        warns.append("⚠️ شماره کارت یا کد دستوری در پست کامل نیست؛ حتماً بررسی کنید.")
    final += "\n\n" + FOOTER
    src = (f"الگوی «{t['topic']}»" if matched or scen == "received" else "پست تازه با الگوگیری از نمونه‌ها") + \
          f" | وضعیت: {SCEN_LABEL[scen]} | مدل: {LAST_MODEL}\n📋 {facts_line(f)}"
    return final, ("\n".join(warns) or None, src)

# ----- آزمایش مدل‌ها: مالک در بله «/models» می‌فرستد -----
def selftest():
    sample = "کمک 500 هزار تومان از طرف سید بزرگوار از منطقه سجاد شهر به مناسبت ایام فاطمیه"
    lines = ["🧪 آزمایش مدل‌ها (به ترتیب اولویت)"]
    for prov, mdl in _chain():
        t0 = time.time()
        try:
            t = _call_one(prov, mdl, EXTRACT_PROMPT.replace("@@MSG@@", sample), 0.1, "low", 700)
            m = re.search(r"\{.*\}", t, re.S)
            j = json.loads(m.group(0))
            got = " | ".join(f"{k}: {j.get(k)}" for k in ("scenario", "donor", "place", "gift", "occasion"))
            dua = _call_one(prov, mdl, "یک دعای کوتاه فارسی (دو جمله) برای سلامتی و برکت زندگی یک خیر بنویس. فقط خود دعا.", 0.7, "low", 300)
            lines.append(f"✅ {prov}/{mdl} ({time.time() - t0:.0f}s)\n   {got}\n   دعا: {dua[:140]}")
        except Exception as ex:
            lines.append(f"❌ {prov}/{mdl}: {str(ex)[:110]}")
    if len(lines) == 1:
        lines.append("هیچ کلیدی تنظیم نشده است.")
    return "\n".join(lines)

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
                if m["from"]["id"] == OWNER and (m.get("text") or "").strip().lower() in ("/models", "/test"):
                    done.add(uid)
                    tell_owner("⏳ در حال آزمایش مدل‌ها؛ چند دقیقه صبر کنید...")
                    tell_owner(selftest())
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
        h = ai(prompt, js=True)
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
