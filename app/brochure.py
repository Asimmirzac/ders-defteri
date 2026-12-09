"""Tanıtım broşürü: velinin ve öğrencinin portalı nasıl kullanacağını anlatan, Ayarlar'dan düzenlenebilen kılavuz.

- Personel: /ayarlar/brosur (metinleri düzenle, varsayılana döndür) ve /brosur?kime=veli|ogrenci (A4 yazdırılabilir).
- Portal: /portal/nasil-kullanilir (portal.guide, app/portal.py) giriş yapan kişinin bölümünü öne çıkarır.

Metinler settings tablosunda brochure_* anahtarlarında durur; boş değer = aşağıdaki varsayılan metin (böylece varsayılan
metin koddan güncellenince değiştirilmemiş kurulumlar da yenisini görür). Metin biçimi basittir ve HTML işlenmez:
"## " ile başlayan satır ara başlık, "- " madde, "1. " numaralı adım, boş satır yeni paragraf; {portal_adresi} Ayarlar'daki
portal adresiyle değişir. Şablonda her şey otomatik kaçışla basılır (XSS yok).
Blueprint adı bilerek "portal" ile BAŞLAMIYOR (yoksa giriş kontrolünden muaf kalır).
"""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .audit import log
from .db import get_db, get_settings, set_setting

bp = Blueprint("brochure", __name__)

PLACEHOLDER = "{portal_adresi}"

DEFAULTS = {
    "brochure_title": "Ders Portalı Kullanım Kılavuzu",
    "brochure_intro": (
        "Enes Kayar ders portalından ders programını, derslerde işlenen konuları, ödevleri ve paylaşılan dosyaları "
        "tek yerden takip edebilirsiniz. Veli hesabında ayrıca ödemeler ve bakiye görünür.\n"
        "Portal telefon, tablet ve bilgisayardan tarayıcıyla açılır; uygulama indirmeniz gerekmez."
    ),
    "brochure_parent": (
        "## Giriş\n"
        "1. Telefonunuzdan veya bilgisayarınızdan {portal_adresi} adresini açın.\n"
        "2. Size verilen kullanıcı adını ve şifreyi yazıp \"Giriş yap\"a dokunun.\n"
        "3. \"Beni hatırla\" işaretliyse bu cihazda 30 gün boyunca yeniden giriş yapmanız gerekmez.\n"
        "\n"
        "## Şifrenizi değiştirin\n"
        "1. İlk girişten sonra sayfanın üstündeki \"Şifre\" bağlantısına dokunun.\n"
        "2. Mevcut şifrenizi, sonra en az 8 karakterlik yeni şifrenizi iki kez yazıp \"Şifreyi değiştir\"e dokunun.\n"
        "3. Şifre değişince diğer cihazlardaki açık oturumlar kapanır.\n"
        "\n"
        "## Neleri görebilirsiniz?\n"
        "- Ana sayfa: bu haftanın ve gelecek haftanın dersleri, son işlenen konular, bekleyen ödeme tutarı; "
        "varsa önceki ödemelerden kalan borç ya da alacağınız.\n"
        "- Program: haftalık ders programı (gün, saat, online / yüz yüze). Oklarla önceki ve sonraki haftalara "
        "geçebilirsiniz; resmi tatiller ve özel günler de burada görünür.\n"
        "- İşlenen konular: her derste işlenen konu, verilen ödev ve paylaşılan dosyalar (PDF vb.). Dosyaya "
        "dokunarak açabilirsiniz. Birden fazla çocuğunuz varsa üstten çocuğunuzu seçebilirsiniz.\n"
        "- Ödemeler: bekleyen ve yapılmış ödemeler; ders saati, son ödeme tarihi ve durum "
        "(Bekliyor, Gecikti, Ödendi, Kısmi ödendi).\n"
        "\n"
        "Portal bilgi amaçlıdır; ödeme portal üzerinden yapılmaz."
    ),
    "brochure_student": (
        "## Giriş\n"
        "1. Telefonundan veya bilgisayarından {portal_adresi} adresini aç.\n"
        "2. Sana verilen kullanıcı adını ve şifreyi yazıp \"Giriş yap\"a dokun.\n"
        "3. İlk girişten sonra sayfanın üstündeki \"Şifre\" bağlantısından en az 8 karakterlik yeni bir şifre belirle.\n"
        "\n"
        "## Neleri görebilirsin?\n"
        "- Ana sayfa: bu haftaki ve gelecek haftaki derslerin, son işlenen konular.\n"
        "- Program: haftalık ders programın; dersin online mı yüz yüze mi olduğu saatin yanında yazar. "
        "Oklarla önceki ve sonraki haftalara bakabilirsin.\n"
        "- İşlenen konular: her derste ne işlendiği, verilen ödev ve paylaşılan dosyalar (PDF, çalışma kâğıdı vb.). "
        "Dosyaya dokunarak açabilirsin.\n"
        "\n"
        "## İpuçları\n"
        "- Dersten önce ödevini \"İşlenen konular\" sayfasından kontrol et.\n"
        "- Öğrenci hesabında ödeme bilgileri görünmez; onlar veli hesabındadır."
    ),
    "brochure_common": (
        "## Telefonun ana ekranına ekleyin\n"
        "- iPhone (Safari): portalı açın, Paylaş düğmesine dokunun ve \"Ana Ekrana Ekle\"yi seçin.\n"
        "- Android (Chrome): portalı açın, sağ üstteki ⋮ menüsünden \"Ana ekrana ekle\"yi seçin.\n"
        "Böylece portal bir uygulama gibi tek dokunuşla açılır.\n"
        "\n"
        "## Sorun olursa\n"
        "- Şifrenizi unutursanız Enes Hoca'dan yeni şifre isteyin.\n"
        "- Ortak kullanılan bir cihazda işiniz bitince sayfanın üstündeki \"Çıkış\"a dokunun."
    ),
    "brochure_footer": "Sorularınız için Enes Kayar ile iletişime geçebilirsiniz · {portal_adresi}",
}

