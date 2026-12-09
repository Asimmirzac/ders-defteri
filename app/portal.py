"""Veli ve öğrenci portalı (portal.eneskayar.com).

Personel girişinden tamamen ayrıdır: ayrı tablo (portal_users), ayrı oturum anahtarı (portal_uid).
Veli: kendi çocuklarının programı, ders kayıtları/dosyaları, ödemeleri ve bakiyesi.
Öğrenci: sadece kendi programı ve ders kayıtları/dosyaları (ödeme bilgisi yok).
Komisyon, iç notlar ve "sadece bize not" hiçbir zaman gösterilmez.
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .audit import log
from .auth import bump_sessions
from .db import get_db, get_settings
from .holidays import days_info
from .lessons import files_by_lesson, lesson_label, send_lesson_file
from .main import parent_balance
from .schedule import monday_of, week_label
from .utils import DAYS, MONTHS, minutes_to_hhmm, parse_int, today_iso

bp = Blueprint("portal", __name__, url_prefix="/portal")

OPEN_ENDPOINTS = {"portal.login"}


def _audit_user():
    """İşlem geçmişinde portal kullanıcısını göstermek için users satırı gibi davranan sözlük."""
    p = g.get("portal")
    if not p:
        return None
    return {"id": None, "username": p["username"], "full_name": f"Portal: {p['display_name']}"}


@bp.before_request
def load_portal_user():
    g.portal = None
    uid = session.get("portal_uid")
    if uid:
        row = get_db().execute(
            """SELECT pu.*, COALESCE(pa.name, sp.name) parent_name, st.name student_name,
                      COALESCE(st.parent_id, pu.parent_id) family_id,
                      CASE WHEN pu.role = 'parent' THEN pa.active ELSE st.active END owner_active
               FROM portal_users pu
               LEFT JOIN parents pa ON pa.id = pu.parent_id
               LEFT JOIN students st ON st.id = pu.student_id
               LEFT JOIN parents sp ON sp.id = st.parent_id
               WHERE pu.id = ?""",
            (uid,),
        ).fetchone()
        if row is None or not row["active"] or not row["owner_active"] or row["session_ver"] != session.get("sv", 0):
            session.pop("portal_uid", None)
            # Şifre başka cihazda değişti / hesap kapatıldı: giriş sayfasında sebepsiz kalmasın
            flash("Oturumunuz kapandı. Lütfen yeniden giriş yapın.", "error")
        else:
            g.portal = dict(row)
            g.portal["display_name"] = row["parent_name"] if row["role"] == "parent" else row["student_name"]
            g.portal_presentation = presentation_visible()
    if g.portal is None and request.endpoint not in OPEN_ENDPOINTS:
        return redirect(url_for("auth.login", next=request.path if request.method == "GET" and request.path != "/portal/" else None))


@bp.after_request
def no_store(resp):
    """Portal sayfaları kişisel veri içerir: ortak kullanılan telefonda çıkıştan sonra "geri" ile görünmesin."""
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "private, no-store"
    return resp


def _students():
    """Giriş yapan kişinin görebileceği öğrenciler."""
    db = get_db()
    p = g.portal
    if p["role"] == "parent":
        return db.execute("SELECT id, name, color, active FROM students WHERE parent_id = ? ORDER BY active DESC, name",
                          (p["parent_id"],)).fetchall()
    return db.execute("SELECT id, name, color, active FROM students WHERE id = ?", (p["student_id"],)).fetchall()


def _ids(students):
    return [s["id"] for s in students]


def _marks(ids):
    return ",".join("?" * len(ids)) or "NULL"


def _lessons(ids, limit=200, student=None):
    if not ids:
        return [], {}
    sel = [student] if student in ids else ids
    rows = get_db().execute(
        f"""SELECT l.id, l.student_id, l.lesson_date, l.start_min, l.lesson_type, l.topic, l.homework,
                   s.name student_name, s.color
            FROM lessons l JOIN students s ON s.id = l.student_id
            WHERE l.student_id IN ({_marks(sel)}) AND l.lesson_date <= ?
              AND (l.topic != '' OR l.homework != '' OR EXISTS (SELECT 1 FROM lesson_files f WHERE f.lesson_id = l.id))
            ORDER BY l.lesson_date DESC, l.start_min DESC LIMIT ?""",
        (*sel, today_iso(), limit),
    ).fetchall()
    return rows, files_by_lesson(get_db(), [r["id"] for r in rows])


def _week_slots(ids, monday):
    if not ids:
        return []
    return get_db().execute(
        f"""SELECT sl.day, sl.start_min, sl.lesson_type, sl.student_id, s.name student_name, s.color
            FROM schedule_slots sl JOIN students s ON s.id = sl.student_id
            WHERE sl.week_start = ? AND sl.student_id IN ({_marks(ids)}) ORDER BY sl.day, sl.start_min""",
        (monday.isoformat(), *ids),
    ).fetchall()


def _merge_runs(slots):
    """Art arda aynı öğrenci/türdeki saatleri tek satır yapar (yönetim programındaki birleşik bloklar gibi)."""
    step = parse_int(get_settings()["slot_minutes"], 60) or 60
    out = []
    for s in sorted(slots, key=lambda s: (s["day"], s["student_id"], s["lesson_type"], s["start_min"])):
        last = out[-1] if out else None
        if last and (last["day"], last["student_id"], last["lesson_type"], last["end_min"]) == \
                (s["day"], s["student_id"], s["lesson_type"], s["start_min"]):
            last["end_min"] += step
        else:
            out.append(dict(s, end_min=s["start_min"] + step))
    return sorted(out, key=lambda s: (s["day"], s["start_min"]))


def _week_days(ids, monday):
    """Haftanın günleri: [{date, name, label, slots, info}]"""
    slots = _merge_runs(_week_slots(ids, monday))
    dates = [monday + timedelta(days=i) for i in range(7)]
    info = days_info(get_db(), dates[0], dates[-1])
    out = []
    for i, d in enumerate(dates):
        out.append(dict(
            iso=d.isoformat(), name=DAYS[i], label=f"{d.day} {MONTHS[d.month - 1]}",
            slots=[s for s in slots if s["day"] == i], info=info.get(d.isoformat(), []),
        ))
    return out


@bp.app_template_global()
def portal_hhmm(m):
    return minutes_to_hhmm(m) if m is not None else ""


# ---------------------------------------------------------------- giriş / çıkış

@bp.route("/giris")
def login():
    """Eski adres: giriş artık tek sayfada (/giris)."""
    return redirect(url_for("auth.login"))


@bp.route("/cikis", methods=["POST"])
def logout():
    session.pop("portal_uid", None)
    flash("Çıkış yaptınız.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/sifre", methods=["GET", "POST"])
def password():
    if request.method == "POST":
        db = get_db()
        user = db.execute("SELECT * FROM portal_users WHERE id = ?", (g.portal["id"],)).fetchone()
        new = request.form.get("new", "")
        if not check_password_hash(user["password_hash"], request.form.get("current", "")):
            flash("Mevcut şifre hatalı.", "error")
        elif len(new) < 8:
            flash("Yeni şifre en az 8 karakter olmalı.", "error")
        elif new != request.form.get("new2"):
            flash("Yeni şifreler eşleşmiyor.", "error")
        elif check_password_hash(user["password_hash"], new):
            flash("Yeni şifre mevcut şifreyle aynı olamaz.", "error")
        else:
            db.execute("UPDATE portal_users SET password_hash = ? WHERE id = ?", (generate_password_hash(new), user["id"]))
            bump_sessions(db, "portal_users", user["id"], keep_current=True)
            log("Portal şifresi değiştirildi", user["username"], "portal", user["id"], user=_audit_user())
            db.commit()
            flash("Şifreniz değiştirildi.", "success")
            return redirect(url_for("portal.home"))
    return render_template("portal/password.html")


# ---------------------------------------------------------------- sayfalar

@bp.route("/")
def home():
    students = _students()
    ids = _ids(students)
    monday = monday_of()
    today = date.today()
    # Ana sayfada sadece dersli günler; boş günler "Ders yok" satırlarıyla uzamasın (tatiller Program sayfasında)
    days = [d for d in _week_days(ids, monday) if d["iso"] >= today.isoformat() and d["slots"]]
    next_days = [d for d in _week_days(ids, monday + timedelta(days=7)) if d["slots"]]
    lessons, files = _lessons(ids, limit=5)
    pay = None
    if g.portal["role"] == "parent":
        db = get_db()
        pending = db.execute(
            f"""SELECT COUNT(*) c, COALESCE(SUM(amount), 0) s,
                       COALESCE(SUM(CASE WHEN due_date IS NOT NULL AND due_date < ? THEN 1 ELSE 0 END), 0) late
                FROM payments WHERE status = 'pending' AND student_id IN ({_marks(ids)})""",
            (today.isoformat(), *ids)).fetchone()
        pay = dict(pending=pending, balance=parent_balance(db, g.portal["parent_id"]))
    return render_template("portal/home.html", students=students, days=days, next_days=next_days,
                           rows=lessons, files=files, pay=pay, label=lesson_label,
                           today=today.isoformat(), multi=len(students) > 1)


@bp.route("/program")
def program():
    students = _students()
    monday = monday_of(request.args.get("hafta"))
    this_monday = monday_of()
    if not 2000 <= monday.year <= 2100:  # ?hafta=0001-01-01 gibi uç tarihler ±7 günde taşmasın (500 hatası)
        monday = this_monday
    return render_template(
        # Sadece dersi olan günler (boş günler gösterilmez)
        "portal/program.html", days=[d for d in _week_days(_ids(students), monday) if d["slots"]],
        label=week_label(monday),
        prev=(monday - timedelta(days=7)).isoformat(), next=(monday + timedelta(days=7)).isoformat(),
        this_week=this_monday.isoformat(), is_this_week=monday == this_monday, today=today_iso(),
        multi=len(students) > 1,
    )


@bp.route("/dersler")
def lessons():
    students = _students()
    sid = parse_int(request.args.get("ogrenci"), 0)
    if sid not in _ids(students):  # başka ailenin / geçersiz öğrenci: kendi öğrencilerinin hepsi gösterilir
        sid = 0
    rows, files = _lessons(_ids(students), limit=300, student=sid or None)
    return render_template("portal/lessons.html", rows=rows, files=files, students=students, sid=sid,
                           label=lesson_label)


@bp.route("/dosya/<int:fid>")
def file(fid):
    ids = _ids(_students())
    row = get_db().execute(
        "SELECT f.*, l.student_id FROM lesson_files f JOIN lessons l ON l.id = f.lesson_id "
        "WHERE f.id = ? AND l.lesson_date <= ?", (fid, today_iso())  # listede görünmeyen gelecek dersler de kapalı
    ).fetchone()
    if row is None or row["student_id"] not in ids:
        abort(404)
    return send_lesson_file(row, download=request.args.get("indir") == "1")


@bp.route("/odemeler")
def payments():
    if g.portal["role"] != "parent":
        abort(404)
    students = _students()
    ids = _ids(students)
    db = get_db()
    rows = db.execute(
        f"""SELECT p.id, p.description, p.online_count, p.inperson_count, p.amount, p.due_date, p.status,
                   p.paid_at, p.paid_amount, p.method, p.carry_in, s.name student_name, s.color
            FROM payments p JOIN students s ON s.id = p.student_id
            WHERE p.student_id IN ({_marks(ids)}) AND p.status != 'cancelled'
            ORDER BY CASE p.status WHEN 'pending' THEN 0 ELSE 1 END,
                     COALESCE(p.paid_at, p.due_date, p.created_at) DESC LIMIT 300""",
        ids,
    ).fetchall()
    pending = sum(r["amount"] for r in rows if r["status"] == "pending")
    paid = sum(r["paid_amount"] or 0 for r in rows if r["status"] == "paid")
    return render_template("portal/payments.html", rows=rows, pending=pending, paid=paid,
                           balance=parent_balance(db, g.portal["parent_id"]), today=today_iso())


@bp.route("/nasil-kullanilir")
def guide():
    """Tanıtım broşürü (Ayarlar → Tanıtım broşürü); giriş yapan kişinin (veli/öğrenci) bölümü öne çıkar."""
    from .brochure import content
    return render_template("portal/guide.html", c=content())


@bp.route("/tanitim-turu")
def tour():
    """Örnek verili tanıtım turu (app/onboarding.py). İlk girişte auth.login buraya yönlendirir; sonra da açılabilir."""
    from .onboarding import render_tour
    return render_tour(g.portal["role"])


@bp.route("/tanitim-turu/tamam", methods=["POST"])
def tour_done():
    """Tur bitti ya da geçildi: bir daha kendiliğinden açılmaz."""
    db = get_db()
    if not g.portal["onboarded_at"]:
        db.execute("UPDATE portal_users SET onboarded_at = datetime('now', 'localtime') WHERE id = ?", (g.portal["id"],))
        log("Portal tanıtım turu tamamlandı", g.portal["username"], "portal", g.portal["id"], user=_audit_user())
        db.commit()
    if request.form.get("sonra") == "sifre":
        return redirect(url_for("portal.password"))
    return redirect(url_for("portal.home"))


def presentation_visible():
    """Tanıtım sunumu portalda gösterilsin mi (Ayarlar → Tanıtım sunumu → "Portalda göster")."""
    return get_settings().get("presentation_portal") == "1"


@bp.route("/sunum")
def presentation():
    """Tanıtım sunumu (Ayarlar → Tanıtım sunumu); personelle aynı slaytlar, geri bağlantısı portala.
    Ayar kapalıyken (varsayılan) veli/öğrenci için yok sayılır: 404."""
    if not presentation_visible():
        abort(404)
    from .presentation import content
    return render_template("presentation.html", c=content(), back_url=url_for("portal.home"), back_label="Portal")
