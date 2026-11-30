"""Ders dosyaları: görüntüleme (satır içi), silme ve sıralama; portalda sıranın yansıması ve erişim sınırı."""
import io
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class LessonFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = cls.tmp
        os.environ["SECRET_KEY"] = "test-key"
        os.environ["COOKIE_SECURE"] = "0"
        os.environ.pop("PORTAL_HOST", None)
        from app import create_app
        from werkzeug.security import generate_password_hash
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        conn = sqlite3.connect(cls.app.config["DATABASE"])
        conn.execute("INSERT INTO users(username, full_name, password_hash) VALUES ('asim', 'Asım', ?)",
                     (generate_password_hash("sifre1234"),))
        conn.execute("INSERT INTO parents(id, name) VALUES (1, 'Demo Veli')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (1, 1, 'Demo Öğrenci')")
        conn.execute("INSERT INTO parents(id, name) VALUES (2, 'Başka Veli')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (2, 2, 'Başka Öğrenci')")
        for uname, pid in (("veli1", 1), ("veli2", 2)):
            conn.execute("INSERT INTO portal_users(username, password_hash, role, parent_id) VALUES (?, ?, 'parent', ?)",
                         (uname, generate_password_hash("portal1234"), pid))
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ------------------------------------------------------------ yardımcılar
    def setUp(self):
        self.c = self.app.test_client()
        html = self.c.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        self.c.post("/giris", data={"_csrf": t, "username": "asim", "password": "sifre1234"})
        self.t = re.search(r'name="csrf-token" content="([^"]+)"', self.c.get("/").get_data(as_text=True)).group(1)

    def db(self):
        conn = sqlite3.connect(self.app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        return conn

    def new_lesson(self, student_id, files, lesson_date="2026-11-02"):
        r = self.c.post("/dersler/yeni", data={"_csrf": self.t, "student_id": student_id, "lesson_date": lesson_date,
                                               "topic": "Türev", "files": files},
                        content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        return int(r.headers["Location"].rstrip("/").split("/")[-1])

    def file_ids(self, lid):
        with self.db() as conn:
            return [r["id"] for r in conn.execute(
                "SELECT id FROM lesson_files WHERE lesson_id = ? ORDER BY sort_order, id", (lid,))]

    def reorder(self, lid, ids):
        return self.c.post(f"/dersler/{lid}/dosya-sirasi", json={"ids": ids}, headers={"X-CSRF-Token": self.t})

    def portal(self, username):
        c = self.app.test_client()
        html = c.get("/giris").get_data(as_text=True)
        t = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        r = c.post("/giris", data={"_csrf": t, "username": username, "password": "portal1234"})
        self.assertIn("/portal", r.headers["Location"])
        return c

    # ------------------------------------------------------------ testler
    def test_upload_order_and_reorder_persists(self):
        lid = self.new_lesson(1, [(io.BytesIO(PDF), "a.pdf"), (io.BytesIO(PNG), "b.png"), (io.BytesIO(PDF), "c.pdf")])
        a, b, c = self.file_ids(lid)
        # Yeni yüklenen dosya sona eklenir
        self.c.post(f"/dersler/{lid}", data={"_csrf": self.t, "topic": "Türev", "lesson_date": "2026-11-02",
                                             "files": [(io.BytesIO(PDF), "d.pdf")]},
                    content_type="multipart/form-data")
        d = self.file_ids(lid)[-1]
        self.assertEqual(self.file_ids(lid), [a, b, c, d])

        r = self.reorder(lid, [c, a, d, b])
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(r.get_json()["changed"])
        self.assertEqual(self.file_ids(lid), [c, a, d, b])
        # Sayfada da bu sırayla
        html = self.c.get(f"/dersler/{lid}").get_data(as_text=True)
        pos = [html.index(f'data-file-id="{i}"') for i in (c, a, d, b)]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("dosya-sirasi", html)
        # İşlem geçmişi
        with self.db() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE action = 'Ders dosyalarının sırası değiştirildi' "
                               "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("c.pdf, a.pdf, d.pdf, b.png", row["detail"])
        # Aynı sıra tekrar gönderilince kayıt düşülmez
        r = self.reorder(lid, [c, a, d, b])
        self.assertFalse(r.get_json()["changed"])
        # Sonra eklenen dosya yine sona
        self.c.post(f"/dersler/{lid}", data={"_csrf": self.t, "topic": "Türev", "lesson_date": "2026-11-02",
                                             "files": [(io.BytesIO(PDF), "e.pdf")]},
                    content_type="multipart/form-data")
        self.assertEqual(self.file_ids(lid)[:4], [c, a, d, b])
        self.assertEqual(len(self.file_ids(lid)), 5)

    def test_reorder_rejects_foreign_missing_or_bad_ids(self):
        lid = self.new_lesson(1, [(io.BytesIO(PDF), "x.pdf"), (io.BytesIO(PDF), "y.pdf")])
        other = self.new_lesson(2, [(io.BytesIO(PDF), "baska.pdf")])
        x, y = self.file_ids(lid)
        (z,) = self.file_ids(other)
        for ids in ([y, z], [y, x, z], [y], [x, x], [y, "x"], [y, True], "x,y"):
            r = self.reorder(lid, ids)
            self.assertIn(r.status_code, (400, 409), ids)
        self.assertEqual(self.file_ids(lid), [x, y])
        self.assertEqual(self.file_ids(other), [z])
        # CSRF'siz istek reddedilir
        r = self.c.post(f"/dersler/{lid}/dosya-sirasi", json={"ids": [y, x]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.file_ids(lid), [x, y])
        # Olmayan ders
        self.assertEqual(self.reorder(99999, []).status_code, 404)
        # Girişsiz erişim yok
        anon = self.app.test_client()
        r = anon.post(f"/dersler/{lid}/dosya-sirasi", json={"ids": [y, x]}, headers={"X-CSRF-Token": "yok"})
        self.assertIn(r.status_code, (302, 400, 401))
        self.assertEqual(self.file_ids(lid), [x, y])

    def test_delete_removes_from_disk_and_logs(self):
        lid = self.new_lesson(1, [(io.BytesIO(PDF), "silinecek.pdf"), (io.BytesIO(PDF), "kalacak.pdf")])
        fid, keep = self.file_ids(lid)
        with self.db() as conn:
            rel = conn.execute("SELECT path FROM lesson_files WHERE id = ?", (fid,)).fetchone()[0]
        path = Path(self.app.config["UPLOAD_DIR"]) / rel
        self.assertTrue(path.is_file())
        # CSRF'siz silme reddedilir
        self.assertEqual(self.c.post(f"/dersler/dosya/{fid}/sil").status_code, 400)
        self.assertTrue(path.is_file())
        r = self.c.post(f"/dersler/dosya/{fid}/sil", data={"_csrf": self.t})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(path.exists())
        self.assertEqual(self.file_ids(lid), [keep])
        self.assertEqual(self.c.get(f"/dersler/dosya/{fid}").status_code, 404)
        with self.db() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE action = 'Ders dosyası silindi' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn("silinecek.pdf", row["detail"])
        self.assertEqual(row["entity_id"], lid)
        # Silme formu onay ister
        html = self.c.get(f"/dersler/{lid}").get_data(as_text=True)
        self.assertIn('data-confirm="kalacak.pdf silinsin mi?', html)

    def test_inline_view_headers(self):
        lid = self.new_lesson(1, [(io.BytesIO(PDF), "konu.pdf"), (io.BytesIO(PNG), "tahta.html.png")])
        pdf_id, png_id = self.file_ids(lid)
        r = self.c.get(f"/dersler/dosya/{pdf_id}")
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        r.close()
        r = self.c.get(f"/dersler/dosya/{png_id}")
        self.assertEqual(r.mimetype, "image/png")
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        self.assertIn("sandbox", r.headers["Content-Security-Policy"])
        self.assertIn("tahta.html.png", r.headers["Content-Disposition"])
        r.close()
        r = self.c.get(f"/dersler/dosya/{pdf_id}?indir=1")
        self.assertTrue(r.headers["Content-Disposition"].startswith("attachment"))
        r.close()
        # Sayfada görüntüle / indir bağlantıları ve resim önizlemesi
        html = self.c.get(f"/dersler/{lid}").get_data(as_text=True)
        self.assertIn(f'<img src="/dersler/dosya/{png_id}"', html)
        self.assertIn(f"/dersler/dosya/{pdf_id}?indir=1", html)

    def test_portal_order_and_access(self):
        lid = self.new_lesson(1, [(io.BytesIO(PDF), "birinci.pdf"), (io.BytesIO(PDF), "ikinci.pdf")])
        other = self.new_lesson(2, [(io.BytesIO(PDF), "gizli.pdf")])
        f1, f2 = self.file_ids(lid)
        (secret,) = self.file_ids(other)
        self.assertEqual(self.reorder(lid, [f2, f1]).status_code, 200)

        c = self.portal("veli1")
        html = c.get("/portal/dersler").get_data(as_text=True)
        self.assertLess(html.index("ikinci.pdf"), html.index("birinci.pdf"))
        self.assertNotIn("gizli.pdf", html)
        self.assertNotIn("dosya-sirasi", html)
        r = c.get(f"/portal/dosya/{f1}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        r.close()
        # Başka velinin dosyası görünmez
        self.assertEqual(c.get(f"/portal/dosya/{secret}").status_code, 404)
        # Portal kullanıcısı personel uçlarını (sıralama/silme/dosya) kullanamaz
        token = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/portal/").get_data(as_text=True))
        hdr = {"X-CSRF-Token": token.group(1)} if token else {}
        r = c.post(f"/dersler/{lid}/dosya-sirasi", json={"ids": [f1, f2]}, headers=hdr)
        self.assertNotEqual(r.status_code, 200)
        r = c.post(f"/dersler/dosya/{f1}/sil", data={"_csrf": token.group(1) if token else ""})
        self.assertNotEqual(r.status_code, 200)
        self.assertEqual(self.file_ids(lid), [f2, f1])
        self.assertNotEqual(c.get(f"/dersler/dosya/{secret}").status_code, 200)

        c2 = self.portal("veli2")
        html = c2.get("/portal/dersler").get_data(as_text=True)
        self.assertIn("gizli.pdf", html)
        self.assertNotIn("birinci.pdf", html)
        self.assertEqual(c2.get(f"/portal/dosya/{f1}").status_code, 404)

    def test_migration_adds_sort_order_in_id_order(self):
        from app import db as dbmod
        schema = (Path(dbmod.__file__).parent / "schema.sql").read_text(encoding="utf-8")
        old = re.sub(r"\n\s*sort_order INTEGER[^\n]*", "", schema)
        self.assertNotEqual(old, schema)
        path = os.path.join(self.tmp, "eski.db")
        conn = sqlite3.connect(path)
        conn.executescript(old)
        self.assertNotIn("sort_order", {r[1] for r in conn.execute("PRAGMA table_info(lesson_files)")})
        conn.execute("INSERT INTO parents(id, name) VALUES (1, 'V')")
        conn.execute("INSERT INTO students(id, parent_id, name) VALUES (1, 1, 'S')")
        conn.execute("INSERT INTO lessons(id, student_id, lesson_date) VALUES (1, 1, '2026-11-02')")
        for n in ("a.pdf", "b.pdf", "c.pdf"):
            conn.execute("INSERT INTO lesson_files(lesson_id, path, name) VALUES (1, ?, ?)", ("lessons/" + n, n))
        conn.commit()
        conn.close()
        dbmod.init_db(path)
        dbmod.init_db(path)  # ikinci çalıştırma zararsız
        conn = sqlite3.connect(path)
        rows = conn.execute("SELECT name, sort_order FROM lesson_files ORDER BY sort_order, id").fetchall()
        conn.close()
        self.assertEqual([r[0] for r in rows], ["a.pdf", "b.pdf", "c.pdf"])
        self.assertEqual(len({r[1] for r in rows}), 3)


if __name__ == "__main__":
    unittest.main()
