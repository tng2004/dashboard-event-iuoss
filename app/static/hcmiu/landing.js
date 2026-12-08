"use strict";
/* Trang chủ HCMIU Run: thông tin giải + tìm ảnh + chứng nhận, gọi đúng API của webapp. */

const $ = (id) => document.getElementById(id);
const RACE_START = Date.parse("2026-12-04T07:15:00+07:00");
const MAX_SIDE = 1280;   // thu nhỏ ảnh selfie ngay trên điện thoại trước khi gửi
const PAGE = 30;

let slug = "";
let event_ = null;
let runnerSession = "";
let faceSession = null;
let selected = new Set();
let results = [];
let shown = 0;
let current = 0;
let busy = false;
let certByPhone = false;   // đăng nhập chứng nhận bằng SĐT + ngày sinh thay vì CCCD

/* ---------- tiện ích ---------- */
function status(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
  if (text && !isError) setTimeout(() => { if ($("status").textContent === text) status(""); }, 4000);
}
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function stored(key) {
  try { return sessionStorage.getItem(key + ":" + slug) || ""; } catch { return ""; }
}
function store(key, value) {
  try {
    if (value) sessionStorage.setItem(key + ":" + slug, value);
    else sessionStorage.removeItem(key + ":" + slug);
  } catch { /* chế độ riêng tư */ }
}
const eventUrl = (path) => `/api/events/${encodeURIComponent(slug)}${path}`;

/* Gọi API; khi máy chủ bận (503/429) thì tự chờ rồi thử lại, giãn ngẫu nhiên để không dồn cùng lúc. */
async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  const code = stored("code");
  if (code) headers["X-Access-Code"] = encodeURIComponent(code);
  if (runnerSession && path.includes("/runner/")) headers["X-Runner-Session"] = runnerSession;
  for (let attempt = 1; ; attempt++) {
    let response;
    try {
      response = await fetch(path, { ...options, headers });
    } catch {
      if (attempt >= 3) throw new Error("Mất kết nối mạng, vui lòng thử lại.");
      await sleep(1500 * attempt);
      continue;
    }
    if (response.ok) return response.json();
    if ((response.status === 503 || response.status === 429) && attempt < 8) {
      const wait = Math.min(Number(response.headers.get("Retry-After")) || 5, 30) + Math.random() * 3;
      status(`Đang đông người dùng, bạn đang xếp hàng. Tự thử lại sau ${Math.ceil(wait)} giây…`);
      await sleep(wait * 1000);
      continue;
    }
    let detail = "Có lỗi xảy ra, vui lòng thử lại.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* không phải JSON */ }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
}

async function run(task) {
  if (busy) return;
  busy = true;
  syncButtons();
  try { await task(); } catch (error) { status(error.message, true); } finally { busy = false; syncButtons(); }
}

function setPressed(buttons, active) {
  for (const button of buttons) {
    const on = button === active;
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", String(on));
  }
}

/* ---------- đếm ngược ---------- */
/* Đổi số thì số mới hiện dịu (mờ rồi rõ), không nhảy giật. */
function setDigit(id, value) {
  const node = $(id);
  if (node.textContent === value) return;
  node.textContent = value;
  node.classList.remove("tick");
  void node.offsetWidth;   // chạy lại hiệu ứng
  node.classList.add("tick");
}
function tick() {
  const left = Math.max(0, RACE_START - Date.now());
  const pad = (n) => String(n).padStart(2, "0");
  setDigit("cd-d", pad(Math.floor(left / 86400000)));
  setDigit("cd-h", pad(Math.floor(left / 3600000) % 24));
  setDigit("cd-m", pad(Math.floor(left / 60000) % 60));
  setDigit("cd-s", pad(Math.floor(left / 1000) % 60));
  $("digits").hidden = left === 0;
  $("cd-done").hidden = left > 0;
}

