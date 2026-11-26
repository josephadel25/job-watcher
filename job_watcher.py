# -*- coding: utf-8 -*-
"""
Job Watcher - ينبّهك على تيليجرام أول ما ينزل مشروع مناسب على مستقل أو نفذلي.
يقرأ صفحات المشاريع العامة فقط (بدون تسجيل دخول) ولا يرسل أي عرض.

التشغيل:        python job_watcher.py
تجربة فقط:      python job_watcher.py --test    (يطبع المشاريع المطابقة الآن ولا يرسل شيئاً)
اختبار تيليجرام: python job_watcher.py --hello
"""
import json, os, re, sys, time, html
import requests
from bs4 import BeautifulSoup

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
for _env, _key in (("TELEGRAM_BOT_TOKEN", "telegram_bot_token"), ("TELEGRAM_CHAT_ID", "telegram_chat_id"),
                   ("ANTHROPIC_API_KEY", "anthropic_api_key")):
    if os.environ.get(_env):
        CONFIG[_key] = os.environ[_env]
MAX_AGE = float(CONFIG.get("max_age_minutes", 10))
SEEN_FILE = os.path.join(HERE, "seen.json")
PROMPT_FILE = os.path.join(HERE, "proposal_prompt.txt")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Accept-Language": "ar,en;q=0.8"}


LOG_FILE = os.path.join(HERE, "watcher.log")


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 500000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        open(LOG_FILE, "a", encoding="utf-8").write(line + "\n")
    except Exception:
        pass
    try:
        if sys.stdout:
            print(line, flush=True)
    except Exception:
        pass


