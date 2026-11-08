"""Takvim aboneliği (ICS): Google Cloud / OAuth kurulumu gerektirmeyen kolay yol.

1) Dışa aktarma: programdaki dersler gizli, tahmin edilemez bir adreste .ics olarak yayınlanır
   (/takvim/<anahtar>.ics). Enes Hoca bu adresi Google Takvim → "Diğer takvimler → URL ile" kısmına bir kez
   ekler. Google aboneliği kendi aralığıyla (birkaç saatte bir) yeniler; anlık değildir.
   Bu adres girişsiz çalışır (bilinçli istisna, Asım'ın kararı 8 Kasım 2026): anahtar 32 karakter rastgele,
   karşılaştırma sabit zamanlı, anahtar Ayarlar'dan yenilenince eski adres hemen geçersiz olur.
2) İçe aktarma: Google Takvim'in "iCal biçimindeki gizli adresi" yapıştırılırsa oradaki etkinlikler
   programda "Dolu" (busy_blocks.source = 'ics') görünür (manage.py ics-sync, 15 dakikada bir).
   Elle girilen dolu saatlere ve derslere dokunulmaz.
"""
import hmac
import ipaddress
import re
import secrets
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlsplit

from flask import Blueprint, Response, abort, flash, redirect, request, url_for

from .audit import log
from .db import get_db, get_settings, set_setting
from .utils import parse_int

bp = Blueprint("ics", __name__)

TZ = timezone(timedelta(hours=3))  # Türkiye 2016'dan beri sabit UTC+3
UID_SUFFIX = "@odemetakip"
EXPORT_WEEKS_BACK, EXPORT_WEEKS_AHEAD = 4, 16
IMPORT_WEEKS_BACK, IMPORT_WEEKS_AHEAD = 1, 8
MAX_BYTES = 5 * 1024 * 1024


class IcsError(Exception):
    pass


# ---------------------------------------------------------------- dışa aktarma

