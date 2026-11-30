"""Tanıtım broşürü: Ayarlar'dan düzenleme (audit + CSRF), yazdırılabilir personel sayfası, portal "Nasıl kullanılır?"."""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest


class BrochureTest(unittest.TestCase):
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
            conn.execute("UPDATE settings SET value = '' WHERE key LIKE 'brochure_%'")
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
    def test_parse_blocks(self):
        from app.brochure import parse
        blocks = parse("## Giriş\n1. Bir\n2) İki\n\nParagraf\nikinci satır\n- madde\n• madde 2")
        self.assertEqual([b["type"] for b in blocks], ["h", "ol", "p", "ul"])
        self.assertEqual(blocks[1]["items"], ["Bir", "İki"])
        self.assertEqual(blocks[2]["lines"], ["Paragraf", "ikinci satır"])
        self.assertEqual(blocks[3]["items"], ["madde", "madde 2"])

    # ------------------------------------------------------------------ erişim
    def test_staff_pages_require_login(self):
        c = self.app.test_client()
        for url in ("/brosur", "/brosur?kime=veli", "/ayarlar/brosur"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/giris", r.headers["Location"])
        # Portal kullanıcısı da personel broşür sayfalarına giremez
        pc, _ = self.login("demo.veli")
        for url in ("/brosur", "/ayarlar/brosur"):
            r = pc.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/giris", r.headers["Location"])
        # Portal sayfası da girişsiz açılmaz
        r = c.get("/portal/nasil-kullanilir")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/giris", r.headers["Location"])

    def test_save_requires_csrf(self):
        c, _ = self.login("asim")
        r = c.post("/ayarlar/brosur", data={"brochure_title": "Saldırı"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.setting("brochure_title"), "")

    # ------------------------------------------------------------------ kaydetme + audit
    def test_save_reset_and_audit(self):
        from app.brochure import DEFAULTS
        c, t = self.login("asim")
        html = c.get("/ayarlar/brosur").get_data(as_text=True)
        self.assertIn("Tanıtım broşürü", html)
        self.assertIn("Ders Portalı Kullanım Kılavuzu", html)  # varsayılan metin formda
        r = c.post("/ayarlar/brosur", data={
            "_csrf": t, "brochure_title": "Yeni Kılavuz",
            "brochure_parent": "## Adımlar\r\n1. {portal_adresi} adresini açın\r\n",
            "brochure_student": DEFAULTS["brochure_student"],  # varsayılanla aynı: boş kalır
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.setting("brochure_title"), "Yeni Kılavuz")
        self.assertEqual(self.setting("brochure_parent"), "## Adımlar\n1. {portal_adresi} adresini açın")
        self.assertEqual(self.setting("brochure_student"), "")
        with self.db() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE action = 'Tanıtım broşürü güncellendi' "
                               "ORDER BY id DESC").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("Başlık", row["detail"])
        self.assertIn("Veli nasıl kullanır?", row["detail"])
        self.assertNotIn("Öğrenci", row["detail"])
        self.assertEqual(row["username"], "Asım")

        html = c.get("/brosur").get_data(as_text=True)
        self.assertIn("Yeni Kılavuz", html)
        self.assertIn("https://portal.eneskayar.com adresini açın", html)  # yer tutucu değişti
        self.assertIn("Öğrenci hesabı nasıl kullanılır?", html)
        self.assertIn("Kullanıcı adı", html)  # elle doldurulacak boşluk
        self.assertNotIn("sifre1234", html)
        only = c.get("/brosur?kime=veli").get_data(as_text=True)
        self.assertIn("Veli hesabı nasıl kullanılır?", only)
        self.assertNotIn("Öğrenci hesabı nasıl kullanılır?", only)
        self.assertIn("Öğrenci hesabı nasıl kullanılır?", c.get("/brosur?kime=ogrenci").get_data(as_text=True))
        self.assertNotIn('class="v"', c.get("/brosur?bosluk=0").get_data(as_text=True))

        # Alanı boşaltmak o alanı varsayılana döndürür
        c.post("/ayarlar/brosur", data={"_csrf": t, "brochure_title": ""})
        self.assertEqual(self.setting("brochure_title"), "")
        # Tümünü varsayılana döndür
        r = c.post("/ayarlar/brosur/varsayilan", data={"_csrf": t})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.setting("brochure_parent"), "")
        with self.db() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action = "
                                         "'Tanıtım broşürü varsayılana döndürüldü'").fetchone())
        self.assertIn("Ders Portalı Kullanım Kılavuzu", c.get("/brosur").get_data(as_text=True))

    def test_html_is_escaped(self):
        c, t = self.login("asim")
        evil = "<script>alert(1)</script>"
        c.post("/ayarlar/brosur", data={"_csrf": t, "brochure_title": evil,
                                       "brochure_parent": "- <img src=x onerror=alert(1)>",
                                       "brochure_footer": "{portal_adresi} {0} {x}"})  # format() kullanılmaz
        for page in (c.get("/brosur").get_data(as_text=True), c.get("/ayarlar/brosur").get_data(as_text=True)):
            self.assertNotIn(evil, page)
            self.assertNotIn("<img src=x", page)
            self.assertIn("&lt;script&gt;", page)
        self.assertIn("https://portal.eneskayar.com {0} {x}", c.get("/brosur").get_data(as_text=True))
        pc, _ = self.login("demo.veli")
        html = pc.get("/portal/nasil-kullanilir").get_data(as_text=True)
        self.assertNotIn(evil, html)
        self.assertIn("&lt;img src=x", html)

    # ------------------------------------------------------------------ portal
    def test_portal_guide_by_role(self):
        pc, _ = self.login("demo.veli")
        r = pc.get("/portal/nasil-kullanilir")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Nasıl kullanılır?", html)  # menü bağlantısı + başlık
        main = html.split('id="diger-hesap"', 1)[0]
        self.assertIn("Veli hesabı nasıl kullanılır?", main)
        self.assertIn("Ödemeler:", main)
        self.assertNotIn("Öğrenci hesabı nasıl kullanılır?", main)
        self.assertIn("/portal/nasil-kullanilir", pc.get("/portal/").get_data(as_text=True))

        sc, _ = self.login("demo.ogr")
        html = sc.get("/portal/nasil-kullanilir").get_data(as_text=True)
        main = html.split('id="diger-hesap"', 1)[0]
        self.assertIn("Öğrenci hesabı nasıl kullanılır?", main)
        self.assertNotIn("Veli hesabı nasıl kullanılır?", main)
        self.assertIn("Veli hesabı nasıl kullanılır?", html)  # diğer bölüm kapalı <details> içinde


if __name__ == "__main__":
    unittest.main()
