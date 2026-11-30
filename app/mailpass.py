"""Email báo BIB dạng "thẻ pass" (HTML) kèm sơ đồ đường chạy theo cự ly.

HTML email phải dùng style inline và bảng (Gmail/Outlook bỏ <style> và CSS hiện đại). Ảnh (sơ đồ) lấy từ
PUBLIC_URL để email nhẹ; tắt ảnh thì thẻ pass vẫn đọc được vì toàn bộ là chữ. Không có mã QR trong email:
Mã QR nhận Race Kit/check-in nhúng trong thẻ pass (ảnh cid:) và đính kèm PNG để tải về; quầy vẫn chặn
nhận Race Kit / check-in thì coi như VĐV đã xác nhận đơn miễn trừ (main.accept_terms_at_desk).
"""
import html
import re

from .config import settings

# Thông tin theo cự ly của HCMIU Run 2026 (giống sơ đồ và lịch trình trên landing).
COURSES = {
    "3": {"start": "07:15", "close": "07:55", "map": "/static/hcmiu/img/map-3km.jpg?v=2"},
    "6": {"start": "07:15", "close": "08:25", "map": "/static/hcmiu/img/map-6km.jpg?v=2"},
}
PICKUP = {"time": "08:30 – 16:00", "date": "02 – 03.12.2026 (thứ Tư, thứ Năm)",
          "place": "Sảnh A1, Trường Đại học Quốc tế",
          "proxy": "Không đến nhận được: VĐV vui lòng đăng ký thông tin người nhận thay tại Không gian Runner "
                   "trước ngày nhận BIB và Race Kit."}

INK, LIME, NIGHT, PAPER, MUTED = "#14106b", "#d6f56b", "#1d1896", "#f4f4fb", "#6b6d99"
FONT = "'Be Vietnam Pro','Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def course_of(distance: str) -> dict | None:
    m = re.search(r"\d+", distance or "")
    return COURSES.get(m.group(0)) if m else None


def _esc(value) -> str:
    return html.escape(str(value or "—"))


def _text_to_html(text: str) -> str:
    """Nội dung mẫu (văn bản thường) -> đoạn HTML; đường link thành thẻ <a>."""
    parts = []
    for block in re.split(r"\n\s*\n", text.strip()):
        safe = html.escape(block)
        safe = re.sub(r"(https?://[^\s<]+)", rf'<a href="\1" style="color:{NIGHT};font-weight:600">\1</a>', safe)
        safe = safe.replace("\n", "<br>")
        parts.append(f'<p style="margin:0 0 14px;font:15px/1.65 {FONT};color:#26284a">{safe}</p>')
    return "".join(parts)


def _cell(label: str, value: str, big: bool = False) -> str:
    size = "26px" if big else "18px"
    return (f'<td valign="top" style="padding:10px 0;width:50%">'
            f'<div style="font:600 11px/1.4 {FONT};letter-spacing:.18em;text-transform:uppercase;color:#a9abe6">'
            f'{label}</div><div style="font:700 {size}/1.25 {FONT};color:#ffffff">{value}</div></td>')


