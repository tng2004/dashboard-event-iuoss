# Graph Report - Album  (2026-12-06)

## Corpus Check
- 56 files · ~123,951 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 4 file(s) not represented in the graph (top: (none) 2, .example 1, .bat 1)

## Summary
- 1780 nodes · 5361 edges · 81 communities (70 shown, 11 thin omitted)
- Extraction: 89% EXTRACTED · 11% INFERRED · 0% AMBIGUOUS · INFERRED: 588 edges (avg confidence: 0.92)
- Token cost: 312,433 input · 0 output

## Community Hubs (Navigation)
- Admin API & tài khoản
- Trang quầy staff.js
- Dựng e-certificate (certgen)
- Giao diện Yearbook (yb.js)
- Admin JS: mẫu chứng nhận & font
- Test ứng dụng chính
- Landing HCMIU (landing.js)
- API Yearbook (yb_admin)
- CLI manage.py & import VĐV
- Xử lý ảnh & khuôn mặt (vision)
- Cấu trúc trang admin HTML
- Lưu trữ ảnh Yearbook
- API Không gian Runner
- Gửi chứng nhận qua email
- Hồ sơ VĐV & duyệt minh chứng
- Mã 6 số Yearbook (refs)
- Nhật ký thao tác admin
- Canvas vẽ chứng nhận
- Test Yearbook & cấu hình
- Admin JS: bảng chứng nhận VĐV
- API quầy: phát áo & huy chương
- Công tắc chức năng & cache
- Trang VĐV runner.js
- Nhập zip/Drive Yearbook
- Model DB & phân quyền
- Tìm ảnh & đăng nhập quầy
- Admin JS: tiến độ việc nền
- So khớp khuôn mặt (matcher)
- Chuẩn hoá & tìm VĐV
- Liên hệ khẩn cấp & event_options
- Indexer & mô hình ONNX
- Admin JS: danh sách & DOM
- Gate & phân luồng Lanes
- Phiên & giới hạn tần suất
- Trang tìm ảnh app.js
- Admin: xem VĐV & mẫu chứng nhận
- Kịch bản kiểm thử tải
- Khởi tạo app & middleware
- Minh chứng hoàn thành (proofs)
- Bộ đếm lượt truy cập
- Tổng quan Yearbook
- Cấu hình SMTP
- Bảo mật HMAC & mã hoá
- Thống kê sự kiện & quầy
- Admin: bố cục chứng nhận
- Mẫu email BIB & QR
- Gửi email BIB
- Admin: danh sách VĐV & xuất CSV
- Vai trò & ma trận quyền
- Sửa/xoá VĐV & tự tạo lại
- Thẻ pass HTML (mailpass)
- Xuất dữ liệu watch-data
- Admin JS: chi tiết VĐV & điều hướng
- Mẫu email & quyền Quản trị viên
- Process pool & tải ảnh VĐV
- Lưu phiên qua khởi động lại
- Deploy tại chỗ
- Đăng nhập VĐV & yêu cầu
- Test email VĐV
- Tổng quan dự án & stack
- Luồng chứng nhận (tài liệu)
- Kiến trúc hiệu năng (tài liệu)
- Mã QR nhận áo
- Dashboard & hạ tầng (tài liệu)
- Quầy, VĐV & quyền (tài liệu)
- BodyLimit giới hạn body
- Trình xem chứng nhận
- Email BIB & huy chương (tài liệu)
- Thư viện nhận diện (--no-deps)
- Luồng nền gửi email
- Phiên, deploy & test (tài liệu)
- Đính kèm thẻ pass
- Logo Hội Sinh viên
- Admin JS: phát áo
- OPENBLAS & numpy

## God Nodes (most connected - your core abstractions)
1. `Event` - 142 edges
2. `AdminUser` - 118 edges
3. `Runner` - 81 edges
4. `log_action()` - 65 edges
5. `RunnerProfile` - 55 edges
6. `api()` - 49 edges
7. `RunnerDataError` - 46 edges
8. `el()` - 35 edges
9. `evPath()` - 33 edges
10. `api()` - 32 edges

## Surprising Connections (you probably didn't know these)
- `_event()` --uses--> `Event`  [INFERRED]
  manage.py → app/db.py
