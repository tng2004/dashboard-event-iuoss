# CLAUDE.md

Album ảnh sự kiện (giải chạy, lễ tốt nghiệp...): người tham gia gửi selfie hoặc nhập số BIB để tìm ảnh có mình. Với giải chạy còn có trang vận động viên (`/runner?e=<slug>`): đăng nhập bằng số BIB + số điện thoại để xem thông tin đăng ký, size áo, xác nhận điều khoản cam kết, lấy mã QR nhận áo, gửi ảnh sau khi chạy và tải chứng nhận (e-certificate). Nhân viên phát áo dùng `/staff?e=<slug>`, đăng nhập bằng tài khoản dashboard có quyền `pickup`: quét QR (camera trong trang: `BarcodeDetector` nếu trình duyệt có, không thì gửi khung hình JPEG lên `/staff/scan` để OpenCV đọc trong bộ nhớ, không lưu; hoặc máy quét cầm tay) bằng camera điện thoại (QR là đường dẫn tới trang này) hoặc nhập số BIB.

Stack: Python 3.12, FastAPI, SQLAlchemy 2, MySQL 8 (test dùng SQLite), YuNet (tìm mặt) + SFace (OpenCV) + face_recognition (dlib), RapidOCR, OpenCV. Frontend là HTML/CSS/JS thuần, không có bước build. Chạy trên Windows.

## Lệnh

```powershell
.\scripts\setup.ps1                                    # tạo .venv, cài thư viện, tạo .env, tải mô hình
.\.venv\Scripts\python.exe manage.py download-models   # tải YuNet + SFace vào data\models (MODEL_DIR)
.\.venv\Scripts\python.exe manage.py setup-mysql       # tạo DB + user; hỏi mật khẩu root (người dùng tự chạy)
.\.venv\Scripts\python.exe manage.py add-event <slug> --name "..." --source D:\anh [--kind run] [--bib] [--code ...] [--allow-original]
.\.venv\Scripts\python.exe manage.py index <slug> [--watch] [--jobs N] [--retry-errors] [--reindex]
.\scripts\run-server.ps1                               # http://127.0.0.1:8100, tự khởi động lại
.\scripts\install-task.ps1                             # cài Task Scheduler "Album Server": chạy run-server.ps1 ẩn khi đăng nhập
.\deploy.bat [-SkipTests]                              # chạy test, khởi động lại server êm (data
estart.request), chờ /health; nhật ký logs\deploy.log
.\deploy.bat -AutoOn | -AutoOff                        # tác vụ "Album Auto Deploy" mỗi 2 phút: commit mới (sạch, có origin thì kéo về) -> deploy; server tắt hẳn -> bật lại
.\.venv\Scripts\python.exe manage.py visits [--days N]   # bộ đếm lượt truy cập theo ngày
.\.venv\Scripts\python.exe -m pytest -q                # test
.\.venv\Scripts\python.exe scripts\loadtest.py selfie.jpg --event <slug> --users 50
.\.venv\Scripts\python.exe scripts
ushtest.py --base http://127.0.0.1:8199 --levels 250 --no-static   # giờ cao điểm: N máy cùng đăng nhập Không gian Runner (chạy server thử ở cổng khác, nên chạy 4 bản song song vì 1 bản chỉ đẩy được ~130 req/s)
```

Lệnh quản trị khác: `list-events`, `open-event`, `close-event`, `delete-event` (xoá dữ liệu, giữ ảnh gốc).

Vận động viên:
```powershell
.\.venv\Scripts\python.exe manage.py import-runners <slug> dang-ky.csv   # CSV UTF-8; chạy lại để cập nhật theo BIB
.\.venv\Scripts\python.exe manage.py export-photos <slug> --out D:\anh-vdv  # ảnh VĐV đã gửi, tên <BIB>.jpg
.\.venv\Scripts\python.exe manage.py assign-certs <slug> --dir D:\chung-nhan # file <BIB>.pdf/.jpg/.png
.\.venv\Scripts\python.exe manage.py set-terms <slug> dieu-khoan.txt       # sửa lại thì VĐV phải xác nhận lại
.\.venv\Scripts\python.exe manage.py pickup <slug> on|off                   # mở/đóng nhận racekit (QR của VĐV + trang /staff)
.\.venv\Scripts\python.exe manage.py ensure-secret                          # tạo SECRET_KEY (ký mã QR)
.\.venv\Scripts\python.exe manage.py add-admin <tên> [--name "Họ tên"]      # tạo tài khoản /admin hoặc đặt lại mật khẩu (nhập ẩn)
.\.venv\Scripts\python.exe manage.py add-admin <tên> --link                 # in link dùng 1 lần, 30 phút, để tự đặt mật khẩu trên web
.\.venv\Scripts\python.exe manage.py list-admins
.\.venv\Scripts\python.exe manage.py watch-data <slug> [--out D:\HCMIU-Run-Data] [--every 60] [--once]  # chạy ngầm: xuất nhat-ky.csv, tinh-trang-vdv.csv, tong-hop.csv để tổng hợp bằng Excel (app/datawatch.py)
```

