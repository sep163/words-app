"""Бот для мини-аппа «Слова».

Запускается GitHub Actions каждые 5 минут:
  1. забирает новые сообщения бота (getUpdates);
  2. разбирает присланные слова и сохраняет их в data/words/<id>.json;
  3. пишет в чат, у каких слов нет перевода;
  4. слова без перевода старше суток удаляет и сообщает об этом.

Мини-апп читает data/words/<id>.json и добавляет эти слова в тему «Из бота».
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN = os.environ.get("BOT_TOKEN", "")
APP_URL = os.environ.get("APP_URL", "https://sep163.github.io/words-app/")
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATE = DATA / "state.json"
DAY = 24 * 3600
REMIND_AFTER = 12 * 3600
DEFAULT_TOPIC = "Из бота"

CYR = re.compile(r"[а-яё]", re.I)
LAT = re.compile(r"[a-z]", re.I)
TRIM = " \t-–—:=,;"


# ---------- разбор строк (та же логика, что во вкладке «Слова») ----------
def parse_line(line: str):
    line = re.sub(r"^[\s•·\-–—*\d.)]+(?=\S)", "", line)
    line = re.sub(r"\s+", " ", line).strip()
    if not line or not LAT.search(line):
        return None
    m = re.match(r"^(.+?)\s*(?:\s[-–—=]\s|\t|[–—]|:\s|\s-\s?|\s?-\s)\s*(.+)$", line)
    if m:
        a, b = m.group(1).strip(), m.group(2).strip()
        if CYR.search(b) and not CYR.search(a):
            return a, b
        if CYR.search(a) and not CYR.search(b):
            return b, a
    i = next((k for k, ch in enumerate(line) if CYR.match(ch)), -1)
    if i > 0:
        en, ru = line[:i].rstrip(TRIM).strip(), line[i:].strip()
        if en and LAT.search(en) and not CYR.search(en):
            return en, ru
    if i == 0:
        j = next((k for k, ch in enumerate(line) if LAT.match(ch)), -1)
        ru, en = line[:j].rstrip(TRIM).strip(), line[j:].strip()
        if ru and not CYR.search(en):
            return en, ru
    if not CYR.search(line):
        return line.rstrip(TRIM).strip(), ""
    return None


# ---------- Telegram ----------
def api(method, **params):
    if not TOKEN:
        print(f"[dry-run] {method} {params}")
        return {"ok": True, "result": []}
    data = urllib.parse.urlencode(
        {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in params.items()}
    ).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except Exception as e:  # не роняем весь прогон из-за одного сообщения
        print(f"{method} failed: {e}", file=sys.stderr)
        return {"ok": False, "result": []}


def send(chat_id, text, button=False):
    extra = {}
    if button:
        extra["reply_markup"] = {"inline_keyboard": [[{"text": "📚 Открыть карточки", "web_app": {"url": APP_URL}}]]}
    api("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview="true", **extra)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def plural(n, one, few, many):
    n = abs(n) % 100
    if 10 < n < 20:
        return many
    n %= 10
    return one if n == 1 else few if 1 < n < 5 else many


# ---------- хранилище ----------
def load(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return default


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf-8")


def user_file(uid):
    return DATA / "words" / f"{uid}.json"


def user_data(uid):
    d = load(user_file(uid), {})
    d.setdefault("words", [])     # [{t,en,ru,ts}]
    d.setdefault("pending", [])   # [{t,en,ts,reminded}]
    d.setdefault("topic", DEFAULT_TOPIC)
    return d


HELP = (
    "Пришли мне слова — каждое с новой строки, в любом виде:\n"
    "<code>apple - яблоко</code>\n<code>pear — груша</code>\n<code>plum: слива</code>\n<code>grape виноград</code>\n\n"
    "Слово без перевода я запомню, но попрошу перевод. Если его не прислать, через сутки слово удалится.\n\n"
    "Тема: первая строка <code>#Название темы</code> — слова попадут в эту тему.\n"
    "Команды: /list — что ждёт перевода, /topic Название — тема по умолчанию.\n\n"
    "Новые слова появляются в приложении в течение ~10 минут."
)


def handle(msg, now):
    chat = msg["chat"]["id"]
    uid = msg.get("from", {}).get("id", chat)
    text = (msg.get("text") or "").strip()
    if not text:
        return
    d = user_data(uid)

    if text.startswith("/start") or text.startswith("/help"):
        send(chat, "Привет! Я помогаю учить английские слова.\n\n" + HELP, button=True)
        return
    if text.startswith("/list"):
        if not d["pending"]:
            send(chat, "Все слова с переводом 👍", button=True)
        else:
            lines = "\n".join(f"• {esc(p['en'])} — удалится через {max(0, int((DAY - (now - p['ts'])) // 3600))} ч" for p in d["pending"])
            send(chat, f"Ждут перевода:\n{lines}\n\nПришли перевод так: <code>{esc(d['pending'][0]['en'])} - перевод</code>")
        return
    if text.startswith("/topic"):
        t = text[len("/topic"):].strip()
        d["topic"] = t or DEFAULT_TOPIC
        save(user_file(uid), d)
        send(chat, f"Тема по умолчанию: <b>{esc(d['topic'])}</b>")
        return
    if text.startswith("/"):
        send(chat, HELP)
        return

    topic = d["topic"]
    lines = text.split("\n")
    if lines and lines[0].lstrip().startswith("#"):
        topic = lines[0].lstrip().lstrip("#").strip() or topic
        lines = lines[1:]

    have = {w["en"].lower() for w in d["words"]}
    pend = {p["en"].lower(): p for p in d["pending"]}
    added, translated, no_tr, dup = [], [], [], 0
    for line in lines:
        r = parse_line(line)
        if not r:
            continue
        en, ru = r
        k = en.lower()
        if not ru:
            if k in have or k in pend:
                dup += 1
                continue
            p = {"t": topic, "en": en, "ts": now, "reminded": False}
            d["pending"].append(p)
            pend[k] = p
            no_tr.append(en)
            continue
        if k in pend:  # пришёл перевод для слова из списка ожидания
            p = pend.pop(k)
            d["pending"] = [x for x in d["pending"] if x["en"].lower() != k]
            d["words"].append({"t": p.get("t", topic), "en": p["en"], "ru": ru, "ts": now})
            have.add(k)
            translated.append(en)
            continue
        if k in have:
            dup += 1
            continue
        d["words"].append({"t": topic, "en": en, "ru": ru, "ts": now})
        have.add(k)
        added.append(en)

    if not (added or translated or no_tr or dup):
        send(chat, "Не нашёл слов 🤔\n\n" + HELP)
        return
    save(user_file(uid), d)

    parts = []
    if added:
        parts.append(f"✅ Добавлено {len(added)} {plural(len(added), 'слово', 'слова', 'слов')} в тему «{esc(topic)}»")
    if translated:
        parts.append(f"✅ Перевод сохранён: {esc(', '.join(translated))}")
    if dup:
        parts.append(f"↩️ Уже были: {dup}")
    if no_tr:
        parts.append(
            f"⚠️ Нет перевода у {len(no_tr)} {plural(len(no_tr), 'слова', 'слов', 'слов')}: <b>{esc(', '.join(no_tr))}</b>\n"
            f"Пришли перевод, например <code>{esc(no_tr[0])} - перевод</code>. Иначе через сутки они удалятся."
        )
    parts.append("Слова появятся в приложении в течение ~10 минут.")
    send(chat, "\n\n".join(parts), button=bool(added or translated))


def housekeeping(now):
    """Напоминания и удаление слов без перевода старше суток."""
    folder = DATA / "words"
    if not folder.exists():
        return
    for f in folder.glob("*.json"):
        uid = f.stem
        d = user_data(uid)
        changed = False
        expired = [p for p in d["pending"] if now - p["ts"] >= DAY]
        if expired:
            d["pending"] = [p for p in d["pending"] if now - p["ts"] < DAY]
            changed = True
            send(uid, f"🗑 Удалены слова без перевода (прошли сутки): {esc(', '.join(p['en'] for p in expired))}")
        due = [p for p in d["pending"] if not p.get("reminded") and now - p["ts"] >= REMIND_AFTER]
        if due:
            for p in due:
                p["reminded"] = True
            changed = True
            send(uid, "⏰ Напоминаю: нет перевода у слов <b>" + esc(", ".join(p["en"] for p in due)) +
                 "</b>.\nПришли перевод в формате <code>слово - перевод</code>, иначе примерно через 12 часов они удалятся.")
        if changed:
            save(f, d)


def main():
    now = int(time.time())
    st = load(STATE, {"offset": 0})
    res = api("getUpdates", offset=st["offset"], timeout=0, allowed_updates=["message"])
    for upd in res.get("result", []):
        st["offset"] = upd["update_id"] + 1
        msg = upd.get("message")
        if msg and msg.get("chat", {}).get("type") == "private":
            try:
                handle(msg, now)
            except Exception as e:
                print(f"update {upd['update_id']} failed: {e}", file=sys.stderr)
    save(STATE, st)
    housekeeping(now)


if __name__ == "__main__":
    main()
