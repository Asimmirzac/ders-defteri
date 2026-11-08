"""Ortak notlar: öğrenciye bağlanabilir, bir kişiye atanabilir, hatırlatma tarihi verilebilir.

Atanan kişiye (Telegram'ı bağlıysa) bildirim gider; günlük Telegram özetinde günü gelen notlar da yer alır.
"""
from datetime import date
from urllib.parse import urlsplit

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .audit import log
from .db import get_db
from .utils import fmt_date, parse_int, today_iso

bp = Blueprint("notes", __name__)

NOTE_SQL = """SELECT n.*, COALESCE(NULLIF(u.full_name, ''), u.username, 'Silinmiş kullanıcı') author,
                     COALESCE(NULLIF(a.full_name, ''), a.username) assignee, s.name student_name, s.color student_color,
                     s.parent_id
              FROM notes n LEFT JOIN users u ON u.id = n.user_id LEFT JOIN users a ON a.id = n.assignee_id
              LEFT JOIN students s ON s.id = n.student_id"""
# Açık notlarda: günü geçen/gelen önce, sonra sabitler, sonra yeniler
OPEN_ORDER = """ORDER BY n.done, CASE WHEN n.done = 0 AND n.due_date IS NOT NULL AND n.due_date <= ? THEN 0 ELSE 1 END,
                n.pinned DESC, CASE WHEN n.done = 0 THEN n.due_date END IS NULL, CASE WHEN n.done = 0 THEN n.due_date END,
                n.created_at DESC, n.id DESC"""


def open_notes(db, limit=5, student_ids=None):
    """Özet ve veli sayfası için açık notlar."""
    sql, args = NOTE_SQL + " WHERE n.done = 0", []
    if student_ids is not None:
        if not student_ids:
            return []
        sql += f" AND n.student_id IN ({', '.join('?' * len(student_ids))})"
        args += list(student_ids)
    return db.execute(f"{sql} {OPEN_ORDER} LIMIT ?", (*args, today_iso(), limit)).fetchall()


def due_notes(db, day=None):
    """Hatırlatma tarihi bugün veya geçmiş olan açık notlar (Telegram günlük özeti)."""
    return db.execute(NOTE_SQL + " WHERE n.done = 0 AND n.due_date IS NOT NULL AND n.due_date <= ? "
                      "ORDER BY n.due_date, n.id", (day or today_iso(),)).fetchall()


def _users(db):
    return db.execute("SELECT id, username, COALESCE(NULLIF(full_name, ''), username) name FROM users ORDER BY id").fetchall()


def _students(db):
    return db.execute("""SELECT s.id, s.name, pa.name parent_name FROM students s JOIN parents pa ON pa.id = s.parent_id
                         WHERE s.active = 1 ORDER BY s.name""").fetchall()


@bp.route("/notlar")
def index():
    db = get_db()
    show = request.args.get("goster", "acik")
    mine = request.args.get("kime") == "ben"
    sid = parse_int(request.args.get("ogrenci"), 0)
    q = request.args.get("q", "").strip()[:100]
    where, args = ["1 = 1"], []
    if show == "acik":
        where.append("n.done = 0")
    elif show == "gunu":
        where.append("n.done = 0 AND n.due_date IS NOT NULL AND n.due_date <= ?")
        args.append(today_iso())
    elif show == "tamam":
        where.append("n.done = 1")
    if mine:
        where.append("n.assignee_id = ?")
        args.append(g.user["id"])
    if sid:
        where.append("n.student_id = ?")
        args.append(sid)
    if q:
        where.append("(n.body LIKE ? OR s.name LIKE ?)")
        args += [f"%{q}%"] * 2
    notes = db.execute(f"{NOTE_SQL} WHERE {' AND '.join(where)} {OPEN_ORDER} LIMIT 500",
                       (*args, today_iso())).fetchall()
    counts = db.execute(
        """SELECT SUM(done = 0) open, SUM(done = 1) done,
                  SUM(done = 0 AND due_date IS NOT NULL AND due_date <= ?) due,
                  SUM(done = 0 AND assignee_id = ?) mine FROM notes""", (today_iso(), g.user["id"])
    ).fetchone()
    return render_template("notes.html", notes=notes, show=show, mine=mine, sid=sid, q=q, counts=counts,
                           users=_users(db), students=_students(db), today=today_iso())