/* ---------- cự ly ---------- */
const COURSES = {
  3: { close: "07:55", map: "/static/hcmiu/img/map-3km.jpg?v=2",
    alt: "Bản đồ đường chạy 3 km quanh hồ đá, xuất phát và về đích tại Trường Đại học Quốc tế",
    desc: "Một vòng quanh hồ đá theo đường Nguyễn Du, Thomas Edison và Marie Curie, xuất phát và về đích tại cổng trường." },
  6: { close: "08:25", map: "/static/hcmiu/img/map-6km.jpg?v=2",
    alt: "Bản đồ đường chạy 6 km, chạy 2 vòng quanh hồ đá",
    desc: "Hai vòng của đường 3 km. Hết vòng 1, tiếp tục chạy vòng 2 trước khi rẽ phải về đích." },
};
function showCourse(button) {
  const km = button.dataset.km;
  const course = COURSES[km];
  setPressed(document.querySelectorAll("[data-km]"), button);
  $("km-num").textContent = km;
  $("km-close").textContent = course.close;
  $("km-desc").textContent = course.desc;
  const img = $("map-img");
  img.src = course.map;
  img.alt = course.alt;
  img.classList.remove("swap");
  void img.offsetWidth;   // chạy lại hiệu ứng hiện dần
  img.classList.add("swap");
  $("map-link").href = course.map;
}

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
/* ---------- tìm ảnh ---------- */
function syncButtons() {
  const off = busy || !$("consent").checked || !event_;
  for (const id of ["camera", "picker"]) {
    $(id).disabled = off;
    $(id + "-btn").classList.toggle("disabled", off);
  }
  $("find").disabled = busy || selected.size === 0;
}

function showTab(byBib) {
  setPressed([$("tab-face"), $("tab-bib")], byBib ? $("tab-bib") : $("tab-face"));
  $("face-panel").hidden = byBib;
  $("bib-panel").hidden = !byBib;
  $("chooser").hidden = true;
  clearResults();
}

function clearResults() {
  results = [];
  shown = 0;
  $("grid").replaceChildren();
  $("results").hidden = true;
  $("skeleton").hidden = true;
}

/* Chưa có ảnh nào thì không gửi selfie lên máy chủ, chỉ báo cho người dùng. */
function noPhotosYet() {
  if (event_ && event_.photos) return false;
  $("chooser").hidden = true;
  $("results").hidden = false;
  $("skeleton").hidden = false;
  $("grid").replaceChildren();
  $("more").hidden = true;
  $("count").textContent = "Ảnh sự kiện sẽ có sau Raceday 04.12.2026. Khi đó ảnh của bạn hiện ngay tại đây.";
  return true;
}

async function shrink(file) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();   // trình duyệt tự xoay ảnh theo EXIF
    img.src = url;
    await img.decode();
    const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.88));
    if (!blob) throw new Error("toBlob");
    return blob;
  } catch {
    throw new Error("Không mở được ảnh này. Hãy dùng ảnh JPG hoặc PNG.");
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function upload(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  await run(async () => {
    clearResults();
    if (noPhotosYet()) return;
    status("Đang nhận diện khuôn mặt…");
    const form = new FormData();
    form.append("file", await shrink(file), "photo.jpg");
    form.append("consent", "true");
    const data = await api(eventUrl("/detect"), { method: "POST", body: form });
    faceSession = data.session;
    status("");
    showFaces(data.faces);
    if (data.faces.length === 1) await findFaces();
  });
}

function showFaces(faces) {
  selected = new Set(faces.length ? [0] : []);
  $("faces").replaceChildren(...faces.map((face) => {
    const button = el("button", "face");
    button.type = "button";
    button.setAttribute("aria-pressed", String(selected.has(face.index)));
    const img = el("img");
    img.src = face.crop;
    img.alt = "";
    button.append(img, el("span", "", `Người ${face.index + 1}`));
    button.onclick = () => {
      if (!selected.delete(face.index)) selected.add(face.index);
      button.setAttribute("aria-pressed", String(selected.has(face.index)));
      $("mode").hidden = selected.size < 2;
      syncButtons();
    };
    return button;
  }));
  $("mode").hidden = true;
  $("find").hidden = faces.length === 0;
  $("chooser-hint").textContent = faces.length > 1
    ? `Tìm thấy ${faces.length} khuôn mặt. Chạm để chọn một hoặc nhiều người.`
    : faces.length === 1 ? "Đã nhận ra khuôn mặt của bạn."
    : "Không thấy khuôn mặt nào. Hãy chụp chính diện, đủ sáng, không che mặt.";
  $("chooser").hidden = false;
  syncButtons();
}

async function findFaces() {
  status("Đang tìm ảnh…");
  const mode = selected.size > 1 ? document.querySelector("input[name=mode]:checked").value : "any";
  showResults(await api(eventUrl("/search"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session: faceSession, faces: [...selected], mode }),
  }));
}

