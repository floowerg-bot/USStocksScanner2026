"""Portrait Telegram reports for Intraday sessions."""
from datetime import datetime, time
from io import BytesIO
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont
import qrcode

NY = ZoneInfo("America/New_York")
WIDTH, MARGIN = 900, 36
OPENING_CUTOFF = time(9, 55)

def _num(value):
    try:
        x = float(value)
        return x if isfinite(x) else None
    except (TypeError, ValueError, OverflowError):
        return None

def _price(value):
    x = _num(value)
    return f"${x:,.2f}" if x is not None else "غير متاح"

def _stamp(value):
    if isinstance(value, str):
        try: value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError: return None
    if not isinstance(value, datetime) or value.tzinfo is None: return None
    return value.astimezone(NY)

def _is_opening(row):
    stamp = _stamp(row.get("signal_at"))
    return bool(stamp and stamp.time().replace(tzinfo=None) <= OPENING_CUTOFF)

def _performance(row):
    # Risk-blocked signals are diagnostic candidates, not eligible strategy
    # performance. Keep their card/status visible but never show a P&L figure.
    if str(row.get("event_type") or "ENTRY").upper() == "PROMOTION":
        return None
    if "risk_approved" in row and row.get("risk_approved") is not True:
        return None
    status = str(row.get("status") or "ACTIVE").upper()
    entry = _num(row.get("entry_price"))
    if entry is None or entry <= 0: return None
    if status == "TARGET_HIT": exit_price = _num(row.get("exit_price")) or _num(row.get("target_price"))
    elif status == "STOP_HIT": exit_price = _num(row.get("exit_price")) or _num(row.get("stop_loss"))
    else: exit_price = _num(row.get("last_price")) or _num(row.get("observed_price"))
    return (exit_price / entry - 1.0) * 100.0 if exit_price is not None else None

def _status(row):
    status = str(row.get("status") or "ACTIVE").upper()
    label, color = {
        "TARGET_HIT": ("حقق الهدف", "#168A50"),
        "STOP_HIT": ("ضرب الوقف", "#D64545"),
        "ACTIVE": ("نشط", "#B7791F"),
        "EXPIRED": ("مفتوح عند الإغلاق", "#B7791F"),
    }.get(status, ("غير محدد", "#667085"))
    if row.get("risk_approved") is not True:
        label = {
            "TARGET_HIT": "هدف محجوب",
            "STOP_HIT": "وقف محجوب",
            "ACTIVE": "نشط محجوب",
            "EXPIRED": "منتهي محجوب",
        }.get(status, "محجوب مخاطر")
        color = "#B7791F"
    return label, color