Trang quản trị: tài khoản trong bảng `admin_users` (mật khẩu băm scrypt, ít nhất 8 ký tự), phiên trong RAM qua header `X-Admin-Session`, mọi thao tác ghi vào `admin_logs`. Endpoint admin dùng `Depends(get_admin)`/`Depends(admin_event)` (thấy cả sự kiện đã đóng). Khi đặt `ADMIN_HOST` (hiện là `run-dashboard.iuoss.com`), middleware trả 404 cho `/admin` và `/api/admin/*` ở tên miền khác; `localhost` chỉ được chấp nhận khi không có header `CF-Connecting-IP`. `PUBLIC_URL` là tên miền người dùng để trang admin dẫn link. Dashboard tổng: đặt `HUB_HOST` (`event-dashboard.iuoss.com`) thì ở tên miền đó `/` là trang chọn sự kiện (`app/static/hub/`, API `GET /api/admin/hub`; hai mảng riêng: giải chạy mở `/admin`, còn lễ tốt nghiệp và Yearbook là một, gộp một thẻ mở `/yb-admin` gồm cả ảnh buổi lễ `YB_EVENT`, cần quyền `yb.view`), `/admin?e=<slug>` mở đúng sự kiện, `/yb-admin` + `/api/yb/*` mở thẳng không cần `X-YB-Proxy` (tài nguyên ở `/admin/assets`, `/admin/fonts`); đăng nhập một lần nhờ khoá chung `admin:session` (yb.js đọc thêm khoá này khi ở `/yb-admin`). Tên miền cũ (`ADMIN_HOST`, yearbook.iuoss.com/admin) chạy song song. Xoá sự kiện không có trên web (chỉ `delete-event`).

Cài thư viện: `face_recognition` và `rapidocr-onnxruntime` nằm trong `requirements-nodeps.txt` và phải cài bằng `--no-deps` (nếu không sẽ kéo theo `dlib` cần biên dịch và `opencv-python` trùng bản headless). Thư viện phụ thuộc của chúng khai báo tay trong `requirements.txt` (dùng `dlib-bin` dựng sẵn).

## Cấu trúc

