"""Bảng dữ liệu (MySQL 8). Ảnh nằm trên ổ đĩa, DB chỉ lưu đường dẫn, mã khuôn mặt và số BIB."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary,
                        String, Text, UniqueConstraint, create_engine, event, func)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings

DEFAULT_BIB_PATTERN = r"^[A-Z]{0,2}\d{3,6}$"


class Base(DeclarativeBase):
    pass


MYSQL = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (MYSQL,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="other")  # run | graduation | other
    source_dir: Mapped[str] = mapped_column(String(500))
    bib_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    bib_pattern: Mapped[str] = mapped_column(String(100), default=DEFAULT_BIB_PATTERN)
    access_code_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    allow_original: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Photo(Base):
    __tablename__ = "photos"
    __table_args__ = (UniqueConstraint("event_id", "path_hash", name="uq_photo_path"), MYSQL)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    rel_path: Mapped[str] = mapped_column(String(700))
    path_hash: Mapped[str] = mapped_column(String(64))
    file_size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    token: Mapped[str] = mapped_column(String(32), unique=True)  # tên file công khai, không đoán được
    status: Mapped[str] = mapped_column(String(10), default="done")  # done | error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Face(Base):
    __tablename__ = "faces"
    __table_args__ = (Index("ix_faces_event_id_id", "event_id", "id"), MYSQL)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    photo_id: Mapped[int] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), index=True)
    # 128 số float32 SFace + 128 số float32 dlib (face_recognition) = 1024 byte; trên MySQL là BLOB
    encoding: Mapped[bytes] = mapped_column(LargeBinary(1024))


class Bib(Base):
    __tablename__ = "bibs"
    __table_args__ = (Index("ix_bibs_event_number", "event_id", "number"), MYSQL)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    photo_id: Mapped[int] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(16))
    confidence: Mapped[float] = mapped_column(Float)


class Runner(Base):
    """Vận động viên, nhập từ file đăng ký (manage.py import-runners)."""
    __tablename__ = "runners"
    __table_args__ = (UniqueConstraint("event_id", "bib", name="uq_runner_bib"), MYSQL)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    bib: Mapped[str] = mapped_column(String(16))           # đã chuẩn hoá: chữ hoa và số
    bib_name: Mapped[str] = mapped_column(String(100), default="")
    full_name: Mapped[str] = mapped_column(String(200))
    distance: Mapped[str] = mapped_column(String(50), default="")
    shirt_size: Mapped[str] = mapped_column(String(20), default="")
    phone: Mapped[str] = mapped_column(String(20))          # chỉ gồm chữ số, dạng 0xxxxxxxxx
    # ảnh VĐV gửi lên để ghép vào chứng nhận, lưu tại UPLOAD_DIR/<event_id>/<photo_token>.jpg
    photo_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    photo_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # chứng nhận do BTC làm sẵn, lưu tại CERT_DIR/<event_id>/<certificate_file>
    certificate_token: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    certificate_file: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # dành cho tính năng điều khoản và nhận áo (chưa dùng), khai báo sẵn để khỏi ALTER TABLE
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    shirt_received_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RunnerProxy(Base):
    """Người nhận racekit thay do chính VĐV khai báo trước trên Không gian Runner.
    Quầy chỉ phát cho người nhận thay khi VĐV đã khai báo ở đây."""
    __tablename__ = "runner_proxies"
    __table_args__ = (MYSQL,)

    runner_id: Mapped[int] = mapped_column(ForeignKey("runners.id", ondelete="CASCADE"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(20))
    id_last4: Mapped[str] = mapped_column(String(4), default="")   # 4 số cuối CCCD người nhận thay, để quầy đối chiếu
    declared_at: Mapped[datetime] = mapped_column(DateTime)


class RunnerMedal(Base):
    """Huy chương đã phát ở vạch đích. Khoá chính runner_id: mỗi BIB chỉ phát một lần
    (hai máy quét cùng lúc thì máy sau bị lỗi trùng khoá, không phát lần 2)."""
    __tablename__ = "runner_medals"
    __table_args__ = (MYSQL,)

    runner_id: Mapped[int] = mapped_column(ForeignKey("runners.id", ondelete="CASCADE"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    given_at: Mapped[datetime] = mapped_column(DateTime)
    given_by: Mapped[str] = mapped_column(String(64), default="")


class RunnerSurvey(Base):
    """Khảo sát VĐV làm trước khi nhận chứng nhận (app/surveys.py). Mỗi VĐV một dòng, gửi một lần;
    `answers`: JSON {mã câu hỏi: câu trả lời}, lựa chọn ghi bằng chữ (sửa bộ câu hỏi không làm lệch câu trả lời cũ)."""
    __tablename__ = "runner_surveys"
    __table_args__ = (MYSQL,)

    runner_id: Mapped[int] = mapped_column(ForeignKey("runners.id", ondelete="CASCADE"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    answers: Mapped[str] = mapped_column(Text, default="{}")
    submitted_at: Mapped[datetime] = mapped_column(DateTime)


class YbCeremonyMatch(Base):
    """Ảnh buổi lễ (sự kiện YB_EVENT) có khuôn mặt khớp ảnh kỷ yếu của một sinh viên (app/yb_match.py).
    Quét lại một MSSV thì xoá các dòng cũ của MSSV đó rồi ghi mới; xoá ảnh buổi lễ thì dòng tự mất (CASCADE)."""
    __tablename__ = "yb_ceremony_matches"
    __table_args__ = (MYSQL,)

    mssv: Mapped[str] = mapped_column(String(20), primary_key=True)
    photo_id: Mapped[int] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), primary_key=True, index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float)   # độ giống 0..1 như tìm ảnh bằng selfie
    matched_at: Mapped[datetime] = mapped_column(DateTime)


class CertBatch(Base):
    """Đợt chứng nhận (workshop, hội thảo, sự kiện khác) không gắn với VĐV (app/certbatch.py, dashboard /cert-admin).
    `config`: JSON mẫu + các dòng chữ như certgen; `columns`: JSON [{key, label}] các cột của danh sách người nhận;
    `mail`: JSON mẫu email riêng của đợt."""
    __tablename__ = "cert_batches"
    __table_args__ = (MYSQL,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    config: Mapped[str | None] = mapped_column(Text, nullable=True)
    columns: Mapped[str] = mapped_column(Text, default="[]")
    mail: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)   # trang tra cứu công khai đang mở
    lookup: Mapped[str] = mapped_column(String(16), default="any")    # email | code | any
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CertRecipient(Base):
    """Người nhận chứng nhận của một đợt. `data`: JSON {cột: giá trị}; `name`, `email` chép ra để tìm và sắp xếp.
    `code`: mã tra cứu ngẫu nhiên; `cert_token`: chìa khoá link xem/tải (đổi mỗi lần tạo lại)."""
    __tablename__ = "cert_recipients"
    __table_args__ = (UniqueConstraint("batch_id", "code", name="uq_cert_recipient_code"), MYSQL)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("cert_batches.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(200), default="", index=True)
    data: Mapped[str] = mapped_column(Text, default="{}")
    cert_file: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cert_token: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    made_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    mailed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    mailed_file: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mailed_to: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RunnerProfile(Base):
    """Thông tin thêm của VĐV (bảng riêng để bảng runners không phải ALTER TABLE).
    Số CCCD không lưu nguyên văn, chỉ lưu HMAC(SECRET_KEY) để so khi đăng nhập."""
    __tablename__ = "runner_profiles"
    __table_args__ = (Index("ix_profile_id_hash", "event_id", "id_hash"), MYSQL)

    runner_id: Mapped[int] = mapped_column(ForeignKey("runners.id", ondelete="CASCADE"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    id_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    email: Mapped[str] = mapped_column(String(200), default="")
    category: Mapped[str] = mapped_column(String(50), default="")   # sinh viên, giảng viên, cựu SV, khách lẻ...
    email_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # người nhận đồ thay (uỷ quyền); trống là VĐV tự nhận
    proxy_name: Mapped[str] = mapped_column(String(200), default="")
    proxy_phone: Mapped[str] = mapped_column(String(20), default="")


class EventSettings(Base):
    """Cấu hình thêm của sự kiện, để bảng events không phải ALTER TABLE."""
    __tablename__ = "event_settings"
    __table_args__ = (MYSQL,)

    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    terms: Mapped[str | None] = mapped_column(Text, nullable=True)          # điều khoản cam kết VĐV phải đọc
    terms_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    staff_code_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)  # mã của nhân viên phát áo


class AdminUser(Base):
    """Tài khoản trang quản trị (/admin). Tạo tài khoản đầu tiên bằng manage.py add-admin."""
    __tablename__ = "admin_users"
    __table_args__ = (MYSQL,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AdminLog(Base):
    """Nhật ký thao tác của quản trị viên."""
    __tablename__ = "admin_logs"
    __table_args__ = (MYSQL,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(String(500), default="")
    # giờ máy chủ (như các mốc nhận áo, xác nhận điều khoản), không dùng giờ của DB
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class EventOption(Base):
    """Cờ bật/tắt theo sự kiện (ẩn/hiện khối trên landing, tạm đóng tìm ảnh, chứng nhận...).
    Dạng khoá-giá trị để thêm cờ mới không phải ALTER TABLE. Xem app/features.py."""
    __tablename__ = "event_options"
    __table_args__ = (MYSQL,)

    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(500), default="")


class AppSetting(Base):
    """Cấu hình chung chỉnh trên trang quản trị (vd. SMTP). Giá trị bí mật lưu đã mã hoá (security.seal)."""
    __tablename__ = "app_settings"
    __table_args__ = (MYSQL,)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class AdminRole(Base):
    """Vai trò của tài khoản quản trị; quyền lưu dạng danh sách mã cách nhau bởi dấu phẩy (xem app/permissions.py)."""
    __tablename__ = "admin_roles"
    __table_args__ = (MYSQL,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(String(300), default="")
    permissions: Mapped[str] = mapped_column(Text, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)   # vai trò Quản trị viên: đủ quyền, không sửa/xoá
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AdminUserRole(Base):
    """Vai trò của từng tài khoản (bảng riêng để admin_users không phải ALTER TABLE).
    Tài khoản chưa có dòng ở đây (tạo trước khi có phân quyền, hoặc bằng manage.py add-admin) là Quản trị viên."""
    __tablename__ = "admin_user_roles"
    __table_args__ = (MYSQL,)

    admin_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("admin_roles.id"))


def make_engine(url=None):
    url = url or settings.database_url
    if str(url).startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _fk_on(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

        return engine
    return create_engine(url, pool_size=10, max_overflow=10, pool_pre_ping=True, pool_recycle=3600)


engine = make_engine()
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)
