"""Raporlar: ay / yıl / tarih aralığı için tahsilat, komisyon, ders saati, veli ve öğrenci dökümü.

Sayfa yazdırılabilir (Yazdır / PDF) ve tüm tablolar Excel'de açılan CSV olarak indirilebilir.
"Programdaki saat" haftalık programdan, "ödemeye yazılan saat" ödemelerden gelir; ikisi arasındaki fark
henüz ödemeye yansımamış (veya programda olmayan) dersleri gösterir — ödemeler derslere birebir bağlı
olmadığından yaklaşık bir karşılaştırmadır.
"""
import csv
import io
import re
from datetime import date, timedelta

from flask import Blueprint, Response, render_template, request

from .audit import log
from .db import get_db, get_settings
from .main import BALANCE_SQL
from .utils import DAYS, MONTHS, fmt_date, num, parse_int, qty, today_iso

bp = Blueprint("reports", __name__)

STATUS_TR = {"pending": "Bekliyor", "paid": "Ödendi", "cancelled": "İptal"}
LESSON_DATE = "date(sl.week_start, '+' || sl.day || ' days')"


def _month_arg():
    m = request.args.get("ay", "")
    return m if re.fullmatch(r"\d{4}-\d{2}", m) and 1 <= int(m[5:]) <= 12 else today_iso()[:7]


def month_label(m):
    y, mo = m.split("-")
    return f"{MONTHS[int(mo) - 1]} {y}"


def _shift(m, delta):
    y, mo = map(int, m.split("-"))
    mo += delta
    y += (mo - 1) // 12
    mo = (mo - 1) % 12 + 1
    return f"{y:04d}-{mo:02d}"


def _month_bounds(m):
    start = date.fromisoformat(m + "-01")
    return start, date.fromisoformat(_shift(m, 1) + "-01")


def period_from_args(args):
    """İstekten dönem: ?ay=YYYY-MM | ?yil=YYYY | ?bas=YYYY-MM-DD&bit=YYYY-MM-DD. bitiş hariç (end exclusive)."""
    y = args.get("yil", "")
    if re.fullmatch(r"20\d{2}", y):
        y = int(y)
        return dict(mode="yil", start=date(y, 1, 1), end=date(y + 1, 1, 1), label=f"{y} yılı", year=y,
                    prev={"yil": y - 1}, next={"yil": y + 1}, is_current=y >= date.today().year)
    try:
        bas, bit = date.fromisoformat(args.get("bas", "")[:10]), date.fromisoformat(args.get("bit", "")[:10])
    except ValueError:
        bas = bit = None
    if bas and bit:
        if bit < bas:
            bas, bit = bit, bas
        bit = min(bit, bas + timedelta(days=3 * 366))
        return dict(mode="aralik", start=bas, end=bit + timedelta(days=1), label=f"{fmt_date(bas)} – {fmt_date(bit)}",
                    prev=None, next=None, is_current=True, bas=bas.isoformat(), bit=bit.isoformat())
    m = _month_arg()
    start, end = _month_bounds(m)
    return dict(mode="ay", start=start, end=end, label=month_label(m), m=m, prev={"ay": _shift(m, -1)},
                next={"ay": _shift(m, 1)}, is_current=m >= today_iso()[:7])


def _slot_hours():
    return (parse_int(get_settings()["slot_minutes"], 60) or 60) / 60