| File | Vai trò |
|---|---|
| `app/main.py` | API và web server: `detect` (bước 1) → `search` (bước 2), tìm BIB, tải ảnh gốc |
| `app/indexer.py` | Đồng bộ thư mục ảnh gốc vào DB, tạo ảnh preview/thumb |
| `app/vision.py` | Giải mã ảnh, tìm mặt, đọc BIB |
| `app/face_models.py` | Tải và kiểm tra mô hình ONNX (ghim SHA-256) |
| `app/runners.py` | Nhập danh sách VĐV, gán chứng nhận, xuất ảnh VĐV |
| `app/matcher.py` | So khớp mặt bằng ma trận numpy trong RAM |
| `app/limits.py` | Giới hạn body, tần suất, hàng đợi, phiên tạm |
| `app/db.py`, `app/config.py`, `app/security.py` | Model, cấu hình từ `.env`, băm mã sự kiện |
| `app/static/` | Giao diện: `index.html` tìm ảnh, `runner.html` trang VĐV, `staff.html` quầy phát áo (2 bước: quét/nhập rồi thông tin VĐV; mọi thao tác huỷ hỏi lại 2 lần bằng hộp trong trang, không dùng `window.confirm`); font tự lưu trong `fonts/` |
| `app/static/hcmiu/` | Trang chủ HCMIU Run 2026 (landing): hiện ở `/` khi đặt `LANDING_EVENT`, gọi cùng API tìm ảnh/VĐV của sự kiện đó. Nội dung giải (lịch trình, giá vé, size áo) viết thẳng trong HTML/JS |
| `app/admin.py`, `app/static/admin/` | Trang quản trị `/admin` (tông màu HCMIU Run): tổng quan, phát áo, huy chương (VĐV đăng ký có huy chương: đã nhận / chưa nhận theo cự ly, ai phát lúc nào, xuất CSV; quyền `pickup` hoặc `runners.view`), VĐV (tìm/sửa/xuất CSV, thêm tay, xoá VĐV thêm nhầm khi chưa có hoạt động), nhập CSV, Ảnh (xử lý ảnh giải chạy; gán chứng nhận theo thư mục chỉ còn ở CLI `assign-certs`), E-certificate theo mẫu, sự kiện, điều khoản + mã phát áo, tài khoản admin, nhật ký |
| `app/permissions.py` | Quyền admin, vai trò mặc định (`admin_roles`, `admin_user_roles`); endpoint dùng `Depends(need("quyền"))` |
| `app/yb_admin.py`, `app/yearbook.py`, `app/yb_jobs.py`, `app/static/yb/` | Dashboard quản lý ảnh Yearbook (`/yb-admin`, API `/api/yb`), người dùng mở ở `yearbook.iuoss.com/admin` (server yearbook Node chuyển tiếp, `D:\yearbook\src\ybproxy.js`). Đọc/ghi thẳng dữ liệu yearbook: MySQL riêng (`YB_DB_*`, cổng 3307: `photos`, `access_log`, `download_log`, `survey_tickets`, thêm bảng `photo_trash`), ảnh `YB_DIR/data/photos/<MSSV>/`, cache `YB_DIR/data/cache`, `YB_DIR/data/refs.csv` (CRLF, không BOM; bản cũ lưu `data/refs-history`). Chức năng: tổng quan, sinh viên & ảnh (tải lên, thay, đổi tên/chuyển MSSV, xoá vào thùng rác `data/trash`), nhập zip/Google Drive chạy nền, mã 6 số (sửa, tạo, nhập CSV có xem trước), kiểm tra DB ↔ ổ đĩa, ảnh buổi lễ (sự kiện `YB_EVENT`, bật/tắt tìm ảnh), hoạt động, nhật ký (`action` bắt đầu bằng "Yearbook:"), tài khoản & ma trận quyền (dùng chung với `/admin`) |
| `app/features.py` | Bật/tắt chức năng và ẩn/hiện khối landing theo sự kiện (`event_options`); `photos`/`certificate` bị chặn ở máy chủ khi tắt; `upload` (Gửi ảnh nhận chứng nhận, tắt khi chứng nhận đã mở cho mọi VĐV): máy chủ chặn `POST .../runner/photo`, Không gian Runner và landing ẩn mục gửi ảnh; `racekit` (tắt khi giải đã xong): Không gian Runner ẩn thẻ VĐV có mã QR, đơn miễn trừ, uỷ quyền, liên hệ khẩn cấp (máy chủ chặn `.../runner/qr`, `qr.png`, `proxy`), chỉ còn chứng nhận, gửi ảnh/minh chứng, tìm ảnh |
| `app/certgen.py` | E-certificate theo mẫu (dashboard > E-certificate): mẫu PNG/JPG hoặc PDF (trang 1), ghi **họ tên VĐV**, tuỳ chọn thêm **số BIB** và **cự ly** (mỗi loại một dòng `key` = `ho_ten`/`bib`/`cu_ly`, có chữ đứng trước/sau, máy chủ dựng `text` qua `certgen.field_from`; luôn có họ tên; cấu hình cũ không có `key` coi là họ tên; sửa họ tên/cự ly thì bản tự tạo được tạo lại; admin chỉnh vị trí, font, cỡ, màu, căn lề, IN HOA, bề rộng tối đa theo tỉ lệ trang; tên dài tự thu nhỏ; hiệu ứng chữ `effect` none/outline/shadow/sticker với `effect_color`/`effect_color2` (các lớp chữ chồng nhau theo `certgen.effect_layers`, giữ khớp `effectLayers` trong admin.js; PDF vẫn là chữ vector); font sang trọng đi kèm trong `app/certfonts` (Google Fonts, giấy phép OFL kèm theo, đã kiểm tra đủ dấu tiếng Việt: Great Vibes, Imperial Script, Corinthia, Dancing Script, Playfair Display, EB Garamond, Cormorant Garamond), font Windows có tiếng Việt, hoặc .ttf tải lên `CERT_DIR/_fonts`; thêm font mới phải kiểm tra đủ dấu tiếng Việt). Trang chỉnh (mẫu rộng hết, thanh chỉnh bên dưới, mỗi dòng một màu, hoàn tác) vẽ chữ ngay trên trình duyệt bằng canvas: nền lấy từ `.../certificates/background`, font từ `/certificates/fonts/<key>/file` (nạp bằng `FontFace` từ dữ liệu nên hợp CSP; header `X-Font-Ascent/Descent` là số đo máy chủ dùng), đặt chữ giống hệt `certgen._layout` (sửa một bên thì sửa cả `drawCert` trong admin.js); "So với bản thật" gọi `.../certificates/preview`. Cấu hình JSON ở `app_settings` khoá `cert.<event_id>`, file mẫu `CERT_DIR/<event_id>/templates/`. Xem lại chứng nhận đã tạo (bảng "Từng vận động viên": nút Xem / Tải riêng, chế độ Lưới ảnh, xem lớn lật ← →): `GET .../runners/<bib>/certificate/view?size=s|l` trả JPEG dựng từ chính file của VĐV, đệm ở `CERT_DIR/<event_id>/_thumbs/<tên file>.<cỡ>.jpg` (`certgen.thumbnail`; thay/xoá file chứng nhận thì gọi `certgen.drop_thumbs`). Xem và Tải luôn là hai nút riêng ở mọi nơi (dashboard, chi tiết VĐV, Không gian Runner, landing): VĐV xem bằng `GET /api/events/<slug>/certificates/<token>/view` (ảnh JPEG, cùng điều kiện với link tải). Bản tạo ra có tên bắt đầu `auto.` (phân biệt bản gán tay), tạo hàng loạt bằng một luồng nền (trạng thái trong RAM); sửa họ tên thì bản tự tạo được tạo lại. Chứng nhận dạng ảnh (mẫu ảnh, hoặc PDF xuất PNG/JPG) luôn tối thiểu 4K: 3840 px cạnh dài (`MIN_LONG_SIDE`, mẫu nhỏ được phóng LANCZOS rồi mới vẽ tên; JPEG chất lượng 97). Mẫu PDF cần `pypdfium2`: xuất PDF thì chèn chữ vector + nhúng font vào PDF gốc; PDFium không an toàn đa luồng nên mọi lời gọi đi qua `_pdfium_lock` |
| `app/certbatch.py`, `app/cert_admin.py`, `app/certlocate.py`, `app/static/certs/` | Module Chứng nhận sự kiện / workshop, tách khỏi giải chạy (`/cert-admin`, thẻ "Chứng nhận" trên dashboard tổng; quyền `cert.batches`). Mỗi **đợt** (bảng `cert_batches`) có mẫu, cột tuỳ ý (`columns` JSON: `ho_ten` luôn có, `email`, cột thêm tự đặt khoá không dấu qua `certlocate.column_key`), danh sách người nhận (`cert_recipients`, khoá `(batch_id, code)`, `code` 8 ký tự là mã tra cứu, giá trị cột trong `data` JSON; nhập CSV/xlsx: cập nhật theo email, không có email thì theo họ tên). Dòng chữ trên chứng nhận là `text` có chữ cố định + `{cot}` (dùng lõi `certgen`, cùng font, cùng trình chỉnh canvas với E-certificate giải chạy, chép từ admin.js sang certs.js: sửa `drawCert` thì sửa cả hai). Nạp mẫu thì `certlocate.locate` tự định vị: mã giữ chỗ `{Họ tên}`/`«x»`/`<<x>>` trong PDF (đọc vị trí, cỡ, font rồi xoá mã khỏi PDF) → dòng chấm → câu dẫn ("Chứng nhận…") → đường kẻ; mẫu ảnh thì tìm khoảng trống. Tạo hàng loạt / gửi email chạy nền một việc mỗi lúc (RAM), file ở `CERT_DIR/_batches/<id>/`, tải ZIP. Trang tra cứu công khai `/chung-nhan/<slug>` (link trong email theo `CERT_PUBLIC_URL`, trống thì `PUBLIC_URL`) (API `/api/certs/*`, tra bằng email và/hoặc mã, giới hạn 20 lần/phút/IP, chỉ khi bật `is_public`). E-certificate của giải chạy giữ nguyên |
| `app/certmail.py` | Gửi e-certificate qua email (dashboard > E-certificate, bước 4 và bảng "Từng vận động viên"): SMTP dùng chung `mailer.smtp_config` (Quản trị viên sửa được ngay trên trang này), mẫu email riêng theo sự kiện ở `app_settings` khoá `certmail.<event_id>` (tiêu đề, nội dung có trường `{ho_ten}`..., đính kèm file hay không; email có cả bản HTML). Trạng thái đã gửi từng VĐV ở `event_options` khoá `certmail.<runner_id>` (JSON `at`/`file`/`to`): `file` khác chứng nhận hiện tại = "đã gửi bản cũ", lần gửi "chưa gửi" sau sẽ gửi lại. Mặc định "không nhận phản hồi": Reply-To = địa chỉ no-reply (tự đặt hoặc `no-reply@<tên miền gửi>`), header `Auto-Submitted`, dòng nhắc cuối thư. Gửi từng VĐV hoặc hàng loạt (chạy nền, một đợt mỗi lúc, trạng thái trong RAM); quyền `certs` |
| `app/proofs.py` | Minh chứng hoàn thành: công tắc theo sự kiện `event_options` khoá `proof.required`; khi bật, VĐV gửi 1–3 ảnh ở Không gian Runner (`POST .../runner/proof`, nén lại bỏ EXIF, lưu `UPLOAD_DIR/<event_id>/proof/`), admin duyệt ở dashboard > E-certificate (`/api/admin/events/<slug>/proofs`). Bản ghi mỗi VĐV ở `event_options` khoá `proof.<runner_id>` (JSON trạng thái pending/approved/rejected, token ảnh, lý do). Chưa duyệt thì máy chủ chặn tải chứng nhận (`proofs.can_download`, kể cả bản gán tay) và không gửi email chứng nhận (`certmail._locked`). VĐV đã nhận huy chương ở vạch đích (`runner_medals`) coi như đã hoàn thành: mở chứng nhận ngay, không cần/không gửi được minh chứng (`proofs.unlocked_ids`); phát huy chương thì tự tạo chứng nhận theo mẫu nếu chưa có bằng một luồng nền (`certgen.queue_missing`); huỷ phát thì khoá lại. Duyệt: tạo chứng nhận theo mẫu nếu chưa có + email kèm file (luồng nền); từ chối: bắt buộc lý do, email báo, VĐV gửi lại. VĐV đã gửi minh chứng thì không xoá được |
| `app/emergency.py` | Người liên hệ khẩn cấp của VĐV: `event_options` khoá `emergency.<runner_id>` (JSON `n`/`p`/`r`/`at`/`src`), không đổi schema. Nguồn: cột trong file đăng ký (`runners.COLUMNS` `emergency_*`; ô trống không xoá, không ghi đè bản VĐV tự sửa `src=runner`) và VĐV tự khai/sửa ở Không gian Runner (`PUT .../runner/emergency`). Chỉ mở khi bấm xem: trang quầy `GET .../staff/emergency` (chi tiết VĐV ở quầy chỉ có `has_emergency`) và chi tiết VĐV trên dashboard `GET /api/admin/events/<slug>/runners/<bib>/emergency`; cần quyền `emergency`, mỗi lần xem ghi nhật ký "Xem liên hệ khẩn cấp", `Cache-Control: no-store`. Không đưa vào danh sách, xuất CSV hay dữ liệu VĐV thông thường |
| `app/mailer.py` | Email báo BIB cho VĐV qua SMTP (`send-emails`) hoặc xuất CSV mail merge (`export-mail`); mẫu email soạn trên dashboard lưu ở `app_settings` (`mail.subject`, `mail.body`), chưa soạn thì dùng `DEFAULT_TEMPLATE` |
| `app/mailpass.py` | Bản HTML "thẻ pass" của email báo BIB (style inline, bảng), giờ xuất phát/đóng đường và sơ đồ theo cự ly viết thẳng trong `COURSES` (lịch nhận Race Kit chỉ ở nội dung mẫu email, không lặp trên thẻ pass). Có mã QR nhận đồ (nhúng `cid:` + đính kèm PNG `QR-BIB-<bib>.png`), quy tắc ngầm: nhận Race Kit / check-in (quầy và dashboard) thì tự ghi nhận VĐV đã xác nhận đơn miễn trừ (`accept_terms_at_desk`, có nhật ký) |
| `app/visits.py` | Bộ đếm lượt truy cập: lượt xem trang (`/`, `/runner`, `/staff`, `/admin`), người truy cập/ngày (HMAC của ngày + IP + User-Agent, chỉ giữ trong ngày), VĐV vào Không gian Runner (đếm ở `get_runner` và đăng nhập). Trong RAM, lưu `VISITS_FILE` mỗi 30 giây và khi tắt; lần đầu tính sẵn VĐV đã xác nhận miễn trừ trên web hoặc khai báo người nhận thay. Xem ở Tổng quan dashboard (`/api/admin/visits`) |
| `scripts/deploy.ps1`, `scripts/auto-deploy.ps1` | Deploy tại chỗ (server chạy thẳng từ thư mục này): test → khởi động lại êm qua `RESTART_FLAG` → kiểm tra `/health`; commit đã deploy ở `data/deploy-state.json`. Auto deploy chỉ chạy khi cây làm việc sạch, commit hỏng thì không thử lại |
| `manage.py` | CLI quản trị |

