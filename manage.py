"""Yönetim komutları.

    python manage.py create-user <kullanici_adi> [--name "Ad Soyad"]
    python manage.py set-password <kullanici_adi>
    python manage.py backup            # haftalık yedek (systemd timer bunu çalıştırır)
    python manage.py notify            # günlük Telegram özeti, bağlı tüm sohbetlere (systemd timer bunu çalıştırır)
    python manage.py telegram-bot      # butonlu Telegram botu (systemd: odemetakip-bot, sürekli çalışır)
    python manage.py ics-sync          # dış takvimden (Google iCal adresi) dolu saatleri içe aktar (timer: 15 dk)
    python manage.py gcal-sync         # Google Takvim senkronu (taslak; bağlı değilse hiçbir şey yapmaz)
    python manage.py run               # geliştirme sunucusu (http://127.0.0.1:5000)
"""
import argparse
import getpass
import sys

from werkzeug.security import generate_password_hash

from app import create_app
from app.audit import log
from app.backup import create_backup
from app.db import connect, DEFAULT_SETTINGS
from app import gcal, ics, telegram
from app.db import get_db


def _ask_password():
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    while True:
        p1 = getpass.getpass("Şifre: ")
        if len(p1) < 8:
            print("En az 8 karakter olmalı.")
            continue
        if p1 == getpass.getpass("Şifre (tekrar): "):
            return p1
        print("Şifreler eşleşmiyor.")


def main():
    parser = argparse.ArgumentParser(description="Ödeme takip yönetim komutları")
    sub = parser.add_subparsers(dest="cmd", required=True)
    cu = sub.add_parser("create-user")
    cu.add_argument("username")
    cu.add_argument("--name", default="")
    sp = sub.add_parser("set-password")
    sp.add_argument("username")
    sub.add_parser("backup")
    nt = sub.add_parser("notify")
    nt.add_argument("--force", action="store_true", help="Bildirim kapalı olsa da gönder")
    sub.add_parser("gcal-sync")
    sub.add_parser("telegram-bot")
    sub.add_parser("ics-sync")
    rn = sub.add_parser("run")
    rn.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()

    app = create_app()
    db_path = app.config["DATABASE"]

    if args.cmd == "run":
        app.run(host="127.0.0.1", port=args.port, debug=True)
        return
    if args.cmd == "telegram-bot":
        print("Telegram botu başladı (durdurmak için Ctrl+C).", flush=True)
        telegram.run_forever(app)
        return

    conn = connect(db_path)
    if args.cmd == "create-user":
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (args.username,)).fetchone():
            sys.exit("Bu kullanıcı zaten var. Şifre değiştirmek için: set-password")
        if conn.execute("SELECT 1 FROM portal_users WHERE username = ?", (args.username,)).fetchone():
            sys.exit("Bu kullanıcı adı bir veli/öğrenci portal hesabında kullanılıyor; başka bir ad seçin.")
        pw = _ask_password()
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES (?, ?, ?)",
                     (args.username, args.name, generate_password_hash(pw)))
        conn.commit()
        print(f"Kullanıcı oluşturuldu: {args.username}")
    elif args.cmd == "set-password":
        pw = _ask_password()
        cur = conn.execute("UPDATE users SET password_hash = ?, session_ver = session_ver + 1 WHERE username = ?",
                           (generate_password_hash(pw), args.username))
        conn.commit()
        print("Şifre güncellendi." if cur.rowcount else "Kullanıcı bulunamadı.")
    elif args.cmd == "backup":
        row = conn.execute("SELECT value FROM settings WHERE key = 'backup_limit_mb'").fetchone()
        limit = float(row[0]) if row else float(DEFAULT_SETTINGS["backup_limit_mb"])
        target, removed = create_backup(db_path, app.config["BACKUP_DIR"], limit,
                                        upload_dir=app.config["UPLOAD_DIR"])
        print(f"Yedek: {target}")
        for name in removed:
            print(f"Silindi (sınır {limit:g} MB): {name}")
        log("Haftalık yedek alındı", target.name, "backup", user=None, db=conn)
        conn.commit()
    elif args.cmd == "notify":
        s = dict(DEFAULT_SETTINGS)
        s.update({r[0]: r[1] for r in conn.execute("SELECT key, value FROM settings")})
        if not (args.force or s["telegram_enabled"] == "1"):
            print("Telegram bildirimi kapalı.")
        elif not s["telegram_token"]:
            print("Telegram bot anahtarı eksik.")
        else:
            with app.app_context():
                sent, err = telegram.send_daily(get_db())
            print(f"{sent} sohbete gönderildi." if sent or not err else "Bildirilecek bir şey yok.")
            if err:
                print(f"Hata: {err}")
                conn.close()
                sys.exit(1)
    elif args.cmd == "gcal-sync":
        try:
            summary = gcal.sync(conn)
        except gcal.GcalError as e:
            conn.close()
            sys.exit(f"Hata: {e}")
        print(summary or "Google Takvim bağlı değil.")
    elif args.cmd == "ics-sync":
        with app.app_context():
            try:
                print(ics.sync_import(get_db()) or "İçe aktarılacak takvim adresi yok.")
            except ics.IcsError as e:
                conn.close()
                sys.exit(f"Hata: {e}")
    conn.close()


if __name__ == "__main__":
    main()
