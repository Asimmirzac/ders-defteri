"""Kasım 2026 eklemeleri: birleşik program blokları, notlar, ayrıntılı raporlar, Telegram botu,
takvim aboneliği (ICS) ve güvenlik düzeltmeleri."""
import io
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock


def monday(offset_weeks=0):
    d = date.today()
    return (d - timedelta(days=d.weekday()) + timedelta(weeks=offset_weeks)).isoformat()


class FeaturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = cls.tmp
        os.environ["SECRET_KEY"] = "test-key"
        os.environ["COOKIE_SECURE"] = "0"
        from app import create_app
        from werkzeug.security import generate_password_hash
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        conn = sqlite3.connect(cls.app.config["DATABASE"])
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES (?, ?, ?)",
                     ("asim", "Asım", generate_password_hash("sifre1234")))
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES (?, ?, ?)",
                     ("enes", "Enes Hoca", generate_password_hash("sifre1234")))
        conn.execute("INSERT INTO parents(name, phone) VALUES ('Demo Veli', '05550000000')")
        conn.execute("INSERT INTO students(parent_id, name, color, online_price, inperson_price) "
                     "VALUES (1, 'Demo Öğrenci', '#3f6fd1', 800, 1000)")
        conn.execute("INSERT INTO students(parent_id, name, color, online_price, inperson_price) "
                     "VALUES (1, 'İkinci', '#d9822b', 800, 1000)")
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.c = self.app.test_client()
        self.t = self.login(self.c)

    def login(self, c, username="asim", password="sifre1234"):
        html = c.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        c.post("/giris", data={"_csrf": t, "username": username, "password": password})
        html = c.get("/").get_data(as_text=True)
        m = re.search(r'name="csrf-token" content="([^"]+)"', html)
        return m.group(1) if m else t

    def db(self):
        conn = sqlite3.connect(self.app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        return conn

    def api(self, method, url, body=None):
        return getattr(self.c, method)(url, json=body, headers={"X-CSRF-Token": self.t})

    def slots(self, week):
        return self.c.get(f"/api/program?hafta={week}").get_json()["slots"]

    # ------------------------------------------------------------------ program blokları
    def test_schedule_blocks_create_move_resize_delete(self):
        w = monday(3)
        r = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 1, "start_min": 600, "blocks": 2})
        self.assertEqual(r.status_code, 201)
        ids = r.get_json()["ids"]
        self.assertEqual(len(ids), 2)
        self.assertEqual(sorted(s["start_min"] for s in self.slots(w)), [600, 660])
        # Bloğu bütün olarak Perşembe 14:00'e taşı
        r = self.api("post", "/api/program/blok", {"ids": ids, "day": 3, "start_min": 840})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted((s["day"], s["start_min"]) for s in self.slots(w)), [(3, 840), (3, 900)])
        # Alt kenardan 3 saate uzat, konu ilk derse yazılsın
        r = self.api("post", "/api/program/blok", {"ids": ids, "blocks": 3, "topic": "Türev", "note": "Mat"})
        self.assertEqual(r.status_code, 200)
        sl = sorted(self.slots(w), key=lambda s: s["start_min"])
        self.assertEqual([s["start_min"] for s in sl], [840, 900, 960])
        self.assertTrue(all(s["note"] == "Mat" for s in sl))
        self.assertEqual(sl[0]["topic"], "Türev")
        # Dolu saate doğru uzatma reddedilir
        self.api("post", "/api/dolu", {"week": w, "day": 3, "start_min": 1020, "count": 1, "label": "Okul"})
        r = self.api("post", "/api/program/blok", {"ids": [s["id"] for s in sl], "blocks": 4})
        self.assertEqual(r.status_code, 409)
        # Kısalt: son saat silinir
        r = self.api("post", "/api/program/blok", {"ids": [s["id"] for s in sl], "blocks": 2})
        self.assertEqual(len(self.slots(w)), 2)
        # Farklı günlerdeki dersler tek blok sayılmaz
        other = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 4, "start_min": 600}).get_json()["id"]
        r = self.api("post", "/api/program/blok", {"ids": [sl[0]["id"], other], "blocks": 0})
        self.assertEqual(r.status_code, 404)
        # Sil (blocks: 0); konusu olan ders kaydı korunur
        r = self.api("post", "/api/program/blok", {"ids": [s["id"] for s in self.slots(w) if s["day"] == 3], "blocks": 0})
        self.assertEqual(r.get_json()["deleted"], 2)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM lessons WHERE topic = 'Türev' AND slot_id IS NULL").fetchone()[0], 1)
            actions = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE entity = 'slot'")]
        self.assertIn("Programda ders taşındı", actions)
        self.assertIn("Programda ders süresi değişti", actions)

    def test_schedule_no_duplicate_lessons(self):
        w = monday(6)
        r = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 5, "start_min": 1020})
        self.assertEqual(r.status_code, 201)
        # Aynı öğrenciye aynı saate ikinci ders açılamaz (çift tık / yanlış tık kopyası)
        r = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 5, "start_min": 1020})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(self.slots(w)), 1)
        # Başka öğrenci aynı saate eklenebilir
        r = self.api("post", "/api/program", {"week": w, "student_id": 2, "day": 5, "start_min": 1020})
        self.assertEqual(r.status_code, 201)
        # 2 saatlik bloğu 1 saat aşağı kaydırmak (kendi saatiyle çakışan taşıma) çalışır
        ids = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 2, "start_min": 600,
                                                "blocks": 2}).get_json()["ids"]
        r = self.api("post", "/api/program/blok", {"ids": ids, "start_min": 660})
        self.assertEqual(r.status_code, 200, r.get_json())
        r = self.api("post", "/api/program/blok", {"ids": ids, "start_min": 600, "blocks": 3})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(s["start_min"] for s in self.slots(w) if s["day"] == 2), [600, 660, 720])
        # Tekli taşıma da öğrencinin kendi dersinin üstüne gidemez
        one = [s for s in self.slots(w) if s["day"] == 2 and s["start_min"] == 720][0]["id"]
        r = self.api("patch", f"/api/program/{one}", {"start_min": 600})
        self.assertEqual(r.status_code, 409)

    def test_missing_lessons_count_blocks_not_rows(self):
        # Geçen hafta Pazar 17:00–18:00, 2 yarım saatlik satır (1 saatlik tek ders)
        w = monday(-1)
        with self.db() as conn:
            conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('slot_minutes', '30')")
        r = self.api("post", "/api/program", {"week": w, "student_id": 2, "day": 6, "start_min": 1020, "blocks": 2})
        self.assertEqual(len(r.get_json()["ids"]), 2)
        html = self.c.get("/dersler?ogrenci=2").get_data(as_text=True)
        self.assertIn("17:00–18:00", html)
        self.assertNotIn("17:30", html)  # ikinci yarım saat ayrı "girilmemiş ders" olmaz
        # Konu bloğun ilk dersine girilince ders listeden düşer
        self.api("post", "/api/program/blok", {"ids": r.get_json()["ids"], "topic": "Limit"})
        self.assertNotIn("17:00–18:00", self.c.get("/dersler?ogrenci=2").get_data(as_text=True))
        with self.db() as conn:
            conn.execute("DELETE FROM settings WHERE key = 'slot_minutes'")

    def test_lesson_record_found_on_any_block_row(self):
        # Kayıt bloğun 2. satırına bağlıysa (ör. 17:00 dersine sonradan üstten 16:30 eklenmiş) aynı kayıt bulunur
        w = monday(7)
        with self.db() as conn:
            conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('slot_minutes', '30')")
        try:
            late = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 0, "start_min": 1050}).get_json()["id"]
            self.api("post", "/api/program/blok", {"ids": [late], "topic": "Olasılık"})
            early = self.api("post", "/api/program", {"week": w, "student_id": 1, "day": 0, "start_min": 1020}).get_json()["id"]
            # Diyalog bloğun ilk satırıyla (early) konuyu kaydeder: yeni kayıt açılmaz, var olan güncellenir
            r = self.api("post", "/api/program/blok", {"ids": [early, late], "topic": "Olasılık 2"})
            self.assertEqual(r.status_code, 200)
            with self.db() as conn:
                rows = conn.execute("SELECT topic FROM lessons WHERE slot_id IN (?, ?)", (early, late)).fetchall()
            self.assertEqual([x[0] for x in rows], ["Olasılık 2"])
            # "Ders kaydı" bağlantısı (ilk satır) var olan kayda gider
            loc = self.c.get(f"/dersler/program/{early}").headers["Location"]
            with self.db() as conn:
                lid = conn.execute("SELECT id FROM lessons WHERE slot_id = ?", (late,)).fetchone()[0]
            self.assertTrue(loc.endswith(f"/dersler/{lid}"))
            # Kısaltınca kayıt silinen satırla birlikte bağını kaybetmez, kalan satıra geçer
            r = self.api("post", "/api/program/blok", {"ids": [early, late], "blocks": 1})
            with self.db() as conn:
                row = conn.execute("SELECT slot_id, start_min FROM lessons WHERE id = ?", (lid,)).fetchone()
            self.assertEqual(tuple(row), (early, 1020))
        finally:
            with self.db() as conn:
                conn.execute("DELETE FROM settings WHERE key = 'slot_minutes'")

    def test_dedupe_existing_duplicate_slots(self):
        from app.db import _dedupe_slots
        conn = sqlite3.connect(":memory:")
        conn.executescript((__import__("pathlib").Path(__file__).parent.parent / "app" / "schema.sql")
                           .read_text(encoding="utf-8"))
        conn.execute("INSERT INTO parents(name) VALUES ('V')")
        conn.execute("INSERT INTO students(parent_id, name) VALUES (1, 'Ö')")
        for _ in range(3):
            conn.execute("INSERT INTO schedule_slots(student_id, week_start, day, start_min) VALUES (1, '2026-11-30', 6, 1020)")
        conn.execute("INSERT INTO lessons(student_id, slot_id, lesson_date, start_min, lesson_type, topic) "
                     "VALUES (1, 2, '2026-12-06', 1020, 'inperson', 'Konu')")
        _dedupe_slots(conn)
        self.assertEqual([r[0] for r in conn.execute("SELECT id FROM schedule_slots")], [2])  # kaydı olan kalır
        self.assertEqual(conn.execute("SELECT slot_id FROM lessons").fetchone()[0], 2)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO schedule_slots(student_id, week_start, day, start_min) VALUES (1, '2026-11-30', 6, 1020)")
        _dedupe_slots(conn)  # ikinci çalıştırma zararsız

    def test_busy_blocks_and_external(self):
        w = monday(4)
        self.api("post", "/api/dolu", {"week": w, "day": 2, "start_min": 600, "count": 2, "label": "Okul"})
        ids = [b["id"] for b in self.c.get(f"/api/program?hafta={w}").get_json()["busy"]]
        r = self.api("post", "/api/dolu/blok", {"ids": ids, "blocks": 3, "label": "İş"})
        self.assertEqual(r.status_code, 200)
        busy = self.c.get(f"/api/program?hafta={w}").get_json()["busy"]
        self.assertEqual(sorted(b["start_min"] for b in busy), [600, 660, 720])
        self.assertTrue(all(b["label"] == "İş" for b in busy))
        # Dış takvimden gelen dolu saat düzenlenemez
        with self.db() as conn:
            conn.execute("INSERT INTO busy_blocks(week_start, day, start_min, label, source) VALUES (?, 5, 600, 'G', 'ics')", (w,))
            ext = conn.execute("SELECT id FROM busy_blocks WHERE source = 'ics'").fetchone()[0]
        self.assertEqual(self.api("post", "/api/dolu/blok", {"ids": [ext], "blocks": 0}).status_code, 409)

    # ------------------------------------------------------------------ notlar
    def test_notes_student_assignee_due(self):
        today = date.today().isoformat()
        with mock.patch("app.telegram.notify_user", return_value=1) as nu:
            r = self.c.post("/notlar", data={"_csrf": self.t, "body": "Kitap alınacak", "student_id": "1",
                                             "assignee_id": "2", "due_date": today})
            self.assertEqual(r.status_code, 302)
            nu.assert_called_once()
            self.assertEqual(nu.call_args[0][1], 2)
            self.assertIn("Kitap alınacak", nu.call_args[0][2])
        html = self.c.get("/notlar?goster=gunu").get_data(as_text=True)
        self.assertIn("Kitap alınacak", html)
        self.assertIn("Demo Öğrenci", html)
        self.assertIn("→ Enes Hoca", html)
        self.assertIn("Kitap alınacak", self.c.get("/notlar?ogrenci=1").get_data(as_text=True))
        self.assertNotIn("Kitap alınacak", self.c.get("/notlar?ogrenci=2").get_data(as_text=True))
        self.assertIn("Kitap alınacak", self.c.get("/veliler/1").get_data(as_text=True))
        self.assertIn("Kitap alınacak", self.c.get("/").get_data(as_text=True))
        # Kendine atanan notta bildirim gitmez; geçersiz tarih yok sayılır
        with mock.patch("app.telegram.notify_user") as nu:
            self.c.post("/notlar", data={"_csrf": self.t, "body": "Kendime", "assignee_id": "1", "due_date": "yanlis"})
            nu.assert_not_called()
        with self.db() as conn:
            n = conn.execute("SELECT * FROM notes WHERE body = 'Kendime'").fetchone()
            self.assertIsNone(n["due_date"])
            nid = conn.execute("SELECT id FROM notes WHERE body = 'Kitap alınacak'").fetchone()[0]
        self.c.post(f"/notlar/{nid}/tamamla", data={"_csrf": self.t})
        with self.db() as conn:
            self.assertIsNotNone(conn.execute("SELECT done_at FROM notes WHERE id = ?", (nid,)).fetchone()[0])
        # Başka siteye geri dönüş yapılmaz
        r = self.c.post(f"/notlar/{nid}/sabitle", data={"_csrf": self.t}, headers={"Referer": "https://kotu.example/notlar"})
        self.assertTrue(r.headers["Location"].endswith("/notlar"))

    # ------------------------------------------------------------------ raporlar
    def test_reports_periods_and_csv(self):
        with self.db() as conn:
            today = date.today().isoformat()
            conn.execute("""INSERT INTO payments(student_id, online_count, inperson_count, amount, status, paid_at, paid_amount,
                            method, commission_amount, description, created_at)
                            VALUES (1, 1, 1, 1800, 'paid', ?, 1800, 'Nakit', 360, '=HYPERLINK("http://x")', ?)""",
                         (today, today + " 10:00:00"))
            conn.execute("INSERT INTO schedule_slots(student_id, week_start, day, start_min) VALUES (1, ?, ?, 600)",
                         (monday(), date.today().weekday()))
        for q in ("", f"?ay={today[:7]}", f"?yil={today[:4]}", f"?bas={today}&bit={today}", "?ay=2026-13", "?bas=x&bit=y"):
            r = self.c.get("/raporlar" + q)
            self.assertEqual(r.status_code, 200, q)
        html = self.c.get(f"/raporlar?ay={today[:7]}").get_data(as_text=True)
        self.assertIn("Öğrenci bazında", html)
        self.assertIn("Demo Öğrenci", html)
        for kind in ("tahsilat", "ogrenci", "veli", "dersler", "odemeler"):
            r = self.c.get(f"/raporlar/csv?tur={kind}&ay={today[:7]}")
            self.assertEqual(r.status_code, 200, kind)
            self.assertIn("text/csv", r.headers["Content-Type"])
        body = self.c.get(f"/raporlar/csv?tur=tahsilat&ay={today[:7]}").get_data(as_text=True)
        self.assertIn("'=HYPERLINK", body)  # formül enjeksiyonu etkisiz
        from app.reports import _safe
        self.assertEqual(_safe("-300"), "-300")
        self.assertEqual(_safe("-300,50"), "-300,50")
        self.assertEqual(_safe("@cmd"), "'@cmd")

    # ------------------------------------------------------------------ Telegram botu
    def test_telegram_bot_link_menu_and_actions(self):
        from app import telegram
        from app.db import get_db, set_setting
        calls = []

        def fake_api(method, _timeout=15, **params):
            calls.append((method, params))
            if method == "getMe":
                return True, {"username": "demo_bot"}
            return True, {"message_id": 1}

        with self.app.app_context(), mock.patch("app.telegram.api", side_effect=fake_api):
            db = get_db()
            set_setting("telegram_token", "123456789:" + "A" * 35)
            db.execute("INSERT INTO payments(student_id, online_count, amount, due_date) VALUES (1, 1, 800, ?)",
                       ((date.today() - timedelta(days=2)).isoformat(),))
            pay_id = db.execute("SELECT MAX(id) FROM payments").fetchone()[0]
            db.commit()
            private = {"id": 5001, "type": "private", "first_name": "Asım"}
            # Bağlı olmayan sohbet: komutlar çalışmaz
            telegram.handle_update(db, {"message": {"chat": private, "from": private, "text": "/ozet"}})
            self.assertFalse(any(m == "sendMessage" and "Özet" in p.get("text", "") for m, p in calls))
            # Bağlantı kodu ile bağlanma
            code = telegram.new_link_code(db, 1)
            db.commit()
            telegram.handle_update(db, {"message": {"chat": private, "from": private, "text": f"/start {code}"}})
            row = db.execute("SELECT * FROM telegram_chats WHERE chat_id = '5001'").fetchone()
            self.assertEqual(row["user_id"], 1)
            self.assertIsNone(db.execute("SELECT 1 FROM telegram_codes WHERE code = ?", (code,)).fetchone())
            # Klavye butonu: Özet
            calls.clear()
            telegram.handle_update(db, {"message": {"chat": private, "from": private, "text": "📊 Özet"}})
            self.assertIn("Özet", calls[-1][1]["text"])
            # Bekleyenler → ödeme → ödendi (Havale/EFT)
            calls.clear()
            telegram.handle_update(db, {"callback_query": {"id": "q1", "from": private, "data": "m:bekleyen",
                                                           "message": {"chat": private, "message_id": 9}}})
            edit = [p for m, p in calls if m == "editMessageText"][-1]
            self.assertIn(f"p:{pay_id}", str(edit["reply_markup"]))
            telegram.handle_update(db, {"callback_query": {"id": "q2", "from": private, "data": f"pm:{pay_id}:1",
                                                           "message": {"chat": private, "message_id": 9}}})
            p = db.execute("SELECT * FROM payments WHERE id = ?", (pay_id,)).fetchone()
            self.assertEqual((p["status"], p["method"], p["paid_amount"]), ("paid", "Havale/EFT", 800))
            audit = db.execute("SELECT * FROM audit_log WHERE entity = 'payment' AND entity_id = ? ORDER BY id DESC",
                               (pay_id,)).fetchone()
            self.assertEqual((audit["action"], audit["user_id"]), ("Ödeme tamamlandı", 1))
            # Not ekleme (yanıt) ve tamamlama
            telegram.handle_update(db, {"message": {"chat": private, "from": private, "text": "Bottan not",
                                                    "reply_to_message": {"text": telegram.NOTE_PROMPT}}})
            nid = db.execute("SELECT id, user_id FROM notes WHERE body = 'Bottan not'").fetchone()
            self.assertEqual(nid["user_id"], 1)
            telegram.handle_update(db, {"callback_query": {"id": "q3", "from": private, "data": f"nd:{nid['id']}",
                                                           "message": {"chat": private, "message_id": 10}}})
            self.assertEqual(db.execute("SELECT done FROM notes WHERE id = ?", (nid["id"],)).fetchone()[0], 1)
            # Veli arama ve gün / hafta ekranları hata vermez
            telegram.handle_update(db, {"message": {"chat": private, "from": private, "text": "Demo",
                                                    "reply_to_message": {"text": telegram.SEARCH_PROMPT}}})
            self.assertIn("Demo Veli", calls[-1][1]["text"])
            for data in ("d:" + date.today().isoformat(), "w:" + monday(), "m:rapor", "m:komisyon", "m:tahsilat",
                         "m:notlar", "m:geciken", "v:1", "pr:%d" % pay_id):
                telegram.handle_update(db, {"callback_query": {"id": "x", "from": private, "data": data,
                                                               "message": {"chat": private, "message_id": 11}}})
            # Grupta bağlı kişinin işlemi kendi adına yazılır
            group = {"id": -100500, "type": "group", "title": "Ekip"}
            code = telegram.new_link_code(db, 2)
            db.commit()
            telegram.handle_update(db, {"message": {"chat": group, "from": {"id": 7}, "text": f"/start@demo_bot {code}"}})
            self.assertIsNone(db.execute("SELECT user_id FROM telegram_chats WHERE chat_id = '-100500'").fetchone()[0])
            actor = telegram._actor(db, db.execute("SELECT * FROM telegram_chats WHERE chat_id = '-100500'").fetchone(),
                                    {"id": 5001, "first_name": "Asım"})
            self.assertEqual(actor["id"], 1)
            # Günlük özet bağlı sohbetlere gider
            calls.clear()
            db.execute("INSERT INTO notes(user_id, body, due_date) VALUES (1, 'Bugün yapılacak', ?)", (date.today().isoformat(),))
            db.commit()
            sent, err = telegram.send_daily(db)
            self.assertEqual(sent, 2)
            self.assertIn("Bugün yapılacak", calls[-1][1]["text"])
        # Ayarlar: menü kaydı ve sohbet kaldırma
        with mock.patch("app.telegram.api", side_effect=fake_api):
            self.c.post("/ayarlar/telegram/menu", data={"_csrf": self.t, "on_notlar": "1", "pos_notlar": "1",
                                                        "on_ozet": "1", "pos_ozet": "2"})
            html = self.c.get("/ayarlar").get_data(as_text=True)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key = 'telegram_menu'").fetchone()[0], "notlar,ozet")
        self.assertIn("Ekip", html)
        self.c.post("/ayarlar/telegram/sohbet/-100500/sil", data={"_csrf": self.t})
        with self.db() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM telegram_chats WHERE chat_id = '-100500'").fetchone())

    # ------------------------------------------------------------------ takvim aboneliği
    def test_ics_feed_and_import(self):
        w = monday()
        self.api("post", "/api/program", {"week": w, "student_id": 2, "day": 0, "start_min": 600, "blocks": 2})
        anon = self.app.test_client()
        self.assertEqual(anon.get("/takvim/yok.ics").status_code, 404)  # link oluşturulmadan kapalı
        self.c.post("/ayarlar/takvim/link", data={"_csrf": self.t, "action": "olustur"})
        with self.db() as conn:
            token = conn.execute("SELECT value FROM settings WHERE key = 'ics_token'").fetchone()[0]
        self.assertGreater(len(token), 20)
        r = anon.get(f"/takvim/{token}.ics")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/calendar", r.headers["Content-Type"])
        self.assertIn("noindex", r.headers["X-Robots-Tag"])
        body = r.get_data(as_text=True)
        self.assertIn("SUMMARY:Ders: İkinci (yüz yüze)", body)
        self.assertEqual(body.count("BEGIN:VEVENT"), 1)  # 2 saat tek etkinlik
        d = date.fromisoformat(w)
        self.assertIn(f"DTSTART:{d:%Y%m%d}T070000Z", body)  # 10:00 İstanbul = 07:00 UTC
        self.assertIn(f"DTEND:{d:%Y%m%d}T090000Z", body)
        self.assertEqual(anon.get(f"/takvim/{token[:-1]}x.ics").status_code, 404)
        # Yenileyince eski link çalışmaz
        self.c.post("/ayarlar/takvim/link", data={"_csrf": self.t, "action": "yenile"})
        self.assertEqual(anon.get(f"/takvim/{token}.ics").status_code, 404)

        # İçe aktarma: tekrarlayan etkinlik, istisna, değiştirilmiş tekrar, tüm gün ve müsait etkinlikler
        nxt = date.fromisoformat(monday(1))
        tue = nxt + timedelta(days=1)
        ics_text = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:okul@x", f"DTSTART;TZID=Europe/Istanbul:{nxt:%Y%m%d}T130000",
            f"DTEND;TZID=Europe/Istanbul:{nxt:%Y%m%d}T150000", "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:Okul",
            f"EXDATE;TZID=Europe/Istanbul:{tue:%Y%m%d}T130000", "BEGIN:VALARM", "TRIGGER:-PT10M", "END:VALARM",
            "END:VEVENT",
            "BEGIN:VEVENT", "UID:okul@x", f"RECURRENCE-ID;TZID=Europe/Istanbul:{nxt + timedelta(days=2):%Y%m%d}T130000",
            f"DTSTART:{nxt + timedelta(days=2):%Y%m%d}T090000Z", f"DTEND:{nxt + timedelta(days=2):%Y%m%d}T100000Z",
            "SUMMARY:Okul (geç)", "END:VEVENT",
            "BEGIN:VEVENT", "UID:tumgun@x", f"DTSTART;VALUE=DATE:{nxt:%Y%m%d}", "SUMMARY:Doğum günü", "END:VEVENT",
            "BEGIN:VEVENT", "UID:musait@x", f"DTSTART:{nxt:%Y%m%d}T070000Z", f"DTEND:{nxt:%Y%m%d}T080000Z",
            "TRANSP:TRANSPARENT", "SUMMARY:Müsait", "END:VEVENT",
            "BEGIN:VEVENT", f"UID:ders-1@odemetakip", f"DTSTART:{nxt:%Y%m%d}T060000Z", f"DTEND:{nxt:%Y%m%d}T070000Z",
            "SUMMARY:Bizim ders", "END:VEVENT",
            "END:VCALENDAR"])
        from app import ics
        from app.db import get_db
        with self.app.app_context():
            summary = ics.sync_import(get_db(), text=ics_text)
            self.assertIn("eklendi", summary)
            rows = get_db().execute("SELECT day, start_min, label FROM busy_blocks WHERE source = 'ics' AND week_start = ? "
                                    "ORDER BY day, start_min", (nxt.isoformat(),)).fetchall()
        got = [(r["day"], r["start_min"], r["label"]) for r in rows]
        # Pazartesi 13-15 (2 blok), Salı istisna (yok), Çarşamba değiştirilmiş: 12:00-13:00 (09Z)
        self.assertEqual(got, [(0, 780, "Okul"), (0, 840, "Okul"), (2, 720, "Okul (geç)")])
        # Etkinlik kalkınca dolu saat de kalkar
        with self.app.app_context():
            ics.sync_import(get_db(), text="BEGIN:VCALENDAR\r\nEND:VCALENDAR")
            n = get_db().execute("SELECT COUNT(*) FROM busy_blocks WHERE source = 'ics'").fetchone()[0]
        self.assertEqual(n, 0)
        self.assertFalse(ics._check_url("http://calendar.google.com/x.ics"))
        self.assertFalse(ics._check_url("https://127.0.0.1/x.ics"))
        self.assertFalse(ics._check_url("https://localhost/x.ics"))
        self.assertTrue(ics._check_url("https://calendar.google.com/calendar/ical/a/private-b/basic.ics"))
        self.assertEqual(self.c.get("/ayarlar").status_code, 200)

    # ------------------------------------------------------------------ güvenlik
    def test_security_fixes(self):
        anon = self.app.test_client()
        html = anon.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        # Açık yönlendirme: sekme / ters bölü ile başka siteye gidilmez
        for bad in ("/%09/evil.com", "//evil.com", "/\\evil.com", "https://evil.com"):
            c = self.app.test_client()
            c.get("/giris")
            with c.session_transaction() as s:
                s["_csrf"] = "tok"
            r = c.post(f"/giris?next={bad}", data={"_csrf": "tok", "username": "enes", "password": "sifre1234"})
            self.assertEqual(r.status_code, 302)
            self.assertNotIn("evil", r.headers["Location"], bad)
        # Şifre değişince diğer cihazdaki oturum düşer, bu cihaz açık kalır
        other = self.app.test_client()
        self.login(other, "enes")
        self.assertEqual(other.get("/").status_code, 200)
        mine = self.app.test_client()
        tok = self.login(mine, "enes")
        mine.post("/ayarlar/sifre", data={"_csrf": tok, "current": "sifre1234", "new": "yenisifre99", "new2": "yenisifre99"})
        self.assertEqual(mine.get("/").status_code, 200)
        self.assertEqual(other.get("/").status_code, 302)
        # Kaba kuvvet: aynı kullanıcı adına çok deneme kilitlenir (başka hesapla başarılı giriş sıfırlamaz)
        for _ in range(6):
            anon.post("/giris", data={"_csrf": t, "username": "hedef", "password": "yanlis"})
        r = anon.post("/giris", data={"_csrf": t, "username": "hedef", "password": "yanlis"})
        self.assertEqual(r.status_code, 429)
        # Dosya: uzun adla uzantı oyunu HTML olarak sunulmaz
        with self.db() as conn:
            conn.execute("INSERT INTO payments(student_id, amount) VALUES (1, 100)")
            pid = conn.execute("SELECT MAX(id) FROM payments").fetchone()[0]
        evil = "A" * 195 + ".html.png"
        self.c.post(f"/odemeler/{pid}/dekont", data={"_csrf": self.t, "receipt": (io.BytesIO(b"<script>x</script>"), evil)},
                    content_type="multipart/form-data")
        r = self.c.get(f"/odemeler/{pid}/dekont")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/png")
        self.assertIn("sandbox", r.headers["Content-Security-Policy"])
        r.close()
        # Güvenlik başlıkları
        r = self.c.get("/")
        self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
        from app.files import display_name
        self.assertEqual(display_name("fatura.html.png", "x.png"), "fatura.html.png")
        self.assertEqual(display_name("a.html", "x.pdf"), "a.pdf")
        from app.utils import parse_money
        self.assertEqual(parse_money("nan", 5), 5)
        self.assertEqual(parse_money("inf", 5), 5)

    # ------------------------------------------------------------------ yükleme sınırı, portal kullanıcı adı
    def test_upload_limit_setting(self):
        from app import upload_limit_mb
        with self.app.app_context():
            self.assertEqual(upload_limit_mb(), 100)
        self.c.post("/ayarlar/yukleme", data={"_csrf": self.t, "upload_limit_mb": "500"})
        r = self.c.post("/ayarlar/yukleme", data={"_csrf": self.t, "upload_limit_mb": "1"})
        self.assertEqual(r.status_code, 302)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='upload_limit_mb'").fetchone()[0], "1")
        big = io.BytesIO(b"x" * (1024 * 1024 + 10))
        r = self.c.post("/dersler/yeni", data={"_csrf": self.t, "files": (big, "a.pdf")},
                        content_type="multipart/form-data")
        self.assertEqual(r.status_code, 413)
        self.assertIn("1 MB", r.get_data(as_text=True))
        self.c.post("/ayarlar/yukleme", data={"_csrf": self.t, "upload_limit_mb": "100"})

    def test_portal_username_rename(self):
        self.c.post("/veliler/1/portal", data={"_csrf": self.t, "username": "eski.ad"})
        with self.db() as conn:
            uid = conn.execute("SELECT id FROM portal_users WHERE username='eski.ad'").fetchone()[0]
        # Geçersiz ve alınmış adlar reddedilir
        self.c.post(f"/portal-hesap/{uid}/kullanici-adi", data={"_csrf": self.t, "username": "a"})
        self.c.post(f"/portal-hesap/{uid}/kullanici-adi", data={"_csrf": self.t, "username": "Enes"})
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT username FROM portal_users WHERE id=?", (uid,)).fetchone()[0], "eski.ad")
        r = self.c.post(f"/portal-hesap/{uid}/kullanici-adi", data={"_csrf": self.t, "username": "Yeni.Ad"})
        self.assertEqual(r.status_code, 302)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT username FROM portal_users WHERE id=?", (uid,)).fetchone()[0], "yeni.ad")
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action='Portal kullanıcı adı değişti'").fetchone())
        self.assertIn("yeni.ad", self.c.get("/veliler/1").get_data(as_text=True))
        self.c.post(f"/portal-hesap/{uid}/sil", data={"_csrf": self.t})


if __name__ == "__main__":
    unittest.main()