## Ràng buộc cần giữ

**Tiến trình**
- Web server chạy đúng **1 tiến trình uvicorn** (không thêm `--workers`): phiên, hàng đợi, rate limit và chỉ mục khuôn mặt đều nằm trong RAM. Tăng tải bằng `WORKERS` (số tiến trình con nhận diện).
- Indexer là tiến trình riêng, độ ưu tiên thấp, để không giành tài nguyên với web.
- `vision.py` chạy trong `ProcessPoolExecutor`: không import database, thư viện nặng chỉ nạp khi cần, hàm gửi sang tiến trình con phải pickle được. Giữ OpenCV và OCR ở 1 luồng.
- `app/__init__.py` đặt `OPENBLAS_NUM_THREADS=1` trước khi numpy được import (nếu không, mỗi tiến trình tốn thêm khoảng 600 MB bộ nhớ trên máy này). Script mới dùng numpy phải import `app` trước.
- Việc nhận diện nặng trong request phải đi qua `Gate` và process pool, không chạy trên event loop.
- Giờ cao điểm: `limits.Lanes` phân luồng: `/api/site`, `/api/events`, `/api/events/<slug>/runner/...` tối đa `LANE_LIMIT` request cùng lúc, còn lại xếp hàng (503 + Retry-After khi quá `LANE_WAIT`/`LANE_QUEUE`, trình duyệt tự thử lại); quầy `/staff` và `/api/admin` không qua hàng đợi. Giữ `LANE_LIMIT` < 40 (threadpool) và `--limit-concurrency` cao (2000) trong `run-server.ps1`. Đo 30/11/2026: khoảng 400 req/s, 1000 máy cùng lúc xong trong ~17–25 s, 3000 máy vẫn thành công 100%.
- Cấu hình đọc nhiều (sự kiện, điều khoản, công tắc, `/api/site`, `/api/events`) giữ trong `features.CACHE` `CONFIG_CACHE_TTL` giây; ghi qua `/api/admin` thì xoá ngay, sửa bằng CLI có hiệu lực sau tối đa TTL. Test đặt TTL = 0.