# (anahtar, etiket, açıklama, satır sayısı, azami uzunluk)
FIELDS = [
    ("brochure_title", "Başlık", "Broşürün ve portal sayfasının başlığı.", 1, 120),
    ("brochure_intro", "Karşılama metni", "Kısa tanıtım; her iki bölümün başında görünür.", 4, 2000),
    ("brochure_parent", "Veli nasıl kullanır?", "Veli hesabına özel adımlar.", 18, 6000),
    ("brochure_student", "Öğrenci nasıl kullanır?", "Öğrenci hesabına özel adımlar.", 14, 6000),
    ("brochure_common", "Herkes için ortak bilgiler",
     "Her iki bölümün sonunda görünür (ana ekrana ekleme, şifre unutma vb.).", 9, 3000),
    ("brochure_footer", "Alt bilgi / iletişim", "Sayfanın en altındaki satır.", 2, 300),
]
KEYS = [f[0] for f in FIELDS]

_HEAD = re.compile(r"#{1,3}\s+(.*)")
_BULLET = re.compile(r"[-•*]\s+(.*)")
_NUMBER = re.compile(r"\d{1,2}[.)]\s+(.*)")


def normalize(text):
    """Satır sonlarını birleştirir, satır sonu boşluklarını ve baştaki/sondaki boş satırları atar."""
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip()


def raw_text(settings, key):
    """Kayıtlı metin; boşsa varsayılan."""
    return normalize(settings.get(key, "")) or DEFAULTS[key]


