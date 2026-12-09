import re
from datetime import datetime, timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .audit import log
from .db import get_db

bp = Blueprint("auth", __name__)

# ics.feed: gizli anahtarlı takvim aboneliği (girişsiz; bilinçli istisna, bkz. app/ics.py)
PUBLIC_ENDPOINTS = {"auth.login", "static", "public.robots", "public.manifest", "public.service_worker", "ics.feed"}

# Kaba kuvvet koruması (15 dakikalık pencere). Hatalı denemeler işlem geçmişinden sayılır; böylece sunucu yeniden
# başlasa da sıfırlanmaz ve başka bir hesapla (ör. veli) başarılı giriş sayacı temizlemez.
WINDOW_MINUTES = 15
MAX_PER_IP = 10          # aynı IP'den, hangi kullanıcı adı olursa olsun
MAX_PER_USER_IP = 6      # aynı IP'den aynı kullanıcı adına
MAX_PER_USER = 30        # aynı kullanıcı adına tüm IP'lerden (IP değiştirerek deneme)
FAIL_ACTION = "Hatalı giriş denemesi"
# Kullanıcı yokken de aynı sürede yanıt verilsin (kullanıcı adı zamanlamayla tahmin edilemesin)
_DUMMY_HASH = generate_password_hash("yok-boyle-bir-kullanici")
_NEXT_RE = re.compile(r"/(?![/\\])[A-Za-z0-9/_\-.~%?=&+]*")


def _client_ip():
    return request.headers.get("CF-Connecting-IP") or request.remote_addr or "?"


def _fail_detail(username):
    return f"kullanıcı adı: {username.lower()[:40]}"