**Dữ liệu**
- Không có migration. `init_db()` chỉ `create_all`, nên thêm/sửa cột trên bảng đã có phải `ALTER TABLE` thủ công. Hỏi người dùng trước khi đổi schema.
- Code phải chạy được trên cả MySQL và SQLite.
- Mỗi khuôn mặt (khung do YuNet tìm) lưu 1024 byte trong `Face.encoding`: 128 số `float32` SFace (độ dài 1, so bằng cosine với `MATCH_THRESHOLD`) rồi 128 số `float32` dlib của face_recognition (so bằng khoảng cách với `DLIB_TOLERANCE`). Chỉ khớp khi CẢ HAI cùng đạt ngưỡng. Mã khác kích thước hoặc phần SFace không dài 1 thì không bao giờ khớp. Đổi mô hình hay định dạng thì phải chạy `index --reindex`.
- face_recognition tốn khoảng 210 ms cho mỗi khuôn mặt trên máy này (SFace khoảng 10 ms), và mỗi tiến trình nhận diện tốn khoảng 290 MB RAM.
- `FaceIndex` phát hiện thay đổi qua số lượng và `id` lớn nhất của `Face`: chỉ thêm hoặc xoá dòng, không sửa `encoding` tại chỗ.
- Mỗi lần xử lý lại ảnh phải sinh `token` mới, vì `/media` được cache `immutable` một năm.
- Indexer chỉ xử lý lại khi kích thước hoặc mtime của file đổi; đổi `INDEX_*` hay kích thước ảnh xuất không tự áp dụng cho ảnh đã xử lý (dùng `index --reindex`).
- File bị xoá khỏi thư mục nguồn thì bản ghi và ảnh thu nhỏ cũng bị xoá. Nếu cả thư mục nguồn biến mất thì dừng, không xoá gì.
- Không ghi, sửa hay xoá ảnh gốc. Thư mục nguồn không được nằm trong thư mục media.
- VĐV (`Runner`) nhận diện theo `(event_id, bib)`. Import chỉ thêm/cập nhật, không xoá VĐV vắng mặt trong file, và giữ nguyên ảnh, chứng nhận, trạng thái đã có. Điều khoản nằm ở bảng `event_settings` (cột `staff_code_hash` không còn dùng, chỉ để sự kiện cũ đã đặt mã coi như đang mở nhận racekit); công tắc mở nhận racekit là `event_options` khoá `pickup.open` (không thêm cột vào `events`). VĐV phải xác nhận lại khi `terms_updated_at` mới hơn `terms_accepted_at`.
- Thông tin thêm của VĐV (CCCD dạng HMAC, ngày sinh, email, đối tượng, check-in, người nhận thay) ở bảng `runner_profiles`. Người nhận racekit thay do chính VĐV khai báo trước trên Không gian Runner (bảng `runner_proxies`); quầy chỉ phát nhận thay cho đúng người đã khai báo (`proxy: true`), rồi ghi vào `proxy_name`/`proxy_phone` của `runner_profiles`. VĐV đăng nhập bằng CCCD hoặc SĐT + ngày sinh; đổi `SECRET_KEY` thì phải import lại để CCCD khớp.
- Huy chương: VĐV có huy chương khi Đối tượng chứa "Có huy chương" (`runners.has_medal`); chú thích dưới ảnh QR ghi CO/KHONG HUY CHUONG; VĐV có huy chương thì giữa mã QR (SVG trên Không gian Runner, PNG trong email/tải về) có hình huy chương (mề đay vàng có ngôi sao, không ghi cự ly; `runners.medal_badge`), mã khi đó dùng mức sửa lỗi H. Phát ở vạch đích bằng chế độ "Phát huy chương" của trang quầy (đang mở cùng "Nhận đồ", `MODES` trong staff.js; "Check-in" vẫn ẩn; ngày chạy quầy mặc định vào chế độ này; quét mã QR hoặc nhập BIB / CCCD / tên khi VĐV không mang điện thoại; tìm tên trên BIB và họ tên không phân biệt dấu, hoa thường, dấu cách qua `runners.fold_name`, khớp đúng / trọn chữ xếp trước, kết quả hiện tên trên BIB to rõ), ghi vào bảng `runner_medals` (khoá chính `runner_id`: mỗi BIB chỉ phát một lần, hai máy quét cùng lúc thì máy sau bị từ chối).
- Gửi email từ trang quản trị chạy nền bằng một luồng trong tiến trình web (`mailer.start_job`), mỗi lúc một đợt, trạng thái trong RAM (khởi động lại server là mất trạng thái; email đã gửi vẫn có `email_sent_at` nên gửi tiếp không bị trùng).
- Đơn miễn trừ trách nhiệm (`PUT .../terms`) và cấu hình SMTP (`/api/admin/smtp`) chỉ vai trò Quản trị viên (`Depends(need_system_admin)`), không cấp qua ma trận quyền. Cấu hình SMTP lưu ở bảng `app_settings` (ưu tiên hơn `.env`), mật khẩu mã hoá bằng `security.seal` với `SECRET_KEY`.
- Tài khoản admin chưa có dòng trong `admin_user_roles` (tạo bằng `add-admin`) là Quản trị viên. Luôn phải còn ít nhất một tài khoản hoạt động có quyền `admins`.
- File tĩnh bị Cloudflare cache 4 giờ: sửa CSS/JS thì tăng `?v=` trong thẻ `<link>`/`<script>` của trang HTML.
- Mã QR nhận áo không lưu DB: là `runner_id.HMAC(SECRET_KEY)`. Đánh dấu nhận áo bằng một câu `UPDATE ... WHERE shirt_received_at IS NULL` để hai máy quét cùng lúc không phát trùng. QR tạo bằng `cv2.QRCodeEncoder` (không thêm thư viện).
- Ảnh VĐV gửi (`UPLOAD_DIR`) và chứng nhận (`CERT_DIR`) có token mới mỗi lần thay, file cũ bị xoá. Hai thư mục này không phục vụ qua `/media`.