def period_stats(db, start, end):
    """Dönem özet sayıları (rapor kartları ve Telegram 'Bu ay')."""
    s, e = start.isoformat(), end.isoformat()
    paid = db.execute(
        """SELECT COUNT(*) c, COALESCE(SUM(paid_amount), 0) amt, COALESCE(SUM(commission_amount), 0) com,
                  COALESCE(SUM(online_count + inperson_count), 0) hours,
                  AVG(julianday(paid_at) - julianday(substr(created_at, 1, 10))) days
           FROM payments WHERE status = 'paid' AND paid_at >= ? AND paid_at < ?""", (s, e)).fetchone()
    billed = db.execute(
        """SELECT COUNT(*) c, COALESCE(SUM(amount), 0) amt, COALESCE(SUM(online_count), 0) on_h,
                  COALESCE(SUM(inperson_count), 0) in_h,
                  COALESCE(SUM(CASE WHEN status = 'paid' THEN paid_amount ELSE 0 END), 0) collected
           FROM payments WHERE status != 'cancelled' AND created_at >= ? AND created_at < ?""", (s, e)).fetchone()
    prog = db.execute(
        f"""SELECT COUNT(*) n, COALESCE(SUM(sl.lesson_type = 'online'), 0) on_n FROM schedule_slots sl
            WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ?""", (s, e)).fetchone()
    payouts = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payouts WHERE paid_on >= ? AND paid_on < ?",
                         (s, e)).fetchone()[0]
    now = db.execute(
        """SELECT COALESCE(SUM(amount), 0) open, COALESCE(SUM(CASE WHEN due_date < ? THEN amount ELSE 0 END), 0) overdue,
                  COUNT(*) c FROM payments WHERE status = 'pending'""", (today_iso(),)).fetchone()
    sh = _slot_hours()
    top = db.execute(
        f"""SELECT s.name, COUNT(*) n FROM schedule_slots sl JOIN students s ON s.id = sl.student_id
            WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ? GROUP BY s.id ORDER BY n DESC""", (s, e)).fetchall()
    return dict(
        collected=paid["amt"], paid_count=paid["c"], commission=paid["com"], payouts=payouts,
        paid_hours=paid["hours"], avg_days=paid["days"],
        per_hour=(paid["amt"] / paid["hours"]) if paid["hours"] else None,
        billed=billed["amt"], billed_count=billed["c"], billed_online=billed["on_h"], billed_inperson=billed["in_h"],
        billed_collected=billed["collected"],
        rate=(billed["collected"] / billed["amt"] * 100) if billed["amt"] else None,
        program_hours=prog["n"] * sh, program_online=prog["on_n"] * sh,
        open_total=now["open"], overdue_total=now["overdue"], open_count=now["c"],
        top=[{"name": t["name"], "hours": t["n"] * sh} for t in top],
    )


def month_summary(db, m):
    start, end = _month_bounds(m)
    return period_stats(db, start, end)


def student_rows(db, start, end):
    """Öğrenci bazında: programdaki saat, ödemeye yazılan saat, tahsilat, komisyon, ortalama ödeme süresi."""
    s, e = start.isoformat(), end.isoformat()
    sh = _slot_hours()
    rows = {}

    def row(r):
        return rows.setdefault(r["id"], {
            "id": r["id"], "name": r["name"], "color": r["color"], "parent": r["parent"], "parent_id": r["parent_id"],
            "prog_on": 0.0, "prog_in": 0.0, "bill_on": 0.0, "bill_in": 0.0, "billed": 0.0, "paid": 0.0,
            "commission": 0.0, "paid_count": 0, "paid_hours": 0.0, "days": None, "last_paid": None})

    base = "s.id, s.name, s.color, pa.name parent, pa.id parent_id"
    for r in db.execute(
            f"""SELECT {base}, SUM(sl.lesson_type = 'online') on_n, SUM(sl.lesson_type != 'online') in_n
                FROM schedule_slots sl JOIN students s ON s.id = sl.student_id JOIN parents pa ON pa.id = s.parent_id
                WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ? GROUP BY s.id""", (s, e)):
        x = row(r)
        x["prog_on"], x["prog_in"] = r["on_n"] * sh, r["in_n"] * sh
    for r in db.execute(
            f"""SELECT {base}, SUM(p.online_count) on_h, SUM(p.inperson_count) in_h, SUM(p.amount) amt
                FROM payments p JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id
                WHERE p.status != 'cancelled' AND p.created_at >= ? AND p.created_at < ? GROUP BY s.id""", (s, e)):
        x = row(r)
        x["bill_on"], x["bill_in"], x["billed"] = r["on_h"] or 0, r["in_h"] or 0, r["amt"] or 0
    for r in db.execute(
            f"""SELECT {base}, SUM(p.paid_amount) amt, SUM(p.commission_amount) com, COUNT(*) c,
                       SUM(p.online_count + p.inperson_count) hours, MAX(p.paid_at) last_paid,
                       AVG(julianday(p.paid_at) - julianday(substr(p.created_at, 1, 10))) days
                FROM payments p JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id
                WHERE p.status = 'paid' AND p.paid_at >= ? AND p.paid_at < ? GROUP BY s.id""", (s, e)):
        x = row(r)
        x.update(paid=r["amt"] or 0, commission=r["com"] or 0, paid_count=r["c"], paid_hours=r["hours"] or 0,
                 days=r["days"], last_paid=r["last_paid"])
    for x in rows.values():
        x["prog"] = x["prog_on"] + x["prog_in"]
        x["bill"] = x["bill_on"] + x["bill_in"]
        x["gap"] = round(x["prog"] - x["bill"], 2)
        x["per_hour"] = x["paid"] / x["paid_hours"] if x["paid_hours"] else None
    return sorted(rows.values(), key=lambda x: (-x["paid"], -x["prog"], x["name"]))


