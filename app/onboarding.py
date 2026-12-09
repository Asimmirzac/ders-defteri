"""Portal tanıtım turu (onboarding): veli/öğrenci ilk girişte, portalın nasıl görüneceğini ÖRNEK (uydurma) verilerle
adım adım gösteren tur. Gerçek bilgi gösterilmez; örnekler gerçek portal parçalarıyla (portal/_week.html,
_lesson_list.html, _pay_list.html) çizilir, böylece görünüm portalla birebir aynıdır.

- Portal: /portal/tanitim-turu (portal.tour) + POST /portal/tanitim-turu/tamam (portal.tour_done) — app/portal.py.
  İlk girişte auth.login buraya yönlendirir (portal_users.onboarded_at NULL ise). "Nasıl kullanılır?"dan yeniden açılır.
- Personel: /ayarlar/tanitim-turu (metinleri düzenle) ve /tanitim-turu?kime=veli|ogrenci (önizleme).
  Veli sayfasındaki "Tanıtımı yeniden göster" (access.replay_tour) onboarded_at'i sıfırlar.

Metinler settings.onboarding_* (boş = DEFAULTS); biçim broşürdeki gibi (brochure.parse), HTML işlenmez.
Blueprint adı bilerek "portal" ile BAŞLAMIYOR (yoksa giriş kontrolünden muaf kalır).
"""
from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .audit import log
from .brochure import PLACEHOLDER, normalize, parse
from .db import get_db, get_settings, set_setting
from .lessons import lesson_label
from .schedule import monday_of
from .utils import DAYS, MONTHS

bp = Blueprint("onboarding", __name__)

# (adım, varsayılan başlık, varsayılan metin, sadece veli mi)
STEPS = [
    ("welcome", "Ders portalına hoş geldiniz",
     "Enes Kayar ile derslerinizi buradan takip edeceksiniz: ders programı, işlenen konular, ödevler ve ders dosyaları "
     "tek yerde.\nAşağıdakiler örnek görünümdür; kendi bilgileriniz dersler başladıkça burada görünür.", False),
    ("program", "Ders programı",
     "Haftalık dersler gün ve saatiyle listelenir; dersin online mı yüz yüze mi olduğu saatin yanında yazar.\n"
     "Program sayfasında oklarla önceki ve sonraki haftalara geçebilirsiniz.", False),
    ("lessons", "İşlenen konular ve ödevler",
     "Her dersten sonra işlenen konu, verilen ödev ve ders dosyaları (tahta kaydı PDF'i, çalışma kâğıdı vb.) eklenir.\n"
     "Dersten önce ödevi buradan kontrol edebilirsiniz.", False),
    ("payments", "Ödemeler",
     "Bekleyen ve yapılmış ödemeler, ders saatleri ve son ödeme günüyle burada görünür; varsa önceki ödemelerden kalan "
     "borç ya da alacak da yazar.\nPortal bilgi amaçlıdır; ödeme portal üzerinden yapılmaz.", True),
    ("finish", "Hazırsınız",
     "- Size verilen şifreyi değiştirmek için sayfanın üstündeki \"Şifre\" bağlantısını kullanın.\n"
     "- Telefonun ana ekranına ekleyin: iPhone'da Paylaş → \"Ana Ekrana Ekle\", Android'de ⋮ → \"Ana ekrana ekle\".\n"
     "- Bu turu istediğiniz zaman \"Nasıl kullanılır?\" sayfasından yeniden izleyebilirsiniz.", False),
]
LABELS = {"welcome": "1. Karşılama", "program": "2. Ders programı", "lessons": "3. İşlenen konular",
          "payments": "4. Ödemeler (sadece veli)", "finish": "5. Son adım"}
DEFAULTS = {}
for _k, _t, _x, _p in STEPS:
    DEFAULTS[f"onboarding_{_k}_title"] = _t
    DEFAULTS[f"onboarding_{_k}_text"] = _x
KEYS = list(DEFAULTS)
MAX_TITLE, MAX_TEXT = 120, 2000

DEMO_STUDENT = "Deniz"
DEMO_COLOR = "#0ea5e9"


def _raw(s, key):
    return normalize(s.get(key, "")) or DEFAULTS[key]


def steps_for(role, settings=None):
    """Rol için tur adımları: [{key, title, blocks}]. Öğrenci "Ödemeler" adımını görmez."""
    s = settings or get_settings()
    url = (s.get("portal_url") or "").rstrip("/") or "https://portal.eneskayar.com"
    out = []
    for key, _t, _x, parent_only in STEPS:
        if parent_only and role != "parent":
            continue
        title = _raw(s, f"onboarding_{key}_title").replace("\n", " ").replace(PLACEHOLDER, url)
        out.append({"key": key, "title": title, "blocks": parse(_raw(s, f"onboarding_{key}_text").replace(PLACEHOLDER, url))})
    return out


