import sqlite3
from datetime import date, timedelta
from pathlib import Path

from flask import current_app, g

DEFAULT_SETTINGS = {
    "commission_type": "percent",  # percent | fixed
    "commission_value": "20",       # yüzde ise %, sabit ise ders başı TL
    "schedule_start_hour": "9",
    "schedule_end_hour": "22",
    "slot_minutes": "60",
    "backup_limit_mb": "100",
    "upload_limit_mb": "100",        # dosya yükleme sınırı (dekont + ders dosyaları), en fazla 100
    "telegram_enabled": "0",
    "telegram_token": "",
    "telegram_chat_id": "",          # eski tek sohbet ayarı (telegram_chats tablosuna taşındı)
    "telegram_bot": "1",              # butonlu bot açık mı (systemd: odemetakip-bot)
    "telegram_menu": "ozet,bugun,hafta,bekleyen,geciken,notlar,notekle,veli,rapor,komisyon,tahsilat,panel",
    "telegram_bot_username": "",
    "telegram_offset": "0",
    "telegram_last_poll": "",
    "portal_url": "https://portal.eneskayar.com",
    # Tanıtım broşürü metinleri (app/brochure.py). Boş = brochure.DEFAULTS'taki varsayılan metin.
    "brochure_title": "",
    "brochure_intro": "",
    "brochure_parent": "",
    "brochure_student": "",
    "brochure_common": "",
    "brochure_footer": "",
    # Takvim aboneliği (ICS): dışa aktarma linki anahtarı (boş = kapalı) ve içe aktarılan dış takvim adresi
    "ics_token": "",
    "ics_import_url": "",
    "ics_last_sync": "",
    "ics_last_error": "",
    # Google Takvim (taslak): istemci bilgileri Google Cloud Console'dan
    "gcal_client_id": "",
    "gcal_client_secret": "",
    "gcal_refresh_token": "",
    "gcal_calendar_id": "primary",
    "gcal_last_sync": "",
    "gcal_last_error": "",
}

PORTAL_TEMPLATE = (
    "Merhaba {veli}\n"
    "Ders programını, derste işlenen konuları ve ödemeleri buradan takip edebilirsiniz:\n"
    "{portal_adresi}\n"
    "Kullanıcı adı: {kullanici_adi}\n"
    "Şifre: {sifre}\n"
    "Giriş yaptıktan sonra isterseniz \"Şifre\" bölümünden şifrenizi değiştirebilirsiniz.\n"
    "\n"
    "Teşekkür ederim🙏"
)

PAYMENT_TEMPLATE = (
    "Merhaba {veli}\n"
    "Ödeme bilgisi için sizlere ulaşıyorum\n"
    "\n"
    "{ders_listesi}\n"
    "Toplam {tutar} ödeme göndermeniz uygundur\n"
    "Ödemeyi gönderdikten sonra dekont gönderirseniz sevinirim\n"
    "\n"
    "Teşekkür ederim🙏"
)

DEFAULT_TEMPLATES = [
    ("Ödeme bilgisi", PAYMENT_TEMPLATE),
    ("Kısa hatırlatma", "Merhaba {veli}, {ogrenci} ders ücreti: {tutar}. Teşekkürler."),
]

# Eski sürümün varsayılan taslağı (değiştirilmemişse yenisiyle güncellenir)
OLD_DEFAULT_BODY = (
    "Merhaba {veli}, {ogrenci} için {ders_sayisi} dersin ücreti olan {tutar} "
    "ödemesini hatırlatmak isteriz. Son ödeme tarihi: {son_odeme}. İyi günler dileriz."
)


def connect(path):
    conn = sqlite3.connect(path, detect_types=0, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    conn.executescript(schema)
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
    if conn.execute("SELECT COUNT(*) FROM message_templates").fetchone()[0] == 0:
        conn.executemany("INSERT INTO message_templates(name, body) VALUES (?, ?)", DEFAULT_TEMPLATES)
    _migrate(conn)
    conn.commit()
    conn.close()


def _migrate(conn):
    """Eski veritabanlarını güncel şemaya getirir."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(payments)")}
    if "online_unit" not in cols:
        conn.execute("ALTER TABLE payments ADD COLUMN online_unit REAL NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE payments ADD COLUMN inperson_unit REAL NOT NULL DEFAULT 0")
        conn.execute(
            """UPDATE payments SET
                 online_unit = (SELECT online_price FROM students s WHERE s.id = payments.student_id),
                 inperson_unit = (SELECT inperson_price FROM students s WHERE s.id = payments.student_id)"""
        )
    if "carry_in" not in cols:
        conn.execute("ALTER TABLE payments ADD COLUMN carry_in REAL NOT NULL DEFAULT 0")
    # Haftalık program: eski (haftasız) kayıtlar geçiş anındaki haftaya atanır
    monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
    for table in ("schedule_slots", "busy_blocks"):
        tcols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "week_start" not in tcols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN week_start TEXT")
        conn.execute(f"UPDATE {table} SET week_start = ? WHERE week_start IS NULL", (monday,))
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_week ON {table}(week_start)")
    # Google Takvim senkronu (taslak)
    for table, cols_sql in (
        ("schedule_slots", ("gcal_event_id TEXT", "gcal_synced INTEGER NOT NULL DEFAULT 0")),
        ("busy_blocks", ("source TEXT NOT NULL DEFAULT ''", "gcal_event_id TEXT")),
    ):
        tcols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols_sql:
            if col.split()[0] not in tcols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
    # Oturum sürümü: şifre değişince / hesap kapatılınca eski oturumlar düşer
    for table in ("users", "portal_users"):
        if "session_ver" not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN session_ver INTEGER NOT NULL DEFAULT 0")
    # Notlar: öğrenci, atanan kişi, hatırlatma tarihi
    ncols = {r[1] for r in conn.execute("PRAGMA table_info(notes)")}
    for col in ("student_id INTEGER REFERENCES students(id) ON DELETE SET NULL",
                "assignee_id INTEGER REFERENCES users(id) ON DELETE SET NULL", "due_date TEXT", "done_at TEXT"):
        if col.split()[0] not in ncols:
            conn.execute(f"ALTER TABLE notes ADD COLUMN {col}")
    # Ders dosyalarının sırası: mevcut dosyalar yüklenme (id) sırasıyla başlar
    if "sort_order" not in {r[1] for r in conn.execute("PRAGMA table_info(lesson_files)")}:
        conn.execute("ALTER TABLE lesson_files ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE lesson_files SET sort_order = id")
    # Telegram: eski tek "Chat ID" ayarı ortak sohbet olarak yeni tabloya taşınır
    old_chat = conn.execute("SELECT value FROM settings WHERE key = 'telegram_chat_id'").fetchone()
    if old_chat and old_chat[0] and not conn.execute("SELECT 1 FROM telegram_chats").fetchone():
        conn.execute("INSERT INTO telegram_chats(chat_id, title) VALUES (?, 'Ana sohbet')", (old_chat[0],))
    conn.execute(
        "UPDATE message_templates SET name = ?, body = ? WHERE body = ?",
        ("Ödeme bilgisi", PAYMENT_TEMPLATE, OLD_DEFAULT_BODY),
    )


def get_settings():
    rows = get_db().execute("SELECT key, value FROM settings").fetchall()
    data = dict(DEFAULT_SETTINGS)
    data.update({r["key"]: r["value"] for r in rows})
    return data


def set_setting(key, value):
    get_db().execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
