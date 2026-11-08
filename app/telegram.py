"""Telegram botu: butonlu menü, birden fazla kişi, günlük özet.

Çalışma: `manage.py telegram-bot` (systemd: odemetakip-bot.service) Telegram'a uzun sorgu (long polling) ile
bağlanır; sunucuda dışarı açık yeni bir adres gerekmez. Servis çalışmıyorsa Ayarlar → Telegram'daki
"Bağlantıyı kontrol et" bekleyen mesajları bir kez işler.

Yetki: sadece telegram_chats tablosundaki sohbetler botu kullanabilir. Kişi, Ayarlar'da kendine özel tek
kullanımlık bağlantı kodu alır (t.me/<bot>?start=KOD); grup için ?startgroup=KOD. Özel sohbet kimliği Telegram
kullanıcı kimliğiyle aynıdır; bu sayede grupta basılan butonlar da (bağlıysa) doğru kişiye yazılır.
Veri değiştiren her bot işlemi audit.log ile işlem geçmişine yazılır.
"""
import json
import secrets
import time
from datetime import date, datetime, timedelta
from html import escape as h

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from . import notify
from .audit import log
from .db import get_db, get_settings, set_setting
from .utils import DAYS, METHODS, MONTHS, fmt_date, minutes_to_hhmm, money, normalize_phone, qty, today_iso

bp = Blueprint("telegram", __name__)

# Menü butonları: (anahtar, etiket, açıklama). Sıra ve görünürlük Ayarlar'dan yönetilir.
BUTTONS = [
    ("ozet", "📊 Özet", "Bekleyen, geciken, bu ay tahsilat, komisyon bakiyesi, bugünün dersleri"),
    ("bugun", "📅 Bugün", "Günün dersleri ve dolu saatleri (gün gün gezilebilir)"),
    ("hafta", "🗓 Bu hafta", "Haftalık program özeti (hafta hafta gezilebilir)"),
    ("bekleyen", "⏳ Bekleyenler", "Bekleyen ödemeler; dokununca detay, “Ödendi” ve hatırlatma metni"),
    ("geciken", "⚠️ Gecikenler", "Son ödeme tarihi geçmiş ödemeler"),
    ("tahsilat", "💰 Tahsilatlar", "Son 10 tahsilat"),
    ("notlar", "📝 Notlar", "Açık notlar; tek tuşla tamamlandı işareti"),
    ("notekle", "➕ Not ekle", "Bota yazılan metni ortak notlara ekler"),
    ("veli", "🔎 Veli ara", "Veli / öğrenci adıyla arama: bakiye, öğrenciler, bekleyen ödemeler"),
    ("rapor", "📈 Bu ay", "Bu ayın tahsilat, komisyon ve ders saati özeti"),
    ("komisyon", "💼 Komisyon", "Komisyon bakiyesi ve son ödemeler"),
    ("panel", "🌐 Paneli aç", "Yönetim panelinin bağlantısı"),
]
LABELS = {k: label for k, label, _ in BUTTONS}
DEFAULT_MENU = "ozet,bugun,hafta,bekleyen,geciken,notlar,notekle,veli,rapor,komisyon,tahsilat,panel"
NOTE_PROMPT = "📝 Notunuzu bu mesaja yanıt olarak yazın."
SEARCH_PROMPT = "🔎 Aranacak veli veya öğrenci adını bu mesaja yanıt olarak yazın."
CODE_MINUTES = 15


# ---------------------------------------------------------------- Telegram API

def api(method, _timeout=15, **params):
    """Bot API çağrısı. (ok, sonuç | hata metni). Testlerde değiştirilir."""
    token = get_settings()["telegram_token"]
    if not token:
        return False, "Bot anahtarı kayıtlı değil."
    clean = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
             for k, v in params.items() if v is not None}
    return notify._call(token, method, clean, timeout=_timeout)


def send(chat_id, text, buttons=None, reply_markup=None):
    markup = reply_markup or ({"inline_keyboard": buttons} if buttons else None)
    return api("sendMessage", chat_id=chat_id, text=text[:4000], parse_mode="HTML",
               disable_web_page_preview="true", reply_markup=markup)


def edit(chat_id, message_id, text, buttons=None):
    ok, res = api("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4000], parse_mode="HTML",
                  disable_web_page_preview="true", reply_markup={"inline_keyboard": buttons or []})
    if not ok and "not modified" not in str(res):
        return send(chat_id, text, buttons)  # eski / silinmiş mesaj: yenisini gönder
    return ok, res


def btn(text, data):
    return {"text": text, "callback_data": data[:64]}


def url_btn(text, url):
    return {"text": text, "url": url}


def rows(items, per=2):
    return [items[i:i + per] for i in range(0, len(items), per)]


# ---------------------------------------------------------------- ayarlar / sohbetler

def menu_keys(s=None):
    s = s or get_settings()
    keys = [k for k in (s.get("telegram_menu") or DEFAULT_MENU).split(",") if k in LABELS]
    return keys or DEFAULT_MENU.split(",")


def chats(db):
    return db.execute(
        """SELECT c.*, COALESCE(NULLIF(u.full_name, ''), u.username) user_name FROM telegram_chats c
           LEFT JOIN users u ON u.id = c.user_id ORDER BY c.created_at""").fetchall()


def notify_user(db, user_id, text):
    """Kişinin bağlı özel sohbetine mesaj (bağlı değilse veya hata olursa sessizce geçer)."""
    s = get_settings()
    if not s["telegram_token"]:
        return 0
    sent = 0
    for c in db.execute("SELECT chat_id FROM telegram_chats WHERE user_id = ?", (user_id,)).fetchall():
        ok, _ = notify._call(s["telegram_token"], "sendMessage",
                             {"chat_id": c["chat_id"], "text": text[:4000], "disable_web_page_preview": "true"},
                             timeout=5)
        sent += ok
    return sent


