"""Tanıtım sunumu: Enes Kayar'ı, ders yaklaşımını ve ders portalını anlatan slaytlar (Ayarlar'dan düzenlenebilir).

- Personel: /sunum (tam ekran slaytlar, yazdır/PDF) ve /ayarlar/sunum (metni düzenle, varsayılana döndür).
- Portal: /portal/sunum (portal.presentation, app/portal.py) aynı slaytları gösterir; yalnızca
  settings.presentation_portal = "1" iken (varsayılan kapalı, 404).

Metin settings.presentation_text'te durur; boş = aşağıdaki DEFAULT_TEXT (broşürdeki gibi: koddaki varsayılan güncellenince
değiştirilmemiş kurulumlar da yenisini görür). Biçim düz metindir, HTML işlenmez:
  "# Başlık"      yeni slayt          "~ yazı"   başlığın üstündeki küçük etiket
  "> cümle"       büyük vurgu cümlesi "= değer | açıklama"  istatistik kartı
  "## Kart"       kart başlığı (altındaki satırlar karta girer); "- " madde, "1. " adım, boş satır yeni paragraf.
İlk ve son slayt koyu zeminli (kapak / iletişim). {portal_adresi} Ayarlar'daki portal adresiyle değişir.
Blueprint adı bilerek "portal" ile BAŞLAMIYOR (yoksa giriş kontrolünden muaf kalır).
"""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .audit import log
from .brochure import PLACEHOLDER, normalize, parse
from .db import get_db, get_settings, set_setting

bp = Blueprint("presentation", __name__)

DEFAULT_TITLE = "Enes Kayar · Matematik Özel Ders"

DEFAULT_TEXT = """# Enes Kayar
~ Matematik özel ders · Ders portalı
> Önce eksiği bulalım.
Birebir matematik dersi: LGS, lise, TYT–AYT, olimpiyat, IB, SAT ve üniversite matematiği.
= Altın madalya | Matematik Olimpiyatı
= 8+ yıl | ders deneyimi
= 150+ | öğrenciyle çalıştı

# Enes Kayar kimdir?
~ Hakkında
- İstanbul Teknik Üniversitesi Makine Mühendisliği mezunu
- İTÜ Matematik Mühendisliği öğrencisi
- Hatay Fen Lisesi mezunu
- 2018'den beri matematik özel dersi veriyor; dershane deneyimi de var
- Politecnico di Torino (İtalya) kabulünde İtalya genelinde 4. oldu
- Gönüllüdenders'in kurucu başkanı: imkânı kısıtlı ailelerin çocuklarına ücretsiz online ders

# Başarılar
~ Olimpiyat
= Altın madalya | Enes Kayar · Matematik Olimpiyatı
= Altın madalya | Öğrencimiz · Matematik Olimpiyatı
= İtalya 4.sü | Politecnico di Torino kabulü
Olimpiyat hazırlığında sayılar teorisi, kombinatorik, cebir ve geometri; TÜBİTAK, Kanguru ve AMC/AIME süreçleri.

# Öğretim yaklaşımı
~ Nasıl çalışıyoruz?
> Sorun çoğu zaman o an işlenen konuda değil.
## Önce tanı, sonra tedavi
İlk derslerde soru çözdürüp öğrencinin hangi adımda takıldığını buluyoruz.
## Formülden önce fikir
Formülü vermeden önce nereden geldiğini birlikte kuruyoruz.
## Hatanın türü
Bilgi eksiği, dikkatsizlik, süre baskısı, yanlış soru seçimi: her birine ayrı çözüm.
## Tek tip program yok
Seviyeye göre öğrenciye özel plan, gerçekçi hedef ve veliye açık geri bildirim.

# Dersler
~ Programlar
## Okul ve sınav
- LGS Matematik (8. sınıf)
- Lise Matematik (9–12), geometri dahil
- TYT, AYT ve YKS hazırlık
## Olimpiyat ve üniversite
- Matematik Olimpiyatı hazırlık
- Calculus, Lineer Cebir
- Diferansiyel Denklemler
## Uluslararası
- IB Matematik (DP, MYP)
- IGCSE, A-Level, SAT/ACT, AP
- İsteğe göre İngilizce ders

# Ders şekli
~ Birebir ders
## Yüz yüze
Anadolu Yakası'nda çoğunlukla öğrencinin evinde ya da Maltepe'deki ders adresinde.
## Online
Dijital tablet ve ekran paylaşımıyla canlı ders; tahta kaydı PDF olarak portala yüklenir.
## Ödev ve takip
Her derste yapılabilir ödev, sonraki derste birlikte kontrol; denemelerde yanlışın türü konuşulur.

# Ders portalı
~ Veli ve öğrenci için
Her veli ve öğrenciye ayrı hesap açılır; {portal_adresi} adresinden telefon, tablet ya da bilgisayarla girilir.
## Program
Haftalık ders programı: gün, saat, online / yüz yüze.
## İşlenen konular
Her derste işlenen konu, verilen ödev ve ders dosyaları.
## Ödemeler
Veli hesabında bekleyen ve yapılmış ödemeler, bakiye.
## Gizlilik
Her hesap yalnızca kendi öğrencisinin bilgilerini görür.

# Nasıl başlarız?
~ Süreç
1. WhatsApp'tan yazın ya da arayın
2. Ücretsiz ön görüşme
3. Seviye belirleme
4. Öğrenciye özel çalışma planı
5. Düzenli dersler, ödev ve kontrol
6. Portalda takip, veliye düzenli bilgi

# İletişim
~ Enes Kayar
> Önce eksiği bulalım.
- Telefon / WhatsApp: +90 543 150 60 31
- Instagram: @eneshocaders
- Web: eneskayar.com
- Ders portalı: {portal_adresi}"""

