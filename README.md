# Event Dashboard — Hướng dẫn quản trị

Tài liệu dành cho quản trị viên và cán bộ dùng **Event Dashboard** của Trường Đại học Quốc tế – ĐHQG-HCM.
Giao diện dashboard không có đoạn hướng dẫn: mọi cách dùng được ghi ở đây.

Mục lục

1. [Tổng quan](#1-tổng-quan)
2. [Đăng nhập, ngôn ngữ, giao diện chung](#2-đăng-nhập-ngôn-ngữ-giao-diện-chung)
3. [Trang tổng: Tất cả sự kiện](#3-trang-tổng-tất-cả-sự-kiện)
4. [Tuyển sinh](#4-tuyển-sinh)
5. [Tốt nghiệp: Yearbook và Ảnh buổi lễ](#5-tốt-nghiệp-yearbook-và-ảnh-buổi-lễ)
6. [Sự kiện khác: HCMIU Run Data (giải chạy)](#6-sự-kiện-khác-hcmiu-run-data-giải-chạy)
7. [Sự kiện khác: Chứng nhận sự kiện & workshop](#7-sự-kiện-khác-chứng-nhận-sự-kiện--workshop)
8. [Tài khoản, vai trò và ma trận quyền](#8-tài-khoản-vai-trò-và-ma-trận-quyền)
9. [Nhật ký thao tác](#9-nhật-ký-thao-tác)
10. [Câu hỏi thường gặp](#10-câu-hỏi-thường-gặp)
11. [Phụ lục cho người bảo trì](#11-phụ-lục-cho-người-bảo-trì)

---

## 1. Tổng quan

| Địa chỉ | Dùng để |
|---|---|
| `https://event-dashboard.iuoss.com/` | **Trang tổng**: chọn sự kiện, chia ba mảng Tuyển sinh / Tốt nghiệp / Sự kiện khác |
| `…/ts-admin` | Dashboard **Tuyển sinh** (mini game "Chơi game, nhận quà", quầy đổi quà, chatbot Zalo OA) |
| `…/yb-admin` (hoặc `yearbook.iuoss.com/admin`) | Dashboard **Yearbook** (ảnh kỷ yếu, mã 6 số, ảnh buổi lễ, phiếu khảo sát) |
| `…/admin?e=<mã sự kiện>` (hoặc `run-dashboard.iuoss.com/admin`) | Dashboard **HCMIU Run Data** cho từng sự kiện giải chạy / sự kiện có ảnh |
| `…/cert-admin` | Dashboard **Chứng nhận** sự kiện & workshop |

Mọi dashboard dùng **chung một tài khoản** và **chung một phiên đăng nhập**: đăng nhập ở trang tổng rồi mở dashboard nào cũng không phải đăng nhập lại. Bạn chỉ thấy những thẻ / mục mà vai trò của mình được phép (xem [mục 8](#8-tài-khoản-vai-trò-và-ma-trận-quyền)).

## 2. Đăng nhập, ngôn ngữ, giao diện chung

**Đăng nhập**

- Nhập tên đăng nhập và mật khẩu được cấp. "Ghi nhớ trên máy này" giữ phiên sau khi đóng trình duyệt; bỏ chọn trên máy dùng chung.
- Tài khoản mới tạo (chưa có mật khẩu) được yêu cầu **tự đặt mật khẩu** ở lần đăng nhập đầu, ít nhất 8 ký tự.
- Quên mật khẩu: nhờ người có quyền "Tài khoản, vai trò & ma trận quyền" đặt lại (mục 8). Đặt lại thì mọi phiên của tài khoản đó bị đăng xuất.
- Phiên hết hạn hoặc máy chủ khởi động lại: trang tự quay về màn hình đăng nhập.

**Giao diện chung** (giống nhau ở mọi dashboard)

- Nền trắng; góc trên bên trái luôn là logo + **Event Dashboard**, dòng nhỏ bên dưới cho biết đang ở dashboard nào. Bấm vào đó để về trang tổng.
- Menu chức năng ở cột trái; trên điện thoại bấm nút ☰ để mở menu, chọn mục hoặc bấm ra ngoài để đóng.
- Thanh trên: nút **Tất cả sự kiện** (về trang tổng), tên trang đang xem, nút **VI / EN**, tên tài khoản, **Đăng xuất**.

**Ngôn ngữ (VI / EN)**

- Bấm **VI** hoặc **EN** ở bất kỳ dashboard nào: **mọi dashboard đổi theo** (lựa chọn lưu trên trình duyệt; các tab đang mở tự tải lại).
- Tiếng Anh dịch phần giao diện (menu, nút, tiêu đề, thông báo). **Dữ liệu giữ nguyên** như đã nhập: tên người, tên trường, tên quà, tên sự kiện, nội dung mẫu email, câu hỏi khảo sát.
- Một số thông báo lỗi do máy chủ trả về vẫn bằng tiếng Việt.

## 3. Trang tổng: Tất cả sự kiện

- Menu trái: **Tất cả sự kiện** và ba mảng **Tuyển sinh**, **Tốt nghiệp**, **Sự kiện khác**, mỗi mục có số thẻ. Bấm một mảng để chỉ xem mảng đó (đường dẫn `#tuyen-sinh`, `#tot-nghiep`, `#su-kien-khac` mở thẳng được).
- Cách xếp thẻ:
  - **Tuyển sinh**: thẻ Tuyển sinh Trường Đại học Quốc tế (mini game + chatbot).
  - **Tốt nghiệp**: thẻ Lễ tốt nghiệp & Yearbook (gồm cả ảnh buổi lễ) và các sự kiện loại "Lễ tốt nghiệp" khác.
  - **Sự kiện khác**: giải chạy, thẻ Chứng nhận sự kiện & workshop, các sự kiện loại "Sự kiện".
  - Trong mỗi mảng, sự kiện đang mở xếp trước sự kiện đã đóng.
- Mỗi thẻ có: tên, loại · mã sự kiện, nhãn trạng thái (xanh = đang chạy / đang mở, xám = đã đóng, đỏ = lỗi kết nối), tối đa ba số liệu chính, nút **Mở dashboard** và nút ↗ mở trang người dùng.
- Nút ⟳ trên thanh trên tải lại số liệu (trang cũng tự cập nhật định kỳ).
- Không thấy thẻ nào: tài khoản chưa được cấp quyền vào sự kiện nào.
- Tài khoản chỉ có quyền **Quầy đổi quà** thấy thẻ "Mở quầy đổi quà", bấm vào là vào thẳng quầy.

## 4. Tuyển sinh

Dashboard `…/ts-admin`. Số liệu lấy trực tiếp từ server mini game; nhãn "Máy chủ" trên thanh trên báo server đang ổn định hay có vấn đề, "cập nhật" là giờ lấy số liệu gần nhất.

**Tổng quan**: số người chơi (và hôm nay), mã quà đã phát / đã nhận tại quầy, số người hoàn thành Bắt quà, trường chưa xác minh, người chơi thử; biểu đồ đăng ký 24 giờ; kho quà; quà theo trò; top tỉnh, trường, ngành.

**Người chơi**: tìm theo tên, trường, SĐT, tỉnh; lọc "Trường chưa xác minh" / "Người chơi thử"; **Xuất CSV** (cần quyền xuất; người chơi thử không có trong file).

**Quà và kho** (cần quyền sửa):

- **Trọng số**: càng lớn càng dễ trúng. Tỉ lệ thực tế = trọng số chia tổng trọng số của các quà **còn hàng**, tự thay đổi khi một quà hết kho. Trọng số 0 = tắt hẳn quà đó. Vòng quay và Hộp quà dùng chung một bảng tỉ lệ.
- Ô số lượng để trống = không giới hạn. Cần ít nhất một quà thật có trọng số > 0.
- **Bắt quà rơi**: hứng đủ số quà trong thời gian quy định thì nhận 1 phần quà, luôn là quà thật (bỏ qua "Chúc may mắn"), mỗi người một lần. Đặt "Thời gian (giây)" và "Số quà cần hứng" rồi Lưu; áp dụng từ lượt chơi tiếp theo.
- "Về trọng số mặc định" trả mọi trọng số về giá trị trong file cấu hình của game.
- Danh sách mã quà: lọc theo trạng thái đã nhận / chưa nhận.

**Quầy đổi quà**:

1. Học sinh đưa màn hình điện thoại có **mã quà 6 số**. Nhập mã, bấm **Tra mã**.
2. Kiểm tra đúng quà và đúng người; nếu "Chưa nhận, có thể trao" thì trao quà rồi bấm **Xác nhận trao quà**.
3. Mỗi mã chỉ nhận một lần; mã đã nhận hiện "ĐÃ NHẬN QUÀ trước đó" kèm giờ nhận.
4. Bấm nhầm: **Hoàn tác (chưa trao)** đưa mã về trạng thái chưa nhận. Mọi lần trao / hoàn tác đều ghi nhật ký.

**Danh sách trường**:

- Tìm theo tên (không cần dấu), lọc theo tỉnh và trạng thái xác minh; xác minh / bỏ xác minh / sửa / xoá từng trường. Xoá trường thì học sinh đã chọn trường đó chuyển thành "chưa xác minh".
- **Thêm một trường**: tên đầy đủ (vd. "Trường THPT Lê Hồng Phong") + tỉnh.
- **Nhập từ CSV**: file UTF-8, dòng đầu là tiêu đề `name,province,district,moet_code,verified,source`, tối đa 5 MB. Tỉnh ghi tỉnh mới (34) hoặc tỉnh cũ (63), hệ thống tự quy về tỉnh mới. `verified=1` nếu lấy từ nguồn chính thức. Trường trùng (cùng tỉnh, cùng tên) bị bỏ qua; bản có `verified=1` nâng cấp bản chưa xác minh.
- **Trường học sinh tự nhập**: bấm "Thêm vào danh sách" để nhận trường (sửa lại tên chuẩn nếu cần); trường được đánh dấu đã xác minh và gắn cho các em đã nhập.

**Công cụ test** (cần quyền sửa):

1. **Tạo người chơi thử**: tạo tài khoản đã đăng ký sẵn, có link chơi ngay (link đăng nhập sẵn tài khoản thử, không chia sẻ ra ngoài). Dữ liệu thử không tính vào CSV.
2. **Cấp lượt / đặt lại**: cấp lượt quay, lượt hộp quà, cho chơi lại Bắt quà.
3. Kịch bản thử gợi ý: tạo người chơi thử → mở trò chơi trên điện thoại → chơi Vòng quay, Hộp quà, Quiz, Bắt quà rơi → mở trang quầy `/quay` và nhập mã quà → xem lại Tổng quan và Máy chủ.
4. **Xóa dữ liệu thử**: xoá mọi người chơi thử và mã quà của họ, trả lại số quà vào kho; người chơi thật không bị ảnh hưởng.

**Chatbot Zalo**:

- Chatbot chạy riêng (thư mục `D:\tuyensinhiu-bot`); webhook Zalo đi qua server game (`/zalo/webhook`) rồi chuyển sang chatbot.
- Không có AI (chưa đặt `ANTHROPIC_API_KEY`) thì bot chỉ trích đoạn tài liệu khớp nhất. Câu bot không trả lời được được chuyển cho cán bộ tư vấn (`STAFF_USER_IDS`).
- Nhật ký hỏi đáp đã ẩn danh: người hỏi là mã băm; tên / lớp / trường thay bằng `[TEN]`, `[LOP]`, `[TRUONG]`.
- **Kết nối Zalo OA**: vào developers.zalo.me → app của OA → **Webhook**: điền URL hiện trong dashboard, bật sự kiện `user_send_text`, `follow` (và gửi ảnh / sticker nếu muốn). Vào **Official Account → Thiết lập chung**: điền Callback URL. Sau đó bấm **Kết nối Zalo OA** và đăng nhập bằng tài khoản Zalo quản trị OA để cấp quyền gửi tin. Bấm lại nút này khi token hỏng.
- **Tài liệu tư vấn (kb/)**: mỗi mục bắt đầu bằng `## ` là một đoạn để bot tra cứu. Nội dung phải lấy từ văn bản chính thức của Trường, ghi rõ `nam` và `nguon`; không tự điền điểm chuẩn, học phí, chỉ tiêu, ngày tháng. Điền xong thì đổi `trang_thai` thành `san-sang` (chỉ tài liệu `san-sang` được dùng). Tên file mới: chữ thường không dấu, số, dấu gạch nối, vd. `hoc-bong-2027.md`. Lưu xong nếu không thấy "chatbot đã nạp lại tài liệu" thì khởi động lại chatbot.

**Máy chủ**: thời gian chạy, bộ nhớ, số yêu cầu, lỗi 5xx, độ trễ API, lỗi gần đây.

## 5. Tốt nghiệp: Yearbook và Ảnh buổi lễ

Dashboard `…/yb-admin` (hoặc `yearbook.iuoss.com/admin`). Dữ liệu là của trang `yearbook.iuoss.com`: thay đổi ở đây có hiệu lực trên trang sinh viên ngay (hoặc trong vài giây).

**Tổng quan**: số ảnh, số MSSV có ảnh (đại học / cao học), danh sách mã 6 số, sinh viên trong danh sách chưa có ảnh, có ảnh nhưng chưa có mã (sinh viên chưa xem được), lượt tra cứu và tải, thùng rác; khối Ảnh buổi lễ.

**Sinh viên & ảnh**: tìm MSSV / họ tên / mã; mở một sinh viên để xem ảnh, tải ảnh lên (ảnh tự đặt tên theo MSSV), thay ảnh, đổi tên / chuyển ảnh sang MSSV khác, xoá vào thùng rác, sửa họ tên và mã 6 số (để trống mã = tạo mã ngẫu nhiên; đổi mã thì mã cũ hết dùng được).

**Tải ảnh lên**:

- **Ảnh lẻ**: tên file bắt đầu bằng MSSV, vd. `ITITIU21001.jpg`, `ITITIU21001_2.jpg`. JPG / PNG / WEBP, tối đa 40 MB mỗi ảnh; mỗi lần vài trăm ảnh, nhiều hơn thì nén zip. "Gán tất cả cho MSSV" dùng khi mọi ảnh là của một người.
- **Zip** (tối đa 1 GB): ảnh đặt tên theo MSSV, hoặc mỗi sinh viên một thư mục tên MSSV (`ITITIU21001/anh1.jpg`). Xử lý chạy nền, có thể rời trang; tiến độ xem ở Tổng quan → Việc nhập ảnh.
- **Google Drive**: thư mục phải chia sẻ "Bất kỳ ai có đường liên kết". Drive giới hạn lượng tải bằng API; thư mục rất lớn có thể bị chặn giữa chừng, thử lại sau khoảng 24 giờ (ảnh đã có được bỏ qua).
- Mặc định bỏ qua ảnh trùng tên; tick "Ghi đè ảnh trùng tên" để thay.

**Danh sách & mã 6 số**:

- **Nhập CSV**: 3 cột Họ tên, MSSV, Mã 6 số (mã để trống thì tự tạo); có hoặc không có dòng tiêu đề; phân cách bằng dấu phẩy, chấm phẩy hoặc tab. Bấm **Kiểm tra** để xem trước (chưa ghi gì), rồi **Nhập**.
- Hai cách nhập: **Gộp** (thêm mới, cập nhật tên, giữ người cũ) hoặc **Thay toàn bộ** (người không có trong file bị bỏ khỏi danh sách; dashboard báo số người bị bỏ trước khi nhập).
- Mỗi lần lưu, bản `refs.csv` cũ được giữ trong `yearbook/data/refs-history`; trang yearbook tự đọc lại danh sách.
- **Tạo mã** cho các MSSV có ảnh mà chưa có mã (họ tên để trống, sửa sau).

**Kiểm tra dữ liệu**: ảnh lỗi (tải lại ảnh cho MSSV đó hoặc bỏ dòng khỏi danh sách), file trên ổ đĩa chưa có trong danh sách (bấm "Đưa vào danh sách"), ảnh trong danh sách nhưng mất file, MSSV có ảnh nhưng chưa có trong danh sách mã.

**Thùng rác**: khôi phục, xoá hẳn từng ảnh, xoá hẳn ảnh cũ hơn 30 ngày, dọn sạch. Xoá hẳn không khôi phục được.

**Ảnh buổi lễ** (cần quyền "Ảnh buổi lễ" để bật / tắt):

- Ảnh buổi lễ nằm ở sự kiện Album `le-tot-nghiep-2026`. Thêm ảnh: chép vào thư mục ảnh gốc trên máy chủ rồi chạy nhận diện (`manage.py index le-tot-nghiep-2026 --watch --jobs 2`).
- **Cho tìm ảnh bằng selfie** / **Cho tải ảnh gốc**: bật / tắt cho sinh viên.
- **Khớp ảnh kỷ yếu với ảnh buổi lễ**: nhận diện khuôn mặt trong ảnh kỷ yếu của từng sinh viên rồi tìm trong ảnh buổi lễ, cùng mô hình và ngưỡng với tìm bằng selfie. Kết quả chỉ xem trong dashboard, không hiện trên trang yearbook. "Quét lại toàn bộ" chạy nền vài phút, thay kết quả cũ.

**Phiếu khảo sát** (khảo sát việc làm, trước khi sinh viên tìm ảnh buổi lễ):

| Công tắc | Bật | Tắt |
|---|---|---|
| Hiện khối Ảnh buổi lễ trên trang chủ | Trang yearbook hiện phiếu khảo sát và tìm ảnh bằng selfie | Trang hiện "Sắp mở"; không ai làm phiếu hay tìm ảnh được, kể cả người đã nộp |
| Nhận phiếu mới | Sinh viên nộp / sửa phiếu được | Không nhận phiếu mới hay sửa phiếu; người đã nộp vẫn tìm ảnh được; người chưa nộp không vào được bước tìm ảnh (trừ khi tắt "Bắt buộc") |
| Bắt buộc nộp phiếu trước khi tìm ảnh | Phải nộp phiếu mới tìm được ảnh | Ai vào trang cũng tìm ảnh bằng selfie ngay |

- Nếu dòng "Đang theo GRAD_OPEN trong .env" hiện dưới công tắc đầu: công tắc chưa từng được bấm trên dashboard, trang đang theo cấu hình máy chủ.
- Thay đổi áp dụng trên trang yearbook trong vài giây.
- **Từng phiếu** (cần quyền "Phiếu khảo sát"): tìm theo MSSV, họ tên, email, SĐT; xem chi tiết; **Xoá phiếu** (xoá hẳn câu trả lời; tick "Bắt làm lại" để trình duyệt đã nộp phải nộp lại mới tìm được ảnh); **Xuất CSV** (cần thêm quyền xuất).

**Tra cứu & tải ảnh**: 300 lượt tra cứu / tải gần nhất, thành công hay sai mã.

## 6. Sự kiện khác: HCMIU Run Data (giải chạy)

Dashboard `…/admin`. Chọn sự kiện ở ô trên thanh trên (hoặc mở từ thẻ trên trang tổng).

**Tổng quan**: ảnh đã xử lý, số VĐV, đã nhận áo, tình hình xác nhận miễn trừ, ảnh VĐV gửi, chứng nhận, lượt truy cập; theo cự ly, theo size áo, phát áo gần đây.

**Phát áo / Quầy phát áo**:

- Nhân viên quầy dùng **trang quầy trên điện thoại** (link trong dashboard), đăng nhập bằng tài khoản có quyền "Phát áo, check-in". Quét mã QR của VĐV hoặc nhập BIB / CCCD / tên, kiểm tra rồi **Xác nhận đã phát áo**.
- **Nhận thay**: VĐV khai người nhận thay trong Không gian Runner; tại quầy đối chiếu CCCD người nhận (đúng họ tên và 4 số cuối) rồi tick "Phát cho người nhận thay".
- Bấm nhầm: **Huỷ xác nhận**. Mọi lượt phát / huỷ đều ghi nhật ký.
- **Mở / Đóng nhận racekit**: khi mở, VĐV thấy mã QR trong Không gian Runner. Chưa có đơn miễn trừ trách nhiệm thì VĐV thấy QR ngay mà không cần xác nhận.
- **Giới hạn vị trí quầy**: bật thì máy nhân viên phải cho phép lấy vị trí và ở trong bán kính quanh điểm phát mới quét / tra cứu / xác nhận được trên trang quầy. Vị trí chỉ dùng để kiểm tra, không lưu. Thao tác trên dashboard không bị giới hạn. Bấm "Dùng vị trí máy này" khi đang đứng ở điểm phát, hoặc dán toạ độ "10.8777, 106.8016".

**Huy chương**: nhân viên phát huy chương bằng trang quầy, chế độ "Phát huy chương" (quét QR hoặc nhập BIB / CCCD / tên); mỗi BIB một lần. Khi bật "Bắt buộc minh chứng", VĐV đã nhận huy chương được mở chứng nhận ngay; chưa có chứng nhận thì hệ thống tự tạo theo mẫu.

**Vận động viên**: tìm theo BIB, họ tên, SĐT, CCCD; xem / sửa; xem liên hệ khẩn cấp (mỗi lần xem ghi nhật ký); xuất CSV; thêm tay từng VĐV; xoá VĐV thêm nhầm (không xoá được VĐV đã nhận đồ, check-in, gửi ảnh hoặc có chứng nhận). VĐV đăng nhập Không gian Runner bằng **CCCD**, hoặc **số điện thoại + ngày sinh**: nên nhập ít nhất một cách. CCCD chỉ lưu dạng mã hoá, không xem lại được.

**Nhập dữ liệu**:

- **Danh sách VĐV**: file CSV UTF-8 (Excel: Lưu thành > CSV UTF-8). Cột bắt buộc: Số BIB, Họ tên, Số điện thoại. Cột thêm: Tên BIB, Cự ly, Size áo, CCCD, Ngày sinh, Email, Đối tượng (ghi "Có huy chương" nếu có). Nhập lại file mới cập nhật theo số BIB; VĐV không có trong file được giữ nguyên cùng ảnh, chứng nhận, trạng thái nhận áo.
- **Ảnh từ Google Drive**: dán link thư mục (chia sẻ "Bất kỳ ai có đường liên kết"); chạy nền. Sau khi tải xong, chạy nhận diện trên máy chủ (nút "Chép lệnh xử lý lại").

**Thư viện ảnh**: lọc theo BIB / tên file, theo khuôn mặt; xem ảnh lỗi.

**E-certificate** (các bước ở cột trái của trang):

1. **Tải mẫu**: PNG, JPG hoặc PDF (khuyên dùng), tối đa 40 MB, đã thiết kế xong và để trống chỗ ghi tên. Chứng nhận xuất ở độ nét tối thiểu 4K; mẫu PDF được chèn chữ dạng vector.
2. **Đặt tên lên mẫu**: kéo khung "Họ tên VĐV" tới chỗ ghi tên; bật thêm dòng Số BIB / Cự ly nếu cần. Bấm chọn dòng, kéo để di chuyển (dính vào giữa trang), kéo hai mép để đổi bề rộng (tên dài tự thu nhỏ), phím mũi tên dịch từng chút (Shift: nhanh), Ctrl+Z hoàn tác. Chỉnh cỡ chữ, căn, màu, font (tải font .ttf có đủ dấu tiếng Việt; font dùng chung mọi sự kiện), hiệu ứng. Thay đổi lưu tự động. "So với bản thật" xem ảnh do máy chủ dựng.
3. **Tạo chứng nhận**: chạy nền, có thể rời trang. Tuỳ chọn: chỉ VĐV chưa có, tạo lại sau khi sửa mẫu, theo cự ly, theo danh sách BIB. Chứng nhận **gán tay** (tải file riêng cho một VĐV) chỉ bị thay khi chọn rõ. VĐV tải chứng nhận ở Không gian Runner khi chức năng E-certificate đang bật (Landing & chức năng).
4. **Email gửi chứng nhận**: soạn tiêu đề / nội dung, bấm chèn trường (họ tên, BIB, link…), có thể đính kèm file. "Gửi thử" dùng mẫu đang soạn, dữ liệu mẫu và một chứng nhận dựng từ mẫu hiện tại. Gửi lần lượt khoảng 1 email/giây (Gmail cá nhân ~500 email/ngày, Google Workspace ~2.000). "Bản cũ" = chứng nhận đã tạo lại sau khi gửi.

**Minh chứng hoàn thành**: bật thì VĐV phải gửi 1–3 ảnh minh chứng và được duyệt mới tải được chứng nhận. Duyệt thì hệ thống tạo chứng nhận (nếu chưa có) và gửi email kèm file; từ chối thì VĐV thấy lý do và gửi lại.

**Khảo sát VĐV**: bật "bắt buộc" thì VĐV phải gửi khảo sát ở Không gian Runner mới xem / tải chứng nhận và được gửi email chứng nhận (kể cả VĐV đã nhận huy chương); gửi xong là mở ngay. Tắt thì VĐV nhận chứng nhận không cần khảo sát. Soạn bộ câu hỏi (chọn một, chọn nhiều, thang điểm, lưới chấm điểm, tự luận) rồi **Lưu bộ câu hỏi**; chưa soạn riêng thì dùng bộ mẫu HCMIU Run 2026. Sửa câu hỏi sau khi đã có người gửi không bắt họ làm lại; lựa chọn bị đổi chữ / xoá được thống kê riêng là "lựa chọn cũ". "Cho làm lại" xoá câu trả lời của một VĐV.

**Các sự kiện** (quyền "Tạo, sửa, đóng/mở sự kiện"): tạo sự kiện (tên, mã slug dùng trong đường dẫn, loại: Giải chạy / Lễ tốt nghiệp / Sự kiện), mã truy cập (bỏ trống = công khai), đóng / mở. Loại sự kiện quyết định thẻ nằm ở mảng nào trên trang tổng.

**Landing & chức năng**: tắt một **chức năng** thì nó bị ẩn trên landing, trang VĐV, trang tìm ảnh và máy chủ chặn luôn; dữ liệu (ảnh, chứng nhận) vẫn giữ, bật lại là dùng tiếp. Các **khối landing** chỉ ẩn / hiện trên trang chủ; màn hình đầu (ảnh cover và nút vào Không gian Runner) luôn hiện.

**Miễn trừ trách nhiệm**: dán hoặc soạn nội dung đơn; VĐV phải đọc và tick xác nhận trước khi nhận mã QR. Lưu nội dung mới thì mọi VĐV đã xác nhận bản cũ phải xác nhận lại.

**Email (SMTP)** (chỉ vai trò Quản trị viên): máy chủ, cổng (465 SSL hoặc 587 STARTTLS), tài khoản, mật khẩu ứng dụng (Gmail / Google Workspace: bật xác minh 2 bước rồi tạo "Mật khẩu ứng dụng"), địa chỉ và tên người gửi. Lưu rồi gửi một email thử. Cấu hình dùng chung cho email báo BIB, email chứng nhận và dashboard Chứng nhận. "Không nhận phản hồi": thư trả lời đi tới địa chỉ no-reply, cuối email có dòng nhắc; nên dùng địa chỉ không có hộp thư thật trên tên miền của bạn.

## 7. Sự kiện khác: Chứng nhận sự kiện & workshop

Dashboard `…/cert-admin`. Mỗi workshop / hội thảo / sự kiện là một **đợt chứng nhận** với 5 bước.

1. **Mẫu & nội dung**
   - Tải mẫu PDF (khuyên dùng), PNG hoặc JPG, tối đa 40 MB.
   - **Tự định vị**: ghi sẵn mã giữ chỗ vào đúng chỗ cần điền trong file thiết kế, vd. `{Họ tên}`, `{Đơn vị}`, `«Họ tên»`, `<<Họ tên>>`. Máy đặt chữ đúng vị trí, cỡ chữ, màu, font gần nhất rồi xoá mã khỏi mẫu; mã mới tự thành cột của danh sách người nhận. Không có mã thì máy tìm dòng chấm "……", khoảng trống dưới câu "Chứng nhận / Certificate of…", đường kẻ ngang, hoặc dải trống giữa trang.
   - Mỗi **dòng chữ** gồm chữ cố định và / hoặc trường `{cot}` từ danh sách (vd. `{ho_ten} · Đơn vị: {don_vi}`); tối đa 20 dòng. Chỉnh như E-certificate (mục 6). Font .ttf tải lên dùng chung cho mọi đợt và E-certificate.
   - Đổi mẫu: nếu mẫu mới có mã giữ chỗ thì dòng chữ đặt lại theo mã, không có thì giữ bố cục.
2. **Người nhận**
   - Thêm cột tuỳ ý (vd. Chức danh, Đơn vị, Ngày cấp); mỗi cột dùng được trên chứng nhận và trong email dạng `{khoa}`.
   - **Nhập CSV / Excel**: dòng đầu là tiêu đề cột, cần cột Họ tên. Nhập lại thì người đã có (cùng email; không có email thì cùng họ tên) được cập nhật, không tạo trùng. "Thay toàn bộ" xoá danh sách cũ và chứng nhận đã tạo.
   - Mỗi người có **mã tra cứu** 8 ký tự để tự tra chứng nhận.
3. **Tạo & tải ZIP**: chạy nền, có thể rời trang. Sửa thông tin một người thì bấm "Tạo" ở dòng của người đó để tạo lại. **Tải ZIP** gồm mọi chứng nhận đã tạo, tên file `001 - Họ tên.pdf` theo thứ tự danh sách.
4. **Gửi email**: soạn mẫu (biến `{ho_ten}`, `{ten_dot}`, `{link}`, `{link_tai}`, `{ma}` và các cột), lưu mẫu, gửi thử, rồi gửi cho người chưa nhận / người đã chọn / gửi lại tất cả. Chỉ gửi cho người đã có chứng nhận và có email; khoảng 1 email/giây (Gmail ~500 email/ngày). Máy chủ gửi dùng chung cấu hình SMTP ở mục 6.
5. **Trang tra cứu**: mở / đóng trang công khai; người nhận vào trang, nhập email hoặc mã tra cứu để xem và tải chứng nhận. Link trong email (`{link}`) dẫn tới trang này. Trang đóng thì người mở link thấy thông báo chưa mở.

**Cài đặt đợt**: đổi tên, mô tả; **Xoá đợt** xoá mẫu, danh sách và mọi chứng nhận đã tạo, link đã gửi không mở được nữa (không hoàn tác).

## 8. Tài khoản, vai trò và ma trận quyền

- Mỗi tài khoản có **một vai trò**; vai trò quyết định quyền. Tài khoản và ma trận quyền **dùng chung** cho mọi dashboard (sửa ở HCMIU Run Data → Phân quyền hoặc Yearbook → Phân quyền đều như nhau).
- Vai trò **Quản trị viên** luôn đủ quyền, gồm cả SMTP. Mọi tài khoản đều xem được trang Tổng quan của mình và tự đổi được mật khẩu.
- **Ma trận quyền**: tick ô để cấp quyền cho vai trò, rồi bấm **Lưu thay đổi**. Thêm vai trò (có thể chép quyền ban đầu từ vai trò khác), xoá vai trò khi không còn tài khoản dùng.
- Tài khoản: thêm (tên đăng nhập 3–64 ký tự: chữ thường không dấu, số, `. _ -`), đổi vai trò, khoá / mở khoá (khoá thì đăng xuất ngay), đặt lại mật khẩu.

Quyền chính và nơi dùng:

| Nhóm | Quyền | Mở được |
|---|---|---|
| Vận hành | Phát áo, check-in | Trang quầy, mục Phát áo |
| Vận động viên | Xem / sửa / xuất CSV / nhập danh sách VĐV; xem liên hệ khẩn cấp | HCMIU Run Data |
| Dữ liệu, Khảo sát | Ảnh & E-certificate; khảo sát VĐV (xem / quản lý) | HCMIU Run Data |
| Chứng nhận | Chứng nhận sự kiện / workshop | Thẻ Chứng nhận, `/cert-admin` |
| Yearbook | Vào dashboard; ảnh; xoá ảnh; danh sách & mã 6 số; xuất CSV; Ảnh buổi lễ (bật / tắt); Phiếu khảo sát (xem từng phiếu, xoá) | Thẻ Tốt nghiệp, `/yb-admin` |
| Tuyển sinh | Vào dashboard; xuất CSV; sửa quà / trường / test / tài liệu chatbot; Quầy đổi quà | Thẻ Tuyển sinh, `/ts-admin` |
| Hệ thống | Sự kiện; landing & chức năng; mở / đóng racekit; tài khoản & quyền; nhật ký | HCMIU Run Data |

Vai trò mẫu có sẵn: Quản trị viên, Điều hành, Nhân viên quầy, Chỉ xem, Yearbook – Quản lý, Yearbook – Biên tập ảnh, Yearbook – Chỉ xem.

## 9. Nhật ký thao tác

Ghi lại mọi thao tác trên các dashboard (sửa VĐV, phát đồ, check-in tại quầy, trao quà, xoá ảnh, đổi công tắc khảo sát, đổi quyền…), kèm tài khoản và thời gian. Tìm theo nội dung (vd. "BIB 3001"), lọc theo tài khoản, xuất CSV (quyền "Xem và xuất nhật ký thao tác"). Nhật ký của Yearbook có tiền tố "Yearbook:", của Tuyển sinh có "Tuyển sinh:".

## 10. Câu hỏi thường gặp

- **Không thấy một thẻ / một mục menu**: vai trò chưa có quyền tương ứng (mục 8).
- **Đổi sang EN nhưng vẫn còn chữ tiếng Việt**: đó là dữ liệu (tên, nội dung đã nhập) hoặc thông báo từ máy chủ; phần giao diện được dịch hết. Báo người bảo trì nếu thấy nút / tiêu đề chưa dịch.
- **Thẻ hiện "Lỗi kết nối"**: server của mảng đó (mini game, yearbook, chatbot) đang tắt hoặc không trả lời; dữ liệu không mất, thử lại sau.
- **Sinh viên báo không thấy ảnh**: kiểm tra Yearbook → Kiểm tra dữ liệu (MSSV có trong danh sách mã chưa, ảnh có lỗi không).
- **Email không tới**: gửi thử ở mục SMTP, kiểm tra hộp Spam, kiểm tra giới hạn số email / ngày của tài khoản gửi.

## 11. Phụ lục cho người bảo trì

- Quy tắc giao diện chung: `app/static/shared/ed.css` (màu, khung menu trái + thanh trên, nút VI/EN, khối "Event Dashboard"). Chỉ nền trắng, nhấn màu chàm `#3b39d6`, không có chế độ tối.
- Ngôn ngữ: `app/static/shared/ed.js`, khoá trình duyệt `ed:lang`. Từ điển tiếng Anh: `ed-en-common.js` (tên quyền, vai trò, mẫu ghép chung), `ed-en-run.js`, `ed-en-yb.js`, `ed-en-ts.js`, `ed-en-cert.js`; trang tổng có từ điển riêng trong `hub/hub.js`. Khoá là chuỗi tiếng Việt đúng như trên giao diện; phần thay đổi viết `{0}`, `{1}`. Thêm chữ mới vào giao diện thì thêm bản dịch vào file tương ứng và tăng `?v=` trong trang HTML.
- Yearbook mở qua `yearbook.iuoss.com/admin` nạp các file chung ở `/admin/ed/*` (server yearbook chuyển tiếp sang `/static/shared/*`).
- Vận hành máy chủ, triển khai, cấu hình `.env`: xem `CLAUDE.md`.