def demo_data(today=None):
    """Turdaki örnek görünümler için uydurma veriler (veritabanına dokunmaz). Tarihler içinde bulunulan haftaya göre."""
    today = today or date.today()
    monday = monday_of()

    def day(offset, slots):
        d = monday + timedelta(days=offset)
        return dict(iso=d.isoformat(), name=DAYS[offset], label=f"{d.day} {MONTHS[d.month - 1]}", info=[],
                    slots=[dict(start_min=a, end_min=b, lesson_type=t, color=DEMO_COLOR, student_name=DEMO_STUDENT)
                           for a, b, t in slots])

    days = [day(1, [(17 * 60, 18 * 60, "inperson")]), day(3, [(18 * 60, 19 * 60, "online")]),
            day(5, [(11 * 60, 12 * 60 + 30, "inperson")])]
    past = [today - timedelta(days=n) for n in (2, 5, 9)]
    lessons = [
        dict(id=-1, lesson_date=past[0].isoformat(), start_min=18 * 60, lesson_type="online", color=DEMO_COLOR,
             student_name=DEMO_STUDENT, topic="Türev: zincir kuralı ve uygulamaları",
             homework="Fasikül s. 112–114, 1–20 arası sorular"),
        dict(id=-2, lesson_date=past[1].isoformat(), start_min=17 * 60, lesson_type="inperson", color=DEMO_COLOR,
             student_name=DEMO_STUDENT, topic="Limit ve süreklilik tekrar, deneme yanlışlarının analizi",
             homework="Denemedeki yanlış soruları yeniden çöz"),
        dict(id=-3, lesson_date=past[2].isoformat(), start_min=11 * 60, lesson_type="inperson", color=DEMO_COLOR,
             student_name=DEMO_STUDENT, topic="Fonksiyonlarda bileşke ve ters fonksiyon", homework=""),
    ]
    files = {-1: [dict(id=0, name="Tahta kaydı – Türev.pdf")], -2: [dict(id=0, name="Deneme analizi.pdf")]}
    pay_base = dict(description="", method="", carry_in=0, student_name=DEMO_STUDENT, color=DEMO_COLOR, paid_amount=None,
                    paid_at=None, due_date=None)
    payments = [
        dict(pay_base, id=-1, online_count=2, inperson_count=4, amount=6000, status="pending",
             description=f"{MONTHS[today.month - 1]} dersleri", due_date=(today + timedelta(days=6)).isoformat()),
        dict(pay_base, id=-2, online_count=1, inperson_count=5, amount=6000, status="paid", paid_amount=6000,
             description="Önceki ay dersleri", paid_at=(today - timedelta(days=24)).isoformat(), method="Havale"),
    ]
    return dict(days=days, lessons=lessons, files=files, payments=payments, pending=6000, paid=6000,
                student=DEMO_STUDENT, today=today.isoformat(), label=lesson_label)


def render_tour(role, preview=False):
    # Turda portal menüsü gizli: kişi turu bitirmeden başka sayfaya dağılmasın (üstte "Turu geç" var)
    return render_template("portal/tour.html", steps=steps_for(role), demo=demo_data(), role=role, preview=preview,
                           hide_nav=True)


# ---------------------------------------------------------------- personel sayfaları

@bp.route("/tanitim-turu")
def preview():
    role = "student" if request.args.get("kime") == "ogrenci" else "parent"
    return render_tour(role, preview=True)


@bp.route("/ayarlar/tanitim-turu")
def edit():
    s = get_settings()
    groups = []
    for key, _t, _x, parent_only in STEPS:
        tk, xk = f"onboarding_{key}_title", f"onboarding_{key}_text"
        groups.append(dict(label=LABELS[key], title_key=tk, text_key=xk, title=_raw(s, tk), text=_raw(s, xk),
                           custom=bool(normalize(s.get(tk, "")) or normalize(s.get(xk, "")))))
    return render_template("onboarding_edit.html", groups=groups, any_custom=any(g["custom"] for g in groups),
                           max_title=MAX_TITLE, max_text=MAX_TEXT, portal_url=s["portal_url"])


@bp.route("/ayarlar/tanitim-turu", methods=["POST"])
def save():
    s = get_settings()
    changed = []
    for key in KEYS:
        if key not in request.form:
            continue
        is_title = key.endswith("_title")
        text = normalize(request.form.get(key, ""))[:MAX_TITLE if is_title else MAX_TEXT]
        if is_title:
            text = text.replace("\n", " ")
        stored = "" if text in ("", DEFAULTS[key]) else text
        if stored != normalize(s.get(key, "")):
            set_setting(key, stored)
            step = key[len("onboarding_"):].rsplit("_", 1)[0]
            label = LABELS[step].split(". ", 1)[1]
            if label not in changed:
                changed.append(label)
    if not changed:
        flash("Değişiklik yok.", "success")
        return redirect(url_for("onboarding.edit"))
    log("Portal tanıtım turu güncellendi", "Değişen: " + ", ".join(changed), "settings")
    get_db().commit()
    flash("Tanıtım turu kaydedildi.", "success")
    return redirect(url_for("onboarding.edit"))


@bp.route("/ayarlar/tanitim-turu/varsayilan", methods=["POST"])
def reset():
    for key in KEYS:
        set_setting(key, "")
    log("Portal tanıtım turu varsayılana döndürüldü", "", "settings")
    get_db().commit()
    flash("Tanıtım turu metinleri varsayılana döndürüldü.", "success")
    return redirect(url_for("onboarding.edit"))
