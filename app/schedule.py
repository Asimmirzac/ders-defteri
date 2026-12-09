"""Haftalık program: her haftanın programı ayrıdır (week_start = o haftanın pazartesisi)."""
from datetime import date, timedelta

from flask import Blueprint, render_template, request

from .audit import log
from .db import get_db, get_settings
from .holidays import days_info
from . import lessons as lesson_mod
from .utils import DAYS, MONTHS, minutes_to_hhmm, parse_int, today_iso

bp = Blueprint("schedule", __name__)

BUSY_MSG = "Bu saat dolu olarak işaretli. Önce dolu işaretini kaldırın."


def _grid_settings():
    s = get_settings()
    start = parse_int(s["schedule_start_hour"], 9)
    end = parse_int(s["schedule_end_hour"], 22)
    slot = parse_int(s["slot_minutes"], 60)
    if slot not in (30, 45, 60, 90, 120):
        slot = 60
    start = min(max(start, 0), 23)
    end = min(max(end, start + 1), 24)
    return start, end, slot


def monday_of(value=None):
    """Verilen tarihin (veya bugünün) haftasının pazartesisi."""
    try:
        d = date.fromisoformat(str(value)[:10]) if value else date.today()
    except ValueError:
        d = date.today()
    return d - timedelta(days=d.weekday())


def week_label(monday):
    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f"{monday.day}–{sunday.day} {MONTHS[monday.month - 1]} {monday.year}"
    if monday.year == sunday.year:
        return f"{monday.day} {MONTHS[monday.month - 1]} – {sunday.day} {MONTHS[sunday.month - 1]} {monday.year}"
    return f"{monday.day} {MONTHS[monday.month - 1]} {monday.year} – {sunday.day} {MONTHS[sunday.month - 1]} {sunday.year}"


def _week_from(data):
    """İstekteki haftayı doğrula; geçerli bir pazartesi değilse None."""
    raw = str(data.get("week") or data.get("hafta") or "")[:10]
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return None
    return d.isoformat() if d.weekday() == 0 else None


@bp.route("/program")
def index():
    db = get_db()
    start, end, slot = _grid_settings()
    monday = monday_of(request.args.get("hafta"))
    students = db.execute(
        """SELECT s.id, s.name, s.color, pa.name parent_name FROM students s
           JOIN parents pa ON pa.id = s.parent_id WHERE s.active = 1 AND pa.active = 1
           ORDER BY s.name"""
    ).fetchall()
    this_monday = monday_of()
    return render_template(
        "schedule.html", students=students, start=start, end=end, slot=slot,
        monday=monday.isoformat(), label=week_label(monday),
        prev=(monday - timedelta(days=7)).isoformat(), next=(monday + timedelta(days=7)).isoformat(),
        this_week=this_monday.isoformat(), is_this_week=monday == this_monday,
    )


def _row_json(row):
    return {k: row[k] for k in row.keys()}


@bp.route("/api/program")
def api_list():
    db = get_db()
    week = _week_from(request.args) or monday_of().isoformat()
    monday = date.fromisoformat(week)
    rows = db.execute(
        """SELECT sl.*, s.name student_name, s.color, l.id lesson_id, COALESCE(l.topic, '') topic,
                  (SELECT COUNT(*) FROM lesson_files f WHERE f.lesson_id = l.id) file_count
           FROM schedule_slots sl JOIN students s ON s.id = sl.student_id
           LEFT JOIN lessons l ON l.slot_id = sl.id
           WHERE sl.week_start = ? ORDER BY sl.day, sl.start_min""",
        (week,),
    ).fetchall()
    busy = db.execute("SELECT * FROM busy_blocks WHERE week_start = ? ORDER BY day, start_min", (week,)).fetchall()
    dates = [(monday + timedelta(days=i)) for i in range(7)]
    prev_week = (monday - timedelta(days=7)).isoformat()
    prev_count = db.execute(
        "SELECT (SELECT COUNT(*) FROM schedule_slots WHERE week_start = ?) + "
        "(SELECT COUNT(*) FROM busy_blocks WHERE week_start = ?)", (prev_week, prev_week)
    ).fetchone()[0]
    return {
        "week": week,
        "label": week_label(monday),
        "today": today_iso(),
        "dates": [{"iso": d.isoformat(), "day": d.day, "month": MONTHS[d.month - 1]} for d in dates],
        "days": days_info(db, dates[0], dates[-1]),
        "slots": [_row_json(r) for r in rows],
        "busy": [_row_json(r) for r in busy],
        "prev_count": prev_count,
    }