async function findBib(number) {
  clearResults();
  if (noPhotosYet()) return;
  status("Đang tìm ảnh…");
  showResults(await api(eventUrl(`/bib/${encodeURIComponent(number)}`)));
}

function showResults(data) {
  clearResults();
  status("");
  results = data.results;
  $("results").hidden = false;
  $("count").textContent = results.length
    ? (data.total > results.length ? `Hiển thị ${results.length}/${data.total} ảnh` : `Tìm thấy ${results.length} ảnh của bạn`)
    : "Chưa tìm thấy ảnh phù hợp. Ảnh có thể vẫn đang được cập nhật, bạn thử lại sau nhé.";
  addPage();
  $("results").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function addPage() {
  const start = shown;
  shown = Math.min(results.length, shown + PAGE);
  $("grid").append(...results.slice(start, shown).map((photo, i) => {
    const button = el("button");
    button.type = "button";
    const img = el("img");
    img.src = photo.thumb;
    img.loading = "lazy";
    img.alt = `Ảnh ${start + i + 1}`;
    button.append(img);
    button.onclick = () => openViewer(start + i);
    return button;
  }));
  $("more").hidden = shown >= results.length;
}

function openViewer(index) {
  current = (index + results.length) % results.length;
  $("viewer-img").src = results[current].preview;
  $("download").href = results[current].download;
  showViewerBibs(results[current]);
  if (!$("viewer").open) $("viewer").showModal();
}

/* ---------- chứng nhận ---------- */
/* Chứng nhận: "Xem" hiện ảnh ngay trên trang (máy chủ dựng từ chính file), "Tải" tải file về máy. */
function openCertLightbox(url) {
  $("cert-lb-img").src = `${url}/view`;
  $("cert-lb-dl").href = url;
  $("cert-lb").hidden = false;
}
const closeCertLightbox = () => { $("cert-lb").hidden = true; };
$("cert-lb-close").onclick = closeCertLightbox;
$("cert-lb").addEventListener("click", (e) => { if (e.target === $("cert-lb")) closeCertLightbox(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("cert-lb").hidden) closeCertLightbox(); });

function showCert(runner) {
  $("cert-login").hidden = true;
  $("cert-view").hidden = false;
  $("c-name").textContent = runner.full_name;
  $("c-bib").textContent = runner.bib;
  $("c-km").textContent = runner.distance || "—";
  $("c-download").hidden = $("c-view").hidden = !runner.certificate;
  const card = document.querySelector("#cert-view .cert");
  card.classList.toggle("real", Boolean(runner.certificate));   // có chứng nhận thật: hiện ảnh thay thẻ minh hoạ
  card.querySelector("img")?.remove();
  card.onclick = null;
  if (runner.certificate) {
    $("c-download").href = runner.certificate;
    const img = document.createElement("img");
    img.alt = "Chứng nhận hoàn thành của bạn";
    img.src = `${runner.certificate}/view`;
    card.append(img);
    card.onclick = $("c-view").onclick = () => openCertLightbox(runner.certificate);
  }
  const proof = runner.proof || { required: false, status: "none" };
  const survey = runner.survey || { required: false };
  $("c-upload").href = "/runner";
  if (survey.required && !survey.done && (!proof.required || proof.status === "approved" || proof.medal)) {
    // giải bật khảo sát: làm khảo sát ở Không gian Runner xong là mở chứng nhận
    $("c-upload").hidden = false;
    $("c-upload").textContent = "Làm khảo sát";
    $("c-upload").href = "/runner#survey-card";
    $("c-state").textContent = "Hoàn thành khảo sát ngắn ở Không gian Runner, chứng nhận của bạn sẽ được mở ngay.";
    return;
  }
  if (proof.required) {   // giải cần minh chứng hoàn thành được duyệt mới nhận chứng nhận
    if (proof.medal && proof.status !== "approved") {   // đã nhận huy chương ở vạch đích: không cần minh chứng
      $("c-upload").hidden = true;
      $("c-state").textContent = runner.certificate ? "Chứng nhận của bạn đã sẵn sàng."
        : "Bạn đã nhận huy chương. Chứng nhận đang được tạo, vui lòng tải lại trang sau ít phút.";
      return;
    }
    $("c-upload").hidden = Boolean(runner.certificate) || proof.status === "approved";
    $("c-upload").textContent = proof.status === "none" ? "Gửi minh chứng hoàn thành" : "Xem / gửi lại minh chứng";
    $("c-state").textContent = runner.certificate ? "Chứng nhận của bạn đã sẵn sàng."
      : { none: "Gửi minh chứng hoàn thành (1–3 ảnh) ở Không gian Runner để nhận chứng nhận.",
        pending: "Minh chứng của bạn đang chờ ban tổ chức duyệt. Chứng nhận sẽ được gửi qua email khi duyệt xong.",
        approved: "Minh chứng đã được duyệt. Chứng nhận đang được chuẩn bị.",
        rejected: `Minh chứng chưa được duyệt${proof.reason ? ` (${proof.reason})` : ""}. Vui lòng gửi lại ở Không gian Runner.` }[proof.status];
    return;
  }
  if (runner.features && runner.features.upload === false) {   // tắt "Gửi ảnh nhận chứng nhận"
    $("c-upload").hidden = true;
    $("c-state").textContent = runner.certificate ? "Chứng nhận của bạn đã sẵn sàng."
      : "Chứng nhận của bạn đang được chuẩn bị, vui lòng quay lại sau.";
    return;
  }
  $("c-upload").hidden = false;
  $("c-upload").textContent = runner.photo_at ? "Gửi ảnh khác" : "Gửi ảnh để in lên chứng nhận";
  $("c-state").textContent = runner.certificate
    ? "Chứng nhận của bạn đã sẵn sàng."
    : runner.photo_at
      ? `Đã nhận ảnh của bạn lúc ${runner.photo_at.replace("T", " ")}. Chứng nhận sẽ có sau khi giải kết thúc.`
      : "Bạn chưa gửi ảnh. Gửi một tấm ảnh sau khi về đích để ban tổ chức in lên chứng nhận.";
}

function logoutRunner() {
  runnerSession = "";
  store("runner", "");
  $("cert-view").hidden = true;
  $("cert-login").hidden = false;
}

async function loadRunner() {
  runnerSession = stored("runner");
  if (!runnerSession) return;
  try {
    showCert(await api(eventUrl("/runner/me")));
  } catch {
    logoutRunner();
  }
}

/* ---------- thanh trên cùng ---------- */
function syncNav() {
  document.querySelector(".nav").classList.toggle("scrolled", window.scrollY > 40);
  // thanh nút dưới cùng (điện thoại) chỉ hiện khi đã cuộn: màn hình đầu đã có ô Không gian Runner lớn
  document.querySelector(".dock").classList.toggle("on", window.scrollY > 40);
}
window.addEventListener("scroll", syncNav, { passive: true });
syncNav();

/* ---------- ẩn/hiện theo cấu hình trong trang quản trị ---------- */
/* Khối có data-feature mặc định ẩn trong HTML, chỉ hiện khi chức năng đang bật, để khối đã tắt không loé lên. */
const LANDING_BLOCKS = ["intro", "facts", "schedule", "course", "after"];
function applyFeatures(features) {
  const on = (key) => (key in features ? features[key] : LANDING_BLOCKS.includes(key));
  for (const node of document.querySelectorAll("[data-feature]")) {
    // data-block: khối landing chứa chức năng (vd. "after" = Sau vạch đích), tắt khối thì ẩn dù chức năng còn bật
    node.hidden = !node.dataset.feature.split(" ").some(on) || (node.dataset.block && !on(node.dataset.block));
  }
  // giải đã xong (tắt "Nhận racekit"): Không gian Runner chỉ còn chứng nhận và ảnh
  document.querySelector(".rl-sub").textContent = features.racekit === false
    ? "Xem và tải chứng nhận hoàn thành, gửi ảnh và tìm ảnh của bạn tại giải."
    : "Xem thông tin đăng ký, xác nhận đơn miễn trừ trách nhiệm và lấy mã QR nhận Race Kit.";
  // "Khám phá thêm" kéo xuống khối đầu tiên còn hiện
  const first = document.querySelector("main > section[data-feature]:not([hidden])");
  $("cue").hidden = !first;
  if (first) $("cue").href = "#" + first.id;
}

/* ---------- khởi động ---------- */
async function start() {
  tick();
  setInterval(tick, 1000);
  let site;
  try {
    site = await api("/api/site");
  } catch (error) {
    applyFeatures({});   // không tải được cấu hình: vẫn hiện thông tin giải, ẩn tìm ảnh và chứng nhận
    throw error;
  }
  applyFeatures(site.features || {});
  slug = site.landing_event || "";   // link .runner-link giữ "/runner": trang Runner tự lấy sự kiện của trang chủ
  const events = await api("/api/events");
  event_ = events.find((e) => e.slug === slug) || null;
  $("not-open").hidden = Boolean(event_);
  syncButtons();
  if (event_) await loadRunner();
  // đến từ link https://run.iuoss.com/runner (hoặc #runner): mở luôn khung đăng nhập Không gian Runner
  if (location.hash === "#runner") {
    history.replaceState(null, "", "/");
    if (event_ && runnerSession) location.href = "/runner";
    else if (event_) openRunnerLogin();
  }
}

document.querySelectorAll("[data-km]").forEach((b) => { b.onclick = () => showCourse(b); });
$("tab-face").onclick = () => showTab(false);
$("tab-bib").onclick = () => showTab(true);
$("consent").onchange = syncButtons;
$("camera").onchange = (e) => upload(e.target);
$("picker").onchange = (e) => upload(e.target);
$("find").onclick = () => run(findFaces);
$("more").onclick = addPage;
$("bib-panel").onsubmit = (e) => {
  e.preventDefault();
  if (!event_) { status("Sự kiện chưa mở trên hệ thống.", true); return; }
  run(() => findBib($("bib-find").value.trim()));
};
$("prev").onclick = () => openViewer(current - 1);
$("next").onclick = () => openViewer(current + 1);
$("close").onclick = () => $("viewer").close();

$("cert-login").onsubmit = (e) => {
  e.preventDefault();
  if (!event_) { status("Sự kiện chưa mở trên hệ thống.", true); return; }
  run(async () => {
    const data = await api(eventUrl("/runner/login"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(certByPhone
        ? { phone: $("cert-phone").value.trim(), birth_date: $("cert-birth").value.trim() }
        : { id_number: $("cert-id").value.trim() }),
    });
    runnerSession = data.session;
    store("runner", runnerSession);   // dùng chung với trang Không gian Runner
    $("cert-id").value = "";
    showCert(data.runner);
  });
};
function certLoginBy(phone) {
  certByPhone = phone;
  setPressed([$("cert-by-id"), $("cert-by-phone")], phone ? $("cert-by-phone") : $("cert-by-id"));
  $("cert-id-box").hidden = phone;
  $("cert-phone-box").hidden = !phone;
  $("cert-id").required = !phone;
  $("cert-phone").required = phone;
  $("cert-birth").required = phone;
}
$("cert-by-id").onclick = () => certLoginBy(false);
$("cert-by-phone").onclick = () => certLoginBy(true);
$("c-logout").onclick = () => { logoutRunner(); status("Đã đăng xuất."); };

/* ---------- Không gian Runner ngay trên màn hình đầu ----------
   Bấm "Không gian Runner": khối đồng hồ trượt sang trái, ô đăng nhập hiện bên phải. Đăng nhập xong thì
   lưu phiên (dùng chung với trang /runner) rồi mở thẳng Không gian Runner. Đã đăng nhập thì đi thẳng. */
const cover = document.querySelector(".cover");
let rlByPhone = false;
function setLoginOpen(open) {
  cover.classList.toggle("is-login", open);
  $("rl").inert = !open;
  $("rl").setAttribute("aria-hidden", String(!open));
}
/* Mở khung đăng nhập: khung trượt vào, quay trọn 360° rồi mới hiện ô nhập thông tin. */
let openTimer = 0;
function openRunnerLogin() {
  window.scrollTo({ top: 0, behavior: "smooth" });
  const card = $("rl-form");
  card.classList.add("await-spin");
  setLoginOpen(true);
  clearTimeout(openTimer);
  openTimer = setTimeout(() => spinSwap(card, () => card.classList.remove("await-spin"),
    () => (rlByPhone ? $("rl-phone") : $("rl-id")).focus({ preventScroll: true })), 650);
}
function closeRunnerLogin() {
  if (!cover.classList.contains("is-login")) return;
  setLoginOpen(false);
  document.querySelector(".portal-card").focus({ preventScroll: true });
}
for (const link of document.querySelectorAll(".runner-link:not(#c-upload)")) {
  link.addEventListener("click", (e) => {
    if (!event_ || runnerSession) return;   // chưa tải xong / đã đăng nhập: mở trang Runner như link thường
    e.preventDefault();
    openRunnerLogin();
  });
}
$("rl-back").onclick = closeRunnerLogin;
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeRunnerLogin(); });

