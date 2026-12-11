"""Phân quyền trang quản trị: danh sách quyền, vai trò mặc định, quyền của từng tài khoản."""
from sqlalchemy import select

from . import db as database
from .db import AdminRole, AdminUser, AdminUserRole, AppSetting

# mã quyền -> (tên hiển thị, nhóm). Thứ tự này là thứ tự hàng trong ma trận quyền.
PERMISSIONS = {
    "pickup": ("Phát áo, check-in: dashboard và đăng nhập trang quầy", "Vận hành"),
    "runners.view": ("Xem danh sách và chi tiết VĐV", "Vận động viên"),
    "runners.edit": ("Sửa thông tin VĐV", "Vận động viên"),
    "runners.export": ("Xuất CSV danh sách VĐV (có số điện thoại)", "Vận động viên"),
    "runners.import": ("Nhập danh sách VĐV (CSV), thêm VĐV thủ công, xoá VĐV thêm nhầm", "Vận động viên"),
    "emergency": ("Xem người liên hệ khẩn cấp của VĐV (trang quầy, dashboard; mỗi lần xem ghi nhật ký)", "Vận động viên"),
    "certs": ("Ảnh giải chạy và E-certificate (mẫu, tạo chứng nhận)", "Dữ liệu"),
    "survey.view": ("Khảo sát VĐV: xem kết quả, danh sách và câu trả lời từng người, xuất CSV", "Khảo sát"),
    "survey.manage": ("Khảo sát VĐV: bật/tắt, soạn bộ câu hỏi, cho VĐV làm lại", "Khảo sát"),
    "cert.batches": ("Chứng nhận sự kiện / workshop: tạo đợt, mẫu, danh sách người nhận, tạo, tải ZIP, gửi email, "
                     "trang tra cứu", "Chứng nhận"),
    "yb.view": ("Vào dashboard Yearbook: xem sinh viên, ảnh, thống kê", "Yearbook"),
    "yb.photos": ("Tải ảnh lên, thay ảnh, đổi tên, chuyển ảnh sang MSSV khác", "Yearbook"),
    "yb.delete": ("Xoá ảnh, khôi phục và dọn thùng rác", "Yearbook"),
    "yb.refs": ("Xem và sửa danh sách sinh viên & mã 6 số", "Yearbook"),
    "yb.export": ("Xuất CSV danh sách sinh viên, mã 6 số, thống kê", "Yearbook"),
    "yb.ceremony": ("Ảnh buổi lễ: bật/tắt tìm ảnh bằng selfie, mở/đóng khối Ảnh buổi lễ và phiếu khảo sát", "Yearbook"),
    "yb.survey": ("Phiếu khảo sát buổi lễ: xem từng phiếu (họ tên, email, SĐT), xuất CSV, xoá phiếu cho làm lại",
                  "Yearbook"),
    "ts.view": ("Vào dashboard Tuyển sinh: người chơi mini game, quà, trường, máy chủ, chatbot", "Tuyển sinh"),
    "ts.export": ("Xuất CSV người chơi mini game (có số điện thoại, email)", "Tuyển sinh"),
    "ts.manage": ("Sửa kho quà, tỉ lệ, cài đặt trò chơi, danh sách trường, công cụ test, tài liệu chatbot", "Tuyển sinh"),
    "ts.redeem": ("Quầy đổi quà: tra mã và xác nhận trao quà cho học sinh", "Tuyển sinh"),
    "events": ("Tạo, sửa, đóng/mở sự kiện", "Hệ thống"),
    "landing": ("Bật/tắt chức năng, ẩn/hiện nội dung landing", "Hệ thống"),
    "terms": ("Mở/đóng nhận racekit (mã QR, trang quầy)", "Hệ thống"),
    "admins": ("Tài khoản, vai trò & ma trận quyền", "Hệ thống"),
    "logs": ("Xem và xuất nhật ký thao tác", "Hệ thống"),
}
ALL = list(PERMISSIONS)
ADMIN_ROLE = "Quản trị viên"
DEFAULT_ROLES = [
    (ADMIN_ROLE, "Toàn quyền, gồm cả quản lý tài khoản và phân quyền.", ALL, True),
    ("Điều hành", "Vận hành giải và dữ liệu VĐV, không quản lý tài khoản.",
     [p for p in ALL if p != "admins"], False),
    ("Nhân viên quầy", "Tra cứu VĐV và phát đồ tại quầy.", ["pickup", "runners.view"], False),
    ("Chỉ xem", "Xem tổng quan và danh sách VĐV.", ["runners.view"], False),
]