**Bảo mật và quyền riêng tư**
- Ảnh selfie tải lên để tìm ảnh và mã khuôn mặt của nó không được lưu vào DB hay file; chỉ giữ trong `SessionStore` đến khi hết hạn. `detect` bắt buộc có `consent`. Ngoại lệ: ảnh VĐV gửi qua trang VĐV để làm chứng nhận thì được lưu (đã nén lại, bỏ EXIF), chỉ chủ nhân đã đăng nhập xem được.
- Endpoint theo sự kiện dùng `Depends(get_event)` để kiểm tra sự kiện đang mở và mã truy cập. Endpoint của VĐV dùng thêm `Depends(get_runner)` (header `X-Runner-Session`), của nhân viên dùng `Depends(get_staff)` (header `X-Staff-Session`; mỗi lần gọi kiểm tra lại tài khoản còn hoạt động, còn quyền `pickup` và quầy còn mở); phiên đều trong RAM. Phiên admin và quầy tự gia hạn mỗi lần dùng (`ADMIN_SESSION_TTL` 7 ngày, `STAFF_SESSION_TTL` 1 ngày bỏ không) và được lưu dạng SHA-256 vào `SESSIONS_FILE` (30 giây/lần và khi tắt), nên deploy/khởi động lại không đăng xuất ai; phiên VĐV và selfie không lưu ra file. Ngoại lệ có chủ ý: ảnh gốc, chứng nhận và `/media` mở bằng thẻ `<a>`/`<img>`, nên `token` ngẫu nhiên đóng vai trò chìa khoá.
- Đường dẫn ảnh gốc phải được kiểm tra nằm trong `source_dir`.
- CSP là `default-src 'self'`: không dùng script/style inline, CDN hay tài nguyên ngoài. Chèn nội dung bằng `textContent`/DOM API.
- Giới hạn vị trí trang quầy (dashboard > Quầy phát áo, `event_options` khoá `staff.geo`): khi bật, `get_staff` đòi header `X-Staff-Geo: lat,lng,sai_số_m` trong bán kính quanh điểm phát (sai số tính có lợi tối đa 500 m), sai thì 428 + `X-Geo: need|far` (trang quầy giữ phiên, hiện hướng dẫn). Không lưu vị trí; đăng nhập quầy và thao tác trên dashboard không bị giới hạn.
- Server chỉ nghe localhost, đưa ra ngoài qua Cloudflare Tunnel. `CF-Connecting-IP` chỉ được tin khi kết nối đến từ localhost và `TRUST_PROXY` bật.
- Không đọc hay in nội dung `.env` ra ngoài khi không cần.