def parent_rows(db, students):
    """Veli bazında (öğrenci satırlarından) + bugünkü bekleyen ve bakiye."""
    out = {}
    for x in students:
        p = out.setdefault(x["parent_id"], {"id": x["parent_id"], "name": x["parent"], "students": [], "prog": 0.0,
                                            "billed": 0.0, "paid": 0.0, "commission": 0.0})
        p["students"].append(x["name"])
        for k in ("prog", "billed", "paid", "commission"):
            p[k] += x[k]
    if out:
        ids = list(out)
        for r in db.execute(
                f"""SELECT pa.id, {BALANCE_SQL.format(parent='pa.id')} balance,
                           (SELECT COALESCE(SUM(p.amount), 0) FROM payments p JOIN students s ON s.id = p.student_id
                            WHERE s.parent_id = pa.id AND p.status = 'pending') pending
                    FROM parents pa WHERE pa.id IN ({', '.join('?' * len(ids))})""", ids):
            out[r["id"]].update(balance=round(r["balance"] or 0, 2), pending=r["pending"])
    return sorted(out.values(), key=lambda p: (-p["paid"], p["name"]))


def trend(db, end_month, months=12):
    """Son N ay: tahsilat, komisyon, programdaki ders saati (tek grafik: tahsilat; diğerleri tabloda)."""
    first = _shift(end_month, -(months - 1))
    s, e = first + "-01", _shift(end_month, 1) + "-01"
    paid = {r["m"]: r for r in db.execute(
        """SELECT substr(paid_at, 1, 7) m, SUM(paid_amount) amt, SUM(commission_amount) com, COUNT(*) c
           FROM payments WHERE status = 'paid' AND paid_at >= ? AND paid_at < ? GROUP BY m""", (s, e))}
    prog = {r["m"]: r["n"] for r in db.execute(
        f"""SELECT strftime('%Y-%m', {LESSON_DATE}) m, COUNT(*) n FROM schedule_slots sl
            WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ? GROUP BY m""", (s, e))}
    sh = _slot_hours()
    out = []
    for i in range(months):
        m = _shift(first, i)
        r = paid.get(m)
        out.append({"m": m, "label": f"{MONTHS[int(m[5:]) - 1][:3]} {m[2:4]}", "full": month_label(m),
                    "paid": (r["amt"] or 0) if r else 0, "commission": (r["com"] or 0) if r else 0,
                    "count": r["c"] if r else 0, "hours": prog.get(m, 0) * sh})
    peak = max((x["paid"] for x in out), default=0) or 1
    for x in out:
        x["pct"] = round(x["paid"] / peak * 100, 1)
    return out


def weekday_hours(db, start, end):
    sh = _slot_hours()
    counts = {r["day"]: r["n"] for r in db.execute(
        f"""SELECT sl.day, COUNT(*) n FROM schedule_slots sl WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ?
            GROUP BY sl.day""", (start.isoformat(), end.isoformat()))}
    peak = max(counts.values(), default=0) or 1
    return [{"day": DAYS[d], "hours": counts.get(d, 0) * sh, "pct": round(counts.get(d, 0) / peak * 100, 1)}
            for d in range(7)]


