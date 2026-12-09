// Dữ liệu tuyển sinh Trường Đại học Quốc tế – ĐHQG TP.HCM, cào ngày 09/12/2026.
// Nguồn từng mục: xem SOURCES bên dưới và tệp NGUON.md. Sửa số liệu ở đây, trang tự cập nhật.
window.TS = {
  updated: '09/12/2026',
  year: 2026,
  totals: { quota: 2300, iuQuota: 1930, jointQuota: 370, iuMajors: 24, jointPrograms: 14 },

  combos: {
    A00: 'Toán, Vật lí, Hoá học', A01: 'Toán, Vật lí, Tiếng Anh', B00: 'Toán, Hoá học, Sinh học',
    B08: 'Toán, Sinh học, Tiếng Anh', C08: 'Ngữ văn, Hoá học, Sinh học', D01: 'Ngữ văn, Toán, Tiếng Anh',
    D07: 'Toán, Hoá học, Tiếng Anh', D09: 'Toán, Lịch sử, Tiếng Anh', D10: 'Toán, Địa lí, Tiếng Anh',
    D12: 'Ngữ văn, Hoá học, Tiếng Anh', D13: 'Ngữ văn, Sinh học, Tiếng Anh', D14: 'Ngữ văn, Lịch sử, Tiếng Anh',
    D15: 'Ngữ văn, Địa lí, Tiếng Anh', X06: 'Toán, Tin học, Vật lí', X10: 'Toán, Tin học, Hoá học',
    X25: 'Toán, Tiếng Anh, Giáo dục kinh tế và pháp luật', X26: 'Toán, Tin học, Tiếng Anh'
  },

  groups: {
    lang: { name: 'Ngôn ngữ', combos: ['D01', 'D09', 'D10', 'D14', 'D15'] },
    biz: { name: 'Kinh tế – Quản trị', combos: ['A01', 'D01', 'D07', 'D09', 'D10', 'X25'] },
    it: { name: 'CNTT – Toán – Dữ liệu', combos: ['A00', 'A01', 'X06', 'X10', 'X26'] },
    bio: { name: 'Sinh học – Hoá học', combos: ['A00', 'B00', 'B08', 'C08', 'D07', 'D12', 'D13'] },
    eng: { name: 'Kỹ thuật – Logistics – Xây dựng', combos: ['A00', 'A01', 'B00', 'B08', 'D01', 'D07'] }
  },

  // Ngành do Trường ĐHQT cấp bằng.
  // quota: chỉ tiêu dự kiến 2026; cut: điểm trúng tuyển 2026 (PT2, thang 100);
  // sem: số học kỳ đóng học phí; fee: học phí mỗi học kỳ (VNĐ) – theo Thông báo 827/TB-ĐHQT ngày 20/10/2026.
  majors: [
    { code: '7220201', name: 'Ngôn ngữ Anh', g: 'lang', quota: 110, cut: 73, sem: 8, fee: 27000000 },
    { code: '7340101', name: 'Quản trị kinh doanh', g: 'biz', quota: 290, cut: 53, sem: 8, fee: 27000000 },
    { code: '7340115', name: 'Marketing', g: 'biz', quota: 140, cut: 53, sem: 8, fee: 27000000 },
    { code: '7340122', name: 'Thương mại điện tử', g: 'biz', quota: 50, cut: 53, sem: 8, fee: 27000000 },
    { code: '7340201', name: 'Tài chính – Ngân hàng', g: 'biz', quota: 170, cut: 53, sem: 8, fee: 27000000 },
    { code: '7340301', name: 'Kế toán', g: 'biz', quota: 60, cut: 53, sem: 8, fee: 27000000 },
    { code: '7310101', name: 'Kinh tế (Phân tích dữ liệu trong kinh tế)', g: 'biz', quota: 80, cut: 62, sem: 8, fee: 27000000 },
    { code: '7480201', name: 'Công nghệ thông tin', g: 'it', quota: 50, cut: 62, sem: 10, fee: 26550000 },
    { code: '7480101', name: 'Khoa học máy tính', g: 'it', quota: 50, cut: 65, sem: 8, fee: 29500000 },
    { code: '7460108', name: 'Khoa học dữ liệu', g: 'it', quota: 50, cut: 62, sem: 8, fee: 29500000 },
    { code: '7460112', name: 'Toán ứng dụng (Kỹ thuật tài chính và quản trị rủi ro)', g: 'it', quota: 50, cut: 52, sem: 8, fee: 29500000 },
    { code: '7460201', name: 'Thống kê (Thống kê ứng dụng)', g: 'it', quota: 30, cut: 52, sem: 8, fee: 29500000 },
    { code: '7420201', name: 'Công nghệ sinh học', g: 'bio', quota: 100, cut: 55, sem: 8, fee: 32000000 },
    { code: '7540101', name: 'Công nghệ thực phẩm', g: 'bio', quota: 40, cut: 52, sem: 10, fee: 28800000 },
    { code: '7440112', name: 'Hoá học (Hoá sinh)', g: 'bio', quota: 40, cut: 58, sem: 8, fee: 32000000 },
    { code: '7520301', name: 'Kỹ thuật hoá học', g: 'bio', quota: 60, cut: 58, sem: 10, fee: 28800000 },
    { code: '7510605', name: 'Logistics và Quản lý chuỗi cung ứng', g: 'eng', quota: 150, cut: 72, sem: 10, fee: 23600000 },
    { code: '7520118', name: 'Kỹ thuật hệ thống công nghiệp', g: 'eng', quota: 40, cut: 63, sem: 10, fee: 23600000 },
    { code: '7520207', name: 'Kỹ thuật điện tử – viễn thông', g: 'eng', quota: 80, cut: 55, sem: 10, fee: 28800000 },
    { code: '7520216', name: 'Kỹ thuật điều khiển và tự động hoá', g: 'eng', quota: 90, cut: 65, sem: 10, fee: 28800000 },
    { code: '7520212', name: 'Kỹ thuật y sinh', g: 'eng', quota: 80, cut: 68, sem: 10, fee: 28800000 },
    { code: '7520121', name: 'Kỹ thuật không gian (Phân tích và ứng dụng dữ liệu lớn)', g: 'eng', quota: 50, cut: 52, sem: 10, fee: 28800000 },
    { code: '7580201', name: 'Kỹ thuật xây dựng', g: 'eng', quota: 40, cut: 50, sem: 10, fee: 28800000 },
    { code: '7580302', name: 'Quản lý xây dựng', g: 'eng', quota: 30, cut: 50, sem: 10, fee: 28800000 }
  ],

  // Chương trình liên kết với đại học nước ngoài (đối tác cấp bằng).
  // feeYear: học phí trung bình/năm ước tính theo Thông tin tuyển sinh 2026 (null = theo tỷ giá).
  joint: [
    { code: '7220201_WE3', name: 'Ngôn ngữ Anh', partner: 'ĐH West of England (Anh)', model: '3+1', g: 'lang', quota: 20, cut: 65, feeYear: 70000000 },
    { code: '7220201_WE4', name: 'Ngôn ngữ Anh', partner: 'ĐH West of England (Anh)', model: '4+0', g: 'lang', quota: 60, cut: 65, feeYear: 90000000 },
    { code: '7340101_AND', name: 'Quản trị kinh doanh', partner: 'ĐH Andrews (Mỹ)', model: '4+0', g: 'biz', quota: 30, cut: 52, feeYear: null, feeNote: '3,07 triệu/tín chỉ' },
    { code: '7340101_MQ', name: 'Quản trị kinh doanh', partner: 'ĐH Macquarie (Úc)', model: '2+1; 2+1.5', g: 'biz', quota: 20, cut: 54, feeYear: 60000000 },
    { code: '7340101_SY', name: 'Quản trị kinh doanh', partner: 'ĐH Sydney (Úc)', model: '2+2', g: 'biz', quota: 20, cut: 65, feeYear: 50000000 },
    { code: '7340101_WE', name: 'Quản trị kinh doanh', partner: 'ĐH West of England (Anh)', model: '2+2', g: 'biz', quota: 20, cut: 52, feeYear: 70000000 },
    { code: '7340101_WE4', name: 'Quản trị kinh doanh', partner: 'ĐH West of England (Anh)', model: '4+0', g: 'biz', quota: 60, cut: 52, feeYear: 100000000 },
    { code: '7340201_MQ', name: 'Tài chính', partner: 'ĐH Macquarie (Úc)', model: '2+1', g: 'biz', quota: 20, cut: 53, feeYear: 50000000 },
    { code: '7340301_MQ', name: 'Kế toán', partner: 'ĐH Macquarie (Úc)', model: '2+1', g: 'biz', quota: 10, cut: 53, feeYear: 50000000 },
    { code: '7480201_WE4', name: 'Công nghệ thông tin', partner: 'ĐH West of England (Anh)', model: '4+0', g: 'it', quota: 30, cut: 60, feeYear: 100000000 },
    { code: '7480201_MQ', name: 'Công nghệ thông tin', partner: 'ĐH Macquarie (Úc)', model: '2+1', g: 'it', quota: 20, cut: 60, feeYear: 85000000 },
    { code: '7480201_DK', name: 'Công nghệ thông tin (Kỹ thuật máy tính và Kỹ thuật mạng)', partner: 'ĐH Deakin (Úc)', model: '2+2 / 3+1', g: 'it', quota: 20, cut: 60, feeYear: 70000000, feeNote: '70–90 triệu/năm' },
    { code: '7420201_WE2', name: 'Công nghệ sinh học', partner: 'ĐH West of England (Anh)', model: '2+2', g: 'bio', quota: 20, cut: 62, feeYear: 70000000 },
    { code: '7420201_WE4', name: 'Công nghệ sinh học định hướng Y sinh', partner: 'ĐH West of England (Anh)', model: '4+0', g: 'bio', quota: 20, cut: 70, feeYear: 90000000 }
  ],

  // Hệ số quy đổi dự kiến (Thông tin tuyển sinh 2026). k1 30–40%, k2 40–50%, k3 10–20%.
  hs: { hs1: 1.28, hs2: 1.31, hs3: 0.78, hs4: 1.02, hs5: 1 },
  kRange: { k1: [0.30, 0.40], k2: [0.40, 0.50], k3: [0.10, 0.20] },

  // Bảng quy đổi chứng chỉ tiếng Anh: điểm môn Tiếng Anh (thang 10) hoặc điểm khuyến khích (thang 100).
  english: [
    { ielts: '≥ 7.0', toefl: '≥ 94', toeicLR: '≥ 850', toeicSW: '≥ 310', cam: '≥ 185', cefr: 'C1 – C2', conv: 10.0, bonus: 5.0 },
    { ielts: '6.5', toefl: '79 – 93', toeicLR: '785 – 845', toeicSW: '280 – 300', cam: '176 – 184', cefr: 'B2+', conv: 9.5, bonus: 4.5 },
    { ielts: '6.0', toefl: '60 – 78', toeicLR: '650 – 780', toeicSW: '250 – 270', cam: '169 – 175', cefr: 'B2', conv: 9.0, bonus: 4.0 },
    { ielts: '5.5', toefl: '46 – 59', toeicLR: '550 – 645', toeicSW: '200 – 240', cam: '160 – 168', cefr: 'B1+', conv: 8.5, bonus: 3.5 },
    { ielts: '5.0', toefl: '35 – 45', toeicLR: '450 – 545', toeicSW: '160 – 190', cam: '154 – 159', cefr: 'B1', conv: 8.0, bonus: 3.0 }
  ],

  prizes: [
    ['Giải Quốc tế (HSG/KHKT)', 10], ['Giải Nhất cấp Quốc gia', 9], ['Giải Nhì cấp Quốc gia', 8], ['Giải Ba cấp Quốc gia', 7]
  ],

  priority: { area: { KV1: 2.5, 'KV2-NT': 1.67, KV2: 0.83, KV3: 0 }, group: { 'Không': 0, UT1: 6.66, UT2: 3.33 } },

  timeline2026: [
    { when: '15/02/2026', what: 'Công bố Thông tin tuyển sinh đại học năm 2026' },
    { when: '01/06 – 20/06/2026', what: 'Phương thức 1: đăng ký xét tuyển thẳng, ưu tiên xét tuyển tại thisinh.hcmiu.edu.vn và nộp hồ sơ giấy' },
    { when: '02/07 – 17h00 14/07/2026', what: 'Phương thức 2: đăng ký nguyện vọng trên Hệ thống của Bộ GD&ĐT' },
    { when: '13/08/2026', what: 'Công bố điểm trúng tuyển; mở trang tra cứu kết quả trước 17h00' },
    { when: '30/11/2026', what: 'Hạn nộp học phí Học kỳ I năm học 2026–2027 cho sinh viên khoá 2026' }
  ],

  contact: {
    address: 'Khu đô thị ĐHQG-HCM, Khu phố 33, Phường Linh Xuân, TP. Hồ Chí Minh',
    phone: '(028) 3724 4270',
    hotlineMethod: ['0839 464 270', '0825 844 270'],
    hotlineCareer: '0898 326 501',
    email: 'info@hcmiu.edu.vn',
    emailAdmission: 'xettuyen.dhqt@hcmiu.edu.vn',
    site: 'https://tuyensinh.hcmiu.edu.vn/',
    register: 'http://thisinh.hcmiu.edu.vn/',
    social: [
      ['Facebook', 'https://www.facebook.com/IUVNUHCMC'], ['YouTube', 'https://www.youtube.com/iuvnuhcmc'],
      ['Instagram', 'https://www.instagram.com/iuvnu.hcmc/'], ['TikTok', 'https://www.tiktok.com/@iuvnu.hcmc']
    ]
  },

  sources: [
    ['Thông tin tuyển sinh đại học năm 2026 (tuyensinh.hcmiu.edu.vn, đăng 15/02/2026)', 'https://tuyensinh.hcmiu.edu.vn/tuyen-sinh/thong-tin-tuyen-sinh-dai-hoc-nam-2026-du-kien/'],
    ['Thông báo 827/TB-ĐHQT ngày 20/10/2026 về học phí khoá 2026', 'https://iuoss.com/wp-content/uploads/2026/10/20261020_TB-hoc-phi-dai-hoc-K2026-Signed-3.pdf'],
    ['Điểm chuẩn Trường Đại học Quốc tế 2026 (Báo Chính phủ, 13/08/2026)', 'https://xaydungchinhsach.chinhphu.vn/diem-chuan-truong-dai-hoc-quoc-te-2026-119260811003816515.htm'],
    ['Tuyển sinh đại học năm 2027: nhiều thay đổi và điều chỉnh (SGGP)', 'https://www.sggp.org.vn/tuyen-sinh-dai-hoc-nam-2027-nhieu-thay-doi-va-dieu-chinh-post883472.html']
  ]
};