def _font(size, bold=False):
    bundled = Path(__file__).resolve().parent / "assets" / "fonts" / "NotoSansArabic[wdth,wght].ttf"
    candidates = [
        str(bundled),
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        try:
            face = ImageFont.truetype(path, size)
            if bold and hasattr(face, "get_variation_axes"):
                try:
                    axes = face.get_variation_axes()
                    values = [
                        axis.get("maximum", axis.get("default", 400))
                        if "weight" in str(axis.get("name", "")).lower()
                        else axis.get("default", 100)
                        for axis in axes
                    ]
                    face.set_variation_by_axes(values)
                except (OSError, ValueError, AttributeError):
                    pass
            return face
        except OSError:
            continue
    return ImageFont.load_default()

def _render(title, session_date, report_id, rows, opening_only, qr_url=None):
    rows = [r for r in rows if isinstance(r, dict)]
    opening = [r for r in rows if _is_opening(r)]
    intraday = [r for r in rows if not _is_opening(r)]
    selected = opening if opening_only else rows
    trade_rows = [r for r in selected if str(r.get("event_type") or "ENTRY").upper() == "ENTRY"]
    eligible = [r for r in trade_rows if r.get("risk_approved") is True]
    blocked_count = len([r for r in trade_rows if r.get("risk_approved") is not True])
    targets = sum(str(r.get("status", "")).upper() == "TARGET_HIT" for r in eligible)
    stops = sum(str(r.get("status", "")).upper() == "STOP_HIT" for r in eligible)
    opens = sum(str(r.get("status", "ACTIVE")).upper() in ("ACTIVE", "EXPIRED") for r in eligible)
    sections = [("توصيات الافتتاح", opening)] if opening_only else [("توصيات الافتتاح", opening), ("توصيات أثناء الجلسة", intraday)]
    card_h = 190
    section_heights = [74 + max(1, len(items))*card_h + 18 for _, items in sections]
    # Reserve enough room for the QR footer and its final caption line.
    # The previous 250px estimate produced a 900x892 opening image.
    height = 360 + sum(section_heights) + 320
    image = Image.new("RGB", (WIDTH, height), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    ink, muted, blue, green, red = "#17212F", "#667085", "#1677C8", "#168A50", "#D64545"
    title_f, section_f, symbol_f, body_f, small_f = _font(38,True), _font(29,True), _font(30,True), _font(22), _font(18)

    def box(coords, fill, outline=None):
        draw.rounded_rectangle(coords, radius=22, fill=fill, outline=outline, width=2 if outline else 1)
    def txt(x,y,s,color=ink,font=body_f):
        value = str(s)
        try:
            if any("\u0600" <= char <= "\u06FF" for char in value):
                draw.text((x,y), value, fill=color, font=font, direction="rtl")
            else:
                draw.text((x,y), value, fill=color, font=font)
        except (TypeError, ValueError):
            draw.text((x,y), value, fill=color, font=font)

    y=28
    box((MARGIN,y,WIDTH-MARGIN,y+132),"#EEF5FC")
    txt(66,y+22,title,blue,title_f); txt(68,y+82,f"SESSION: {session_date} | NEW YORK",muted,body_f)
    y+=150
    box((MARGIN,y,WIDTH-MARGIN,y+154),"#F5F7FA")
    txt(66,y+18,f"التوصيات المؤهلة: {len(eligible)}",ink,section_f)
    txt(66,y+78,f"حققت الهدف: {targets}",green,body_f)
    txt(350,y+78,f"ضربت الوقف: {stops}",red,body_f)
    txt(640,y+78,f"مفتوحة: {opens}","#B7791F",body_f)
    txt(66,y+120,f"إشارات محجوبة ببوابة المخاطر: {blocked_count} (مستبعدة من الأداء)","#B7791F",small_f)
    y+=174

    for section_index,(section_title,section_rows) in enumerate(sections):
        sh=section_heights[section_index]
        box((MARGIN,y,WIDTH-MARGIN,y+sh),"#F7F9FC")
        txt(66,y+18,section_title,blue,section_f)
        y+=74
        if not section_rows:
            box((60,y,WIDTH-60,y+card_h-10),"#FFFFFF","#E2E8F0")
            txt(82,y+25,"لا توجد توصيات مسجلة في هذه المجموعة",muted,body_f)
            y+=card_h
        else:
            ordered=sorted(section_rows,key=lambda r:_stamp(r.get("signal_at")) or datetime.min.replace(tzinfo=NY))
            for row in ordered:
                box((60,y,WIDTH-60,y+card_h-10),"#FFFFFF","#E2E8F0")
                symbol=str(row.get("symbol") or "N/A").upper()
                signal=str(row.get("signal") or "").upper()
                status_label,status_color=_status(row)
                if not opening_only and str(row.get("status") or "").upper() in ("ACTIVE", "EXPIRED"):
                    status_label = "مفتوح عند الإغلاق"
                perf=_performance(row)
                perf_text=f"{perf:+.2f}%" if perf is not None else "غير متاح"
                stamp=_stamp(row.get("signal_at"))
                time_text=stamp.strftime("%H:%M") if stamp else "--:--"
                txt(82,y+15,symbol,ink,symbol_f)
                txt(300,y+20,signal,green if signal=="STRONG BUY" else blue,body_f)
                txt(680,y+20,status_label,status_color,small_f)
                txt(82,y+66,f"وقت التوصية: {time_text}",muted,small_f)
                txt(82,y+102,f"الدخول: {_price(row.get('entry_price'))}",blue,body_f)
                txt(465,y+102,f"الحالي: {_price(row.get('last_price') or row.get('observed_price'))}",blue,body_f)
                txt(82,y+140,f"الهدف: {_price(row.get('target_price'))}",green,small_f)
                txt(340,y+140,f"الوقف: {_price(row.get('stop_loss'))}",red,small_f)
                txt(650,y+140,f"التغير: {perf_text}",green if perf is not None and perf>=0 else red,small_f)
                y+=card_h
        y+=18

    qr=qrcode.QRCode(version=2,box_size=5,border=2)
    qr.add_data(qr_url or report_id); qr.make(fit=True)
    qr_img=qr.make_image(fill_color="#17212F",back_color="white").convert("RGB").resize((120,120))
    box((MARGIN,y,WIDTH-MARGIN,y+194),"#EEF5FC")
    image.paste(qr_img,(66,y+34))
    txt(220,y+32,"REPORT REFERENCE",blue,small_f)
    txt(220,y+66,report_id,ink,section_f)
    txt(220,y+116,"امسح الرمز لفتح التقرير" if qr_url else "امسح الرمز لمعرفة رقم التقرير",muted,small_f)
    txt(220,y+145,"رابط آمن | أرشيف تقارير Intraday" if qr_url else "البيانات محفوظة في سجل توصيات Intraday",muted,small_f)
    txt(66,y+202,"الدخول/الحالي أزرق • الهدف أخضر • الوقف أحمر",muted,small_f)
    out=BytesIO(); image.save(out,format="PNG",optimize=True); out.seek(0)
    return out

def create_opening_report_image(session_date,recommendations,qr_url=None):
    rid=f"IN-{str(session_date).replace('-','')}-OPEN"
    rows=[r for r in (recommendations or []) if _is_opening(r)]
    return _render("INTRADAY | OPENING REPORT",session_date,rid,rows,True,qr_url=qr_url)

def create_closing_report_image(session_date,recommendations,qr_url=None):
    rid=f"IN-{str(session_date).replace('-','')}-CLOSE"
    return _render("INTRADAY | CLOSING REPORT",session_date,rid,recommendations or [],False,qr_url=qr_url)