def _is_locked(db, ip, username):
    since = (datetime.now() - timedelta(minutes=WINDOW_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    base = "SELECT COUNT(*) FROM audit_log WHERE action = ? AND created_at >= ?"
    count = lambda extra, *args: db.execute(base + extra, (FAIL_ACTION, since, *args)).fetchone()[0]  # noqa: E731
    return (count(" AND ip = ?", ip) >= MAX_PER_IP
            or count(" AND ip = ? AND detail = ?", ip, _fail_detail(username)) >= MAX_PER_USER_IP
            or count(" AND detail = ?", _fail_detail(username)) >= MAX_PER_USER)


@bp.before_app_request
def load_user():
    g.user = None
    uid = session.get("user_id")
    if uid:
        row = get_db().execute(
            "SELECT id, username, full_name, session_ver FROM users WHERE id = ?", (uid,)
        ).fetchone()
        # Şifre değişince / "tüm cihazlardan çık" denince session_ver artar; eski oturumlar geçersiz olur
        if row is None or row["session_ver"] != session.get("sv", 0):
            session.clear()
        else:
            g.user = row
    # Portal sayfaları kendi girişini yapar (portal.py)
    if g.user is None and request.endpoint not in PUBLIC_ENDPOINTS and not (request.endpoint or "").startswith("portal."):
        if request.path.startswith("/api/"):
            return {"error": "Oturum süresi doldu, tekrar giriş yapın."}, 401
        return redirect(url_for("auth.login", next=(request.full_path.rstrip("?") if request.method == "GET" and request.path != "/" else None)))


def _start_session(key, uid, remember, version=0):
    csrf = session.get("_csrf")
    session.clear()
    if csrf:
        session["_csrf"] = csrf
    session[key] = uid
    session["sv"] = version
    session.permanent = remember


def bump_sessions(db, table, uid, keep_current=False):
    """Hesabın tüm oturumlarını geçersiz kılar (şifre değişimi, sıfırlama, kapatma). İsterseniz bu oturum açık kalır."""
    assert table in ("users", "portal_users")
    db.execute(f"UPDATE {table} SET session_ver = session_ver + 1 WHERE id = ?", (uid,))
    if keep_current:
        session["sv"] = db.execute(f"SELECT session_ver FROM {table} WHERE id = ?", (uid,)).fetchone()[0]


def _safe_next(default):
    """Sadece bu sitedeki bir yola dön (//, ters bölü, sekme vb. ile başka siteye yönlendirme olmasın)."""
    nxt = request.args.get("next") or ""
    return nxt if _NEXT_RE.fullmatch(nxt) else default


@bp.route("/giris", methods=["GET", "POST"])
def login():
    """Tek giriş sayfası: personel (users) yönetim paneline, veli/öğrenci (portal_users) portala gider."""
    if g.user:
        return redirect(url_for("main.dashboard"))
    if session.get("portal_uid"):
        return redirect(url_for("portal.home"))
    if request.method == "POST":
        ip = _client_ip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember"))
        db = get_db()
        if _is_locked(db, ip, username):
            flash("Çok fazla hatalı deneme. Lütfen 15 dakika sonra tekrar deneyin.", "error")
            return render_template("login.html"), 429
        user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password) and user:
            _start_session("user_id", user["id"], remember, user["session_ver"])
            log("Giriş yapıldı", "", "auth", user=user)
            db.commit()
            nxt = _safe_next(url_for("main.dashboard"))
            return redirect(url_for("main.dashboard") if nxt.startswith("/portal") else nxt)
        puser = db.execute("SELECT * FROM portal_users WHERE username = ?", (username,)).fetchone()
        pw_ok = check_password_hash(puser["password_hash"] if puser else _DUMMY_HASH, password) and puser
        if pw_ok and not (puser["active"] and _portal_owner_active(db, puser)):
            # Şifre doğru ama hesap (ya da veli/öğrenci kaydı) kapalı: sessizce giriş sayfasına dönmesin
            flash("Hesabınız şu anda kapalı. Lütfen Enes Hoca'nın yardımcısıyla iletişime geçin.", "error")
            return render_template("login.html"), 403
        if pw_ok:
            _start_session("portal_uid", puser["id"], remember, puser["session_ver"])
            db.execute("UPDATE portal_users SET last_login = datetime('now', 'localtime') WHERE id = ?", (puser["id"],))
            log("Portala giriş yapıldı", f"{username} ({'veli' if puser['role'] == 'parent' else 'öğrenci'})",
                "portal", puser["id"], user={"id": None, "username": username, "full_name": f"Portal: {username}"})
            db.commit()
            if not puser["onboarded_at"]:  # ilk giriş: örnek verili tanıtım turu
                return redirect(url_for("portal.tour"))
            nxt = _safe_next(url_for("portal.home"))
            return redirect(nxt if nxt.startswith("/portal/") else url_for("portal.home"))
        log(FAIL_ACTION, _fail_detail(username), "auth", user=None)
        db.commit()
        flash("Kullanıcı adı veya şifre hatalı.", "error")
    return render_template("login.html")


def _portal_owner_active(db, puser):
    """Portal hesabının sahibi (veli ya da öğrenci kaydı) aktif mi? Pasifse portal oturumu hemen düşer."""
    if puser["role"] == "parent":
        row = db.execute("SELECT active FROM parents WHERE id = ?", (puser["parent_id"],)).fetchone()
    else:
        row = db.execute("SELECT active FROM students WHERE id = ?", (puser["student_id"],)).fetchone()
    return bool(row and row["active"])


def username_taken(db, username):
    """Personel ve portal hesapları aynı giriş sayfasını kullanır; kullanıcı adı iki tabloda da benzersiz olmalı."""
    return bool(db.execute(
        "SELECT 1 FROM users WHERE username = ? UNION ALL SELECT 1 FROM portal_users WHERE username = ?",
        (username, username)).fetchone())


@bp.route("/cikis", methods=["POST"])
def logout():
    if g.user:
        log("Çıkış yapıldı", "", "auth")
        get_db().commit()
    session.clear()
    return redirect(url_for("auth.login"))