/* Đổi cách đăng nhập (CCCD <-> SĐT + ngày sinh): ô nhập cũ mờ đi, khung xoay trọn một vòng 360°
   quanh trục dọc, quay xong mới hiện ô nhập mới (mờ sang rõ). Máy bật "Giảm chuyển động" thì đổi ngay. */
function spinSwap(card, swap, done) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { swap(); done(); return; }
  if (card.classList.contains("spin")) return;
  card.classList.remove("swap-in");
  card.classList.add("spin");
  setTimeout(() => {
    card.classList.remove("spin");
    swap();
    card.classList.add("swap-in");
    done();
    setTimeout(() => card.classList.remove("swap-in"), 700);
  }, 950);
}
/* Đăng nhập đúng: lốc xoáy cuốn khung đăng nhập và màn hình đầu vào tâm, phủ màu nền, rồi mở
   Không gian Runner; trang Runner "nhả" ra từ tâm xoáy (cờ arrive trong sessionStorage). */
async function vortexTo(url) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { location.href = url; return; }
  try { sessionStorage.setItem("arrive", "vortex"); } catch { /* chế độ riêng tư */ }
  $("vortex").hidden = false;
  document.body.classList.add("whirl");
  await sleep(1400);
  location.href = url;
}

function rlLoginBy(phone) {
  if (phone === rlByPhone || $("rl-form").classList.contains("spin")) return;
  rlByPhone = phone;
  setPressed([$("rl-by-id"), $("rl-by-phone")], phone ? $("rl-by-phone") : $("rl-by-id"));
  spinSwap($("rl-form"), () => {
    $("rl-id-box").hidden = phone;
    $("rl-phone-box").hidden = !phone;
    $("rl-id").required = !phone;
    $("rl-phone").required = phone;
    $("rl-birth").required = phone;
  }, () => (phone ? $("rl-phone") : $("rl-id")).focus({ preventScroll: true }));
}
$("rl-by-id").onclick = () => rlLoginBy(false);
$("rl-by-phone").onclick = () => rlLoginBy(true);
$("rl-form").onsubmit = (e) => {
  e.preventDefault();
  if (!event_) { status("Sự kiện chưa mở trên hệ thống.", true); return; }
  run(async () => {
    const data = await api(eventUrl("/runner/login"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(rlByPhone
        ? { phone: $("rl-phone").value.trim(), birth_date: $("rl-birth").value.trim() }
        : { id_number: $("rl-id").value.trim() }),
    });
    runnerSession = data.session;
    store("runner", runnerSession);
    $("rl-id").value = "";
    await vortexTo("/runner");
  });
};