def _esc(text):
    return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line):
    """RFC 5545: satırlar 75 baytı geçmesin (UTF-8 karakter bölünmeden)."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > (75 if not out else 74):
            out.append(cur)
            cur = ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n ".join(out)


def _utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def lesson_runs(db, start_week, end_week, slot):
    """Haftalar arasındaki dersler; aynı gün art arda aynı öğrenci/tür/not birleşik."""
    rows = db.execute(
        """SELECT sl.*, s.name student_name, l.topic FROM schedule_slots sl JOIN students s ON s.id = sl.student_id
           LEFT JOIN lessons l ON l.slot_id = sl.id
           WHERE sl.week_start >= ? AND sl.week_start < ?
           ORDER BY sl.week_start, sl.day, sl.student_id, sl.lesson_type, sl.note, sl.start_min""",
        (start_week, end_week)).fetchall()
    runs = []
    for r in rows:
        last = runs[-1] if runs else None
        key = (r["week_start"], r["day"], r["student_id"], r["lesson_type"], r["note"])
        if last and last["key"] == key and last["end"] == r["start_min"]:
            last["end"] += slot
            last["topic"] = last["topic"] or (r["topic"] or "")
        else:
            runs.append({"key": key, "id": r["id"], "name": r["student_name"], "type": r["lesson_type"],
                         "note": r["note"], "topic": r["topic"] or "", "week": r["week_start"], "day": r["day"],
                         "start": r["start_min"], "end": r["start_min"] + slot})
    return runs


def build_feed(db):
    s = get_settings()
    slot = parse_int(s["slot_minutes"], 60) or 60
    monday = date.today() - timedelta(days=date.today().weekday())
    start = (monday - timedelta(weeks=EXPORT_WEEKS_BACK)).isoformat()
    end = (monday + timedelta(weeks=EXPORT_WEEKS_AHEAD)).isoformat()
    stamp = _utc(datetime.now(TZ))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Ders Defteri//Odeme Takip//TR", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:Ders programı", "X-WR-TIMEZONE:Europe/Istanbul",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H"]
    for r in lesson_runs(db, start, end, slot):
        d = date.fromisoformat(r["week"]) + timedelta(days=r["day"])
        t0 = datetime(d.year, d.month, d.day, tzinfo=TZ) + timedelta(minutes=r["start"])
        t1 = datetime(d.year, d.month, d.day, tzinfo=TZ) + timedelta(minutes=r["end"])
        kind = "online" if r["type"] == "online" else "yüz yüze"
        desc = "\n".join(x for x in [r["note"], f"Konu: {r['topic']}" if r["topic"] else "",
                                     "Ders Defteri programından otomatik."] if x)
        lines += ["BEGIN:VEVENT", f"UID:ders-{r['id']}{UID_SUFFIX}", f"DTSTAMP:{stamp}", f"DTSTART:{_utc(t0)}",
                  f"DTEND:{_utc(t1)}", _fold(f"SUMMARY:{_esc('Ders: ' + r['name'] + ' (' + kind + ')')}"),
                  _fold(f"DESCRIPTION:{_esc(desc)}"), "TRANSP:OPAQUE", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


@bp.route("/takvim/<token>.ics")
def feed(token):
    """Girişsiz takvim aboneliği: sadece doğru gizli anahtarla açılır."""
    db = get_db()
    expected = get_settings()["ics_token"]
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        abort(404)
    resp = Response(build_feed(db), mimetype="text/calendar")
    resp.headers["Content-Type"] = "text/calendar; charset=utf-8"
    resp.headers["Content-Disposition"] = 'inline; filename="ders-programi.ics"'
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


def feed_url(s=None):
    s = s or get_settings()
    if not s["ics_token"]:
        return ""
    return (s["portal_url"] or request.host_url).rstrip("/") + url_for("ics.feed", token=s["ics_token"])


# ---------------------------------------------------------------- içe aktarma (ayrıştırma)

def _unfold(text):
    out = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        elif raw:
            out.append(raw)
    return out


def _prop(line):
    """'DTSTART;TZID=Europe/Istanbul:20261110T100000' -> ('DTSTART', {'TZID': ...}, '20261110T100000')"""
    head, _, value = line.partition(":")
    name, *params = head.split(";")
    pd = {}
    for p in params:
        k, _, v = p.partition("=")
        pd[k.upper()] = v.strip('"')
    return name.upper(), pd, value


def parse_events(text):
    events, cur, depth = [], None, 0
    for line in _unfold(text):
        name, params, value = _prop(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            cur, depth = {}, 0
        elif cur is not None and name == "BEGIN":
            depth += 1  # VALARM vb. iç bloklar
        elif cur is not None and name == "END" and value.upper() != "VEVENT":
            depth -= 1
        elif name == "END" and value.upper() == "VEVENT":
            if cur is not None:
                events.append(cur)
            cur = None
        elif cur is not None and depth == 0:
            cur.setdefault(name, []).append((params, value))
    return events


def _zone(tzid):
    if not tzid:
        return TZ
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tzid)
    except Exception:  # noqa: BLE001 — bilinmeyen / Windows tarzı ad: Türkiye saati varsay
        return TZ


def _dt(params, value):
    """(datetime | None, tüm_gün_mü). Tüm gün etkinliklerinde datetime None."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return None, True
    m = re.fullmatch(r"(\d{8})T(\d{6})(Z?)", value)
    if not m:
        return None, False
    naive = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    if m.group(3):
        return naive.replace(tzinfo=timezone.utc), False
    return naive.replace(tzinfo=_zone(params.get("TZID"))), False


def _duration(value):
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip())
    if not m:
        return None
    w, d, hh, mm, ss = (int(x or 0) for x in m.groups()[1:])
    return timedelta(weeks=w, days=d, hours=hh, minutes=mm, seconds=ss)


def _first(ev, name):
    v = ev.get(name)
    return v[0] if v else (None, None)


def _rrule_occurrences(rule, start, win_start, win_end):
    from dateutil.rrule import rrulestr
    try:
        r = rrulestr("RRULE:" + rule, dtstart=start)
    except ValueError:
        # UNTIL tarih/yerel saat olarak verilmişse UTC'ye çevirip tekrar dene
        def fix(mo):
            v = mo.group(1)
            if len(v) == 8:
                v += "T235959"
            return "UNTIL=" + v.rstrip("Z") + "Z"
        r = rrulestr("RRULE:" + re.sub(r"UNTIL=([0-9TZ]+)", fix, rule), dtstart=start)
    return r.between(win_start, win_end, inc=True)


