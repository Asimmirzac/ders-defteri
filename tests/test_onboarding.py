"""Portal tanıtım turu: ilk girişte yönlendirme, örnek veri (gerçek veri sızmaz), bitirme + audit, personel önizleme/düzenleme."""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest


class OnboardingTest(unittest.TestCase):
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
        pw = generate_password_hash("sifre1234")
        conn = sqlite3.connect(cls.app.config["DATABASE"])
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES ('asim', 'Asım', ?)", (pw,))
        conn.execute("INSERT INTO parents(id, name) VALUES (1, 'Gerçek Veli')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (1, 1, 'GERCEK-OGRENCI')")
        conn.execute("INSERT INTO payments(student_id, amount, status) VALUES (1, 98765, 'pending')")
        conn.execute("INSERT INTO portal_users(id, username, password_hash, role, parent_id) VALUES (1, 'veli1', ?, 'parent', 1)", (pw,))
        conn.execute("INSERT INTO portal_users(id, username, password_hash, role, student_id) VALUES (2, 'ogr1', ?, 'student', 1)", (pw,))
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        with self.db() as conn:
            conn.execute("UPDATE portal_users SET onboarded_at = NULL")
            conn.execute("UPDATE settings SET value = '' WHERE key LIKE 'onboarding_%'")
            conn.commit()

    def db(self):
        conn = sqlite3.connect(self.app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        return conn

    def login(self, username):
        c = self.app.test_client()
        html = c.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        r = c.post("/giris", data={"_csrf": t, "username": username, "password": "sifre1234"})
        self.assertEqual(r.status_code, 302)
        return c, t, r

    def onboarded(self, uid):
        with self.db() as conn:
            return conn.execute("SELECT onboarded_at FROM portal_users WHERE id = ?", (uid,)).fetchone()[0]

    # ------------------------------------------------------------------ portal
    def test_first_login_tour_and_finish(self):
        c, t, r = self.login("veli1")
        self.assertEqual(r.headers["Location"], "/portal/tanitim-turu")
        html = c.get("/portal/tanitim-turu").get_data(as_text=True)
        self.assertIn("Ders portalına hoş geldiniz", html)
        self.assertIn("Örnek görünüm", html)
        self.assertIn("Deniz", html)                      # uydurma öğrenci
        self.assertIn("Tahta kaydı – Türev.pdf", html)
        self.assertIn('data-step="payments"', html)       # veli ödemeler adımını görür
        self.assertNotIn("GERCEK-OGRENCI", html)          # gerçek veri turda yok
        self.assertNotIn("98.765", html)
        self.assertNotIn('class="portal-nav"', html)      # turda menü gizli
        # CSRF'siz bitirilemez
        self.assertEqual(c.post("/portal/tanitim-turu/tamam").status_code, 400)
        self.assertIsNone(self.onboarded(1))
        r = c.post("/portal/tanitim-turu/tamam", data={"_csrf": t})
        self.assertEqual(r.headers["Location"], "/portal/")
        self.assertIsNotNone(self.onboarded(1))
        with self.db() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE action = 'Portal tanıtım turu tamamlandı'").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("Portal:", row["username"])
        # Sonraki girişte doğrudan portala; tur "Nasıl kullanılır?"dan yeniden açılabilir
        c2, _, r = self.login("veli1")
        self.assertEqual(r.headers["Location"], "/portal/")
        self.assertIn("/portal/tanitim-turu", c2.get("/portal/nasil-kullanilir").get_data(as_text=True))
        self.assertEqual(c2.get("/portal/tanitim-turu").status_code, 200)

    def test_student_tour_and_password_shortcut(self):
        c, t, r = self.login("ogr1")
        self.assertEqual(r.headers["Location"], "/portal/tanitim-turu")
        html = c.get("/portal/tanitim-turu").get_data(as_text=True)
        self.assertNotIn('data-step="payments"', html)    # öğrenci ödeme görmez
        self.assertNotIn("Bekleyen ödeme", html)
        r = c.post("/portal/tanitim-turu/tamam", data={"_csrf": t, "sonra": "sifre"})
        self.assertEqual(r.headers["Location"], "/portal/sifre")
        self.assertIsNotNone(self.onboarded(2))

    def test_tour_requires_login(self):
        anon = self.app.test_client()
        for url in ("/portal/tanitim-turu", "/tanitim-turu", "/ayarlar/tanitim-turu"):
            r = anon.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/giris", r.headers["Location"])
        pc, _, _ = self.login("veli1")  # portal kullanıcısı personel önizlemesine giremez
        self.assertIn("/giris", pc.get("/ayarlar/tanitim-turu").headers["Location"])

    # ------------------------------------------------------------------ personel
    def test_staff_edit_preview_and_replay(self):
        from app.onboarding import DEFAULTS
        c, t, _ = self.login("asim")
        self.assertIn("Portal tanıtım turu", c.get("/ayarlar/tanitim-turu").get_data(as_text=True))
        self.assertIn('data-step="payments"', c.get("/tanitim-turu?kime=veli").get_data(as_text=True))
        self.assertNotIn('data-step="payments"', c.get("/tanitim-turu?kime=ogrenci").get_data(as_text=True))
        evil = "<script>alert(1)</script>"
        r = c.post("/ayarlar/tanitim-turu", data={"_csrf": t, "onboarding_welcome_title": "Selam " + evil,
                                                  "onboarding_program_text": DEFAULTS["onboarding_program_text"],
                                                  "onboarding_finish_text": "- Adres: {portal_adresi}"})
        self.assertEqual(r.status_code, 302)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key = 'onboarding_program_text'").fetchone()[0], "")
            row = conn.execute("SELECT detail FROM audit_log WHERE action = 'Portal tanıtım turu güncellendi'").fetchone()
        self.assertIn("Karşılama", row["detail"])
        self.assertIn("Son adım", row["detail"])
        self.assertNotIn("Ders programı", row["detail"])
        html = c.get("/tanitim-turu").get_data(as_text=True)
        self.assertNotIn(evil, html)
        self.assertIn("Selam &lt;script&gt;", html)
        self.assertIn("Adres: https://portal.eneskayar.com", html)
        r = c.post("/ayarlar/tanitim-turu/varsayilan", data={"_csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertIn("Ders portalına hoş geldiniz", c.get("/tanitim-turu").get_data(as_text=True))

        # Veli sayfası: durum + yeniden göster
        with self.db() as conn:
            conn.execute("UPDATE portal_users SET onboarded_at = '2026-12-01 10:00' WHERE id = 1")
            conn.commit()
        html = c.get("/veliler/1").get_data(as_text=True)
        self.assertIn("tanıtım turu: izlendi", html)
        r = c.post("/portal-hesap/1/tur", data={"_csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.onboarded(1))
        with self.db() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action = 'Portal tanıtım turu yeniden açıldı'").fetchone())
        _, _, r = self.login("veli1")
        self.assertEqual(r.headers["Location"], "/portal/tanitim-turu")

    def test_migration_marks_existing_users(self):
        from app.db import _migrate
        conn = sqlite3.connect(":memory:")
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "schema.sql"), encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.execute("ALTER TABLE portal_users DROP COLUMN onboarded_at")
        conn.execute("INSERT INTO portal_users(username, password_hash, role, last_login) VALUES ('eski', 'x', 'parent', '2026-11-01 09:00')")
        conn.execute("INSERT INTO portal_users(username, password_hash, role) VALUES ('yeni', 'x', 'parent')")
        _migrate(conn)
        rows = dict(conn.execute("SELECT username, onboarded_at FROM portal_users").fetchall())
        self.assertEqual(rows, {"eski": "2026-11-01 09:00", "yeni": None})


if __name__ == "__main__":
    unittest.main()