def _is_busy(db, week, day, start_min, exclude_id=None):
    return db.execute(
        "SELECT 1 FROM busy_blocks WHERE week_start = ? AND day = ? AND start_min = ? AND id IS NOT ?",
        (week, day, start_min, exclude_id),
    ).fetchone() is not None


def _has_lesson(db, week, day, start_min):
    return db.execute(
        "SELECT 1 FROM schedule_slots WHERE week_start = ? AND day = ? AND start_min = ?", (week, day, start_min)
    ).fetchone() is not None


def _student_has_lesson(db, week, day, start_min, sid, exclude_id=None):
    return db.execute(
        "SELECT 1 FROM schedule_slots WHERE week_start = ? AND day = ? AND start_min = ? AND student_id = ? AND id IS NOT ?",
        (week, day, start_min, sid, exclude_id),
    ).fetchone() is not None


def _validate(data, partial=False):
    start, end, slot = _grid_settings()
    out = {}
    if "day" in data or not partial:
        day = parse_int(data.get("day"), -1)
        if not 0 <= day <= 6:
            return None, "Geçersiz gün"
        out["day"] = day
    if "start_min" in data or not partial:
        m = parse_int(data.get("start_min"), -1)
        if not (start * 60 <= m < end * 60):
            return None, "Saat program aralığının dışında"
        out["start_min"] = m
    if "lesson_type" in data:
        out["lesson_type"] = "online" if data.get("lesson_type") == "online" else "inperson"
    if "note" in data:
        out["note"] = str(data.get("note") or "")[:200]
    return out, None


def _when(week, day, start_min):
    d = date.fromisoformat(week) + timedelta(days=day)
    return f"{d.day} {MONTHS[d.month - 1]} {DAYS[day]} {minutes_to_hhmm(start_min)}"


def _span(week, day, start_min, blocks, slot):
    """'10 Kasım Pazartesi 10:00–12:00' (art arda birkaç blok için)."""
    return f"{_when(week, day, start_min)}–{minutes_to_hhmm(start_min + blocks * slot)}"


def _rows_by_ids(db, table, ids):
    """İstekteki id listesi aynı hafta + aynı gündeki kayıtlarsa (başlangıca göre sıralı) döner, değilse None."""
    if not isinstance(ids, list):
        return None
    ids = {parse_int(i) for i in ids[:96]} - {0}
    if not ids:
        return None
    rows = db.execute(f"SELECT * FROM {table} WHERE id IN ({', '.join('?' * len(ids))}) ORDER BY start_min, id",
                      tuple(ids)).fetchall()
    if len(rows) != len(ids) or len({(r["week_start"], r["day"]) for r in rows}) != 1:
        return None
    return rows


def _student_name(db, sid):
    row = db.execute("SELECT name FROM students WHERE id = ?", (sid,)).fetchone()
    return row["name"] if row else f"#{sid}"


def _before_delete(db, slot):
    """Ders silinmeden önce: ders kaydını koru/temizle, Google'daki etkinliği silinecekler listesine al."""
    lesson_mod.before_slot_delete(db, slot["id"])
    if slot["gcal_event_id"]:
        db.execute("INSERT OR IGNORE INTO gcal_trash(event_id) VALUES (?)", (slot["gcal_event_id"],))


# ---------------------------------------------------------- Dersler