def _back():
    """Notun eklendiği sayfaya dön (sadece bu sitedeki notlar / veli / özet sayfaları)."""
    ref = urlsplit(request.referrer or "")
    if ref.netloc == request.host and (ref.path.startswith(("/notlar", "/veliler/")) or ref.path == "/"):
        return redirect(ref.path + (f"?{ref.query}" if ref.query else ""))
    return redirect(url_for("notes.index"))


def _fields(db):
    """Formdan öğrenci / atanan kişi / tarih (geçersizse None)."""
    f = request.form
    sid = parse_int(f.get("student_id"), 0) or None
    if sid and not db.execute("SELECT 1 FROM students WHERE id = ?", (sid,)).fetchone():
        sid = None
    aid = parse_int(f.get("assignee_id"), 0) or None
    if aid and not db.execute("SELECT 1 FROM users WHERE id = ?", (aid,)).fetchone():
        aid = None
    due = (f.get("due_date") or "").strip()[:10]
    try:
        due = date.fromisoformat(due).isoformat() if due else None
    except ValueError:
        due = None
    return sid, aid, due


def _describe(db, body, sid, aid, due):
    parts = [body[:120]]
    if sid:
        parts.append("öğrenci: " + db.execute("SELECT name FROM students WHERE id = ?", (sid,)).fetchone()["name"])
    if aid:
        u = db.execute("SELECT COALESCE(NULLIF(full_name, ''), username) n FROM users WHERE id = ?", (aid,)).fetchone()
        parts.append("kime: " + u["n"])
    if due:
        parts.append("tarih: " + fmt_date(due))
    return " · ".join(parts)


def _notify_assignee(db, aid, body, due, sid):
    """Not başka birine atandıysa Telegram'dan haber ver (bağlıysa)."""
    if not aid or aid == g.user["id"]:
        return
    from . import telegram
    who = g.user["full_name"] or g.user["username"]
    student = db.execute("SELECT name FROM students WHERE id = ?", (sid,)).fetchone() if sid else None
    text = f"📝 {who} size bir not bıraktı" + (f" ({student['name']})" if student else "") + ":\n\n" + body[:1500]
    if due:
        text += f"\n\n⏰ Tarih: {fmt_date(due)}"
    telegram.notify_user(db, aid, text)


@bp.route("/notlar", methods=["POST"])
def create():
    body = request.form.get("body", "").strip()
    if not body:
        flash("Not boş olamaz.", "error")
        return _back()
    db = get_db()
    sid, aid, due = _fields(db)
    cur = db.execute("INSERT INTO notes(user_id, body, pinned, student_id, assignee_id, due_date) VALUES (?, ?, ?, ?, ?, ?)",
                     (g.user["id"], body[:5000], 1 if request.form.get("pinned") else 0, sid, aid, due))
    log("Not eklendi", _describe(db, body, sid, aid, due), "note", cur.lastrowid)
    db.commit()
    _notify_assignee(db, aid, body, due, sid)
    flash("Not eklendi.", "success")
    return _back()


@bp.route("/notlar/<int:nid>/duzenle", methods=["POST"])
def edit(nid):
    body = request.form.get("body", "").strip()
    db = get_db()
    old = db.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
    if body and old:
        sid, aid, due = _fields(db)
        db.execute("""UPDATE notes SET body = ?, student_id = ?, assignee_id = ?, due_date = ?,
                      updated_at = datetime('now', 'localtime') WHERE id = ?""", (body[:5000], sid, aid, due, nid))
        log("Not düzenlendi", _describe(db, body, sid, aid, due), "note", nid)
        db.commit()
        if aid != old["assignee_id"]:
            _notify_assignee(db, aid, body, due, sid)
        flash("Not güncellendi.", "success")
    return _back()


@bp.route("/notlar/<int:nid>/<action>", methods=["POST"])
def toggle(nid, action):
    db = get_db()
    row = db.execute("SELECT body FROM notes WHERE id = ?", (nid,)).fetchone()
    short = (row["body"][:80] if row else f"#{nid}")
    labels = {"sabitle": "Not sabitleme değişti", "tamamla": "Not durumu değişti", "sil": "Not silindi"}
    if action in labels:
        log(labels[action], short, "note", nid)
    if action == "sabitle":
        db.execute("UPDATE notes SET pinned = 1 - pinned WHERE id = ?", (nid,))
    elif action == "tamamla":
        db.execute("""UPDATE notes SET done = 1 - done,
                      done_at = CASE WHEN done = 0 THEN datetime('now', 'localtime') END WHERE id = ?""", (nid,))
    elif action == "sil":
        db.execute("DELETE FROM notes WHERE id = ?", (nid,))
        flash("Not silindi.", "success")
    db.commit()
    return _back()