@bp.route("/raporlar")
def index():
    db = get_db()
    per = period_from_args(request.args)
    start, end = per["start"], per["end"]
    s, e = start.isoformat(), end.isoformat()
    paid = db.execute(
        """SELECT p.*, s.name student_name, s.color, pa.name parent_name, pa.id parent_id
           FROM payments p JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id
           WHERE p.status = 'paid' AND p.paid_at >= ? AND p.paid_at < ? ORDER BY p.paid_at, p.id""", (s, e)
    ).fetchall()
    methods = {}
    for p in paid:
        methods[p["method"] or "—"] = methods.get(p["method"] or "—", 0) + (p["paid_amount"] or 0)
    debts = db.execute(
        f"""SELECT pa.id, pa.name, {BALANCE_SQL.format(parent='pa.id')} balance FROM parents pa ORDER BY pa.name"""
    ).fetchall()
    debts = [d for d in debts if abs(d["balance"] or 0) > 0.005]
    overdue = db.execute(
        """SELECT p.*, s.name student_name, s.color, pa.name parent_name FROM payments p
           JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id
           WHERE p.status = 'pending' AND p.due_date < ? ORDER BY p.due_date""", (today_iso(),)).fetchall()
    students = student_rows(db, start, end)
    end_month = (end - timedelta(days=1)).isoformat()[:7]
    q = {"ay": per["m"]} if per["mode"] == "ay" else {"yil": per["year"]} if per["mode"] == "yil" else \
        {"bas": per["bas"], "bit": per["bit"]}
    return render_template(
        "reports.html", per=per, q=q, stats=period_stats(db, start, end), paid=paid, methods=methods, debts=debts,
        overdue=overdue, students=students, parents=parent_rows(db, students), trend=trend(db, end_month),
        weekdays=weekday_hours(db, start, end), today=today_iso(), this_month=today_iso()[:7],
        this_year=date.today().year, generated=fmt_date(today_iso()),
    )


# ---------------------------------------------------------------- CSV

_NUMERIC = re.compile(r"-?\d+(,\d+)?")


def _safe(cell):
    """Excel formül enjeksiyonuna karşı: = + - @ ile başlayan metinlerin başına ' eklenir (sayılar hariç)."""
    if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@", "\t", "\r") and not _NUMERIC.fullmatch(cell):
        return "'" + cell
    return cell