def parse(text):
    """Düz metni bloklara ayırır: [{type: h|p|ul|ol, text|lines|items}]. HTML üretmez; kaçış şablonda yapılır."""
    blocks, cur = [], None
    for line in normalize(text).split("\n"):
        s = line.strip()
        if not s:
            cur = None
            continue
        m = _HEAD.fullmatch(s)
        if m:
            blocks.append({"type": "h", "text": m.group(1)})
            cur = None
            continue
        for kind, rx in (("ul", _BULLET), ("ol", _NUMBER)):
            m = rx.fullmatch(s)
            if m:
                if cur is None or cur["type"] != kind:
                    cur = {"type": kind, "items": []}
                    blocks.append(cur)
                cur["items"].append(m.group(1))
                break
        else:
            if cur is None or cur["type"] != "p":
                cur = {"type": "p", "lines": []}
                blocks.append(cur)
            cur["lines"].append(s)
    return blocks


def content(settings=None):
    """Şablonlar için broşür içeriği: başlık (metin) ve diğer alanlar blok listesi olarak."""
    s = settings or get_settings()
    url = (s.get("portal_url") or "").rstrip("/") or "https://portal.eneskayar.com"
    sub = lambda key: raw_text(s, key).replace(PLACEHOLDER, url)  # noqa: E731  (format() değil: { } güvenli)
    return {
        "title": sub("brochure_title").replace("\n", " "),
        "intro": parse(sub("brochure_intro")),
        "parent": parse(sub("brochure_parent")),
        "student": parse(sub("brochure_student")),
        "common": parse(sub("brochure_common")),
        "footer": parse(sub("brochure_footer")),
        "portal_url": url,
    }


# ---------------------------------------------------------------- personel sayfaları

@bp.route("/ayarlar/brosur")
def edit():
    s = get_settings()
    fields = [dict(key=k, label=lbl, hint=h, rows=r, max=mx, value=raw_text(s, k), custom=bool(normalize(s.get(k, ""))))
              for k, lbl, h, r, mx in FIELDS]
    return render_template("brochure_edit.html", fields=fields, portal_url=s["portal_url"],
                           any_custom=any(f["custom"] for f in fields))


@bp.route("/ayarlar/brosur", methods=["POST"])
def save():
    s = get_settings()
    changed, reverted = [], []
    for key, label, _hint, _rows, mx in FIELDS:
        if key not in request.form:
            continue
        text = normalize(request.form.get(key, ""))[:mx]
        if key == "brochure_title":
            text = text.replace("\n", " ")
        old = normalize(s.get(key, ""))
        stored = "" if text in ("", DEFAULTS[key]) else text  # boş / varsayılanla aynı = varsayılan metin
        if stored != old:
            set_setting(key, stored)
            changed.append(label)
            if text == "":
                reverted.append(label)
    if not changed:
        flash("Değişiklik yok.", "success")
        return redirect(url_for("brochure.edit"))
    log("Tanıtım broşürü güncellendi", "Değişen: " + ", ".join(changed), "settings")
    get_db().commit()
    msg = "Broşür kaydedildi."
    if reverted:
        msg += " Boş bırakılan alanlar varsayılan metne döndü: " + ", ".join(reverted) + "."
    flash(msg, "success")
    return redirect(url_for("brochure.edit"))


@bp.route("/ayarlar/brosur/varsayilan", methods=["POST"])
def reset():
    for key in KEYS:
        set_setting(key, "")
    log("Tanıtım broşürü varsayılana döndürüldü", "", "settings")
    get_db().commit()
    flash("Broşür metinleri varsayılana döndürüldü.", "success")
    return redirect(url_for("brochure.edit"))


@bp.route("/brosur")
def printable():
    kime = request.args.get("kime", "")
    c = content()
    sections = []
    if kime in ("", "veli"):
        sections.append(dict(kind="veli", heading="Veli hesabı nasıl kullanılır?", kicker="Veliler için",
                             blocks=c["parent"]))
    if kime in ("", "ogrenci"):
        sections.append(dict(kind="ogrenci", heading="Öğrenci hesabı nasıl kullanılır?", kicker="Öğrenciler için",
                             blocks=c["student"]))
    if not sections:  # bilinmeyen değer: hepsi
        return redirect(url_for("brochure.printable"))
    return render_template("brochure_print.html", c=c, sections=sections, kime=kime,
                           blank=request.args.get("bosluk") != "0")