@bp.route("/api/program", methods=["POST"])
def api_create():
    data = request.get_json(silent=True) or {}
    db = get_db()
    week = _week_from(data)
    if not week:
        return {"error": "Geçersiz hafta"}, 400
    sid = parse_int(data.get("student_id"))
    if not db.execute("SELECT 1 FROM students WHERE id = ?", (sid,)).fetchone():
        return {"error": "Öğrenci bulunamadı"}, 400
    vals, err = _validate(data)
    if err:
        return {"error": err}, 400
    if _is_busy(db, week, vals["day"], vals["start_min"]):
        return {"error": BUSY_MSG}, 409
    if _student_has_lesson(db, week, vals["day"], vals["start_min"], sid):
        return {"error": f"{_student_name(db, sid)} için bu saatte zaten ders var."}, 409
    _, end, slot = _grid_settings()
    wanted = min(max(parse_int(data.get("blocks"), 1), 1), 48)  # art arda kaç blok (ör. 2 saatlik ders)
    ltype, note = vals.get("lesson_type", "inperson"), vals.get("note", "")
    ids = []
    for k in range(wanted):
        m = vals["start_min"] + k * slot
        if k and (m >= end * 60 or _is_busy(db, week, vals["day"], m)
                  or _student_has_lesson(db, week, vals["day"], m, sid)):
            break  # blok bir sonraki dolu saate / programın sonuna kadar uzar
        cur = db.execute(
            """INSERT INTO schedule_slots(student_id, week_start, day, start_min, lesson_type, note)
               VALUES (?, ?, ?, ?, ?, ?)""", (sid, week, vals["day"], m, ltype, note))
        lesson_mod.relink_slot(db, cur.lastrowid)
        ids.append(cur.lastrowid)
    if data.get("topic"):
        lesson_mod.set_topic_for_slot(db, ids[0], data.get("topic"))
    when = _when(week, vals["day"], vals["start_min"]) if len(ids) == 1 else \
        _span(week, vals["day"], vals["start_min"], len(ids), slot)
    log("Programa ders eklendi", f"{_student_name(db, sid)} · {when}"
        f" · {'online' if ltype == 'online' else 'yüz yüze'}", "slot", ids[0])
    db.commit()
    return {"id": ids[0], "ids": ids}, 201


@bp.route("/api/program/<int:slot_id>", methods=["PATCH"])
def api_update(slot_id):
    data = request.get_json(silent=True) or {}
    vals, err = _validate(data, partial=True)
    if err:
        return {"error": err}, 400
    db = get_db()
    old = db.execute("SELECT * FROM schedule_slots WHERE id = ?", (slot_id,)).fetchone()
    if old is None:
        return {"error": "Bulunamadı"}, 404
    topic_changed = "topic" in data and lesson_mod.set_topic_for_slot(db, slot_id, data.get("topic"))
    if not vals:
        if topic_changed:
            log("Derste işlenen konu girildi", f"{_student_name(db, old['student_id'])} · "
                f"{_when(old['week_start'], old['day'], old['start_min'])}", "slot", slot_id)
            db.commit()
        return {"ok": True}
    day, m = vals.get("day", old["day"]), vals.get("start_min", old["start_min"])
    moved = (day, m) != (old["day"], old["start_min"])
    if moved and _is_busy(db, old["week_start"], day, m):
        return {"error": BUSY_MSG}, 409
    if moved and _student_has_lesson(db, old["week_start"], day, m, old["student_id"], slot_id):
        return {"error": f"{_student_name(db, old['student_id'])} için bu saatte zaten ders var."}, 409
    sets = ", ".join(f"{k} = ?" for k in vals)
    db.execute(f"UPDATE schedule_slots SET {sets}, gcal_synced = 0 WHERE id = ?", (*vals.values(), slot_id))
    lesson_mod.sync_from_slot(db, slot_id)
    name = _student_name(db, old["student_id"])
    if moved:
        log("Programda ders taşındı", f"{name} · {_when(old['week_start'], old['day'], old['start_min'])} → "
            f"{_when(old['week_start'], day, m)}", "slot", slot_id)
    else:
        log("Programda ders düzenlendi", f"{name} · {_when(old['week_start'], old['day'], old['start_min'])}"
            + (" · konu girildi" if topic_changed else ""), "slot", slot_id)
    db.commit()
    return {"ok": True}


