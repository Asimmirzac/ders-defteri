import hmac
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, flash, g, request, session
from markupsafe import escape
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db, utils

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file():
    """Basit .env okuyucu (ek bağımlılık olmadan)."""
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


MAX_UPLOAD_MB = 100  # Cloudflare (ücretsiz plan) 100 MB üstü istekleri zaten geri çevirir


def upload_limit_mb():
    """Ayarlar → Dosya yükleme sınırı (MB), 1..MAX_UPLOAD_MB."""
    try:
        return max(1, min(MAX_UPLOAD_MB, int(db.get_settings()["upload_limit_mb"])))
    except (ValueError, KeyError):
        return MAX_UPLOAD_MB


def create_app():
    _load_env_file()
    data_dir = Path(os.environ.get("DATA_DIR", BASE_DIR / "data")).resolve()

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or "dev-insecure-key-change-me",
        DATA_DIR=str(data_dir),
        DATABASE=str(data_dir / "odeme.db"),
        UPLOAD_DIR=str(data_dir / "uploads"),
        BACKUP_DIR=str(data_dir / "backups"),
        MAX_CONTENT_LENGTH=MAX_UPLOAD_MB * 1024 * 1024,  # üst sınır; asıl sınır ayarlardan (upload_limit_mb)
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )
    if app.config["SECRET_KEY"].startswith("dev-") and os.environ.get("COOKIE_SECURE") == "1":
        raise RuntimeError("Canlı ortamda SECRET_KEY ayarlanmalı (.env).")

    # Cloudflare Tunnel arkasında doğru şema/IP için
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    for d in (data_dir, app.config["UPLOAD_DIR"], app.config["BACKUP_DIR"]):
        Path(d).mkdir(parents=True, exist_ok=True)
    db.init_db(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)

    # CSRF koruması
    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    @app.before_request
    def upload_limit():
        # Yükleme sınırı Ayarlar'dan değiştirilebilir; form okunmadan (CSRF kontrolünden önce) uygulanmalı
        if request.method in ("POST", "PUT", "PATCH") and request.content_length:
            request.max_content_length = upload_limit_mb() * 1024 * 1024

    @app.before_request
    def check_csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            token = request.form.get("_csrf") or request.headers.get("X-CSRF-Token") or ""
            expected = session.get("_csrf") or ""
            if not token or not expected or not hmac.compare_digest(token.encode(), expected.encode()):
                if request.endpoint == "auth.login":
                    # Giriş sayfası uzun süre açık kaldı (telefonda sık olur): çıplak hata yerine giriş formu
                    # yeni güvenlik anahtarıyla yeniden gösterilir (istek yine reddedilir: 400)
                    from flask import render_template
                    flash("Sayfanın süresi doldu. Lütfen tekrar giriş yapın.", "error")
                    return render_template("login.html"), 400
                abort(400, "Güvenlik doğrulaması başarısız. Sayfayı yenileyip tekrar deneyin.")

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if request.is_secure:  # canlıda (Cloudflare → https): tarayıcı siteye hep https ile gelsin
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if resp.mimetype == "text/html":
            # Satır içi betikleri bozmayan temel CSP: başka sitede çerçeveleme, form gönderme, eklenti, <base> yok
            resp.headers.setdefault("Content-Security-Policy",
                                    "frame-ancestors 'none'; form-action 'self'; base-uri 'self'; object-src 'none'")
        # Arama motorları ve yapay zekâ botları indekslemesin
        resp.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive, nosnippet, noimageindex, noai, noimageai"
        return resp

    app.jinja_env.globals.update(
        csrf_token=csrf_token,
        upload_limit_mb=upload_limit_mb,
        DAYS=utils.DAYS,
        METHODS=utils.METHODS,
        hhmm=utils.minutes_to_hhmm,
    )
    app.jinja_env.filters.update(
        money=utils.money,
        num=utils.num,
        qty=utils.qty,
        tarih=utils.fmt_date,
        tarihsaat=utils.fmt_datetime,
        wa_phone=lambda p: utils.normalize_phone(p).lstrip("+"),
    )

    from .auth import bp as auth_bp
    from .main import bp as main_bp
    from .payments import bp as payments_bp
    from .commission import bp as commission_bp
    from .schedule import bp as schedule_bp
    from .settings import bp as settings_bp
    from .notes import bp as notes_bp
    from .reports import bp as reports_bp
    from .public import bp as public_bp
    from .lessons import bp as lessons_bp
    from .portal import bp as portal_bp
    from .access import bp as access_bp
    from .gcal import bp as gcal_bp
    from .telegram import bp as telegram_bp
    from .ics import bp as ics_bp
    from .brochure import bp as brochure_bp
    from .presentation import bp as presentation_bp
    from .onboarding import bp as onboarding_bp

    for bp in (auth_bp, main_bp, payments_bp, commission_bp, schedule_bp, notes_bp, reports_bp, settings_bp,
               public_bp, lessons_bp, portal_bp, access_bp, gcal_bp, telegram_bp, ics_bp, brochure_bp,
               presentation_bp, onboarding_bp):
        app.register_blueprint(bp)

    from flask import render_template
    from werkzeug.exceptions import HTTPException

    messages = {404: "Sayfa bulunamadı.", 500: "Beklenmeyen bir hata oluştu."}

    @app.errorhandler(HTTPException)
    def http_error(e):
        if request.path.startswith("/api/"):
            return {"error": e.description}, e.code
        msg = messages.get(e.code) if e.code == 404 else e.description
        if e.code == 413:
            msg = f"Dosya çok büyük (toplam en fazla {upload_limit_mb()} MB)."
        if g.get("user") is None:
            # Veli/öğrenci (ya da giriş yapmamış biri): yönetim menüsü olmadan, portal görünümünde
            try:
                return render_template("portal/error.html", code=e.code, message=msg), e.code
            except Exception:  # şablon hatası olsa bile hata sayfası çalışsın
                return f"<h1>{e.code}</h1><p>{escape(msg)}</p><a href='/'>Ana sayfa</a>", e.code
        return render_template("error.html", code=e.code, message=msg), e.code

    return app