# Vai trò mặc định của dashboard Yearbook: chỉ tạo một lần (đã xoá thì không tạo lại), đánh dấu trong app_settings
YEARBOOK_ROLES = [
    ("Yearbook – Quản lý", "Toàn bộ dashboard Yearbook, không quản lý tài khoản.",
     ["yb.view", "yb.photos", "yb.delete", "yb.refs", "yb.export", "yb.ceremony", "yb.survey", "logs"]),
    ("Yearbook – Biên tập ảnh", "Xem, tải lên, sửa ảnh sinh viên; không xoá, không xem mã 6 số.",
     ["yb.view", "yb.photos"]),
    ("Yearbook – Chỉ xem", "Xem sinh viên, ảnh và thống kê.", ["yb.view"]),
]
YEARBOOK_SEEDED = "roles.yearbook_seeded"
YB_PERMS = [p for p in PERMISSIONS if p.startswith("yb.")]
# Quyền Khảo sát tách khỏi "certs" (12/2026): cấp một lần cho vai trò đang có "certs" để không ai mất quyền đang dùng
SURVEY_SEEDED = "roles.survey_seeded"
SURVEY_PERMS = ["survey.view", "survey.manage"]
# Quyền "yb.survey" (12/2026): cấp một lần cho vai trò đang có "yb.ceremony"
YB_SURVEY_SEEDED = "roles.yb_survey_seeded"


def parse(text: str) -> list[str]:
    return [p for p in (text or "").split(",") if p in PERMISSIONS]


def ensure_defaults() -> None:
    """Tạo các vai trò mặc định khi chưa có vai trò nào; luôn giữ vai trò Quản trị viên đủ quyền."""
    with database.SessionLocal.begin() as db:
        roles = {r.name: r for r in db.scalars(select(AdminRole))}
        if not roles:
            for name, text, perms, system in DEFAULT_ROLES:
                db.add(AdminRole(name=name, description=text, permissions=",".join(perms), is_system=system))
        elif ADMIN_ROLE in roles:
            roles[ADMIN_ROLE].is_system = True
            roles[ADMIN_ROLE].permissions = ",".join(ALL)
        else:
            db.add(AdminRole(name=ADMIN_ROLE, description=DEFAULT_ROLES[0][1], permissions=",".join(ALL),
                             is_system=True))
        if not db.get(AppSetting, YEARBOOK_SEEDED):
            for name, text, perms in YEARBOOK_ROLES:
                if name not in roles:
                    db.add(AdminRole(name=name, description=text, permissions=",".join(perms), is_system=False))
            db.add(AppSetting(key=YEARBOOK_SEEDED, value="1"))
        if not db.get(AppSetting, SURVEY_SEEDED):
            db.flush()
            for role in db.scalars(select(AdminRole).where(AdminRole.is_system.is_(False))):
                perms = parse(role.permissions)
                if "certs" in perms:
                    role.permissions = ",".join(perms + [p for p in SURVEY_PERMS if p not in perms])
            db.add(AppSetting(key=SURVEY_SEEDED, value="1"))
        if not db.get(AppSetting, YB_SURVEY_SEEDED):
            db.flush()
            for role in db.scalars(select(AdminRole).where(AdminRole.is_system.is_(False))):
                perms = parse(role.permissions)
                if "yb.ceremony" in perms and "yb.survey" not in perms:
                    role.permissions = ",".join(perms + ["yb.survey"])
            db.add(AppSetting(key=YB_SURVEY_SEEDED, value="1"))


def role_of(db, admin_id: int) -> AdminRole | None:
    """Vai trò của tài khoản; chưa gán thì là vai trò hệ thống (Quản trị viên)."""
    link = db.get(AdminUserRole, admin_id)
    role = db.get(AdminRole, link.role_id) if link else None
    return role or db.scalar(select(AdminRole).where(AdminRole.is_system).order_by(AdminRole.id))


def is_system_admin(db, admin: AdminUser) -> bool:
    """Vai trò Quản trị viên (hệ thống). Một số phần (đơn miễn trừ, SMTP) chỉ vai trò này được làm,
    không cấp qua ma trận quyền."""
    role = role_of(db, admin.id)
    return role is None or role.is_system


def permissions_of(db, admin: AdminUser) -> set[str]:
    role = role_of(db, admin.id)
    if role is None:   # chưa có bảng vai trò (chưa chạy ensure_defaults): giữ hành vi cũ, đủ quyền
        return set(ALL)
    return set(ALL) if role.is_system else set(parse(role.permissions))


def active_managers(db, excluding: int | None = None) -> int:
    """Số tài khoản đang hoạt động còn quyền quản lý tài khoản (để không ai tự khoá mất quyền của hệ thống)."""
    count = 0
    for admin in db.scalars(select(AdminUser).where(AdminUser.is_active)):
        if admin.id != excluding and "admins" in permissions_of(db, admin):
            count += 1
    return count