@bp.route("/api/program/<int:slot_id>", methods=["DELETE"])
def api_delete(slot_id):
    db = get_db()
    old = db.execute("SELECT * FROM schedule_slots WHERE id = ?", (slot_id,)).fetchone()
    if old:
        _before_delete(db, old)
    db.execute("DELETE FROM schedule_slots WHERE id = ?", (slot_id,))
    if old:
        log("Programdan ders silindi", f"{_student_name(db, old['student_id'])} · "
            f"{_when(old['week_start'], old['day'], old['start_min'])}", "slot", slot_id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------- Birleşik bloklar (art arda saatler)

def _block_targets(data, first, n):
    """Bloğun yeni yeri: (gün, başlangıç dakikaları listesi) ya da hata metni."""
    start, end, slot = _grid_settings()
    day = parse_int(data.get("day"), first["day"]) if "day" in data else first["day"]
    m0 = parse_int(data.get("start_min"), first["start_min"]) if "start_min" in data else first["start_min"]
    if not 0 <= day <= 6:
        return None, None, "Geçersiz gün"
    targets = [m0 + k * slot for k in range(n)]
    if targets and (targets[0] < start * 60 or targets[-1] >= end * 60):
        return None, None, "Saat program aralığının dışında"
    return day, targets, None


@bp.route("/api/program/blok", methods=["POST"])
def api_block():
    """Art arda duran (programda tek blok görünen) dersleri birlikte taşır, uzatır/kısaltır, düzenler veya siler.

    ids: bloğun ders kimlikleri · day/start_min: yeni yer · blocks: yeni uzunluk (0 = sil)
    lesson_type/note: tüm bloğa · topic: bloğun ilk dersine.
    """
    data = request.get_json(silent=True) or {}
    db = get_db()
    rows = _rows_by_ids(db, "schedule_slots", data.get("ids"))
    if not rows or len({r["student_id"] for r in rows}) != 1:
        return {"error": "Ders bulunamadı. Sayfayı yenileyin."}, 404
    first, n_old = rows[0], len(rows)
    week, sid = first["week_start"], first["student_id"]
    _, _, slot = _grid_settings()
    name = _student_name(db, sid)
    old_span = _span(week, first["day"], first["start_min"], n_old, slot)
    n = min(max(parse_int(data.get("blocks"), n_old), 0), 48)

    if n == 0:
        for r in rows:
            _before_delete(db, r)
            db.execute("DELETE FROM schedule_slots WHERE id = ?", (r["id"],))
        log("Programdan ders silindi", f"{name} · {old_span}", "slot", first["id"])
        db.commit()
        return {"ok": True, "deleted": n_old}

    vals, err = _validate({k: data[k] for k in ("lesson_type", "note") if k in data}, partial=True)
    day, targets, err2 = _block_targets(data, first, n)
    if err or err2:
        return {"error": err or err2}, 400
    own = {r["id"] for r in rows}
    for m in targets:
        if _is_busy(db, week, day, m):
            return {"error": BUSY_MSG}, 409
        clash = db.execute("SELECT id FROM schedule_slots WHERE week_start = ? AND day = ? AND start_min = ? "
                           "AND student_id = ?", (week, day, m, sid)).fetchall()
        if any(c["id"] not in own for c in clash):
            return {"error": f"{name} için {minutes_to_hhmm(m)} saatinde zaten ders var."}, 409

    ltype = vals.get("lesson_type", first["lesson_type"])
    note = vals.get("note", first["note"])
    # Kısaltılırken ders kaydı silinecek bir satıra bağlıysa (ve kalanlarda kayıt yoksa) ilk satıra taşınır
    kept = [r["id"] for r in rows[:n]]
    if not db.execute(f"SELECT 1 FROM lessons WHERE slot_id IN ({', '.join('?' * len(kept))})", kept).fetchone():
        for r in rows[n:]:
            if db.execute("UPDATE lessons SET slot_id = ? WHERE slot_id = ?", (first["id"], r["id"])).rowcount:
                lesson_mod.sync_from_slot(db, first["id"])
                break
    # Sıra önemli (öğrenci+saat benzersiz): önce fazlalar silinir, değişecek satırlar geçici saate
    # alınır, sonra yerlerine yazılır, en son yeni satırlar eklenir.
    for r in rows[n:]:
        _before_delete(db, r)
        db.execute("DELETE FROM schedule_slots WHERE id = ?", (r["id"],))
    changed = [(r, m) for r, m in zip(rows, targets)
               if (r["day"], r["start_min"], r["lesson_type"], r["note"]) != (day, m, ltype, note)]
    for r, _m in changed:
        db.execute("UPDATE schedule_slots SET start_min = ? WHERE id = ?", (-r["id"], r["id"]))
    for r, m in changed:
        db.execute("UPDATE schedule_slots SET day = ?, start_min = ?, lesson_type = ?, note = ?, gcal_synced = 0 "
                   "WHERE id = ?", (day, m, ltype, note, r["id"]))
        lesson_mod.sync_from_slot(db, r["id"])
    for m in targets[n_old:]:
        cur = db.execute("""INSERT INTO schedule_slots(student_id, week_start, day, start_min, lesson_type, note)
                            VALUES (?, ?, ?, ?, ?, ?)""", (sid, week, day, m, ltype, note))
        lesson_mod.relink_slot(db, cur.lastrowid)
    topic_changed = "topic" in data and lesson_mod.set_topic_for_slot(db, first["id"], data.get("topic"))

    new_span = _span(week, day, targets[0], n, slot)
    moved = (day, targets[0]) != (first["day"], first["start_min"])
    edited = (ltype, note) != (first["lesson_type"], first["note"]) or any(
        (r["lesson_type"], r["note"]) != (ltype, note) for r in rows)
    if moved:
        log("Programda ders taşındı", f"{name} · {old_span} → {new_span}", "slot", first["id"])
    elif n != n_old:
        log("Programda ders süresi değişti", f"{name} · {old_span} → {new_span}", "slot", first["id"])
    if edited or topic_changed:
        log("Programda ders düzenlendi", f"{name} · {new_span}" + (" · konu girildi" if topic_changed else ""),
            "slot", first["id"])
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------- Haftayı kopyala / temizle

@bp.route("/api/program/kopyala", methods=["POST"])
def api_copy_week():
    """Bir haftanın programını (dersler + dolu saatler) başka bir haftaya kopyalar. Çakışanlar atlanır."""
    data = request.get_json(silent=True) or {}
    target = _week_from(data)
    if not target:
        return {"error": "Geçersiz hafta"}, 400
    try:
        source = date.fromisoformat(str(data.get("from") or "")[:10])
    except ValueError:
        source = date.fromisoformat(target) - timedelta(days=7)
    source = (source - timedelta(days=source.weekday())).isoformat()
    if source == target:
        return {"error": "Aynı hafta"}, 400
    db = get_db()
    added = skipped = 0
    for b in db.execute("SELECT * FROM busy_blocks WHERE week_start = ? AND source = ''", (source,)).fetchall():
        if _is_busy(db, target, b["day"], b["start_min"]) or _has_lesson(db, target, b["day"], b["start_min"]):
            skipped += 1
            continue
        db.execute("INSERT INTO busy_blocks(week_start, day, start_min, label) VALUES (?, ?, ?, ?)",
                   (target, b["day"], b["start_min"], b["label"]))
        added += 1
    for s in db.execute(
        """SELECT sl.* FROM schedule_slots sl JOIN students st ON st.id = sl.student_id
           WHERE sl.week_start = ? AND st.active = 1""", (source,)
    ).fetchall():
        exists = db.execute(
            "SELECT 1 FROM schedule_slots WHERE week_start = ? AND day = ? AND start_min = ? AND student_id = ?",
            (target, s["day"], s["start_min"], s["student_id"]),
        ).fetchone()
        if exists or _is_busy(db, target, s["day"], s["start_min"]):
            skipped += 1
            continue
        db.execute(
            """INSERT INTO schedule_slots(student_id, week_start, day, start_min, lesson_type, note)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (s["student_id"], target, s["day"], s["start_min"], s["lesson_type"], s["note"]),
        )
        added += 1
    if added:
        log("Program kopyalandı", f"{week_label(date.fromisoformat(source))} → {week_label(date.fromisoformat(target))}"
            f" ({added} öğe)", "slot")
    db.commit()
    if not added and not skipped:
        return {"error": "Kopyalanacak hafta boş."}, 409
    return {"added": added, "skipped": skipped}


@bp.route("/api/program/temizle", methods=["POST"])
def api_clear_week():
    data = request.get_json(silent=True) or {}
    week = _week_from(data)
    if not week:
        return {"error": "Geçersiz hafta"}, 400
    db = get_db()
    for s in db.execute("SELECT * FROM schedule_slots WHERE week_start = ?", (week,)).fetchall():
        _before_delete(db, s)
    n1 = db.execute("DELETE FROM schedule_slots WHERE week_start = ?", (week,)).rowcount
    n2 = db.execute("DELETE FROM busy_blocks WHERE week_start = ?", (week,)).rowcount
    if n1 or n2:
        log("Hafta temizlendi", f"{week_label(date.fromisoformat(week))}: {n1} ders, {n2} dolu saat", "slot")
    db.commit()
    return {"lessons": n1, "busy": n2}


# ---------------------------------------------------------- Dolu saatler

@bp.route("/api/dolu", methods=["POST"])
def busy_create():
    """Bir veya art arda birkaç saati dolu işaretler. Ders olan / zaten dolu saatler atlanır."""
    data = request.get_json(silent=True) or {}
    week = _week_from(data)
    if not week:
        return {"error": "Geçersiz hafta"}, 400
    vals, err = _validate(data)
    if err:
        return {"error": err}, 400
    start, end, slot = _grid_settings()
    count = min(max(parse_int(data.get("count"), 1), 1), 48)
    label = str(data.get("label") or "").strip()[:60]
    db = get_db()
    added, skipped = 0, 0
    for i in range(count):
        m = vals["start_min"] + i * slot
        if m >= end * 60:
            break
        if _is_busy(db, week, vals["day"], m) or _has_lesson(db, week, vals["day"], m):
            skipped += 1
            continue
        db.execute("INSERT INTO busy_blocks(week_start, day, start_min, label) VALUES (?, ?, ?, ?)",
                   (week, vals["day"], m, label))
        added += 1
    if added:
        log("Dolu saat eklendi", f"{_when(week, vals['day'], vals['start_min'])}, {added} blok"
            + (f" · {label}" if label else ""), "busy")
    db.commit()
    if not added:
        return {"error": "Bu saatte ders var veya zaten dolu."}, 409
    return {"added": added, "skipped": skipped}, 201


@bp.route("/api/dolu/<int:bid>", methods=["PATCH"])
def busy_update(bid):
    data = request.get_json(silent=True) or {}
    db = get_db()
    row = db.execute("SELECT * FROM busy_blocks WHERE id = ?", (bid,)).fetchone()
    if row is None:
        return {"error": "Bulunamadı"}, 404
    vals, err = _validate(data, partial=True)
    if err:
        return {"error": err}, 400
    week = row["week_start"]
    day = vals.get("day", row["day"])
    m = vals.get("start_min", row["start_min"])
    if (day, m) != (row["day"], row["start_min"]):
        if _has_lesson(db, week, day, m):
            return {"error": "Bu saatte ders var."}, 409
        if _is_busy(db, week, day, m, exclude_id=bid):
            return {"error": "Bu saat zaten dolu."}, 409
    label = str(data["label"]).strip()[:60] if "label" in data else row["label"]
    db.execute("UPDATE busy_blocks SET day = ?, start_min = ?, label = ? WHERE id = ?", (day, m, label, bid))
    log("Dolu saat düzenlendi", f"{_when(week, row['day'], row['start_min'])} → {_when(week, day, m)}"
        + (f" · {label}" if label else ""), "busy", bid)
    db.commit()
    return {"ok": True}


@bp.route("/api/dolu/<int:bid>", methods=["DELETE"])
def busy_delete(bid):
    db = get_db()
    row = db.execute("SELECT * FROM busy_blocks WHERE id = ?", (bid,)).fetchone()
    db.execute("DELETE FROM busy_blocks WHERE id = ?", (bid,))
    if row:
        log("Dolu saat silindi", _when(row["week_start"], row["day"], row["start_min"])
            + (f" · {row['label']}" if row["label"] else ""), "busy", bid)
    db.commit()
    return {"ok": True}


@bp.route("/api/dolu/blok", methods=["POST"])
def busy_block():
    """Art arda dolu saatleri birlikte taşır, uzatır/kısaltır, açıklamasını değiştirir veya siler (blocks: 0)."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    rows = _rows_by_ids(db, "busy_blocks", data.get("ids"))
    if not rows:
        return {"error": "Dolu saat bulunamadı. Sayfayı yenileyin."}, 404
    if any(r["source"] for r in rows):
        return {"error": "Bu dolu saat dış takvimden geliyor; oradan değiştirin."}, 409
    first, n_old = rows[0], len(rows)
    week = first["week_start"]
    _, _, slot = _grid_settings()
    old_span = _span(week, first["day"], first["start_min"], n_old, slot)
    n = min(max(parse_int(data.get("blocks"), n_old), 0), 48)
    label = str(data["label"]).strip()[:60] if "label" in data else first["label"]

    if n == 0:
        db.execute(f"DELETE FROM busy_blocks WHERE id IN ({', '.join('?' * n_old)})", tuple(r["id"] for r in rows))
        log("Dolu saat silindi", old_span + (f" · {first['label']}" if first["label"] else ""), "busy", first["id"])
        db.commit()
        return {"ok": True, "deleted": n_old}

    day, targets, err = _block_targets(data, first, n)
    if err:
        return {"error": err}, 400
    own = {r["id"] for r in rows}
    for m in targets:
        if _has_lesson(db, week, day, m):
            return {"error": f"{minutes_to_hhmm(m)} saatinde ders var."}, 409
        other = db.execute("SELECT id FROM busy_blocks WHERE week_start = ? AND day = ? AND start_min = ?",
                           (week, day, m)).fetchall()
        if any(o["id"] not in own for o in other):
            return {"error": f"{minutes_to_hhmm(m)} zaten dolu."}, 409
    for k, m in enumerate(targets):
        if k < n_old:
            db.execute("UPDATE busy_blocks SET day = ?, start_min = ?, label = ? WHERE id = ?",
                       (day, m, label, rows[k]["id"]))
        else:
            db.execute("INSERT INTO busy_blocks(week_start, day, start_min, label) VALUES (?, ?, ?, ?)",
                       (week, day, m, label))
    for r in rows[n:]:
        db.execute("DELETE FROM busy_blocks WHERE id = ?", (r["id"],))
    new_span = _span(week, day, targets[0], n, slot)
    action = "Dolu saat taşındı" if (day, targets[0]) != (first["day"], first["start_min"]) else \
        "Dolu saat süresi değişti" if n != n_old else "Dolu saat düzenlendi"
    log(action, (f"{old_span} → {new_span}" if old_span != new_span else new_span)
        + (f" · {label}" if label else ""), "busy", first["id"])
    db.commit()
    return {"ok": True}