- `list_events()` --uses--> `Event`  [INFERRED]
  manage.py → app/db.py
- `show_visits()` --uses--> `Event`  [INFERRED]
  manage.py → app/db.py
- `accounts()` --uses--> `Event`  [INFERRED]
  scripts/rushtest.py → app/db.py
- `level()` --uses--> `Event`  [INFERRED]
  scripts/rushtest.py → app/db.py

## Import Cycles
- 2-file cycle: `app/certmail.py -> app/proofs.py -> app/certmail.py`

## Hyperedges (group relationships)
- **Luồng e-certificate: minh chứng → tạo theo mẫu → gửi email** — claude_proofs, claude_ecertificate, claude_certmail, claude_mailer [EXTRACTED 1.00]
- **Nhận diện mặt: face_recognition + dlib-bin + models + OpenCV headless (--no-deps)** — requirements_nodeps_face_recognition, requirements_dlib_bin, requirements_face_recognition_models, requirements_opencv_python_headless, claude_nodeps_install [EXTRACTED 1.00]
- **Trạng thái trong RAM buộc 1 tiến trình uvicorn** — claude_single_uvicorn_process, claude_session_dependencies, claude_lanes_queue, claude_selfie_privacy [INFERRED 0.85]
- **E-certificate 4-step workflow (template, layout, generate, email) with proof review** — app_static_admin_admin_cert_editor, app_static_admin_admin_cert_generate, app_static_admin_admin_cert_mail, app_static_admin_admin_proof_review, app_static_admin_admin_cert_runner_table [EXTRACTED 1.00]
- **Racekit pickup operations (desk toggle, location limit, waiver, pickup lookup)** — app_static_admin_admin_racekit_page, app_static_admin_admin_geo_form, app_static_admin_admin_waiver_page, app_static_admin_admin_pickup_page [INFERRED 0.85]
- **Racekit pickup flow: waiver -> QR -> staff scan -> proxy check -> give** — app_static_runner_terms_card, app_static_runner_qr_box, app_static_runner_proxy_card, app_static_staff_find, app_static_staff_pickup_panel [INFERRED 0.85]
- **E-certificate flow: photo/proof upload -> certificate view/download** — app_static_runner_photo_card, app_static_runner_proof_card, app_static_runner_cert_card, app_static_hcmiu_landing_certificate_panel [INFERRED 0.85]
- **Selfie/BIB photo search UIs** — app_static_index_finder, app_static_hcmiu_landing_photo_finder, app_static_index_viewer, app_static_hcmiu_landing_viewer [INFERRED 0.85]

## Communities (81 total, 11 thin omitted)

### Community 0 - "Admin API & tài khoản"
Cohesion: 0.06
Nodes (66): admin_event(), admin_is_system(), admin_json(), AdminCreate, AdminLogin, AdminUpdate, authenticate(), cert_delete_font() (+58 more)