def expand(events, win_start, win_end):
    """Pencere içindeki dolu aralıklar: [(başlangıç, bitiş, başlık)] (tekrarlar açılmış, iptaller atlanmış)."""
    overrides = {}  # (uid, orijinal başlangıç) -> değiştirilmiş etkinlik
    for ev in events:
        rid = _first(ev, "RECURRENCE-ID")
        if rid[0] is not None:
            when, _ = _dt(*rid)
            if when:
                overrides[(_first(ev, "UID")[1], when.astimezone(timezone.utc))] = ev
    out = []

    def add(ev, start):
        if (_first(ev, "STATUS")[1] or "").upper() == "CANCELLED":
            return
        if (_first(ev, "TRANSP")[1] or "").upper() == "TRANSPARENT":
            return
        end_p = _first(ev, "DTEND")
        if end_p[0] is not None:
            base_start, _ = _dt(*_first(ev, "DTSTART"))
            base_end, _ = _dt(*end_p)
            length = (base_end - base_start) if base_start and base_end else None
        else:
            length = _duration(_first(ev, "DURATION")[1] or "")
        if not length or length.total_seconds() <= 0:
            return
        end = start + length
        if end > win_start and start < win_end:
            out.append((start, end, (_first(ev, "SUMMARY")[1] or "Meşgul").replace("\\,", ",").replace("\\;", ";")
                        .replace("\\n", " ").strip()))

    for ev in events:
        uid = _first(ev, "UID")[1] or ""
        if uid.endswith(UID_SUFFIX):
            continue  # kendi yayınladığımız dersler
        start, all_day = _dt(*_first(ev, "DTSTART")) if _first(ev, "DTSTART")[0] is not None else (None, False)
        if start is None or all_day:
            continue  # tüm gün etkinlikleri (doğum günü, tatil vb.) atlanır
        if _first(ev, "RECURRENCE-ID")[0] is not None:
            add(ev, start)  # değiştirilmiş tekil tekrar
            continue
        rule = _first(ev, "RRULE")[1]
        if not rule:
            add(ev, start)
            continue
        excluded = set()
        for params, value in ev.get("EXDATE", []):
            for v in value.split(","):
                d, _ = _dt(params, v)
                if d:
                    excluded.add(d.astimezone(timezone.utc))
        try:
            occ = _rrule_occurrences(rule, start, win_start - timedelta(days=1), win_end)
        except (ValueError, TypeError):
            continue
        for o in occ:
            key = o.astimezone(timezone.utc)
            if key in excluded or (uid, key) in overrides:
                continue
            add(ev, o)
    return out


def _cells(ev_start, ev_end, grid_start, grid_end, slot_minutes):
    """Etkinliğin kapladığı program hücreleri: [(week_start, day, start_min)]"""
    out = []
    ev_start, ev_end = ev_start.astimezone(TZ), ev_end.astimezone(TZ)
    d = ev_start.date()
    while d <= ev_end.date():
        day_start = datetime(d.year, d.month, d.day, tzinfo=TZ)
        for m in range(grid_start * 60, grid_end * 60, slot_minutes):
            c0 = day_start + timedelta(minutes=m)
            c1 = c0 + timedelta(minutes=slot_minutes)
            if c0 < ev_end and c1 > ev_start:
                monday = d - timedelta(days=d.weekday())
                out.append((monday.isoformat(), d.weekday(), m))
        d += timedelta(days=1)
    return out


def _check_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host or host == "localhost" or "." not in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False  # IP adresi değil, alan adı olmalı
    except ValueError:
        return True