def new_link_code(db, user_id):
    code = secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
    expires = (datetime.now() + timedelta(minutes=CODE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("DELETE FROM telegram_codes WHERE user_id = ? OR expires_at < datetime('now', 'localtime')", (user_id,))
    db.execute("INSERT INTO telegram_codes(code, user_id, expires_at) VALUES (?, ?, ?)", (code, user_id, expires))
    return code


def bot_username(refresh=False):
    s = get_settings()
    if s["telegram_bot_username"] and not refresh:
        return s["telegram_bot_username"]
    ok, res = api("getMe")
    if ok and res.get("username"):
        set_setting("telegram_bot_username", res["username"])
        return res["username"]
    return ""


def set_commands():
    cmds = [{"command": "menu", "description": "Menüyü göster"}]
    cmds += [{"command": k, "description": LABELS[k].split(" ", 1)[1]} for k in menu_keys()]
    return api("setMyCommands", commands=cmds)


# ---------------------------------------------------------------- yardımcılar

def _monday(d):
    return d - timedelta(days=d.weekday())


def _day_label(d, short=False):
    return f"{d.day} {MONTHS[d.month - 1][:3] if short else MONTHS[d.month - 1]} {DAYS[d.weekday()][:3] if short else DAYS[d.weekday()]}"


def lesson_runs(db, d):
    """O günün dersleri, art arda saatler birleşik: [(başlangıç, bitiş, öğrenci, tür, not)] + dolu saatler."""
    slot = int(get_settings()["slot_minutes"] or 60)
    week, wd = _monday(d).isoformat(), d.weekday()
    rows_ = db.execute(
        """SELECT sl.*, s.name student_name FROM schedule_slots sl JOIN students s ON s.id = sl.student_id
           WHERE sl.week_start = ? AND sl.day = ? ORDER BY sl.student_id, sl.lesson_type, sl.note, sl.start_min""",
        (week, wd)).fetchall()
    runs = []
    for r in rows_:
        last = runs[-1] if runs else None
        if last and last["sid"] == r["student_id"] and last["type"] == r["lesson_type"] and last["note"] == r["note"] \
                and last["end"] == r["start_min"]:
            last["end"] += slot
        else:
            runs.append({"sid": r["student_id"], "name": r["student_name"], "type": r["lesson_type"], "note": r["note"],
                         "start": r["start_min"], "end": r["start_min"] + slot})
    busy = []
    for b in db.execute("SELECT * FROM busy_blocks WHERE week_start = ? AND day = ? ORDER BY label, start_min",
                        (week, wd)).fetchall():
        if busy and busy[-1]["label"] == b["label"] and busy[-1]["end"] == b["start_min"]:
            busy[-1]["end"] += slot
        else:
            busy.append({"label": b["label"], "start": b["start_min"], "end": b["start_min"] + slot})
    return sorted(runs, key=lambda x: x["start"]), sorted(busy, key=lambda x: x["start"])


def _hours(minutes):
    return qty(minutes / 60)


def _run_line(r):
    kind = "online" if r["type"] == "online" else "yüz yüze"
    return (f"<code>{minutes_to_hhmm(r['start'])}–{minutes_to_hhmm(r['end'])}</code> {h(r['name'])} · {kind}"
            + (f" · {h(r['note'])}" if r["note"] else ""))


def _pending(db, overdue_only=False, limit=25):
    sql = """SELECT p.*, s.name student_name, pa.name parent_name FROM payments p
             JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id WHERE p.status = 'pending'"""
    args = []
    if overdue_only:
        sql += " AND p.due_date IS NOT NULL AND p.due_date < ?"
        args.append(today_iso())
    return db.execute(sql + " ORDER BY p.due_date IS NULL, p.due_date, p.id LIMIT ?", (*args, limit)).fetchall()


def _panel_url(path=""):
    return (get_settings()["portal_url"] or "").rstrip("/") + path


# ---------------------------------------------------------------- ekranlar: (metin, butonlar)

def view_menu(db):
    keys = menu_keys()
    return "📋 <b>Menü</b> — ne yapmak istersiniz?", rows([
        url_btn(LABELS[k], _panel_url("/")) if k == "panel" else btn(LABELS[k], f"m:{k}") for k in keys])


def view_ozet(db):
    from .main import summary_stats
    from .notes import due_notes
    st = summary_stats(db)
    runs, _ = lesson_runs(db, date.today())
    open_notes = db.execute("SELECT COUNT(*) FROM notes WHERE done = 0").fetchone()[0]
    due = len(due_notes(db))
    lines = [f"📊 <b>Özet</b> — {fmt_date(today_iso())}", "",
             f"⏳ Bekleyen: <b>{st['pending']['c']}</b> ödeme · {money(st['pending']['s'])}",
             f"⚠️ Geciken: <b>{st['overdue']['c']}</b> · {money(st['overdue']['s'])}",
             f"💰 Bu ay tahsilat: <b>{money(st['collected'])}</b> (komisyon {money(st['month_commission'])})",
             f"💼 Komisyon bakiyesi: <b>{money(st['balance'])}</b>",
             f"📅 Bugün: <b>{len(runs)}</b> ders ({_hours(sum(r['end'] - r['start'] for r in runs))} saat)",
             f"📝 Açık not: <b>{open_notes}</b>" + (f" (günü gelen {due})" if due else "")]
    if st["carried"]:
        lines.insert(5, f"↩️ Velilerin devreden borcu: {money(st['carried'])}")
    return "\n".join(lines), [[btn(LABELS["bekleyen"], "m:bekleyen"), btn(LABELS["geciken"], "m:geciken")],
                              [btn(LABELS["bugun"], "m:bugun"), btn(LABELS["notlar"], "m:notlar")]]


def view_day(db, d):
    runs, busy = lesson_runs(db, d)
    lines = [f"📅 <b>{_day_label(d)}</b>" + (" (bugün)" if d == date.today() else "")]
    if runs:
        total = sum(r["end"] - r["start"] for r in runs)
        lines.append(f"{len(runs)} ders · {_hours(total)} saat\n")
        lines += [_run_line(r) for r in runs]
    else:
        lines.append("\nDers yok.")
    if busy:
        lines.append("")
        lines += [f"<code>{minutes_to_hhmm(b['start'])}–{minutes_to_hhmm(b['end'])}</code> ⛔ Dolu"
                  + (f" · {h(b['label'])}" if b["label"] else "") for b in busy]
    nav = [btn("◀️ Önceki", f"d:{(d - timedelta(days=1)).isoformat()}"),
           btn("Bugün", f"d:{date.today().isoformat()}"),
           btn("Sonraki ▶️", f"d:{(d + timedelta(days=1)).isoformat()}")]
    return "\n".join(lines), [nav, [btn(LABELS["hafta"], f"w:{_monday(d).isoformat()}")]]


def view_week(db, monday):
    lines = [f"🗓 <b>{monday.day} {MONTHS[monday.month - 1]} haftası</b>"]
    total_min = count = 0
    for i in range(7):
        d = monday + timedelta(days=i)
        runs, busy = lesson_runs(db, d)
        if not runs:
            continue
        count += len(runs)
        total_min += sum(r["end"] - r["start"] for r in runs)
        lines.append(f"\n<b>{_day_label(d, short=True)}</b>")
        lines += [_run_line(r) for r in runs]
    if not count:
        lines.append("\nBu hafta programda ders yok.")
    else:
        lines.insert(1, f"{count} ders · {_hours(total_min)} saat")
    this = _monday(date.today())
    nav = [btn("◀️ Önceki", f"w:{(monday - timedelta(days=7)).isoformat()}"),
           btn("Bu hafta", f"w:{this.isoformat()}"),
           btn("Sonraki ▶️", f"w:{(monday + timedelta(days=7)).isoformat()}")]
    return "\n".join(lines), [nav]


def view_pending(db, overdue_only=False):
    items = _pending(db, overdue_only)
    title = "⚠️ <b>Geciken ödemeler</b>" if overdue_only else "⏳ <b>Bekleyen ödemeler</b>"
    if not items:
        return title + "\n\n" + ("Geciken ödeme yok. 🎉" if overdue_only else "Bekleyen ödeme yok. 🎉"), []
    total = sum(p["amount"] for p in items)
    today = today_iso()
    lines = [title, f"{len(items)} ödeme · toplam {money(total)}", "", "Ayrıntı ve “Ödendi” için dokunun:"]
    buttons = [[btn(f"{'⚠️ ' if (p['due_date'] or '9') < today else ''}{p['parent_name']} · {p['student_name']} · "
                    f"{money(p['amount'])}", f"p:{p['id']}")] for p in items]
    return "\n".join(lines), buttons


def view_payment(db, pid):
    from .payments import get_payment_row
    p = get_payment_row(db, pid)
    if p is None:
        return "Ödeme bulunamadı (silinmiş olabilir).", [[btn("« Bekleyenler", "m:bekleyen")]]
    status = {"pending": "Bekliyor", "paid": "Ödendi", "cancelled": "İptal"}[p["status"]]
    overdue = p["status"] == "pending" and p["due_date"] and p["due_date"] < today_iso()
    hours = " + ".join(x for x in [f"{qty(p['online_count'])} saat online" if p["online_count"] else "",
                                   f"{qty(p['inperson_count'])} saat yüz yüze" if p["inperson_count"] else ""] if x)
    lines = [f"💳 <b>{h(p['parent_name'])}</b> · {h(p['student_name'])}", "",
             f"Tutar: <b>{money(p['amount'])}</b>" + (f" (önceki bakiye {money(p['carry_in'])} dahil)" if p["carry_in"] else ""),
             f"Dersler: {hours or '—'}",
             f"Son ödeme: {fmt_date(p['due_date']) if p['due_date'] else '—'}" + (" ⚠️ gecikti" if overdue else ""),
             f"Durum: {status}" + (f" · {fmt_date(p['paid_at'])} · {money(p['paid_amount'])}" if p["status"] == "paid" else "")]
    if p["description"]:
        lines.append(f"Açıklama: {h(p['description'])}")
    if p["reminder_sent_at"]:
        lines.append(f"Hatırlatıldı: {fmt_date(p['reminder_sent_at'])}")
    buttons = []
    if p["status"] == "pending":
        buttons.append([btn("✅ Ödendi", f"pd:{pid}"), btn("📨 Hatırlatma metni", f"pr:{pid}")])
    buttons.append([url_btn("🌐 Panelde aç", _panel_url(f"/odemeler/{pid}")), btn("👤 Veli", f"v:{p['parent_id']}")])
    buttons.append([btn("« Bekleyenler", "m:bekleyen")])
    return "\n".join(lines), buttons


def view_pay_confirm(db, pid):
    from .payments import get_payment_row
    p = get_payment_row(db, pid)
    if p is None or p["status"] != "pending":
        return "Bu ödeme artık beklemede değil.", [[btn("« Bekleyenler", "m:bekleyen")]]
    text = (f"✅ <b>{h(p['parent_name'])} · {h(p['student_name'])}</b>\n{money(p['amount'])} tam ödendi olarak "
            "işaretlenecek (bugünün tarihiyle; komisyon otomatik hesaplanır).\n\nÖdeme yöntemini seçin:")
    return text, rows([btn(m, f"pm:{pid}:{i}") for i, m in enumerate(METHODS)]) + [[btn("Vazgeç", f"p:{pid}")]]


def do_mark_paid(db, pid, method_idx, actor):
    from .payments import get_payment_row, mark_paid
    p = get_payment_row(db, pid)
    if p is None or p["status"] != "pending":
        return "Bu ödeme zaten kapatılmış.", [[btn("« Bekleyenler", "m:bekleyen")]]
    method = METHODS[method_idx] if 0 <= method_idx < len(METHODS) else ""
    msg, _ = mark_paid(db, p, p["amount"], method, today_iso(), user=actor)
    db.commit()
    return (f"✅ <b>{h(p['parent_name'])} · {h(p['student_name'])}</b> — {money(p['amount'])} ({h(method)})\n{h(msg)}",
            [[btn(LABELS["bekleyen"], "m:bekleyen"), url_btn("🌐 Panelde aç", _panel_url(f"/odemeler/{pid}"))]])


def view_reminder(db, pid, tid=None):
    from .payments import get_payment_row, render_message
    p = get_payment_row(db, pid)
    if p is None:
        return "Ödeme bulunamadı.", [], None
    templates = db.execute("SELECT * FROM message_templates ORDER BY id").fetchall()
    if not templates:
        return "Mesaj taslağı yok (Ayarlar → Mesaj taslakları).", [[btn("« Geri", f"p:{pid}")]], None
    if tid is None and len(templates) > 1:
        return ("📨 Hangi taslak?", rows([btn(t["name"], f"pt:{pid}:{t['id']}") for t in templates])
                + [[btn("« Geri", f"p:{pid}")]], None)
    t = next((t for t in templates if t["id"] == tid), templates[0])
    text = render_message(t["body"], p)
    buttons = []
    phone = normalize_phone(p["parent_phone"]).lstrip("+")
    if phone:
        from urllib.parse import quote
        buttons.append([url_btn("💬 WhatsApp'ta aç", f"https://wa.me/{phone}?text={quote(text)}"[:2000])])
    buttons.append([btn("✔️ Hatırlatıldı olarak işaretle", f"rm:{pid}")])
    # Metin ayrı mesaj olarak gelir; uzun basıp kopyalanabilir / iletilebilir
    return "📨 Hatırlatma metni aşağıda (uzun basıp kopyalayın veya iletin):", [[btn("« Geri", f"p:{pid}")]], (text, buttons)


def do_reminded(db, pid, actor):
    from .payments import get_payment_row
    p = get_payment_row(db, pid)
    if p is None:
        return "Ödeme bulunamadı.", []
    db.execute("UPDATE payments SET reminder_sent_at = datetime('now', 'localtime') WHERE id = ?", (pid,))
    log("Hatırlatma gönderildi", f"#{pid} {p['parent_name']} / {p['student_name']} (Telegram)", "payment", pid,
        user=actor, db=db)
    db.commit()
    return f"✔️ {h(p['parent_name'])} hatırlatıldı olarak işaretlendi.", [[btn("« Ödeme", f"p:{pid}")]]


def view_collections(db):
    items = db.execute(
        """SELECT p.*, s.name student_name, pa.name parent_name FROM payments p
           JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id
           WHERE p.status = 'paid' ORDER BY p.paid_at DESC, p.id DESC LIMIT 10""").fetchall()
    if not items:
        return "💰 Henüz tahsilat yok.", []
    lines = ["💰 <b>Son tahsilatlar</b>", ""]
    lines += [f"{fmt_date(p['paid_at'])} · {h(p['parent_name'])} ({h(p['student_name'])}) · <b>{money(p['paid_amount'])}</b>"
              + (f" · {h(p['method'])}" if p["method"] else "") for p in items]
    return "\n".join(lines), []


def view_notes(db):
    from .notes import open_notes
    items = open_notes(db, limit=10)
    if not items:
        return "📝 Açık not yok.", [[btn(LABELS["notekle"], "m:notekle")]]
    today = today_iso()
    lines = ["📝 <b>Açık notlar</b>", "Tamamlamak için numaraya dokunun:", ""]
    for i, n in enumerate(items, 1):
        extra = []
        if n["student_name"]:
            extra.append(h(n["student_name"]))
        if n["assignee"]:
            extra.append("→ " + h(n["assignee"]))
        if n["due_date"]:
            extra.append(("⚠️ " if n["due_date"] < today else "⏰ ") + fmt_date(n["due_date"]))
        body = n["body"] if len(n["body"]) <= 300 else n["body"][:300] + "…"
        lines.append(f"<b>{i}.</b> {'📌 ' if n['pinned'] else ''}{h(body)}" + (f"\n    <i>{' · '.join(extra)}</i>" if extra else ""))
    buttons = rows([btn(f"✔️ {i}", f"nd:{n['id']}") for i, n in enumerate(items, 1)], per=5)
    return "\n".join(lines), buttons + [[btn(LABELS["notekle"], "m:notekle"), url_btn("🌐 Tümü", _panel_url("/notlar"))]]


def do_note_done(db, nid, actor):
    row = db.execute("SELECT body, done FROM notes WHERE id = ?", (nid,)).fetchone()
    if row and not row["done"]:
        db.execute("UPDATE notes SET done = 1, done_at = datetime('now', 'localtime') WHERE id = ?", (nid,))
        log("Not durumu değişti", row["body"][:80] + " (Telegram: tamamlandı)", "note", nid, user=actor, db=db)
        db.commit()
    return view_notes(db)


def do_note_add(db, body, actor):
    body = body.strip()[:5000]
    if not body:
        return "Not boş olamaz.", []
    if actor["id"] is None:  # bağlı olmayan grup üyesi: kim yazdığı notta görünsün
        body = f"({actor['full_name']}) {body}"
    cur = db.execute("INSERT INTO notes(user_id, body) VALUES (?, ?)", (actor["id"], body))
    log("Not eklendi", body[:120] + " (Telegram)", "note", cur.lastrowid, user=actor, db=db)
    db.commit()
    return "✅ Not eklendi.", [[btn(LABELS["notlar"], "m:notlar"), btn(LABELS["notekle"], "m:notekle")]]


def view_search(db, text):
    q = f"%{text.strip()[:60]}%"
    found = db.execute(
        """SELECT DISTINCT pa.id, pa.name FROM parents pa LEFT JOIN students s ON s.parent_id = pa.id
           WHERE pa.name LIKE ? OR s.name LIKE ? ORDER BY pa.active DESC, pa.name LIMIT 15""", (q, q)).fetchall()
    if not found:
        return f"🔎 “{h(text.strip()[:60])}” ile eşleşen veli / öğrenci yok.", [[btn(LABELS["veli"], "m:veli")]]
    if len(found) == 1:
        return view_parent(db, found[0]["id"])
    return "🔎 Bulunanlar:", [[btn(f["name"], f"v:{f['id']}")] for f in found]


def view_parent(db, pid):
    from .main import parent_balance
    pa = db.execute("SELECT * FROM parents WHERE id = ?", (pid,)).fetchone()
    if pa is None:
        return "Veli bulunamadı.", []
    studs = db.execute("SELECT * FROM students WHERE parent_id = ? ORDER BY active DESC, name", (pid,)).fetchall()
    bal = parent_balance(db, pid)
    pend = db.execute(
        """SELECT p.*, s.name student_name FROM payments p JOIN students s ON s.id = p.student_id
           WHERE s.parent_id = ? AND p.status = 'pending' ORDER BY p.due_date""", (pid,)).fetchall()
    last = db.execute(
        """SELECT p.paid_at, p.paid_amount FROM payments p JOIN students s ON s.id = p.student_id
           WHERE s.parent_id = ? AND p.status = 'paid' ORDER BY p.paid_at DESC LIMIT 1""", (pid,)).fetchone()
    lines = [f"👤 <b>{h(pa['name'])}</b>" + ("" if pa["active"] else " (pasif)")]
    if pa["phone"]:
        lines.append(f"📞 {h(pa['phone'])}")
    for s in studs:
        lines.append(f"• {h(s['name'])} — online {money(s['online_price'])}, yüz yüze {money(s['inperson_price'])} /saat"
                     + ("" if s["active"] else " (pasif)"))
    if bal > 0:
        lines.append(f"↩️ Devreden borç: <b>{money(bal)}</b>")
    elif bal < 0:
        lines.append(f"↩️ Alacağı (fazla ödeme): <b>{money(-bal)}</b>")
    lines.append(f"⏳ Bekleyen: {len(pend)} ödeme · {money(sum(p['amount'] for p in pend))}")
    if last:
        lines.append(f"💰 Son ödeme: {fmt_date(last['paid_at'])} · {money(last['paid_amount'])}")
    buttons = [[btn(f"💳 {p['student_name']} · {money(p['amount'])} · {fmt_date(p['due_date']) if p['due_date'] else '—'}",
                    f"p:{p['id']}")] for p in pend[:8]]
    extra = [url_btn("🌐 Panelde aç", _panel_url(f"/veliler/{pid}"))]
    phone = normalize_phone(pa["phone"]).lstrip("+")
    if phone:
        extra.insert(0, url_btn("💬 WhatsApp", f"https://wa.me/{phone}"))
    return "\n".join(lines), buttons + [extra]


def view_month(db):
    from .reports import month_summary
    m = today_iso()[:7]
    r = month_summary(db, m)
    lines = [f"📈 <b>{MONTHS[int(m[5:]) - 1]} {m[:4]}</b>", "",
             f"💰 Tahsilat: <b>{money(r['collected'])}</b> ({r['paid_count']} ödeme)",
             f"💼 Komisyon: {money(r['commission'])} · bana ödenen {money(r['payouts'])}",
             f"🧾 Oluşturulan ödemeler: {money(r['billed'])} ({r['billed_count']} kayıt)",
             f"📅 Programdaki ders: <b>{qty(r['program_hours'])} saat</b> ({qty(r['program_online'])} online)",
             f"⏳ Açık alacak (bugün): {money(r['open_total'])}"]
    if r["top"]:
        lines += ["", "<b>En çok ders saati</b>"] + [f"• {h(t['name'])}: {qty(t['hours'])} saat" for t in r["top"][:5]]
    return "\n".join(lines), [[url_btn("🌐 Ayrıntılı rapor", _panel_url("/raporlar"))]]


def view_commission(db):
    from .main import commission_balance
    earned, paid_out, balance = commission_balance(db)
    month = db.execute("SELECT COALESCE(SUM(commission_amount), 0) FROM payments WHERE status = 'paid' "
                       "AND substr(paid_at, 1, 7) = ?", (today_iso()[:7],)).fetchone()[0]
    payouts = db.execute("SELECT * FROM payouts ORDER BY paid_on DESC, id DESC LIMIT 3").fetchall()
    lines = ["💼 <b>Komisyon</b>", "", f"Bakiye (ödenmemiş): <b>{money(balance)}</b>",
             f"Bu ay: {money(month)}", f"Toplam kazanılan: {money(earned)} · ödenen: {money(paid_out)}"]
    if payouts:
        lines += ["", "<b>Son ödemeler</b>"] + [f"• {fmt_date(p['paid_on'])} · {money(p['amount'])}"
                                                 + (f" · {h(p['note'])}" if p["note"] else "") for p in payouts]
    return "\n".join(lines), [[url_btn("🌐 Komisyon sayfası", _panel_url("/komisyon"))]]


def feature(db, key):
    if key == "ozet":
        return view_ozet(db)
    if key == "bugun":
        return view_day(db, date.today())
    if key == "hafta":
        return view_week(db, _monday(date.today()))
    if key in ("bekleyen", "geciken"):
        return view_pending(db, overdue_only=key == "geciken")
    if key == "tahsilat":
        return view_collections(db)
    if key == "notlar":
        return view_notes(db)
    if key == "rapor":
        return view_month(db)
    if key == "komisyon":
        return view_commission(db)
    if key == "panel":
        return "🌐 Yönetim paneli:", [[url_btn("Paneli aç", _panel_url("/"))]]
    if key == "menu":
        return view_menu(db)
    return None


# ---------------------------------------------------------------- günlük özet

def build_daily(db, today=None):
    """Sabah özeti: bugünün dersleri, ödemeler (bugün/yarın/geciken), günü gelen notlar. Boşsa None."""
    from .notes import due_notes
    today = today or date.today()
    runs, _ = lesson_runs(db, today)
    pay = notify.daily_summary(db, today)
    notes_ = due_notes(db, today.isoformat())
    if not (runs or pay or notes_):
        return None
    parts = [f"☀️ <b>Günaydın</b> — {_day_label(today)}"]
    if runs:
        parts.append(f"\n📅 <b>Bugün {len(runs)} ders</b> ({_hours(sum(r['end'] - r['start'] for r in runs))} saat)\n"
                     + "\n".join(_run_line(r) for r in runs))
    if pay:
        parts.append("\n" + h(pay.split("\n", 1)[1].strip() if "\n" in pay else pay))
    if notes_:
        lines = [f"\n📝 <b>Günü gelen notlar ({len(notes_)})</b>"]
        for n in notes_[:10]:
            extra = " · ".join(x for x in [h(n["student_name"] or ""), "→ " + h(n["assignee"]) if n["assignee"] else "",
                                           fmt_date(n["due_date"])] if x)
            lines.append(f"• {h(n['body'][:200])} <i>({extra})</i>")
        parts.append("\n".join(lines))
    return "\n".join(parts)


def send_daily(db, today=None):
    """Günlük özeti 'günlük özet' açık tüm bağlı sohbetlere gönderir. (gönderilen, hata) döner."""
    text = build_daily(db, today)
    if text is None:
        return 0, None
    buttons = [[btn(LABELS["bekleyen"], "m:bekleyen"), btn(LABELS["notlar"], "m:notlar")]]
    sent, err = 0, None
    for c in db.execute("SELECT chat_id FROM telegram_chats WHERE daily = 1").fetchall():
        ok, res = send(c["chat_id"], text, buttons)
        if ok:
            sent += 1
        else:
            err = res
    return sent, err


# ---------------------------------------------------------------- güncellemeleri işle

def _actor(db, chat, from_user):
    """İşlemi yapan kişi: sohbete bağlı kullanıcı; grupta, kişinin kendi bağlı özel sohbeti."""
    uid = chat["user_id"] if chat else None
    if uid is None and from_user:
        r = db.execute("SELECT user_id FROM telegram_chats WHERE chat_id = ? AND user_id IS NOT NULL",
                       (str(from_user.get("id")),)).fetchone()
        uid = r["user_id"] if r else None
    if uid:
        u = db.execute("SELECT id, username, full_name FROM users WHERE id = ?", (uid,)).fetchone()
        if u:
            return u
    name = " ".join(filter(None, [(from_user or {}).get("first_name"), (from_user or {}).get("last_name")]))
    return {"id": None, "username": "", "full_name": f"Telegram: {name or '?'}"}


def _reply_keyboard():
    keys = [k for k in menu_keys() if k != "panel"]
    return {"keyboard": rows([{"text": LABELS[k]} for k in keys]), "resize_keyboard": True, "is_persistent": True}


def _link(db, msg, code):
    chat = msg["chat"]
    row = db.execute("SELECT * FROM telegram_codes WHERE code = ? AND expires_at >= datetime('now', 'localtime')",
                     (code,)).fetchone()
    if row is None:
        send(chat["id"], "Bu bağlantı kodu geçersiz veya süresi dolmuş. Ayarlar → Telegram'dan yeni kod alın.")
        return
    private = chat.get("type") == "private"
    title = (" ".join(filter(None, [chat.get("first_name"), chat.get("last_name")])) if private else chat.get("title")) or ""
    db.execute("DELETE FROM telegram_codes WHERE code = ?", (code,))
    db.execute("""INSERT INTO telegram_chats(chat_id, user_id, title, daily) VALUES (?, ?, ?, 1)
                  ON CONFLICT(chat_id) DO UPDATE SET user_id = excluded.user_id, title = excluded.title""",
               (str(chat["id"]), row["user_id"] if private else None, title[:100]))
    u = db.execute("SELECT id, username, full_name FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    log("Telegram bağlandı", f"{'Özel sohbet' if private else 'Grup'}: {title}", "telegram", user=u, db=db)
    db.commit()
    who = (u["full_name"] or u["username"]) if u else ""
    text = (f"✅ Bağlandı{', ' + h(who) if private and who else ''}! Aşağıdaki butonları kullanabilirsiniz."
            if private else "✅ Grup bağlandı. Menü için /menu yazın.")
    send(chat["id"], text, reply_markup=_reply_keyboard() if private else None)
    if not private:
        t, b = view_menu(db)
        send(chat["id"], t, b)


def handle_message(db, msg):
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id"))
    text = (msg.get("text") or "").strip()
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    if cmd == "/start" and arg.strip():
        return _link(db, msg, arg.strip())
    row = db.execute("SELECT * FROM telegram_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row is None:
        if cmd in ("/start", "/menu") and chat.get("type") == "private":
            send(chat_id, "Bu bot özel kullanım içindir. Bağlanmak için yönetim paneli → Ayarlar → Telegram'dan "
                          "“Telegram hesabımı bağla”ya basın ve gelen bağlantıyı açın.")
        return
    actor = _actor(db, row, msg.get("from"))
    reply_to = (msg.get("reply_to_message") or {}).get("text") or ""
    if cmd == "/iptal":
        return send(chat_id, "Tamam, iptal edildi.")
    if reply_to.startswith(NOTE_PROMPT[:12]) and text and not text.startswith("/"):
        return send(chat_id, *do_note_add(db, text, actor))
    if reply_to.startswith(SEARCH_PROMPT[:12]) and text and not text.startswith("/"):
        return send(chat_id, *view_search(db, text))
    if cmd in ("/start", "/menu"):
        if chat.get("type") == "private":
            send(chat_id, "📋 Menü aşağıda. Butonları Ayarlar → Telegram'dan düzenleyebilirsiniz.",
                 reply_markup=_reply_keyboard())
        return send(chat_id, *view_menu(db))
    if cmd == "/kimim":
        return send(chat_id, f"Bu sohbet: {h(row['title'] or chat_id)}\nİşlemler şu adla kaydedilir: "
                             f"<b>{h(actor['full_name'] or actor['username'])}</b>")
    key = next((k for k, label in LABELS.items() if text == label), None) or (cmd[1:] if cmd.startswith("/") else None)
    if key == "notekle":
        return send(chat_id, NOTE_PROMPT + " (Vazgeçmek için /iptal)",
                    reply_markup={"force_reply": True, "input_field_placeholder": "Not…"})
    if key == "veli":
        return send(chat_id, SEARCH_PROMPT, reply_markup={"force_reply": True, "input_field_placeholder": "Ad…"})
    out = feature(db, key) if key else None
    if out:
        return send(chat_id, *out)
    if chat.get("type") == "private" and text and not text.startswith("/"):
        return send(chat_id, "Anlayamadım. Butonları kullanın ya da /menu yazın.")


def handle_callback(db, cq):
    msg = cq.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id"))
    row = db.execute("SELECT * FROM telegram_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    data = cq.get("data") or ""
    if row is None:
        api("answerCallbackQuery", callback_query_id=cq.get("id"), text="Bu sohbet bağlı değil.")
        return
    api("answerCallbackQuery", callback_query_id=cq.get("id"))
    actor = _actor(db, row, cq.get("from"))
    mid = msg.get("message_id")
    kind, _, rest = data.partition(":")
    parts = rest.split(":")
    num = lambda i: int(parts[i]) if len(parts) > i and parts[i].lstrip("-").isdigit() else 0  # noqa: E731
    out = None
    if kind == "m":
        if rest == "notekle":
            return send(chat_id, NOTE_PROMPT + " (Vazgeçmek için /iptal)", reply_markup={"force_reply": True})
        if rest == "veli":
            return send(chat_id, SEARCH_PROMPT, reply_markup={"force_reply": True})
        out = feature(db, rest)
    elif kind in ("d", "w"):
        try:
            d = date.fromisoformat(rest)
        except ValueError:
            d = date.today()
        out = view_day(db, d) if kind == "d" else view_week(db, _monday(d))
    elif kind == "p":
        out = view_payment(db, num(0))
    elif kind == "pd":
        out = view_pay_confirm(db, num(0))
    elif kind == "pm":
        out = do_mark_paid(db, num(0), num(1), actor)
    elif kind in ("pr", "pt"):
        text, buttons, extra = view_reminder(db, num(0), num(1) if kind == "pt" else None)
        edit(chat_id, mid, text, buttons)
        if extra:
            send(chat_id, h(extra[0]), extra[1])
        return
    elif kind == "rm":
        out = do_reminded(db, num(0), actor)
    elif kind == "nd":
        out = do_note_done(db, num(0), actor)
    elif kind == "v":
        out = view_parent(db, num(0))
    if out:
        edit(chat_id, mid, *out)


def handle_update(db, upd):
    if upd.get("message"):
        handle_message(db, upd["message"])
    elif upd.get("callback_query"):
        handle_callback(db, upd["callback_query"])
    elif upd.get("my_chat_member"):
        m = upd["my_chat_member"]
        if (m.get("new_chat_member") or {}).get("status") in ("left", "kicked"):
            cid = str((m.get("chat") or {}).get("id"))
            if db.execute("DELETE FROM telegram_chats WHERE chat_id = ?", (cid,)).rowcount:
                log("Telegram bağlantısı kaldırıldı", f"Bot sohbetten çıkarıldı ({cid})", "telegram", user=None, db=db)
                db.commit()


def poll_once(db, timeout=0, mark_alive=False):
    """Bekleyen güncellemeleri bir kez çeker ve işler. (işlenen, hata) döner."""
    offset = int(get_settings()["telegram_offset"] or 0)
    ok, res = api("getUpdates", _timeout=timeout + 15, offset=offset or None, timeout=timeout,
                  allowed_updates=["message", "callback_query", "my_chat_member"])
    if mark_alive:  # ayarlar sayfası "bot servisi çalışıyor" bilgisini buradan gösterir
        set_setting("telegram_last_poll", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        db.commit()
    if not ok:
        return 0, res
    n = 0
    for upd in res or []:
        set_setting("telegram_offset", upd["update_id"] + 1)
        db.commit()  # önce işaretle: hatalı bir mesaj botu döngüye sokmasın
        try:
            handle_update(db, upd)
        except Exception:  # noqa: BLE001
            db.rollback()
            current_app.logger.exception("Telegram güncellemesi işlenemedi")
        n += 1
    return n, None


def run_forever(app):
    """systemd servisi: sürekli uzun sorgu. Token yoksa veya bot kapalıysa bekler."""
    with app.app_context():
        if get_settings()["telegram_token"]:
            set_commands()
    while True:
        try:
            with app.app_context():
                s = get_settings()
                if not s["telegram_token"] or s["telegram_bot"] != "1":
                    time.sleep(30)
                    continue
                _, err = poll_once(get_db(), timeout=50, mark_alive=True)
            if err:
                app.logger.warning("Telegram: %s", err)
                time.sleep(10)
        except Exception:  # noqa: BLE001
            app.logger.exception("Telegram döngüsü")
            time.sleep(10)


# ---------------------------------------------------------------- ayar sayfası uçları

def _back():
    return redirect(url_for("settings.index") + "#telegram")


@bp.route("/ayarlar/telegram", methods=["POST"])
def save():
    import re
    f = request.form
    token = f.get("telegram_token", "").strip()
    chat_id = f.get("telegram_chat_id", "").strip()
    if token and not re.fullmatch(r"\d{5,}:[A-Za-z0-9_\-]{20,}", token):
        flash("Bot anahtarı (token) geçersiz görünüyor. BotFather'ın verdiği 123456:ABC... biçiminde olmalı.", "error")
        return _back()
    if chat_id and not re.fullmatch(r"-?\d{3,20}", chat_id):
        flash("Chat ID sadece rakamlardan oluşmalı.", "error")
        return _back()
    db = get_db()
    if token:  # boş bırakılırsa mevcut anahtar korunur
        set_setting("telegram_token", token)
        set_setting("telegram_bot_username", "")
        set_setting("telegram_offset", "0")
    if chat_id:  # elle eklenen sohbet (ör. eski kurulumdaki grup) ortak sohbet olarak eklenir
        db.execute("INSERT OR IGNORE INTO telegram_chats(chat_id, title) VALUES (?, ?)", (chat_id, "Elle eklenen sohbet"))
    set_setting("telegram_enabled", "1" if f.get("telegram_enabled") else "0")
    set_setting("telegram_bot", "1" if f.get("telegram_bot") else "0")
    log("Telegram ayarı değişti", f"günlük özet {'açık' if f.get('telegram_enabled') else 'kapalı'}, "
        f"butonlu bot {'açık' if f.get('telegram_bot') else 'kapalı'}" + (", yeni bot anahtarı" if token else "")
        + (f", sohbet eklendi: {chat_id}" if chat_id else ""), "settings")
    db.commit()
    if token:
        name = bot_username(refresh=True)
        set_commands()
        db.commit()
        flash(f"Bot kaydedildi: @{name}" if name else "Bot anahtarı kaydedildi ama Telegram'a ulaşılamadı; anahtarı kontrol edin.",
              "success" if name else "error")
    else:
        flash("Telegram ayarları kaydedildi.", "success")
    return _back()


@bp.route("/ayarlar/telegram/bagla", methods=["POST"])
def link():
    db = get_db()
    if not get_settings()["telegram_token"]:
        flash("Önce bot anahtarını kaydedin.", "error")
        return _back()
    code = new_link_code(db, g.user["id"])
    log("Telegram bağlantı kodu oluşturuldu", g.user["username"], "telegram")
    if not bot_username():
        flash("Telegram'a ulaşılamadı; bot anahtarını kontrol edin.", "error")
    db.commit()
    return _back()


@bp.route("/ayarlar/telegram/kontrol", methods=["POST"])
def check():
    db = get_db()
    n, err = poll_once(db, timeout=0)
    if err:
        flash(f"Telegram'a ulaşılamadı: {err}" + (" (Bot servisi çalışıyorsa bu normaldir; bağlantı kendiliğinden kurulur.)"
                                                  if "Conflict" in str(err) else ""), "error")
    else:
        flash(f"{n} yeni mesaj işlendi." if n else "Yeni mesaj yok. Bağlantıyı açıp Telegram'da “Başlat”a bastınız mı?", "success")
    return _back()


@bp.route("/ayarlar/telegram/sohbet/<path:chat_id>/<action>", methods=["POST"])
def chat_action(chat_id, action):
    db = get_db()
    row = db.execute("SELECT * FROM telegram_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row is None:
        return _back()
    if action == "ozet":
        db.execute("UPDATE telegram_chats SET daily = 1 - daily WHERE chat_id = ?", (chat_id,))
        log("Telegram günlük özet ayarı değişti", f"{row['title'] or chat_id}: {'kapalı' if row['daily'] else 'açık'}",
            "telegram")
    elif action == "sil":
        db.execute("DELETE FROM telegram_chats WHERE chat_id = ?", (chat_id,))
        log("Telegram bağlantısı kaldırıldı", row["title"] or chat_id, "telegram")
        flash("Sohbetin bağlantısı kaldırıldı; artık botu kullanamaz.", "success")
    db.commit()
    return _back()


@bp.route("/ayarlar/telegram/menu", methods=["POST"])
def save_menu():
    order = []
    for i, (k, _, _) in enumerate(BUTTONS):
        if request.form.get(f"on_{k}"):
            try:
                pos = float(request.form.get(f"pos_{k}") or i + 1)
            except ValueError:
                pos = i + 1
            order.append((pos, i, k))
    keys = [k for _, _, k in sorted(order)] or ["ozet"]
    set_setting("telegram_menu", ",".join(keys))
    log("Telegram menüsü değişti", ", ".join(LABELS[k] for k in keys), "settings")
    get_db().commit()
    ok, _ = set_commands() if get_settings()["telegram_token"] else (False, None)
    flash("Bot menüsü kaydedildi." + (" Telegram'daki komut listesi de güncellendi." if ok else
                                      " Telegram'da menüyü yenilemek için bota /menu yazın."), "success")
    return _back()


@bp.route("/ayarlar/telegram/test", methods=["POST"])
def test():
    db = get_db()
    s = get_settings()
    targets = [c["chat_id"] for c in chats(db)]
    if not (s["telegram_token"] and targets):
        flash("Bot anahtarı ve en az bir bağlı sohbet gerekli.", "error")
        return _back()
    text = build_daily(db) or "✅ Ödeme Takip bağlantısı çalışıyor. Şu an bildirilecek bir şey yok."
    errors = []
    for cid in targets:
        ok, err = notify.send_message(s["telegram_token"], cid, _plain(text))
        if not ok:
            errors.append(f"{cid}: {err}")
    flash("Test mesajı gönderildi, Telegram'ı kontrol edin." if not errors else "Gönderilemedi: " + "; ".join(errors),
          "error" if errors else "success")
    return _back()


def _plain(text):
    """HTML biçimli metni düz metne çevirir (test mesajı düz gönderilir)."""
    import re
    from html import unescape
    return unescape(re.sub(r"<[^>]+>", "", text))


def settings_context(db):
    """Ayarlar sayfasının Telegram bölümü için veriler."""
    s = get_settings()
    code = db.execute("SELECT * FROM telegram_codes WHERE user_id = ? AND expires_at >= datetime('now', 'localtime') "
                      "ORDER BY expires_at DESC LIMIT 1", (g.user["id"],)).fetchone()
    last = s["telegram_last_poll"]
    alive = False
    if last:
        try:
            alive = (datetime.now() - datetime.fromisoformat(last)).total_seconds() < 180
        except ValueError:
            pass
    enabled = menu_keys(s)
    buttons = sorted(BUTTONS, key=lambda b: (enabled.index(b[0]) if b[0] in enabled else 99))
    return dict(tg_chats=chats(db), tg_code=code, tg_bot=s["telegram_bot_username"], tg_alive=alive, tg_last=last,
                tg_buttons=[(k, label, desc, k in enabled, (enabled.index(k) + 1) if k in enabled else "")
                            for k, label, desc in buttons])