def _csv_response(filename, header, rows):
    buf = io.StringIO()
    buf.write("﻿")  # Excel'in Türkçe karakterleri doğru açması için
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    w.writerows([[_safe(c) for c in r] for r in rows])
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@bp.route("/raporlar/csv")
def export_csv():
    db = get_db()
    kind = request.args.get("tur", "tahsilat")
    has_period = any(request.args.get(k) for k in ("ay", "yil", "bas"))
    per = period_from_args(request.args)
    s, e = per["start"].isoformat(), per["end"].isoformat()
    tag = per.get("m") or per.get("year") or (f"{per.get('bas')}_{per.get('bit')}" if per["mode"] == "aralik" else "")
    tag = str(tag) if has_period else "tumu"
    base = """SELECT p.*, s.name student_name, pa.name parent_name, pa.phone parent_phone
              FROM payments p JOIN students s ON s.id = p.student_id JOIN parents pa ON pa.id = s.parent_id"""
    if kind == "tahsilat":
        sql, args = base + " WHERE p.status = 'paid'", []
        if has_period:
            sql += " AND p.paid_at >= ? AND p.paid_at < ?"
            args += [s, e]
        rows = db.execute(sql + " ORDER BY p.paid_at, p.id", args).fetchall()
        header = ["Ödeme tarihi", "Veli", "Öğrenci", "Online saat", "Yüz yüze saat", "Tutar", "Ödenen",
                  "Yöntem", "Komisyon", "Açıklama", "Dekont"]
        data = [[r["paid_at"], r["parent_name"], r["student_name"], qty(r["online_count"]),
                 qty(r["inperson_count"]), num(r["amount"]), num(r["paid_amount"]), r["method"],
                 num(r["commission_amount"]), r["description"], "Var" if r["receipt_path"] else ""] for r in rows]
        name = f"tahsilatlar-{tag}.csv"
    elif kind == "ogrenci":
        rows = student_rows(db, per["start"], per["end"])
        header = ["Öğrenci", "Veli", "Programdaki saat (online)", "Programdaki saat (yüz yüze)", "Ödemeye yazılan saat",
                  "Fark (saat)", "Oluşturulan ödeme", "Tahsilat", "Komisyon", "Saat başı ortalama", "Ort. ödeme süresi (gün)",
                  "Son ödeme"]
        data = [[x["name"], x["parent"], qty(x["prog_on"]), qty(x["prog_in"]), qty(x["bill"]), qty(x["gap"]),
                 num(x["billed"]), num(x["paid"]), num(x["commission"]), num(x["per_hour"]) if x["per_hour"] else "",
                 qty(round(x["days"], 1)) if x["days"] is not None else "", x["last_paid"] or ""] for x in rows]
        name = f"ogrenci-ozeti-{tag}.csv"
    elif kind == "veli":
        rows = parent_rows(db, student_rows(db, per["start"], per["end"]))
        header = ["Veli", "Öğrenciler", "Programdaki saat", "Oluşturulan ödeme", "Tahsilat", "Komisyon",
                  "Bekleyen (bugün)", "Bakiye (bugün, + borç / - alacak)"]
        data = [[p["name"], ", ".join(p["students"]), qty(p["prog"]), num(p["billed"]), num(p["paid"]),
                 num(p["commission"]), num(p.get("pending", 0)), num(p.get("balance", 0))] for p in rows]
        name = f"veli-ozeti-{tag}.csv"
    elif kind == "dersler":
        slot = parse_int(get_settings()["slot_minutes"], 60) or 60
        rows = db.execute(
            f"""SELECT {LESSON_DATE} d, sl.start_min, sl.lesson_type, sl.note, s.name student_name, pa.name parent_name,
                       COALESCE(l.topic, '') topic
                FROM schedule_slots sl JOIN students s ON s.id = sl.student_id JOIN parents pa ON pa.id = s.parent_id
                LEFT JOIN lessons l ON l.slot_id = sl.id
                WHERE {LESSON_DATE} >= ? AND {LESSON_DATE} < ? ORDER BY d, sl.start_min, s.name""", (s, e)).fetchall()
        header = ["Tarih", "Gün", "Başlangıç", "Bitiş", "Öğrenci", "Veli", "Tür", "Saat", "Not", "İşlenen konu"]
        data = [[r["d"], DAYS[date.fromisoformat(r["d"]).weekday()], f"{r['start_min'] // 60:02d}:{r['start_min'] % 60:02d}",
                 f"{(r['start_min'] + slot) // 60:02d}:{(r['start_min'] + slot) % 60:02d}", r["student_name"],
                 r["parent_name"], "Online" if r["lesson_type"] == "online" else "Yüz yüze", qty(slot / 60), r["note"],
                 r["topic"]] for r in rows]
        name = f"program-dersleri-{tag if has_period else today_iso()[:7]}.csv"
    else:
        sql, args = base, []
        if has_period:
            sql += " WHERE p.created_at >= ? AND p.created_at < ?"
            args += [s, e]
        rows = db.execute(sql + " ORDER BY p.created_at, p.id", args).fetchall()
        header = ["No", "Oluşturulma", "Veli", "Telefon", "Öğrenci", "Online saat", "Yüz yüze saat",
                  "Önceki bakiye", "Tutar", "Son ödeme", "Durum", "Ödeme tarihi", "Ödenen", "Komisyon", "Açıklama"]
        data = [[r["id"], r["created_at"][:10], r["parent_name"], r["parent_phone"], r["student_name"],
                 qty(r["online_count"]), qty(r["inperson_count"]), num(r["carry_in"]), num(r["amount"]),
                 r["due_date"] or "", STATUS_TR.get(r["status"], r["status"]), r["paid_at"] or "",
                 num(r["paid_amount"]), num(r["commission_amount"]), r["description"]] for r in rows]
        name = f"odemeler-{tag}.csv"
    log("Rapor indirildi", name, "report")
    db.commit()
    return _csv_response(name, header, data)


@bp.app_template_filter("ay")
def _ay_filter(m):
    try:
        return month_label(m)
    except (ValueError, IndexError, AttributeError):
        return m