def fetch(url):
    if not _check_url(url):
        raise IcsError("Takvim adresi https:// ile başlayan bir alan adı olmalı.")
    req = urllib.request.Request(url, headers={"User-Agent": "DersDefteri-ICS/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise IcsError(f"Takvim indirilemedi (HTTP {e.code}). Adres doğru mu, gizli adres sıfırlanmış olabilir mi?")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise IcsError(f"Takvime ulaşılamadı: {e}")
    if len(data) > MAX_BYTES:
        raise IcsError("Takvim dosyası çok büyük (5 MB üstü).")
    text = data.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text:
        raise IcsError("Adres bir iCal (.ics) takvimi döndürmedi.")
    return text


def apply_busy(db, intervals, win_start_week, win_end_week):
    """Dış takvim aralıklarını programa 'dolu' olarak yazar; artık olmayanları kaldırır. (eklenen, kaldırılan)"""
    s = get_settings()
    grid_start, grid_end = parse_int(s["schedule_start_hour"], 9), parse_int(s["schedule_end_hour"], 22)
    slot = parse_int(s["slot_minutes"], 60) or 60
    wanted = {}
    for start, end, title in intervals:
        for cell in _cells(start, end, grid_start, grid_end, slot):
            if win_start_week <= cell[0] < win_end_week:
                wanted.setdefault(cell, title[:60] or "Meşgul")
    existing = {(r["week_start"], r["day"], r["start_min"]): r for r in db.execute(
        "SELECT * FROM busy_blocks WHERE source = 'ics' AND week_start >= ? AND week_start < ?",
        (win_start_week, win_end_week))}
    added = removed = 0
    for key, row in existing.items():
        if key not in wanted:
            db.execute("DELETE FROM busy_blocks WHERE id = ?", (row["id"],))
            removed += 1
        elif row["label"] != wanted[key]:
            db.execute("UPDATE busy_blocks SET label = ? WHERE id = ?", (wanted[key], row["id"]))
    for key, label in wanted.items():
        if key in existing:
            continue
        week, day, m = key
        taken = db.execute(
            "SELECT 1 FROM schedule_slots WHERE week_start = ? AND day = ? AND start_min = ? UNION ALL "
            "SELECT 1 FROM busy_blocks WHERE week_start = ? AND day = ? AND start_min = ?", (week, day, m) * 2,
        ).fetchone()
        if taken:
            continue
        db.execute("INSERT INTO busy_blocks(week_start, day, start_min, label, source) VALUES (?, ?, ?, ?, 'ics')",
                   (week, day, m, label))
        added += 1
    return added, removed


def sync_import(db, text=None):
    """Bir içe aktarma turu. Adres yoksa None; hata olursa IcsError (ayara da yazılır)."""
    s = get_settings()
    url = s["ics_import_url"]
    if not url and text is None:
        return None
    monday = date.today() - timedelta(days=date.today().weekday())
    w0, w1 = monday - timedelta(weeks=IMPORT_WEEKS_BACK), monday + timedelta(weeks=IMPORT_WEEKS_AHEAD)
    try:
        text = text if text is not None else fetch(url)
        intervals = expand(parse_events(text), datetime(w0.year, w0.month, w0.day, tzinfo=TZ),
                           datetime(w1.year, w1.month, w1.day, tzinfo=TZ))
        added, removed = apply_busy(db, intervals, w0.isoformat(), w1.isoformat())
    except IcsError as e:
        db.rollback()
        set_setting("ics_last_error", f"{datetime.now():%d.%m.%Y %H:%M} · {e}")
        db.commit()
        raise
    summary = f"Dış takvimden {added} dolu saat eklendi, {removed} kaldırıldı"
    if added or removed:
        log("Takvim içe aktarıldı", summary, "ics", user=None, db=db)
    set_setting("ics_last_sync", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    set_setting("ics_last_error", "")
    db.commit()
    return summary


# ---------------------------------------------------------------- ayar sayfası uçları

def _back():
    return redirect(url_for("settings.index") + "#takvim")


@bp.route("/ayarlar/takvim/link", methods=["POST"])
def link():
    db = get_db()
    action = request.form.get("action")
    if action == "kapat":
        set_setting("ics_token", "")
        log("Takvim aboneliği kapatıldı", "", "ics")
        flash("Takvim linki kapatıldı; eski adres artık çalışmaz.", "success")
    else:
        had = bool(get_settings()["ics_token"])
        set_setting("ics_token", secrets.token_urlsafe(24))
        log("Takvim aboneliği linki " + ("yenilendi" if had else "oluşturuldu"), "", "ics")
        flash("Yeni takvim linki oluşturuldu." + (" Eski link artık çalışmaz; Google Takvim'deki aboneliği yeni linkle "
                                                  "güncelleyin." if had else ""), "success")
    db.commit()
    return _back()


@bp.route("/ayarlar/takvim/ice-aktar", methods=["POST"])
def import_settings():
    db = get_db()
    action = request.form.get("action")
    if action == "kaldir":
        set_setting("ics_import_url", "")
        n = db.execute("DELETE FROM busy_blocks WHERE source = 'ics'").rowcount
        log("Takvim içe aktarma kapatıldı", f"dış takvimden gelen {n} dolu saat kaldırıldı", "ics")
        db.commit()
        flash("İçe aktarma kapatıldı, dış takvimden gelen dolu saatler kaldırıldı.", "success")
        return _back()
    url = request.form.get("ics_import_url", "").strip()
    if url:
        url = url.replace("webcal://", "https://", 1)
        if not _check_url(url):
            flash("Geçerli bir https:// takvim adresi girin (Google: Ayarlar → takvim → “iCal biçimindeki gizli adres”).", "error")
            return _back()
        set_setting("ics_import_url", url[:1000])
        log("Takvim içe aktarma adresi değişti", urlsplit(url).hostname or "", "ics")
        db.commit()
    try:
        summary = sync_import(db)
    except IcsError as e:
        flash(str(e), "error")
        return _back()
    flash(summary or "Önce takvim adresini girin.", "success" if summary else "error")
    return _back()


def settings_context(s):
    url = feed_url(s)
    webcal = url.replace("https://", "webcal://", 1).replace("http://", "webcal://", 1) if url else ""
    imp = s["ics_import_url"]
    return dict(ics_url=url, ics_webcal=webcal,
                ics_google_add=f"https://calendar.google.com/calendar/render?cid={quote(webcal, safe='')}" if url else "",
                ics_import_hint=(urlsplit(imp).hostname + " …" + imp[-6:]) if imp else "",
                ics_last_sync=s["ics_last_sync"], ics_last_error=s["ics_last_error"])