MAX_TITLE = 120
MAX_TEXT = 20000
MAX_SLIDES = 40

_SLIDE = re.compile(r"#\s+(.*)")       # tek # = yeni slayt (## kart başlığı brochure.parse'a gider)
_KICKER = re.compile(r"~\s+(.*)")
_QUOTE = re.compile(r">\s*(.*)")
_STAT = re.compile(r"=\s+(.*)")


def raw_title(s):
    return normalize(s.get("presentation_title", "")).replace("\n", " ") or DEFAULT_TITLE


def raw_text(s):
    return normalize(s.get("presentation_text", "")) or DEFAULT_TEXT


def _body(lines):
    """Slayt gövdesi → parçalar: quote, stats (kartlar), cards (## başlıklı gruplar), blocks (düz brochure blokları)."""
    parts, buf = [], []

    def flush():
        if not buf:
            return
        for b in parse("\n".join(buf)):
            if b["type"] == "h":
                if not parts or parts[-1]["type"] != "cards":
                    parts.append({"type": "cards", "items": []})
                parts[-1]["items"].append({"title": b["text"], "blocks": []})
            elif parts and parts[-1]["type"] == "cards":
                parts[-1]["items"][-1]["blocks"].append(b)
            else:
                parts.append({"type": "blocks", "blocks": [b]})
        buf.clear()

    for line in lines:
        s = line.strip()
        m = _QUOTE.fullmatch(s) if s.startswith(">") else None
        if m and m.group(1):
            flush()
            parts.append({"type": "quote", "text": m.group(1)})
            continue
        m = _STAT.fullmatch(s)
        if m:
            flush()
            value, _, label = m.group(1).partition("|")
            if not parts or parts[-1]["type"] != "stats":
                parts.append({"type": "stats", "items": []})
            parts[-1]["items"].append({"value": value.strip(), "label": label.strip()})
            continue
        if not s and parts and parts[-1]["type"] in ("quote", "stats") and not buf:
            continue
        buf.append(line)
    flush()
    return parts