### Community 1 - "Trang quầy staff.js"
Cohesion: 0.05
Nodes (77): Landing certificate lightbox (#cert-lb), Landing e-certificate panel (#chung-nhan: cert-login, cert-view, Xem/Tai), Raceday countdown (cd-d/h/m/s), Course section 3 km / 6 km with map (#cu-ly), Landing inline Runner login (rl-form, CCCD or SDT + ngay sinh), data-feature blocks (photos, certificate, schedule, course, intro, facts), HCMIU Run 2026 landing page (landing.html), Landing photo finder panel (#tim-anh: face/BIB tabs, consent, chooser, results) (+69 more)

### Community 2 - "Dựng e-certificate (certgen)"
Cohesion: 0.07
Nodes (49): cert_background(), background(), CertError, _clusters(), delete_template(), _draw(), drop_thumbs(), effect_layers() (+41 more)

### Community 3 - "Giao diện Yearbook (yb.js)"
Cohesion: 0.12
Nodes (67): api(), ApiError, barFill(), blobUrls, buildNav(), BUST, can(), clearBlobs() (+59 more)

### Community 4 - "Admin JS: mẫu chứng nhận & font"
Cohesion: 0.04
Nodes (57): ADMIN_ONLY, catalog, CERT_EFFECTS, CERT_KEYS, CERT_KIND, certFaces, certOutputHint(), certOutSize() (+49 more)

### Community 5 - "Test ứng dụng chính"
Cohesion: 0.07
Nodes (28): new_setup_link(), setup_hash(), import_runners(), hash_code(), qr_svg(), add_event(), bib_image(), certgen_running() (+20 more)

### Community 6 - "Landing HCMIU (landing.js)"
Cohesion: 0.09
Nodes (43): addPage(), api(), applyFeatures(), certLoginBy(), clearResults(), closeRunnerLogin(), COURSES, cover (+35 more)

### Community 7 - "API Yearbook (yb_admin)"
Cohesion: 0.08
Nodes (31): can_enter(), ceremony_search(), _check_codes(), _csv(), DriveBody, _filter(), GenerateBody, import_drive() (+23 more)

### Community 8 - "CLI manage.py & import VĐV"
Cohesion: 0.11
Nodes (27): init_db(), assign_certificates(), _event(), export_photos(), photo_path(), RunnerDataError, set_pickup(), set_terms() (+19 more)

### Community 9 - "Xử lý ảnh & khuôn mặt (vision)"
Cohesion: 0.09
Nodes (22): process_file(), analyze_upload(), BadImage, _bgr(), _covered(), decode(), detect_faces(), _draw_medal() (+14 more)

### Community 10 - "Cấu trúc trang admin HTML"
Cohesion: 0.06
Nodes (42): Manual add runner dialog (ra-dialog), Admin users page, Certificate template editor (cg-stage canvas, field controls, effects), Luxury font gallery and custom .ttf upload, Bulk certificate generation (cg-gen, scope options), Certificate email step (template, no-reply, SMTP, bulk send), Per-runner certificate table/grid (cr-card), Certificate viewer dialog (cv-viewer) (+34 more)

### Community 11 - "Lưu trữ ảnh Yearbook"
Cohesion: 0.13
Nodes (29): integrity(), cache_dir(), check_image(), check_mssv(), clear_cache(), data_dir(), disk_usage(), engine() (+21 more)

### Community 12 - "API Không gian Runner"
Cohesion: 0.10
Nodes (22): EventSettings, certificate(), _certificate_file(), certificate_view(), list_events(), _list_events(), load_settings(), load() (+14 more)

### Community 13 - "Gửi chứng nhận qua email"
Cohesion: 0.12
Nodes (24): cert_mail_preview(), build_message(), check_template(), _Fields, job_status(), load_template(), no_reply_address(), _origin() (+16 more)

### Community 14 - "Hồ sơ VĐV & duyệt minh chứng"
Cohesion: 0.09
Nodes (20): add_runner(), cert_runners(), _login_warnings(), proof_approve_many(), _proof_counts(), proof_list(), counts(), _locked() (+12 more)

### Community 15 - "Mã 6 số Yearbook (refs)"
Cohesion: 0.13
Nodes (26): act(), bulk_delete(), bulk_move(), BulkBody, delete_ref(), _err(), ExtraBody, forget() (+18 more)

### Community 16 - "Nhật ký thao tác admin"
Cohesion: 0.11
Nodes (27): assign_certificates(), _cert_error(), cert_generate(), done(), cert_generate_one(), cert_mail_send(), done(), cert_send_one() (+19 more)

### Community 17 - "Canvas vẽ chứng nhận"
Cohesion: 0.10
Nodes (32): addCertField(), applyCertSnap(), boxGeometry(), certChanged(), certFont(), certSampleBody(), certSaveState(), certText() (+24 more)

### Community 18 - "Test Yearbook & cấu hình"
Cohesion: 0.08
Nodes (12): Settings, reset_engine(), client(), schema(), app(), client(), jpeg(), login() (+4 more)

### Community 19 - "Admin JS: bảng chứng nhận VĐV"
Cohesion: 0.20
Nodes (31): api(), busy(), certRunnerRow(), confirmText(), deleteCertFont(), download(), downloadCert(), evPath() (+23 more)

### Community 20 - "API quầy: phát áo & huy chương"
Cohesion: 0.15
Nodes (19): Runner, RunnerMedal, accept_terms_at_desk(), HandoverRequest, load_medal(), load_profile(), load_proxy(), PickupRequest (+11 more)

### Community 21 - "Công tắc chức năng & cache"
Cohesion: 0.10
Nodes (16): get_features(), put_features(), describe(), desk_mode(), distance_m(), geo_fence(), load(), _load() (+8 more)

### Community 22 - "Trang VĐV runner.js"
Cohesion: 0.16
Nodes (25): api(), arrange(), blobs, checkRead(), loadImage(), loginBy(), logout(), openCertLightbox() (+17 more)

### Community 23 - "Nhập zip/Drive Yearbook"
Cohesion: 0.14
Nodes (20): import_cancel(), cancel(), _count(), _drive(), download(), _drive_error(), folder_id(), _get() (+12 more)

### Community 24 - "Model DB & phân quyền"
Cohesion: 0.12
Nodes (12): AdminLog, AdminRole, AdminUserRole, AppSetting, Base, Bib, Face, make_engine() (+4 more)

### Community 25 - "Tìm ảnh & đăng nhập quầy"
Cohesion: 0.13
Nodes (18): runner_options(), Event, public(), client_ip(), get_event(), get_runner(), _load_event(), photo_json() (+10 more)

### Community 26 - "Admin JS: tiến độ việc nền"
Cohesion: 0.15
Nodes (26): certSteps(), ev(), indexCommand(), loadLogs(), loadOverview(), loadPhotos(), loadPickupCounts(), loadSendStatus() (+18 more)

### Community 27 - "So khớp khuôn mặt (matcher)"
Cohesion: 0.12
Nodes (7): _distinct(), assign(), _EventIndex, FaceIndex, split(), test_distinct_faces(), test_face_search_end_to_end()

### Community 28 - "Chuẩn hoá & tìm VĐV"
Cohesion: 0.13
Nodes (11): _clean_runner_fields(), _runner_query(), event_settings(), find_for_login(), id_hash(), normalize_id_number(), normalize_phone(), parse_birth_date() (+3 more)

### Community 29 - "Liên hệ khẩn cấp & event_options"
Cohesion: 0.15
Nodes (14): _mark_sent(), sent_map(), EventOption, all_for_event(), clean(), dump(), EmergencyError, get() (+6 more)

### Community 30 - "Indexer & mô hình ONNX"
Cohesion: 0.13
Nodes (9): download(), missing(), require(), _sha256(), index_event(), lower_priority(), remove_media(), _save() (+1 more)

### Community 31 - "Admin JS: danh sách & DOM"
Cohesion: 0.15
Nodes (23): certTile(), el(), loadAdmins(), loadEvents(), loadEventsPage(), loadFeatures(), loadMatrix(), loadRoles() (+15 more)

### Community 32 - "Gate & phân luồng Lanes"
Cohesion: 0.12
Nodes (6): Busy, Gate, Lanes, test_gate_rejects_when_full(), scenario(), scenario()

### Community 33 - "Phiên & giới hạn tần suất"
Cohesion: 0.15
Nodes (4): RateLimiter, SessionStore, test_rate_limit_and_sessions(), test_sessions_survive_restart()

### Community 34 - "Trang tìm ảnh app.js"
Cohesion: 0.23
Nodes (21): addPage(), api(), clearResults(), findBib(), findFaces(), KINDS, openViewer(), results (+13 more)

### Community 35 - "Admin: xem VĐV & mẫu chứng nhận"
Cohesion: 0.12
Nodes (14): cert_font_file(), cert_font_sample(), cert_sample(), _find_runner(), get_geo(), proof_file(), runner_certificate(), runner_certificate_view() (+6 more)

### Community 36 - "Kịch bản kiểm thử tải"
Cohesion: 0.21
Nodes (8): main(), accounts(), call(), device(), level(), main(), pct(), Stats

### Community 37 - "Khởi tạo app & middleware"
Cohesion: 0.10
Nodes (6): admin_host_allowed(), create_app(), admin_host_only(), count_visits(), site(), ImmutableFiles

### Community 38 - "Minh chứng hoàn thành (proofs)"
Cohesion: 0.21
Nodes (12): can_download(), file_of(), for_runner(), get(), _key(), _parse(), proof_path(), ProofError (+4 more)

### Community 39 - "Bộ đếm lượt truy cập"
Cohesion: 0.17
Nodes (4): seed_visits(), read_file(), Visits, test_visits_counter()

### Community 40 - "Tổng quan Yearbook"
Cohesion: 0.14
Nodes (14): activity(), ceremony(), _ceremony_brief(), list_photos(), overview(), refs(), student(), activity_summary() (+6 more)

### Community 41 - "Cấu hình SMTP"
Cohesion: 0.16
Nodes (6): _connect(), reset_template(), save_smtp(), send_test(), smtp_config(), stop_job()

### Community 42 - "Bảo mật HMAC & mã hoá"
Cohesion: 0.24
Nodes (7): _keys(), _scrypt(), seal(), _stream(), unseal(), verify_code(), verify_password()

### Community 43 - "Thống kê sự kiện & quầy"
Cohesion: 0.14
Nodes (10): breakdown(), _count_by_event(), event_stats(), get_terms(), photo_errors(), _time(), Photo, pickup_ready() (+2 more)

### Community 44 - "Admin: bố cục chứng nhận"
Cohesion: 0.15
Nodes (12): cert_generate_stop(), cert_preview(), cert_remove_auto(), cert_save_layout(), _cert_state(), cert_template(), CertLayout, CertPreview (+4 more)

### Community 45 - "Mẫu email BIB & QR"
Cohesion: 0.18
Nodes (8): preview_mail_template(), check_template(), _Fields, render(), sample_fields(), save_template(), send_sample(), qr_png()

### Community 46 - "Gửi email BIB"
Cohesion: 0.20
Nodes (8): export_csv(), fields(), portal_link(), recipients(), send(), medal_badge(), qr_caption(), send_emails()

### Community 47 - "Admin: danh sách VĐV & xuất CSV"
Cohesion: 0.23
Nodes (9): admin_pickup(), _conf(), export_runners(), list_runners(), _profiles(), _proxies(), runner_row(), RunnerProxy (+1 more)

### Community 48 - "Vai trò & ma trận quyền"
Cohesion: 0.21
Nodes (11): _clean_permissions(), create_role(), edit_role(), list_roles(), need(), check(), role_json(), RoleBody (+3 more)

### Community 49 - "Sửa/xoá VĐV & tự tạo lại"
Cohesion: 0.15
Nodes (9): delete_runner(), edit_runner(), RunnerCreate, RunnerUpdate, _shown(), is_auto(), refresh_if_auto(), select_runners() (+1 more)

### Community 50 - "Thẻ pass HTML (mailpass)"
Cohesion: 0.27
Nodes (7): to_html(), build_html(), _cell(), course_of(), _esc(), _qr_block(), _text_to_html()

### Community 51 - "Xuất dữ liệu watch-data"
Cohesion: 0.28
Nodes (8): export_once(), log_rows(), runner_rows(), summary_rows(), _t(), _text(), watch(), _write()

### Community 52 - "Admin JS: chi tiết VĐV & điều hướng"
Cohesion: 0.22
Nodes (13): applyPermissions(), can(), canView(), enter(), fillRunner(), go(), hideRunnerEmergency(), isoDate() (+5 more)

### Community 53 - "Mẫu email & quyền Quản trị viên"
Cohesion: 0.18
Nodes (4): load_template(), parse_template(), saved_template(), test_waiver_and_smtp_admin_only()

### Community 54 - "Process pool & tải ảnh VĐV"
Cohesion: 0.23
Nodes (6): detect(), new_pool(), require_feature(), run_job(), runner_upload_photo(), runner_upload_proof()

### Community 55 - "Lưu phiên qua khởi động lại"
Cohesion: 0.27
Nodes (6): load_sessions(), save_sessions(), lifespan(), persistent_sessions(), save_sessions_forever(), save_visits_forever()

### Community 56 - "Deploy tại chỗ"
Cohesion: 0.24
Nodes (3): Get-ServerProcess(), Say(), Stop-Server()

### Community 57 - "Đăng nhập VĐV & yêu cầu"
Cohesion: 0.22
Nodes (6): EmergencyRequest, LoginRequest, ProxyRequest, runner_login(), runner_set_proxy(), SearchRequest

### Community 59 - "Tổng quan dự án & stack"
Cohesion: 0.25
Nodes (6): Album ảnh sự kiện (event photo album), Quy ước: tiếng Việt, UTF-8, cấu hình trong config.py, ghim phiên bản, Trang vận động viên / Không gian Runner (/runner), Stack: Python 3.12, FastAPI, SQLAlchemy 2, MySQL 8/SQLite, YuNet+SFace+face_recognition, RapidOCR, OpenCV, fastapi==0.165.0 + uvicorn[standard]==0.54.0, SQLAlchemy==2.1.9 + PyMySQL==1.2.4

### Community 60 - "Luồng chứng nhận (tài liệu)"
Cohesion: 0.29
Nodes (5): Font chứng nhận đi kèm app/certfonts (OFL, đủ dấu tiếng Việt), Gửi e-certificate qua email (certmail, no-reply), E-certificate theo mẫu (certgen), Minh chứng hoàn thành (proofs, duyệt trước khi tải chứng nhận), pypdfium2==5.15.2 (mẫu e-certificate PDF)

### Community 61 - "Kiến trúc hiệu năng (tài liệu)"
Cohesion: 0.25
Nodes (4): Face.encoding 1024 byte: SFace + dlib, khớp khi cả hai đạt ngưỡng, Bật/tắt chức năng theo sự kiện (event_options, features.CACHE), Indexer (tiến trình riêng, ưu tiên thấp, size/mtime, --reindex), Landing HCMIU Run 2026 (LANDING_EVENT)

### Community 62 - "Mã QR nhận áo"
Cohesion: 0.29
Nodes (4): staff_link(), pickup_token(), runner_id_from_token(), staff_query()

### Community 63 - "Dashboard & hạ tầng (tài liệu)"
Cohesion: 0.33
Nodes (3): Trang quản trị /admin (admin_users, X-Admin-Session, admin_logs), Bộ đếm lượt truy cập (visits, HMAC ngày+IP+UA, VISITS_FILE), Dashboard Yearbook (/yb-admin, /api/yb, X-YB-Proxy)

### Community 64 - "Quầy, VĐV & quyền (tài liệu)"
Cohesion: 0.33
Nodes (6): Người liên hệ khẩn cấp (emergency, quyền emergency, no-store), manage.py CLI quản trị, Ma trận quyền admin (admin_roles, admin_user_roles, need()), Import VĐV theo (event_id, bib), chỉ thêm/cập nhật, runner_profiles + runner_proxies (CCCD HMAC, người nhận thay), Trang quầy phát áo (/staff)

### Community 66 - "Trình xem chứng nhận"
Cohesion: 0.47
Nodes (6): certImage(), certKey(), openCertViewer(), showCertViewer(), stepCertViewer(), withCert()

### Community 67 - "Email BIB & huy chương (tài liệu)"
Cohesion: 0.33
Nodes (4): Email báo BIB (mailer, SMTP, mail merge, start_job), Thẻ pass HTML email BIB (mailpass, COURSES, QR cid), Huy chương (has_medal, medal_badge, runner_medals, chế độ Phát huy chương), opencv-python-headless==4.14.0.94

### Community 68 - "Thư viện nhận diện (--no-deps)"
Cohesion: 0.40
Nodes (5): dlib-bin==20.0.1.post1 (dlib dựng sẵn), face_recognition_models==0.3.0 + setuptools<81 (pkg_resources), face_recognition==1.3.0, rapidocr-onnxruntime==1.4.4, Phụ thuộc đọc BIB: onnxruntime, pyclipper, shapely, six, tqdm, PyYAML

### Community 69 - "Luồng nền gửi email"
Cohesion: 0.60
Nodes (4): job_status(), start_job(), progress(), run()

### Community 70 - "Phiên, deploy & test (tài liệu)"
Cohesion: 0.40
Nodes (4): Deploy tại chỗ + Auto Deploy (RESTART_FLAG, /health), get_event / get_runner / get_staff (phiên trong RAM, SESSIONS_FILE SHA-256), Test: SQLite tạm, TEST_DB_URL, TEST_FACES_DIR, pytest==9.2.0 + httpx==0.29.0

### Community 72 - "Logo Hội Sinh viên"
Cohesion: 0.67
Nodes (3): Logo Hội Sinh viên Việt Nam (logo-hsv.svg), Biểu tượng tròn xanh #00aeef: ngôi sao trắng và ngọn lửa, chữ vòng cung phía dưới, Hội Sinh viên Việt Nam (tổ chức)

## Knowledge Gaps
- **29 isolated node(s):** `Landing HCMIU Run 2026 (LANDING_EVENT)`, `Font chứng nhận đi kèm app/certfonts (OFL, đủ dấu tiếng Việt)`, `Quy ước: tiếng Việt, UTF-8, cấu hình trong config.py, ghim phiên bản`, `numpy==2.5.5`, `pypdfium2==5.15.2 (mẫu e-certificate PDF)` (+24 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 477 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **11 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Event` connect `Tìm ảnh & đăng nhập quầy` to `Admin API & tài khoản`, `Dựng e-certificate (certgen)`, `Test ứng dụng chính`, `API Yearbook (yb_admin)`, `CLI manage.py & import VĐV`, `API Không gian Runner`, `Gửi chứng nhận qua email`, `Hồ sơ VĐV & duyệt minh chứng`, `Nhật ký thao tác admin`, `API quầy: phát áo & huy chương`, `Công tắc chức năng & cache`, `Model DB & phân quyền`, `So khớp khuôn mặt (matcher)`, `Chuẩn hoá & tìm VĐV`, `Indexer & mô hình ONNX`, `Admin: xem VĐV & mẫu chứng nhận`, `Kịch bản kiểm thử tải`, `Khởi tạo app & middleware`, `Minh chứng hoàn thành (proofs)`, `Bộ đếm lượt truy cập`, `Tổng quan Yearbook`, `Cấu hình SMTP`, `Thống kê sự kiện & quầy`, `Admin: bố cục chứng nhận`, `Gửi email BIB`, `Admin: danh sách VĐV & xuất CSV`, `Sửa/xoá VĐV & tự tạo lại`, `Xuất dữ liệu watch-data`, `Process pool & tải ảnh VĐV`, `Đăng nhập VĐV & yêu cầu`?**
  _High betweenness centrality (0.060) - this node is a cross-community bridge._
- **Are the 125 inferred relationships involving `Event` (e.g. with `add_runner()` and `admin_event()`) actually correct?**
  _`Event` has 125 INFERRED edges - model-reasoned connections that need verification._
- **What connects `Landing HCMIU Run 2026 (LANDING_EVENT)`, `Font chứng nhận đi kèm app/certfonts (OFL, đủ dấu tiếng Việt)`, `Quy ước: tiếng Việt, UTF-8, cấu hình trong config.py, ghim phiên bản` to the rest of the system?**
  _29 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Admin API & tài khoản` be split into smaller, more focused modules?**
  _Cohesion score 0.059876543209876544 - nodes in this community are weakly interconnected._
- **Why does `AdminUser` connect `Admin API & tài khoản` to `Test ứng dụng chính`, `API Yearbook (yb_admin)`, `CLI manage.py & import VĐV`, `API Không gian Runner`, `Hồ sơ VĐV & duyệt minh chứng`, `Mã 6 số Yearbook (refs)`, `Nhật ký thao tác admin`, `Test Yearbook & cấu hình`, `Công tắc chức năng & cache`, `Nhập zip/Drive Yearbook`, `Model DB & phân quyền`, `Tìm ảnh & đăng nhập quầy`, `Admin: xem VĐV & mẫu chứng nhận`, `Tổng quan Yearbook`, `Thống kê sự kiện & quầy`, `Admin: bố cục chứng nhận`, `Admin: danh sách VĐV & xuất CSV`, `Vai trò & ma trận quyền`, `Sửa/xoá VĐV & tự tạo lại`, `Mẫu email & quyền Quản trị viên`?**
  _High betweenness centrality (0.043) - this node is a cross-community bridge._
- **Are the 95 inferred relationships involving `AdminUser` (e.g. with `add_runner()` and `admin_event()`) actually correct?**
  _`AdminUser` has 95 INFERRED edges - model-reasoned connections that need verification._
- **Should `Trang quầy staff.js` be split into smaller, more focused modules?**
  _Cohesion score 0.05485232067510549 - nodes in this community are weakly interconnected._