**Dashboard Yearbook**
- `/yb-admin` và `/api/yb/*` chỉ mở khi có header `X-YB-Proxy` đúng `YB_PROXY_SECRET` (middleware `yearbook_proxy_only`; bí mật trống = tắt); cùng giá trị nằm trong `.env` của yearbook. Trang mở qua yearbook nên đường dẫn tài nguyên là `/admin/assets/*` (= `/static/yb/*`) và `/admin/fonts/*`.
- Dùng chung tài khoản, phiên (`X-Admin-Session`), vai trò, ma trận quyền và nhật ký với `/admin`. Quyền nhóm "Yearbook": `yb.view` (vào dashboard), `yb.photos`, `yb.delete`, `yb.refs` (thấy và sửa mã 6 số; không có quyền này thì API không trả mã), `yb.export`, `yb.ceremony`. Đăng nhập dashboard cần `yb.view` hoặc `admins`. Ba vai trò "Yearbook – …" tạo một lần lúc khởi động (cờ `roles.yearbook_seeded` trong `app_settings`, đã xoá thì không tạo lại).
- `BodyLimit` cho `/api/yb/` tới `YB_MAX_UPLOAD_MB` và không đọc dồn body vào RAM (zip lớn); các đường dẫn khác giữ `MAX_UPLOAD_MB`.
- MSSV đoán từ tên file theo mẫu chữ rồi số (`[A-Za-z]{4,8}[0-9]{4,6}`), để "DSC00022.jpg" không thành MSSV; không đoán được thì báo lỗi, người dùng chọn MSSV trước khi tải.
- Sửa/chuyển/xoá ảnh phải xoá cache của ảnh đó (`yearbook.clear_cache`: `v<id>_*`, `m<id>_*`, `p<id>_*`, `a<id>.jpg`) để trang yearbook tạo lại. Ghi file ảnh và `refs.csv` qua khoá `_files_lock`, ghi file tạm rồi đổi tên.

## Test

- Mặc định chạy trên SQLite tạm, không cần MySQL. Cần có sẵn mô hình trong `data/models`.
- `TEST_DB_URL` phải trỏ tới một database **trống dùng riêng cho test**: test xoá toàn bộ bảng trước và sau khi chạy.
- Test nhận diện mặt end-to-end bị skip nếu không đặt `TEST_FACES_DIR` (cần `obama.jpg`, `obama2.jpg`, `biden.jpg`, `two_people.jpg` từ thư mục examples của `ageitgey/face_recognition`). Sửa `matcher`, `vision` hay `indexer` thì nên chạy cả test này.
- Biến môi trường trong test được đặt trước khi import `app`, vì `settings` và `engine` được tạo ngay lúc import.

## Quy ước

- Docstring, comment, thông báo lỗi và giao diện viết bằng tiếng Việt. File đọc/ghi dùng UTF-8.
- Thông báo trong `BadImage` và `detail` của `HTTPException` hiển thị trực tiếp cho người dùng.
- Thêm cấu hình mới: khai báo trong `app/config.py`; nếu người vận hành cần chỉnh thì thêm vào `.env.example`.
- Thư viện được ghim phiên bản chính xác.
