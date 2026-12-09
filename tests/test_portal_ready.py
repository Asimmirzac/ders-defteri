"""Portal tanıtıma hazırlık: gizlilik (IDOR), boş durumlar, ilk giriş deneyimi, hata sayfaları."""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class PortalReadyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = cls.tmp
        os.environ["SECRET_KEY"] = "test-key"
        os.environ["COOKIE_SECURE"] = "0"
        os.environ.pop("PORTAL_HOST", None)
        from app import create_app
        from werkzeug.security import generate_password_hash as h
        cls.app = create_app()
        today = date.today()
        cls.today = today
        past = (today - timedelta(days=2)).isoformat()
        future = (today + timedelta(days=3)).isoformat()
        monday = today - timedelta(days=today.weekday())
        conn = sqlite3.connect(cls.app.config["DATABASE"])
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES ('asim', 'Asım', ?)", (h("sifre1234"),))
        conn.execute("INSERT INTO parents(id, name, notes) VALUES (1, 'Ayşe Demir', 'VELI-IC-NOT')")
        conn.execute("INSERT INTO students(id, parent_id, name, notes) VALUES (1, 1, 'Mehmet', 'OGR-IC-NOT')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (2, 1, 'Zeynep')")
        conn.execute("INSERT INTO parents(id, name) VALUES (2, 'Başka Veli')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (3, 2, 'Can')")
        conn.execute("INSERT INTO parents(id, name) VALUES (3, 'Boş Veli')")
        conn.execute("INSERT INTO parents(id, name, active) VALUES (4, 'Pasif Veli', 0)")
        P = """INSERT INTO payments(id, student_id, description, online_count, amount, due_date, status, paid_at,
                                    paid_amount, notes, commission_amount, carry_in) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"""
        conn.execute(P, (1, 1, 'Kasım dersleri', 2, 2375, future, 'pending', None, None, 'ODEME-IC-NOT', 0, 375))
        conn.execute(P, (2, 1, 'Eylül dersleri', 3, 3000, None, 'paid', past, 2625, '', 525, 0))
        conn.execute(P, (3, 3, 'BASKA-AILE-ODEME', 1, 777, None, 'pending', None, None, '', 0, 0))
        L = """INSERT INTO lessons(id, student_id, lesson_date, start_min, topic, homework, private_note)
               VALUES (?,?,?,?,?,?,?)"""
        conn.execute(L, (1, 1, past, 600, 'Türev konusu', 'Sayfa 45', 'GIZLI-OZEL-NOT'))
        conn.execute(L, (2, 3, past, 600, 'BASKA-AILE-KONU', '', ''))
        conn.execute(L, (3, 1, future, 600, 'GELECEK-KONU', '', ''))
        conn.execute(L, (4, 2, past, 660, 'Zeynep konusu', '', ''))
        files = os.path.join(cls.app.config["UPLOAD_DIR"], "lessons")
        os.makedirs(files, exist_ok=True)
        for fid, lid in ((1, 1), (2, 2), (3, 3)):
            with open(os.path.join(files, f"f{fid}.pdf"), "wb") as f:
                f.write(PDF)
            conn.execute("INSERT INTO lesson_files(id, lesson_id, path, name) VALUES (?, ?, ?, ?)",
                         (fid, lid, f"lessons/f{fid}.pdf", f"dosya{fid}.pdf"))
        conn.execute("INSERT INTO schedule_slots(student_id, week_start, day, start_min, note) VALUES (1, ?, ?, 1020, 'SLOT-IC-NOT')",
                     (monday.isoformat(), today.weekday()))
        conn.execute("INSERT INTO schedule_slots(student_id, week_start, day, start_min) VALUES (3, ?, ?, 1080)",
                     (monday.isoformat(), today.weekday()))
        conn.execute("INSERT INTO notes(body, student_id) VALUES ('NOT-GIZLI', 1)")
        U = "INSERT INTO portal_users(id, username, password_hash, role, parent_id, student_id, active) VALUES (?,?,?,?,?,?,?)"
        conn.execute(U, (1, 'ayse', h('velisifre1'), 'parent', 1, None, 1))
        conn.execute(U, (2, 'mehmet', h('ogrsifre12'), 'student', None, 1, 1))
        conn.execute(U, (3, 'bos.veli', h('bossifre12'), 'parent', 3, None, 1))
        conn.execute(U, (4, 'pasif.veli', h('pasifsifre1'), 'parent', 4, None, 1))
        conn.execute(U, (5, 'kapali', h('kapalisifre1'), 'parent', 2, None, 0))
        conn.execute("UPDATE portal_users SET onboarded_at = '2026-01-01 10:00'")  # tanıtım turu test_onboarding.py'de
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ------------------------------------------------------------ yardımcılar
    def login(self, username, password):
        c = self.app.test_client()
        html = c.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        r = c.post("/giris", data={"_csrf": t, "username": username, "password": password})
        return c, r

    def token(self, c, path="/portal/"):
        return re.search(r'name="csrf-token" content="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)

    def db(self):
        conn = sqlite3.connect(self.app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ gizlilik
    def test_parent_sees_only_own_data(self):
        c, r = self.login("ayse", "velisifre1")
        self.assertEqual(r.headers["Location"], "/portal/")
        pages = "".join(c.get(p).get_data(as_text=True) for p in
                        ("/portal/", "/portal/program", "/portal/dersler", "/portal/odemeler", "/portal/sifre"))
        for secret in ("GIZLI-OZEL-NOT", "VELI-IC-NOT", "OGR-IC-NOT", "ODEME-IC-NOT", "SLOT-IC-NOT", "NOT-GIZLI",
                       "BASKA-AILE", "GELECEK-KONU", "Can", "omisyon", "525"):
            self.assertNotIn(secret, pages, secret)
        self.assertIn("Türev konusu", pages)
        self.assertIn("Zeynep konusu", pages)

    def status(self, c, path):
        r = c.get(path)
        r.close()
        return r.status_code

    def test_file_idor(self):
        c, _ = self.login("ayse", "velisifre1")
        self.assertEqual(self.status(c, "/portal/dosya/1"), 200)   # kendi çocuğunun geçmiş dersi
        self.assertEqual(self.status(c, "/portal/dosya/2"), 404)   # başka aile
        self.assertEqual(self.status(c, "/portal/dosya/3"), 404)   # gelecek ders (listede yok)
        self.assertEqual(self.status(c, "/portal/dosya/999"), 404)
        sc, _ = self.login("mehmet", "ogrsifre12")
        self.assertEqual(self.status(sc, "/portal/dosya/1"), 200)
        self.assertEqual(self.status(sc, "/portal/dosya/2"), 404)

    def test_student_filter_param_cannot_reach_other_family(self):
        c, _ = self.login("ayse", "velisifre1")
        html = c.get("/portal/dersler?ogrenci=3").get_data(as_text=True)
        self.assertNotIn("BASKA-AILE-KONU", html)
        self.assertIn('class="active">Hepsi', html)  # geçersiz seçim "Hepsi"ye döner
        sc, _ = self.login("mehmet", "ogrsifre12")
        html = sc.get("/portal/dersler?ogrenci=2").get_data(as_text=True)  # kardeşi
        self.assertNotIn("Zeynep konusu", html)
        self.assertIn("Türev konusu", html)

    def test_student_has_no_payments(self):
        sc, _ = self.login("mehmet", "ogrsifre12")
        home = sc.get("/portal/").get_data(as_text=True)
        self.assertNotIn("Bekleyen ödeme", home)
        self.assertNotIn("/portal/odemeler", home)
        self.assertEqual(sc.get("/portal/odemeler").status_code, 404)

    def test_portal_pages_not_cached(self):
        c, _ = self.login("ayse", "velisifre1")
        for p in ("/portal/", "/portal/odemeler", "/portal/dersler", "/portal/program"):
            self.assertIn("no-store", c.get(p).headers.get("Cache-Control", ""), p)

    # ------------------------------------------------------------ sayfalar ve boş durumlar
    def test_payments_explain_balance_moves(self):
        c, _ = self.login("ayse", "velisifre1")
        html = c.get("/portal/odemeler").get_data(as_text=True)
        self.assertIn("Önceki bakiyeden kalan 375 ₺ bu tutara eklendi", html)
        self.assertIn("Kalan 375 ₺ sonraki ödemeye aktarıldı", html)
        self.assertIn("Son ödeme günü:", html)
        self.assertIn("Kısmi ödendi", html)
        home = c.get("/portal/").get_data(as_text=True)
        self.assertIn("1 ödeme", home)
        self.assertNotIn("kayıt</div>", home)
        self.assertIn("Bugün", home)

    def test_empty_parent(self):
        c, _ = self.login("bos.veli", "bossifre12")
        home = c.get("/portal/").get_data(as_text=True)
        self.assertIn("Henüz size bağlı bir öğrenci kaydı yok", home)
        self.assertNotIn(">  için", home)
        self.assertIn("Bekleyen ödemeniz yok", home)
        self.assertIn("Bu hafta kalan ders yok", home)
        self.assertIn("Henüz ödeme kaydı yok", c.get("/portal/odemeler").get_data(as_text=True))
        self.assertIn("Bu hafta için planlanmış ders yok", c.get("/portal/program").get_data(as_text=True))

    def test_program_extreme_week_no_500(self):
        c, _ = self.login("ayse", "velisifre1")
        for w in ("0001-01-01", "9999-12-31", "abc", "2026-02-30"):
            self.assertEqual(c.get(f"/portal/program?hafta={w}").status_code, 200, w)

    def test_error_page_is_portal_styled(self):
        c, _ = self.login("ayse", "velisifre1")
        r = c.get("/portal/dosya/999")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 404)
        self.assertIn("Sayfa bulunamadı", html)
        self.assertIn("Ders Portalı", html)
        self.assertNotIn("Komisyon", html)  # yönetim menüsü yok
        # Personel hâlâ yönetim hata sayfasını görür
        staff, _ = self.login("asim", "sifre1234")
        self.assertIn("Ana sayfaya dön", staff.get("/odemeler/99999").get_data(as_text=True))

    # ------------------------------------------------------------ giriş / çıkış / şifre
    def test_closed_accounts_get_clear_message(self):
        for user, pw in (("kapali", "kapalisifre1"), ("pasif.veli", "pasifsifre1")):
            c, r = self.login(user, pw)
            self.assertEqual(r.status_code, 403, user)
            self.assertIn("Hesabınız şu anda kapalı", r.get_data(as_text=True))
        # Yanlış şifrede hesabın kapalı olduğu söylenmez
        _, r = self.login("kapali", "yanlis-sifre")
        self.assertIn("Kullanıcı adı veya şifre hatalı", r.get_data(as_text=True))
        self.assertNotIn("kapalı", r.get_data(as_text=True))
        with self.db() as conn:
            logins = conn.execute("SELECT detail FROM audit_log WHERE action = 'Portala giriş yapıldı'").fetchall()
        self.assertFalse(any(d[0].startswith(("kapali", "pasif.veli")) for d in logins))

    def test_wrong_password_keeps_username(self):
        _, r = self.login("ayse", "yanlis")
        html = r.get_data(as_text=True)
        self.assertIn('value="ayse"', html)
        self.assertIn("Şifreyi göster", html)

    def test_stale_login_form_redirects_back(self):
        c = self.app.test_client()
        r = c.post("/giris", data={"username": "ayse", "password": "velisifre1"})  # CSRF yok / süresi dolmuş
        self.assertEqual(r.status_code, 400)  # istek reddedilir ama çıplak hata yerine giriş formu gelir
        html = r.get_data(as_text=True)
        self.assertIn("Sayfanın süresi doldu", html)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        r = c.post("/giris", data={"_csrf": t, "username": "ayse", "password": "velisifre1"})
        self.assertEqual(r.headers["Location"], "/portal/")  # yeni formla hemen girebilir

    def test_session_drop_and_logout_messages(self):
        with self.db() as conn:
            from werkzeug.security import generate_password_hash
            conn.execute("INSERT INTO portal_users(id, username, password_hash, role, parent_id) VALUES (20, 'gecici', ?, 'parent', 1)",
                         (generate_password_hash("gecicisifre1"),))
        c, _ = self.login("gecici", "gecicisifre1")
        t = self.token(c)
        r = c.post("/portal/cikis", data={"_csrf": t}, follow_redirects=True)
        self.assertIn("Çıkış yaptınız", r.get_data(as_text=True))
        self.assertIn("/giris", c.get("/portal/").headers["Location"])
        # Hesap kapatılınca açık oturum düşer ve sebebi söylenir
        c, _ = self.login("gecici", "gecicisifre1")
        with self.db() as conn:
            conn.execute("UPDATE portal_users SET active = 0 WHERE id = 20")
        r = c.get("/portal/", follow_redirects=True)
        self.assertIn("Oturumunuz kapandı", r.get_data(as_text=True))

    def test_password_change_rules(self):
        with self.db() as conn:
            from werkzeug.security import generate_password_hash
            conn.execute("INSERT INTO portal_users(id, username, password_hash, role, student_id) VALUES (21, 'sifreci', ?, 'student', 2)",
                         (generate_password_hash("eskisifre1"),))
        c, _ = self.login("sifreci", "eskisifre1")
        t = self.token(c)
        r = c.post("/portal/sifre", data={"_csrf": t, "current": "eskisifre1", "new": "eskisifre1", "new2": "eskisifre1"})
        self.assertIn("aynı olamaz", r.get_data(as_text=True))
        r = c.post("/portal/sifre", data={"_csrf": t, "current": "eskisifre1", "new": "yenisifre22", "new2": "yenisifre22"})
        self.assertEqual(r.status_code, 302)
        with self.db() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM audit_log WHERE action = 'Portal şifresi değiştirildi'").fetchone())

    def test_credential_message_mentions_password_change(self):
        staff, _ = self.login("asim", "sifre1234")
        t = re.search(r'name="csrf-token" content="([^"]+)"', staff.get("/").get_data(as_text=True)).group(1)
        r = staff.post("/veliler/2/portal", data={"_csrf": t, "student_id": 3})
        self.assertEqual(r.status_code, 302)
        html = staff.get("/veliler/2").get_data(as_text=True)
        self.assertIn("bölümünden şifrenizi değiştirebilirsiniz", html)
        self.assertNotIn("ve ödemeleri", html)  # öğrenci mesajında ödeme yazmaz


if __name__ == "__main__":
    unittest.main()