def fetch(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r.text


def clean(text, limit=None):
    text = re.sub(r"\s+", " ", html.unescape(text or "")).strip()
    return text[:limit] if limit else text


def mostaql():
    soup = BeautifulSoup(fetch("https://mostaql.com/projects?sort=latest"), "html.parser")
    jobs = []
    for row in soup.select("tr.project-row"):
        a = row.select_one("h2 a")
        if not a:
            continue
        link = a["href"].split("?")[0]
        m = re.search(r"/project/(\d+)", link)
        age = None
        t = row.select_one("time[datetime]")
        if t:
            try:
                from datetime import datetime, timezone
                age = minutes_since(datetime.strptime(t["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc))
            except Exception:
                age = arabic_age(t.get_text())
        for junk in row.select(".card--actions, .project__meta"):
            junk.decompose()
        jobs.append({"site": "مستقل", "id": "mostaql-" + (m.group(1) if m else link),
                     "title": clean(a.get_text()), "link": link, "age": age,
                     "desc": clean(row.get_text(" "), 1500)})
    return jobs


def nafezly():
    xml = fetch("https://nafezly.com/feed")
    jobs = []
    for item in re.findall(r"<item>(.*?)</item>", xml, flags=re.S):
        def tag(name):
            m = re.search(r"<%s>(.*?)</%s>" % (name, name), item, flags=re.S)
            return re.sub(r"^<!\[CDATA\[|\]\]>$", "", m.group(1).strip()) if m else ""
        link = tag("link")
        m = re.search(r"/project/(\d+)", link)
        if not m:
            continue
        age = None      # تاريخ الخلاصة في نفذلي هو آخر تحديث وليس تاريخ النشر، فلا نعتمد عليه
        jobs.append({"site": "نفذلي", "age": age, "id": "nafezly-" + m.group(1),
                     "title": clean(tag("title")), "link": link,
                     "desc": clean(BeautifulSoup(html.unescape(tag("description")), "html.parser").get_text(" "), 1500)})
    return jobs


def khamsat():
    soup = BeautifulSoup(fetch("https://khamsat.com/community/requests"), "html.parser")
    jobs = []
    for row in soup.select("tr.forum_post"):
        a = row.select_one('a[href*="/community/requests/"]')
        m = re.search(r"/requests/(\d+)", a["href"]) if a else None
        if not m:
            continue
        text = clean(row.get_text(" "))
        age = re.search(r"منذ\s+(\S+(?:\s+\S+)?)", text.replace(clean(a.get_text()), ""))
        # الصفحة مرتبة بآخر تفاعل، فنتجاهل الطلبات القديمة التي عادت للأعلى
        jobs.append({"site": "خمسات", "age": arabic_age(age.group(0)) if age else None, "id": "khamsat-" + m.group(1), "title": clean(a.get_text()),
                     "link": "https://khamsat.com" + a["href"] if a["href"].startswith("/") else a["href"], "desc": ""})
    return jobs


def minutes_since(dt):
    from datetime import datetime, timezone
    return (datetime.now(timezone.utc) - dt).total_seconds() / 60


def arabic_age(text):
    """'منذ 5 دقائق' -> 5 ، 'منذ ساعة' -> 60 . يرجع None إذا لم يُفهم النص."""
    m = re.search(r"منذ\s+(\d+)?\s*(\S+)", text or "")
    if not m:
        return None
    n, unit = m.group(1), m.group(2)
    if re.search(r"ثاني|ثوان|لحظ", unit):
        return 0
    if "دقيقتين" in unit:
        return 2
    if "دقيق" in unit or "دقائق" in unit:
        return int(n) if n else 1
    if "ساعتين" in unit:
        return 120
    if "ساع" in unit:
        return 60 * (int(n) if n else 1)
    return 100000


SOURCES = {"mostaql": mostaql, "nafezly": nafezly, "khamsat": khamsat}


def matches(job):
    text = (job["title"] + " " + job["desc"]).lower()
    if any(k.lower() in text for k in CONFIG.get("exclude", [])):
        return None
    hits = [k for k in CONFIG["keywords"] if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(k.lower()), text)]
    return hits or None


def full_description(job):
    """يفتح صفحة المشروع نفسها للحصول على النص الكامل (للمشاريع المطابقة فقط)."""
    if job["id"].startswith("khamsat-"):
        return job["desc"]      # خمسات لا يسمح للبرامج بفتح صفحة الطلب نفسها، فنكتفي بالعنوان
    try:
        soup = BeautifulSoup(fetch(job["link"]), "html.parser")
        for sel in ("#project-brief-panel", ".project-post__body", ".carda__content", ".replace_urls", "article"):
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) > 80:
                return clean(el.get_text(" "), 4000)
    except Exception as e:
        log("could not open project page: %s" % e)
    return job["desc"]


def draft_proposal(job_text):
    key = CONFIG.get("anthropic_api_key", "").strip()
    if not key or not os.path.exists(PROMPT_FILE):
        return None
    prompt = open(PROMPT_FILE, encoding="utf-8-sig").read().replace("(الصق هنا نص الإعلان)", job_text)
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=90,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": CONFIG.get("model", "claude-haiku-5-5"), "max_tokens": 1200,
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["content"][0]["text"].strip()
    except Exception as e:
        log("proposal draft failed: %s" % e)
        return None


def telegram(text):
    token = CONFIG.get("telegram_bot_token", "").strip()
    chat = str(CONFIG.get("telegram_chat_id", "")).strip()
    if not token or not chat:
        log("Telegram not configured; message not sent")
        return False
    for i in range(0, len(text), 3900):
        r = requests.post("https://api.telegram.org/bot%s/sendMessage" % token, timeout=30,
                          data={"chat_id": chat, "text": text[i:i + 3900], "disable_web_page_preview": "true"})
        if r.status_code != 200:
            log("Telegram error %s: %s" % (r.status_code, r.text[:200]))
            return False
    return True


def load_state():
    """يرجع (المشاريع التي تم فحصها, وقت آخر فحص) أو (None, 0) في أول تشغيل."""
    try:
        data = json.load(open(SEEN_FILE, encoding="utf-8"))
        if isinstance(data, list):                      # صيغة قديمة
            return set(data), os.path.getmtime(SEEN_FILE)
        return set(data["seen"]), float(data.get("last", 0))
    except Exception:
        return None, 0


def save_state(seen, last):
    json.dump({"last": last, "seen": sorted(seen)[-3000:]}, open(SEEN_FILE, "w", encoding="utf-8"))


def collect():
    jobs = []
    for name in CONFIG.get("sites", list(SOURCES)):
        try:
            jobs += SOURCES[name]()
        except Exception as e:
            log("%s: could not read (%s)" % (name, e))
    return jobs


def main():
    if "--test" in sys.argv:
        jobs = collect()
        log("read %d projects" % len(jobs))
        n = 0
        for j in jobs:
            hits = matches(j)
            if hits:
                n += 1
                log("MATCH [%s] %s min ago | %s  (%s)" % (j["site"], "?" if j.get("age") is None else int(j["age"]), j["title"], ", ".join(hits)))
        log("%d matching right now" % n)
        return
    if "--setup" in sys.argv:
        token = CONFIG.get("telegram_bot_token", "").strip()
        r = requests.get("https://api.telegram.org/bot%s/getUpdates" % token, timeout=30).json()
        chats = [u["message"]["chat"] for u in r.get("result", []) if "message" in u]
        if not r.get("ok"):
            log("Telegram refused the token: %s" % r.get("description")); return
        me = requests.get("https://api.telegram.org/bot%s/getMe" % token, timeout=30).json().get("result", {})
        log("this token belongs to the bot: @%s" % me.get("username"))
        if not chats:
            log("No messages reached this bot yet. Open https://t.me/%s , press Start, send any message, then run --setup again." % me.get("username")); return
        CONFIG["telegram_chat_id"] = str(chats[-1]["id"])
        json.dump(CONFIG, open(os.path.join(HERE, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        log("chat id saved for: %s" % (chats[-1].get("first_name") or chats[-1].get("title") or ""))
        log("test message sent" if telegram("Job Watcher is running. New matching projects will arrive here.") else "test message NOT sent")
        return
    if "--hello" in sys.argv:
        log("sent" if telegram("Job Watcher يعمل ✅\nهتوصلك هنا المشاريع الجديدة المناسبة.") else "not sent")
        return

    if "--once" not in sys.argv:
        import socket
        global _LOCK
        _LOCK = socket.socket()
        try:
            _LOCK.bind(("127.0.0.1", 47653))
        except OSError:
            log("another Job Watcher is already running; this one exits")
            return
    seen, last_check = load_state()
    first_run = seen is None
    seen = seen or set()
    once = "--once" in sys.argv
    every = max(2, float(CONFIG.get("check_every_minutes", 5)))
    log("watching: %s | %s | max age %g min" % (", ".join(CONFIG.get("sites", list(SOURCES))),
                                                "single run" if once else "every %g min" % every, MAX_AGE))
    while True:
        gap_min = (time.time() - last_check) / 60       # كم دقيقة مرت منذ آخر فحص
        last_check = time.time()
        for j in [j for j in collect() if j["id"] not in seen]:
            seen.add(j["id"])
            if first_run:
                continue          # أول تشغيل: نسجّل الموجود فقط ولا نرسل مشاريع قديمة
            hits = matches(j)
            if not hits:
                continue
            if j.get("age") is None and gap_min > MAX_AGE:
                log("skipped, appeared while the tool was off: %s" % j["title"])
                continue
            if j.get("age") is not None and j["age"] > MAX_AGE:
                log("skipped, posted %d min ago: %s" % (j["age"], j["title"]))
                continue
            log("new match: %s" % j["title"])
            body = full_description(j)
            telegram("🔔 مشروع جديد على %s\n\n%s\n\nالكلمات: %s\n%s\n\n%s"
                     % (j["site"], j["title"], "، ".join(hits), j["link"], body[:900]))
            draft = draft_proposal(j["title"] + "\n\n" + body)
            if draft:
                telegram("✍️ مسودة عرض (راجعها قبل الإرسال):\n\n" + draft)
        if first_run:
            log("first run: recorded %d existing projects; alerts start with the next new one" % len(seen))
            first_run = False
        save_state(seen, last_check)
        if once:
            log("done, %d projects known" % len(seen))
            return
        time.sleep(every * 60)

if __name__ == "__main__":
    main()
