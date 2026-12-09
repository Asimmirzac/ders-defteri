"""Tanıtım sunumu: slayt ayrıştırma, düzenleme (audit + CSRF), personel ve portal görünümü, kaçış."""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest


class PresentationTest(unittest.TestCase):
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
        conn.execute("INSERT INTO parents(id, name) VALUES (1, 'Demo Veli')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (1, 1, 'Demo Öğrenci')")
        conn.execute("INSERT INTO portal_users(username, password_hash, role, parent_id) VALUES ('demo.veli', ?, 'parent', 1)", (pw,))
        conn.execute("INSERT INTO portal_users(username, password_hash, role, student_id) VALUES ('demo.ogr', ?, 'student', 1)", (pw,))
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        with self.db() as conn:
            conn.execute("UPDATE settings SET value = '' WHERE key LIKE 'presentation_%'")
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
        return c, t

    def setting(self, key):
        with self.db() as conn:
            return conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()[0]

    # ------------------------------------------------------------------ biçim
    def test_parse_slides(self):
        from app.presentation import parse_slides
        slides = parse_slides("Giriş metni\n\n# Bir\n~ Etiket\n> Vurgu\n= 8+ | yıl\n= 150+ | öğrenci\nParagraf\n"
                              "## Kart A\n- madde\n## Kart B\nyazı\n\n# İki\n1. adım\n2. adım\n~ sonradan etiket değil")
        self.assertEqual(len(slides), 3)
        self.assertEqual(slides[0]["title"], "")
        self.assertEqual(slides[0]["parts"][0]["blocks"][0]["lines"], ["Giriş metni"])
        one = slides[1]
        self.assertEqual((one["title"], one["kicker"]), ("Bir", "Etiket"))
        self.assertEqual([p["type"] for p in one["parts"]], ["quote", "stats", "blocks", "cards"])
        self.assertEqual(one["parts"][1]["items"], [{"value": "8+", "label": "yıl"}, {"value": "150+", "label": "öğrenci"}])
        cards = one["parts"][3]["items"]
        self.assertEqual([c["title"] for c in cards], ["Kart A", "Kart B"])
        self.assertEqual(cards[0]["blocks"][0]["items"], ["madde"])
        two = slides[2]
        self.assertEqual(two["kicker"], "")
        self.assertEqual(two["parts"][0]["blocks"][0]["items"], ["adım", "adım"])

    def test_default_content(self):
        from app.presentation import DEFAULT_TEXT, parse_slides
        slides = parse_slides(DEFAULT_TEXT)
        self.assertGreaterEqual(len(slides), 8)
        self.assertEqual(slides[0]["title"], "Enes Kayar")
        self.assertEqual(slides[-1]["title"], "İletişim")
        self.assertIn("Öğrencimiz · Matematik Olimpiyatı", DEFAULT_TEXT)

    # ------------------------------------------------------------------ erişim
    def test_pages_require_login(self):
        c = self.app.test_client()
        for url in ("/sunum", "/ayarlar/sunum", "/portal/sunum"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/giris", r.headers["Location"])
        pc, _ = self.login("demo.veli")
        for url in ("/sunum", "/ayarlar/sunum"):  # portal kullanıcısı personel sayfalarına giremez
            r = pc.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/giris", r.headers["Location"])

    def test_save_requires_csrf(self):
        c, _ = self.login("asim")
        r = c.post("/ayarlar/sunum", data={"presentation_title": "Saldırı"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.setting("presentation_title"), "")

    # ------------------------------------------------------------------ kaydetme + audit
    def test_save_reset_and_audit(self):
        from app.presentation import DEFAULT_TEXT
        c, t = self.login("asim")
        html = c.get("/ayarlar/sunum").get_data(as_text=True)
        self.assertIn("Tanıtım sunumu", html)
        self.assertIn("Önce eksiği bulalım.", html)
        html = c.get("/sunum").get_data(as_text=True)
        self.assertIn("Altın madalya", html)
        self.assertIn("https://portal.eneskayar.com", html)  # {portal_adresi} değişti
        self.assertNotIn("{portal_adresi}", html)

        # Varsayılanla aynı metin kaydedilmez
        r = c.post("/ayarlar/sunum", data={"_csrf": t, "presentation_text": DEFAULT_TEXT.replace("\n", "\r\n")})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.setting("presentation_text"), "")

        r = c.post("/ayarlar/sunum", data={"_csrf": t, "presentation_title": "Yeni Sunum",
                                           "presentation_text": "# Kapak\n> Merhaba\n\n# Son\n- {portal_adresi}"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.setting("presentation_title"), "Yeni Sunum")
        with self.db() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE action = 'Tanıtım sunumu güncellendi' "
                               "ORDER BY id DESC").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("Slaytlar", row["detail"])
        self.assertEqual(row["username"], "Asım")
        html = c.get("/sunum").get_data(as_text=True)
        self.assertIn("<title>Yeni Sunum</title>", html)
        self.assertIn("Merhaba", html)
        self.assertNotIn("Altın madalya", html)
        self.assertEqual(html.count('class="slide'), 2)

        r = c.post("/ayarlar/sunum/varsayilan", data={"_csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.setting("presentation_text"), "")
        with self.db() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action = "
                                         "'Tanıtım sunumu varsayılana döndürüldü'").fetchone())
        self.assertIn("Altın madalya", c.get("/sunum").get_data(as_text=True))

    def test_html_is_escaped(self):
        c, t = self.login("asim")
        evil = "<script>alert(1)</script>"
        c.post("/ayarlar/sunum", data={"_csrf": t, "presentation_title": evil,
                                       "presentation_text": f"# {evil}\n> <img src=x onerror=alert(1)>\n= <b>1</b> | x"})
        for page in (c.get("/sunum").get_data(as_text=True), c.get("/ayarlar/sunum").get_data(as_text=True)):
            self.assertNotIn(evil, page)
            self.assertNotIn("<img src=x", page)
            self.assertIn("&lt;script&gt;", page)
        c.post("/ayarlar/sunum/portal", data={"_csrf": t, "presentation_portal": "1"})
        pc, _ = self.login("demo.ogr")
        html = pc.get("/portal/sunum").get_data(as_text=True)
        self.assertNotIn(evil, html)
        self.assertIn("&lt;img src=x", html)

    # ------------------------------------------------------------------ portal
    def test_portal_presentation_hidden_by_default(self):
        for user in ("demo.veli", "demo.ogr"):
            pc, _ = self.login(user)
            self.assertEqual(pc.get("/portal/sunum").status_code, 404, user)
            self.assertNotIn("/portal/sunum", pc.get("/portal/").get_data(as_text=True))
        c, _ = self.login("asim")
        self.assertEqual(c.get("/sunum").status_code, 200)  # personel görür

    def test_portal_presentation(self):
        c, t = self.login("asim")
        c.post("/ayarlar/sunum/portal", data={"_csrf": t, "presentation_portal": "1"})
        self.assertEqual(self.setting("presentation_portal"), "1")
        with self.db() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action = "
                                         "'Tanıtım sunumu portal görünürlüğü'").fetchone())
        for user in ("demo.veli", "demo.ogr"):
            pc, _ = self.login(user)
            r = pc.get("/portal/sunum")
            self.assertEqual(r.status_code, 200, user)
            html = r.get_data(as_text=True)
            self.assertIn("Enes Kayar", html)
            self.assertIn('href="/portal/"', html)   # geri bağlantısı portala
            self.assertNotIn("/ayarlar/sunum", html)  # düzenleme bağlantısı yok
            self.assertIn("/portal/sunum", pc.get("/portal/").get_data(as_text=True))  # menüde


if __name__ == "__main__":
    unittest.main()