def parse_slides(text):
    """Metni slaytlara ayırır: [{title, kicker, parts}]. İlk "# " satırından önceki metin de bir slayt olur."""
    slides, cur = [], None
    for line in normalize(text).split("\n"):
        s = line.strip()
        m = _SLIDE.fullmatch(s) if not s.startswith("##") else None
        if m:
            cur = {"title": m.group(1), "kicker": "", "lines": []}
            slides.append(cur)
            continue
        if cur is None:
            if not s:
                continue
            cur = {"title": "", "kicker": "", "lines": []}
            slides.append(cur)
        m = _KICKER.fullmatch(s)
        if m and not cur["kicker"] and not any(ln.strip() for ln in cur["lines"]):
            cur["kicker"] = m.group(1)
            continue
        cur["lines"].append(line)
    out = []
    for sl in slides[:MAX_SLIDES]:
        out.append({"title": sl["title"], "kicker": sl["kicker"], "parts": _body(sl["lines"])})
    return out


def content(settings=None):
    s = settings or get_settings()
    url = (s.get("portal_url") or "").rstrip("/") or "https://portal.eneskayar.com"
    slides = parse_slides(raw_text(s).replace(PLACEHOLDER, url))
    return {"title": raw_title(s).replace(PLACEHOLDER, url), "slides": slides, "portal_url": url}


# ---------------------------------------------------------------- personel sayfaları

@bp.route("/sunum")
def show():
    return render_template("presentation.html", c=content(), back_url=url_for("presentation.edit"),
                           back_label="Düzenle")


@bp.route("/ayarlar/sunum")
def edit():
    s = get_settings()
    c = content(s)
    return render_template("presentation_edit.html", title=raw_title(s), text=raw_text(s),
                           custom_title=bool(normalize(s.get("presentation_title", ""))),
                           custom_text=bool(normalize(s.get("presentation_text", ""))),
                           slide_count=len(c["slides"]), portal_url=c["portal_url"],
                           in_portal=s.get("presentation_portal") == "1",
                           max_title=MAX_TITLE, max_text=MAX_TEXT, max_slides=MAX_SLIDES)


@bp.route("/ayarlar/sunum", methods=["POST"])
def save():
    s = get_settings()
    changed = []
    for key, label, default, mx in (("presentation_title", "Başlık", DEFAULT_TITLE, MAX_TITLE),
                                    ("presentation_text", "Slaytlar", DEFAULT_TEXT, MAX_TEXT)):
        if key not in request.form:
            continue
        text = normalize(request.form.get(key, ""))[:mx]
        if key == "presentation_title":
            text = text.replace("\n", " ")
        stored = "" if text in ("", default) else text
        if stored != normalize(s.get(key, "")):
            set_setting(key, stored)
            changed.append(label)
    if not changed:
        flash("Değişiklik yok.", "success")
        return redirect(url_for("presentation.edit"))
    log("Tanıtım sunumu güncellendi", "Değişen: " + ", ".join(changed), "settings")
    get_db().commit()
    flash("Sunum kaydedildi.", "success")
    return redirect(url_for("presentation.edit"))


@bp.route("/ayarlar/sunum/portal", methods=["POST"])
def portal_visibility():
    """Sunumun veli/öğrenci portalında görünüp görünmeyeceği."""
    on = request.form.get("presentation_portal") == "1"
    set_setting("presentation_portal", "1" if on else "0")
    log("Tanıtım sunumu portal görünürlüğü", "Portalda gösteriliyor" if on else "Portalda gizli", "settings")
    get_db().commit()
    flash("Sunum artık portalda görünüyor." if on else "Sunum portalda gizlendi; sadece personel görür.", "success")
    return redirect(url_for("presentation.edit"))


@bp.route("/ayarlar/sunum/varsayilan", methods=["POST"])
def reset():
    set_setting("presentation_title", "")
    set_setting("presentation_text", "")
    log("Tanıtım sunumu varsayılana döndürüldü", "", "settings")
    get_db().commit()
    flash("Sunum varsayılan metne döndürüldü.", "success")
    return redirect(url_for("presentation.edit"))
