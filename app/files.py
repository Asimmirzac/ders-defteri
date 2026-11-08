"""Yüklenen dosyaları (dekont, ders dosyaları) güvenli biçimde sunar.

İçerik türü, kullanıcının verdiği orijinal dosya adından DEĞİL sunucunun kaydettiği uzantıdan belirlenir;
böylece "xxx.html.png" gibi adlarla tarayıcıda HTML/JS çalıştırılamaz. Sadece PDF ve yaygın resimler
tarayıcıda açılır, diğer her şey indirilir. Resimler ayrıca kısıtlayıcı CSP (sandbox) ile gönderilir.
"""
import re
from pathlib import Path

from flask import send_from_directory

INLINE_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                ".webp": "image/webp", ".gif": "image/gif"}
OTHER_TYPES = {".heic": "image/heic"}


def display_name(original, stored):
    """İndirilen dosyanın adı: orijinal adın gövdesi + KAYITLI uzantı (uzantı oyunlarını etkisiz kılar)."""
    ext = Path(stored).suffix.lower()
    stem = Path(str(original or "")).stem
    stem = re.sub(r'[\x00-\x1f\x7f\\/:*?"<>|]', "_", stem).strip(" .")[:150] or "dosya"
    return stem + ext


def send_upload(directory, rel_path, original=None, download=False):
    ext = Path(rel_path).suffix.lower()
    mimetype = INLINE_TYPES.get(ext) or OTHER_TYPES.get(ext) or "application/octet-stream"
    inline = ext in INLINE_TYPES and not download
    resp = send_from_directory(directory, rel_path, mimetype=mimetype, as_attachment=not inline,
                               download_name=display_name(original, rel_path), max_age=0)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if ext != ".pdf":  # Chrome'un PDF görüntüleyicisi sandbox altında açılmıyor; PDF'in türü zaten sabit
        resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    return resp
