"""Cấu hình đọc từ file .env (xem .env.example)."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # Database. DB_URL (nếu có) sẽ được ưu tiên, dùng cho test.
    db_url: str = ""
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "album"
    db_password: str = ""
    db_name: str = "album"

    media_dir: Path = ROOT / "data" / "media"
    # ảnh VĐV gửi lên và chứng nhận: không công khai qua /media
    upload_dir: Path = ROOT / "data" / "uploads"
    cert_dir: Path = ROOT / "data" / "certs"

    # Chống nghẽn
    workers: int = 2              # số tiến trình nhận diện chạy song song
    max_queue: int = 60           # số yêu cầu được phép chờ
    queue_timeout: float = 45     # giây chờ tối đa
    max_upload_mb: float = 6
    cert_upload_mb: float = 40    # mẫu chứng nhận PNG/PDF và font tải lên ở dashboard
    max_upload_pixels: int = 25_000_000
    detect_per_minute: int = 60   # theo IP; wifi sự kiện thường chung 1 IP nên để rộng
    search_per_minute: int = 240
    session_ttl: int = 600
    max_sessions: int = 3000
    trust_proxy: bool = True      # tin header CF-Connecting-IP khi kết nối đến từ localhost
    # Phân luồng giờ cao điểm: request của VĐV (trang chủ, Không gian Runner) tối đa LANE_LIMIT cùng lúc,
    # còn lại xếp hàng tối đa LANE_WAIT giây (hàng dài quá LANE_QUEUE thì báo bận ngay). Nhân viên quầy và
    # trang quản trị đi luồng riêng, không phải chờ.
    lane_limit: int = 24
    lane_queue: int = 3000
    lane_wait: float = 25
    config_cache_ttl: float = 2   # giây giữ cấu hình sự kiện (sự kiện, điều khoản, công tắc) trong RAM
    # Bộ đếm lượt truy cập (app/visits.py): đếm trong RAM, lưu ra file này mỗi VISITS_SAVE_EVERY giây.
    # Chạy server thử (rushtest) ở cổng khác thì đặt file khác để không lẫn số liệu thật.
    visits_file: Path = ROOT / "data" / "visits.json"
    visits_save_every: float = 30
    # scripts/deploy.ps1 tạo file này để server tự dừng êm (xử lý nốt request, lưu bộ đếm);
    # run-server.ps1 khởi động lại với code mới. Server thử ở cổng khác nên đặt file khác.
    restart_flag: Path = ROOT / "data" / "restart.request"
    # Cổng của server để nhận thêm kết nối ở [::1] (app/loopback6.py): Cloudflare Tunnel đặt "localhost:<cổng>"
    # thì Windows phân giải ra ::1 trước. 0 = tắt (server thử ở cổng khác để 0).
    ipv6_loopback_port: int = 0

    # Nhận diện
    model_dir: Path = ROOT / "data" / "models"
    match_threshold: float = 0.58  # cosine SFace tối thiểu để coi là cùng người; càng lớn càng khắt khe
    dlib_tolerance: float = 0.5    # khoảng cách face_recognition tối đa; càng nhỏ càng khắt khe (thư viện: 0.6)
    selfie_max_side: int = 1000
    index_max_side: int = 1600
    max_faces_per_upload: int = 8
    max_results: int = 600

    # Trang chủ riêng của một sự kiện (landing page). Có LANDING_EVENT thì "/" hiện trang này,
    # còn trang tìm ảnh vẫn ở "/?e=<slug>".
    landing_event: str = ""
    landing_page: str = "hcmiu/landing.html"   # đường dẫn trong app/static

    # Vận động viên
    secret_key: str = ""              # ký mã QR nhận áo; manage.py ensure-secret tự tạo
    runner_session_ttl: int = 12 * 3600
    staff_session_ttl: int = 24 * 3600   # bỏ không quá 1 ngày thì hết (tự gia hạn khi dùng)
    runner_photo_max_side: int = 2560
    login_fail_per_minute: int = 10   # theo IP, chống dò số điện thoại

    # Email báo số BIB cho VĐV (manage.py send-emails). Gmail/Google Workspace: smtp.gmail.com, cổng 587,
    # SMTP_PASSWORD là App Password. Cổng 465 thì đặt SMTP_SSL=true.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_ssl: bool = False
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""          # địa chỉ gửi
    smtp_from_name: str = ""     # tên hiển thị; trống thì dùng tên sự kiện
    smtp_reply_to: str = ""

    # Trang quản trị. ADMIN_HOST đặt thì /admin chỉ mở ở tên miền đó (và localhost), tên miền khác trả 404.
    admin_host: str = ""
    # Dashboard tổng (vd. event-dashboard.iuoss.com): "/" là trang chọn sự kiện; ở tên miền này mở được /admin và
    # dashboard Yearbook (/yb-admin, không cần qua server yearbook). Tên miền cũ vẫn chạy song song.
    hub_host: str = ""
    public_url: str = ""   # địa chỉ trang người dùng (vd. https://run.iuoss.com), để trang quản trị dẫn link tới
    # Tên miền của link chứng nhận sự kiện / workshop (trang tra cứu, link tải trong email); trống = PUBLIC_URL
    cert_public_url: str = ""
    # Phiên admin và quầy tự gia hạn mỗi lần dùng: chỉ hết khi bỏ không quá số giây này hoặc bấm Đăng xuất.
    # Phiên được lưu (đã băm) vào SESSIONS_FILE nên khởi động lại server (deploy) không làm ai bị đăng xuất.
    admin_session_ttl: int = 7 * 24 * 3600
    sessions_file: Path = ROOT / "data" / "sessions.json"

    # Ảnh xuất ra
    preview_max_side: int = 2048
    thumb_max_side: int = 480

    # Dashboard quản lý ảnh Yearbook (yearbook.iuoss.com/admin, do server yearbook chuyển tiếp về đây).
    # /yb-admin và /api/yb chỉ mở khi request mang header X-YB-Proxy đúng YB_PROXY_SECRET; bỏ trống = tắt hẳn.
    yb_proxy_secret: str = ""
    yb_dir: Path = Path("D:/yearbook")          # thư mục dự án yearbook (data/photos, data/cache, data/refs.csv)
    yb_db_url: str = ""                         # để trống thì ghép từ YB_DB_* (MySQL riêng của yearbook)
    yb_db_host: str = "127.0.0.1"
    yb_db_port: int = 3307
    yb_db_user: str = "yearbook"
    yb_db_password: str = ""
    yb_db_name: str = "yearbook"
    yb_event: str = "le-tot-nghiep-2026"        # sự kiện Album chứa ảnh buổi lễ
    yb_google_api_key: str = ""                 # nhập ảnh từ thư mục Google Drive công khai
    yb_max_upload_mb: int = 1024                # tổng dung lượng 1 lần tải lên (zip lớn)
    yb_max_photo_mb: int = 40                   # mỗi ảnh
    drive_max_photo_mb: int = 60                # mỗi ảnh khi nhập ảnh giải chạy từ Google Drive (dashboard > Ảnh)

    # Tuyển sinh IU (mini game "Chơi game, nhận quà" + chatbot Zalo OA): hai server Node riêng trên máy này.
    # Dashboard tổng mở /ts-admin, Album chuyển tiếp tới API quản trị của game (kèm ADMIN_PIN của game) sau khi
    # đã kiểm tra tài khoản + quyền ts.*. TS_GAME_URL trống = tắt thẻ Tuyển sinh.
    ts_game_url: str = ""          # vd. http://127.0.0.1:4000 (server game, D:\tuyensinhiu-zalo\server)
    ts_game_admin_pin: str = ""    # = ADMIN_PIN trong .env của game
    ts_public_url: str = ""        # trang học sinh chơi (vd. https://tuyensinh.iuoss.com), để dẫn link
    ts_bot_url: str = ""           # vd. http://127.0.0.1:3001 (chatbot, D:\tuyensinhiu-bot); trống = không hiện
    ts_game_staff_pin: str = ""    # = STAFF_PIN của game: tab "Quầy đổi quà" trên dashboard; trống = tắt tab
    ts_bot_dir: str = ""           # thư mục chatbot (vd. D:\tuyensinhiu-bot): nhật ký hỏi đáp, sửa tài liệu kb/

    @property
    def yb_database_url(self):
        if self.yb_db_url:
            return self.yb_db_url
        return URL.create(
            "mysql+pymysql", username=self.yb_db_user, password=self.yb_db_password,
            host=self.yb_db_host, port=self.yb_db_port, database=self.yb_db_name,
            query={"charset": "utf8mb4"},
        )

    @property
    def database_url(self):
        if self.db_url:
            return self.db_url
        return URL.create(
            "mysql+pymysql", username=self.db_user, password=self.db_password,
            host=self.db_host, port=self.db_port, database=self.db_name,
            query={"charset": "utf8mb4"},
        )


settings = Settings()