run(start);

/* ---------- Hiệu ứng động nhẹ (tắt hết khi máy bật "Giảm chuyển động") ---------- */
const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* Thanh tiến độ cuộn mảnh ở mép trên. */
let progressFrame = 0;
function syncProgress() {
  progressFrame = 0;
  const max = document.documentElement.scrollHeight - window.innerHeight;
  $("progress").style.transform = `scaleX(${max > 0 ? Math.min(1, window.scrollY / max) : 0})`;
}
window.addEventListener("scroll", () => { progressFrame ||= requestAnimationFrame(syncProgress); }, { passive: true });
syncProgress();

/* Trình duyệt chưa có hiệu ứng theo cuộn (animation-timeline): hiện dần các khối khi cuộn tới. */
if (!calm && !CSS.supports("animation-timeline: view()") && "IntersectionObserver" in window) {
  document.documentElement.classList.add("rv-io");
  const seen = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add("seen");
      seen.unobserve(entry.target);
    }
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
  document.querySelectorAll(".rv").forEach((node) => seen.observe(node));
}

/* Chuột di trên màn hình đầu: logo, tên giải và nền lệch rất nhẹ theo, tạo chiều sâu (chỉ máy có chuột). */
if (!calm && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
  let frame = 0;
  let px = 0;
  let py = 0;
  cover.addEventListener("pointermove", (e) => {
    const box = cover.getBoundingClientRect();
    px = (e.clientX - box.left) / box.width - 0.5;
    py = (e.clientY - box.top) / box.height - 0.5;
    frame ||= requestAnimationFrame(() => {
      frame = 0;
      cover.style.setProperty("--px", px.toFixed(3));
      cover.style.setProperty("--py", py.toFixed(3));
    });
  });
  cover.addEventListener("pointerleave", () => {
    cover.style.setProperty("--px", "0");
    cover.style.setProperty("--py", "0");
  });
}

/* Số BIB có trong ảnh (máy chủ đã đối chiếu với danh sách VĐV), kèm tên in trên BIB. */
function showViewerBibs(photo) {
  const box = $("viewer-bibs");
  const bibs = (photo && photo.bibs) || [];
  box.hidden = !bibs.length;
  box.replaceChildren(...bibs.map((x) => {
    const chip = document.createElement("span");
    const num = document.createElement("b");
    num.textContent = x.bib;
    chip.append(num);
    if (x.name) chip.append(" " + x.name);
    return chip;
  }));
  if (bibs.length) box.prepend("Số BIB trong ảnh:");
}