def build_html(values: dict, text: str, qr_cid: str = "") -> str:
    """values: các trường của mẫu (ho_ten, bib, ten_bib, cu_ly, size_ao, doi_tuong, su_kien, link)."""
    course = course_of(values.get("cu_ly", ""))
    base = (settings.public_url or "").rstrip("/")
    link = html.escape(values.get("link", ""), quote=True)
    rows = (f'<tr>{_cell("Cự ly", _esc(values.get("cu_ly")), True)}{_cell("Số BIB", _esc(values.get("bib")), True)}</tr>'
            f'<tr>{_cell("Tên trên BIB", _esc(values.get("ten_bib")))}{_cell("Size áo", _esc(values.get("size_ao")))}</tr>')
    if values.get("doi_tuong") and values.get("doi_tuong") != "—":
        rows += f'<tr>{_cell("Đối tượng", _esc(values.get("doi_tuong")))}<td></td></tr>'
    times = ""
    if course:
        times = (f'<tr><td colspan="2" style="padding:14px 0 0;border-top:1px dashed rgba(255,255,255,.3)">'
                 f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
                 f'{_cell("Xuất phát", course["start"])}{_cell("Đóng đường chạy", course["close"])}'
                 f'</tr></table></td></tr>')
    pass_card = f'''
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{INK};border-radius:20px">
  <tr><td style="padding:22px 24px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="font:600 11px/1.4 {FONT};letter-spacing:.22em;text-transform:uppercase;color:{LIME}">{_esc(values.get("su_kien"))}</td>
      <td align="right" style="font:600 11px/1.4 {FONT};letter-spacing:.22em;text-transform:uppercase;color:{LIME}">Runner pass</td>
    </tr></table>
    <div style="margin:14px 0 6px;font:700 28px/1.15 {FONT};color:#ffffff">{_esc(values.get("ho_ten"))}</div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{rows}{times}</table>
  </td></tr>
{_qr_block(qr_cid, values)}
  <tr><td style="padding:6px 24px 22px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:rgba(214,245,107,.12);border:1px solid rgba(214,245,107,.45);border-radius:14px">
      <tr><td style="padding:14px 16px;font:14px/1.6 {FONT};color:#ffffff">
        <div style="font:600 11px/1.4 {FONT};letter-spacing:.18em;text-transform:uppercase;color:{LIME};margin-bottom:4px">Nhận BIB &amp; Race Kit</div>
        <b>{PICKUP["time"]}</b> · {PICKUP["date"]}<br>{PICKUP["place"]}
        <div style="margin-top:8px;font:13px/1.55 {FONT};color:#e6e7ff">{PICKUP["proxy"]}</div>
      </td></tr>
    </table>
  </td></tr>
</table>'''
    button = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:22px auto 6px"><tr>'
              f'<td style="background:{LIME};border-radius:999px"><a href="{link}" style="display:inline-block;'
              f'padding:14px 28px;font:700 15px/1 {FONT};color:{INK};text-decoration:none">Mở Không gian Runner →</a>'
              f'</td></tr></table><p style="margin:0 0 6px;text-align:center;font:13px/1.6 {FONT};color:{MUTED}">'
              + ('Vui lòng đọc đơn miễn trừ trách nhiệm trên Không gian Runner. Khi nhận Race Kit hoặc check-in, '
                 'bạn được xem là đã đọc và đồng ý với đơn miễn trừ trách nhiệm.'
                 if qr_cid else 'Xác nhận đơn miễn trừ trách nhiệm để nhận mã QR nhận Race Kit và check-in.') + '</p>')
    course_map = ""
    if course and base:
        src = html.escape(base + course["map"], quote=True)
        course_map = (f'<div style="margin:26px 0 8px;font:600 11px/1.4 {FONT};letter-spacing:.18em;'
                      f'text-transform:uppercase;color:{MUTED}">Sơ đồ đường chạy {_esc(values.get("cu_ly"))}</div>'
                      f'<a href="{src}"><img src="{src}" width="552" alt="Sơ đồ đường chạy {_esc(values.get("cu_ly"))}" '
                      f'style="display:block;width:100%;max-width:552px;height:auto;border:0;border-radius:14px"></a>')
    return f'''<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(values.get("su_kien"))}</title></head>
<body style="margin:0;padding:0;background:{PAPER}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER}"><tr><td align="center" style="padding:24px 12px">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:22px">
    <tr><td style="padding:26px 24px 8px">
      <div style="font:800 22px/1.2 {FONT};color:{NIGHT};letter-spacing:.02em">{_esc(values.get("su_kien"))}</div>
      <div style="font:13px/1.6 {FONT};color:{MUTED}">Run for Joy · Trường Đại học Quốc tế</div>
    </td></tr>
    <tr><td style="padding:12px 24px 4px">{pass_card}</td></tr>
    <tr><td style="padding:6px 24px 0">{button}</td></tr>
    <tr><td style="padding:22px 24px 4px">{_text_to_html(text)}{course_map}</td></tr>
    <tr><td style="padding:14px 24px 26px;font:12px/1.6 {FONT};color:{MUTED}">
      Email này gửi tới bạn vì bạn đã đăng ký {_esc(values.get("su_kien"))}.
    </td></tr>
  </table>
</td></tr></table>
</body></html>'''


def _qr_block(qr_cid: str, values: dict) -> str:
    if not qr_cid:
        return ""
    return f'''
  <tr><td align="center" style="padding:6px 24px 14px">
    <table role="presentation" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:16px"><tr>
      <td style="padding:14px"><img src="cid:{qr_cid}" width="220" alt="Mã QR nhận Race Kit và check-in – BIB {_esc(values.get("bib"))}"
        style="display:block;width:220px;height:auto;border:0"></td></tr></table>
    <div style="margin:10px 0 0;font:13px/1.6 {FONT};color:#e6e7ff">Đưa mã này cho nhân viên khi nhận Race Kit và check-in ngày Raceday.<br>
      Mã QR cũng được <b style="color:{LIME}">đính kèm trong email</b> để tải về điện thoại.</div>
  </td></tr>'''
