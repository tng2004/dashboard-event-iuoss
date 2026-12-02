"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
// /staff không có ?e= thì dùng sự kiện của trang chủ (LANDING_EVENT): link ngắn run-dashboard.iuoss.com/staff
let slug = params.get("e") || "";
let base = `/api/events/${encodeURIComponent(slug)}/staff`;
let shortUrl = false;   // sự kiện của trang chủ: địa chỉ gọn /staff
let accessCode = "";
let session = "";
let current = null;   // VĐV đang hiển thị
let mode = "pickup";  // quầy đang làm: "pickup" nhận đồ, "checkin" check-in chạy, "medal" phát huy chương
const ALL_MODES = ["pickup", "checkin", "medal"];
// Chế độ quầy đang mở. Tạm ẩn "checkin" (check-in chạy) và "medal" (phát huy chương) cho đợt phát Race Kit;
// thêm lại vào danh sách để hiện. API vẫn giữ nguyên.
const MODES = ["pickup"];
let busy = false;
const options = { scanner: false, autoCheckin: false, beep: true };

/* Camera điện thoại mở mã QR trong tab mới, nên lưu phiên ở localStorage để dùng chung các tab. */
function stored(key) {
  try { return localStorage.getItem(key + ":" + slug) || ""; } catch { return ""; }
}
function store(key, value) {
  try {
    if (value) localStorage.setItem(key + ":" + slug, value);
    else localStorage.removeItem(key + ":" + slug);
  } catch { /* chế độ riêng tư */ }
}
const when = (iso) => (iso || "").replace("T", " ");

function status(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
  if (text && !isError) setTimeout(() => { if ($("status").textContent === text) status(""); }, 4000);
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (accessCode) headers["X-Access-Code"] = encodeURIComponent(accessCode);
  if (session) headers["X-Staff-Session"] = session;
  const where = geoHeader();
  if (where) headers["X-Staff-Geo"] = where;
  if (options.json) {
    headers["Content-Type"] = "application/json";
    options = { ...options, method: "POST", body: JSON.stringify(options.json) };
  }
  let response;
  try {
    response = await fetch(path, { ...options, headers });
  } catch {
    throw new Error("Mất kết nối mạng, vui lòng thử lại.");
  }
  if (response.ok) {
    if (path.startsWith(base)) $("geo-box").hidden = true;
    return response.json();
  }
  let detail = "Có lỗi xảy ra, vui lòng thử lại.";
  try {
    const body = await response.json();
    if (typeof body.detail === "string") detail = body.detail;
  } catch { /* không phải JSON */ }
  if (response.status === 401) logout();
  if (response.status === 428) geoBlocked(detail, response.headers.get("X-Geo"));
  if (response.status === 403 && !path.endsWith("/login")) show("code");
  const error = new Error(detail);
  error.status = response.status;
  throw error;
}

/* ---------- Giới hạn vị trí (bật ở dashboard): gửi vị trí máy kèm mỗi lần gọi quầy, không lưu ở máy chủ ---------- */
let geo = null;          // {lat, lng, acc, at}
let geoWatch = null;
let geoRetry = false;    // quầy đang bị chặn vì chưa có vị trí: có vị trí đầu tiên thì tự mở lại
let geoWaiters = [];
let geoTimer = 0;     // chờ vị trí đầu tiên (waitGeo)
function geoHeader() {
  // máy đứng yên thì watchPosition không báo lại: giữ vị trí cuối cùng khi còn đang theo dõi
  if (!geo) return "";
  return `${geo.lat.toFixed(6)},${geo.lng.toFixed(6)},${Math.round(geo.acc)}`;
}
function geoNote(text) {
  $("geo-text").textContent = text;
  $("geo-box").hidden = false;
}
function gotPosition(p) {
  const first = !geo;
  geo = { lat: p.coords.latitude, lng: p.coords.longitude, acc: p.coords.accuracy || 0, at: Date.now() };
  geoWaiters.splice(0).forEach((done) => done());
  if (first && geoRetry) { geoRetry = false; run(openDesk); }
}
/** Chờ có vị trí đầu tiên (tối đa ms), để lần gọi quầy đầu tiên đã kèm vị trí. */
function waitGeo(ms) {
  if (geo || geoWatch === null) return Promise.resolve();
  return new Promise((done) => { geoWaiters.push(done); setTimeout(done, ms); });
}
function startGeo() {
  store("geo", "1");
  if (geoWatch !== null) return;
  if (!navigator.geolocation) { geoNote("Trình duyệt này không lấy được vị trí. Hãy dùng Chrome hoặc Safari."); return; }
  // watchPosition không phải lúc nào cũng báo khi máy di chuyển: hỏi lại vị trí mỗi phút
  if (!geoTimer) geoTimer = setInterval(() => {
    if (geoWatch !== null) navigator.geolocation.getCurrentPosition(gotPosition, () => {}, { enableHighAccuracy: true, maximumAge: 30000, timeout: 20000 });
  }, 60000);
  geoWatch = navigator.geolocation.watchPosition(gotPosition, (error) => {
    geoNote(error.code === 1
      ? "Chưa cho phép truy cập vị trí. Vào cài đặt trình duyệt, cho phép Vị trí với trang này rồi bấm Thử lại."
      : "Chưa lấy được vị trí. Bật GPS / Dịch vụ định vị trên điện thoại rồi bấm Thử lại.");
    geoWaiters.splice(0).forEach((done) => done());
    if (error.code === 1) { navigator.geolocation.clearWatch(geoWatch); geoWatch = null; geo = null; }
  }, { enableHighAccuracy: true, maximumAge: 30000, timeout: 20000 });
}
function geoBlocked(detail, kind) {
  geoNote(kind === "far" ? `${detail} Hãy đến khu vực phát Race Kit rồi bấm Thử lại.` : `${detail} Đang lấy vị trí...`);
  startGeo();
  if (kind === "far") return;
  // vị trí đã về trong lúc request đang chạy: mở lại ngay; chưa có thì mở lại khi có
  if (geo) setTimeout(() => run(openDesk), 0); else geoRetry = true;
}

async function run(task) {
  if (busy) return;
  busy = true;
  try { await task(); } catch (error) { status(error.message, true); } finally { busy = false; }
}

function show(part) {
  $("code-box").hidden = part !== "code";
  $("login").hidden = part !== "login";
  $("desk").hidden = part !== "desk";
}

/* Chế độ quầy: mặc định theo ngày (máy chủ báo: trước Raceday là Nhận đồ, từ Raceday là Check-in).
   Nhân viên đổi tay thì giữ trong ngày hôm đó, sang ngày khác lại theo mặc định. */
let today = "";
let defaultMode = "pickup";
function setMode(next, manual = false) {
  mode = MODES.includes(next) ? next : MODES[0];
  if (manual) store("mode", `${mode}|${today}`);
  for (const m of ALL_MODES) {
    $(`mode-${m}`).classList.toggle("active", m === mode);
    $(`mode-${m}`).setAttribute("aria-pressed", String(m === mode));
    $(`${m}-panel`).hidden = m !== mode;
  }
  if (current) render(current, false);
}

function resetProxy() {
  $("proxy-on").checked = false;
}

function render(runner, scroll = true) {
  if (!current || current.token !== runner.token) resetProxy();
  current = runner;
  const received = Boolean(runner.shirt_received_at);
  const checked = Boolean(runner.checked_in_at);
  $("result").hidden = false;
  $("result").classList.toggle("is-done", received);
  $("r-name").textContent = runner.full_name;
  $("r-bib").textContent = runner.bib;
  $("r-bib-name").textContent = runner.bib_name || "—";
  $("r-distance").textContent = runner.distance || "—";
  $("r-category").textContent = runner.category || "—";
  // quy tắc ngầm: nhận đồ / check-in là máy chủ tự ghi nhận đã xác nhận, nên không cảnh báo đỏ
  $("r-terms").textContent = runner.terms_accepted ? "Đã xác nhận" : "Chưa (tự ghi nhận khi nhận đồ / check-in)";
  $("r-terms").className = "";
  $("r-received").textContent = received
    ? `Đã nhận lúc ${when(runner.shirt_received_at)}${runner.proxy_name ? ` · nhận thay: ${runner.proxy_name} (${runner.proxy_phone})` : ""}`
    : "Chưa nhận";
  $("r-checkin").textContent = checked ? `Đã check-in lúc ${when(runner.checked_in_at)}` : "Chưa";
  $("r-shirt").textContent = runner.shirt_size || "—";
  // huy chương: nhãn lớn để nhìn là biết; ở chế độ phát huy chương còn báo đã phát chưa
  const given = Boolean(runner.medal_given_at);
  $("r-medal").textContent = !runner.medal ? "Không đăng ký"
    : given ? `Đã phát lúc ${when(runner.medal_given_at)}` : "Có, chưa phát";
  const badge = $("r-medal-badge");
  badge.textContent = !runner.medal ? "Không có huy chương"
    : `Có huy chương${given ? " · đã phát" : ""}`;
  badge.className = `medal-badge ${!runner.medal ? "no" : given ? "done" : "yes"}`;
  $("medal-give").hidden = !runner.medal || given;
  $("medal-undo").hidden = !given;
  const declared = runner.proxy_declared;
  $("proxy-declared").hidden = !declared;
  $("proxy-none").hidden = Boolean(declared);
  if (declared) {
    $("proxy-d-name").textContent = declared.name;
    $("proxy-d-phone").textContent = ` · ${declared.phone}`;
    $("proxy-d-last4").textContent = declared.id_last4 || "—";
  } else {
    $("proxy-on").checked = false;
  }
  $("give-box").hidden = received;
  $("undo").hidden = !received;
  $("checkin").hidden = checked;
  $("checkin-undo").hidden = !checked;
  if (scroll) $("result").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function refreshStats() {
  const s = await api(`${base}/stats`);
  $("stat-received").textContent = s.received;
  $("stat-checked").textContent = s.checked_in;
  $("stat-medals").textContent = s.medals;
  $("stat-total").textContent = s.total;
}

function logout() {
  session = "";
  $("geo-box").hidden = true;
  store("staff", "");
  store("staff-user", "");
  show("login");
}

async function openDesk() {
  show("desk");
  const s = await api(`${base}/stats`);
  today = s.today;
  defaultMode = s.default_mode;
  const [saved, day] = stored("mode").split("|");
  setMode(day === today && MODES.includes(saved) ? saved : defaultMode);
  $("who").textContent = stored("staff-user") ? `Đang đăng nhập: ${stored("staff-user")}` : "";
  await refreshStats();
  const token = params.get("t");
  if (token) {
    // không giữ mã trong lịch sử
    history.replaceState(null, "", shortUrl ? "/staff" : `/staff?e=${encodeURIComponent(slug)}`);
    render(await api(`${base}/runner?t=${encodeURIComponent(token)}`));
  }
}

async function start() {

  const [site, events] = await Promise.all([api("/api/site").catch(() => ({})), api("/api/events")]);
  if (!slug && site.landing_event) {
    slug = site.landing_event;
    base = `/api/events/${encodeURIComponent(slug)}/staff`;
  }
  if (!slug) { status("Thiếu tên sự kiện trong đường dẫn.", true); return; }
  shortUrl = slug === site.landing_event;
  // trang này ở tên miền quản trị: "Trang chủ" dẫn về tên miền công khai (PUBLIC_URL)
  const home = (site.public_url || "") + (site.landing_event === slug ? "/" : "/?e=" + encodeURIComponent(slug));
  $("back").href = home;
  $("back-logos").href = home;
  // Mã QR nhận đồ là link tới trang này (in sẵn trong email, không đổi được). Người chưa từng đăng nhập quầy
  // trên trình duyệt này (thường là VĐV tự quét mã của mình) thì chuyển về trang chủ. Máy đã đăng nhập quầy
  // dù phiên đã hết (server khởi động lại) vẫn ở lại để đăng nhập tiếp.
  if (stored("staff")) store("desk", "1");   // máy đã đăng nhập từ trước bản này
  if (params.get("t") && !stored("staff") && !stored("desk")) { location.replace(home); return; }
  const event = events.find((e) => e.slug === slug);
  if (!event) { status("Không tìm thấy sự kiện.", true); return; }
  $("title").textContent = event.name;
  document.title = "Quầy VĐV · " + event.name;
  accessCode = event.needs_code ? stored("code") : "";
  if (event.needs_code && !accessCode) { show("code"); return; }
  session = stored("staff");
  if (!session) { show("login"); return; }
  if (stored("geo")) { startGeo(); await waitGeo(10000); }
  await openDesk();
}

$("code-save").onclick = () => {
  accessCode = $("code").value.trim();
  if (!accessCode) return;
  store("code", accessCode);
  run(start);
};

$("login").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    const result = await api(`${base}/login`,
      { json: { username: $("staff-user").value.trim(), password: $("staff-pass").value } });
    $("staff-pass").value = "";
    session = result.session;
    store("staff", session);
    store("desk", "1");   // máy quầy: giữ lại khi đăng xuất, quét mã bằng camera không bị chuyển về trang chủ
    store("staff-user", result.full_name ? `${result.full_name} (${result.username})` : result.username);
    if (result.geo && result.geo.on) { startGeo(); await waitGeo(15000); } else store("geo", "");
    await openDesk();
  });
};

/* Nhiều VĐV khớp (thường khi tìm theo tên): liệt kê để chọn đúng người. */
function showMatches(results) {
  const list = $("matches");
  list.replaceChildren();
  list.hidden = results.length === 0;
  for (const r of results) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    const name = document.createElement("strong");
    name.textContent = `${r.bib} · ${r.full_name}`;
    const meta = document.createElement("span");
    meta.textContent = [r.bib_name, r.distance, r.medal ? "có HC" : "không HC", r.received ? "đã nhận đồ" : "chưa nhận đồ"]
      .filter(Boolean).join(" · ");
    button.append(name, meta);
    button.onclick = () => run(async () => {
      showMatches([]);
      render(await api(`${base}/runner?t=${encodeURIComponent(r.token)}`));
    });
    item.append(button);
    list.append(item);
  }
  if (results.length > 1) status(`Có ${results.length} VĐV khớp, chọn đúng người.`);
}

/* Nội dung quét được là đường dẫn .../staff?e=...&t=<mã>; cũng nhận mã trần "<số>.<chữ ký>". */
function tokenFrom(text) {
  const value = text.trim();
  if (/^\d+\.[\w-]{16,}$/.test(value)) return value;
  try {
    const url = new URL(value);
    if (url.pathname.replace(/\/$/, "") === "/staff") return url.searchParams.get("t") || "";
  } catch { /* không phải đường dẫn */ }
  return "";
}

/* Âm báo ngắn: cao khi được, trầm khi lỗi. */
let audio = null;
function beep(ok) {
  if (!options.beep) return;
  try {
    audio = audio || new AudioContext();
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.frequency.value = ok ? 1320 : 220;
    gain.gain.value = 0.15;
    osc.connect(gain).connect(audio.destination);
    osc.start();
    osc.stop(audio.currentTime + (ok ? 0.12 : 0.35));
  } catch { /* trình duyệt chặn âm thanh */ }
}

async function lookup(text) {
  const token = tokenFrom(text);
  if (token) {
    showMatches([]);
    const runner = await api(`${base}/runner?t=${encodeURIComponent(token)}`);
    render(runner);
    if (mode === "checkin" && runner.checked_in_at) {
      beep(false);
      status(`BIB ${runner.bib} đã check-in lúc ${when(runner.checked_in_at)}.`, true);
      return;
    }
    if (mode === "medal" && (!runner.medal || runner.medal_given_at)) {
      beep(false);
      status(!runner.medal ? `BIB ${runner.bib} KHÔNG đăng ký huy chương.`
        : `BIB ${runner.bib} đã nhận huy chương lúc ${when(runner.medal_given_at)}.`, true);
      return;
    }
    beep(true);
    if (options.autoCheckin && mode === "checkin") await act("checkin", {}, `Đã check-in BIB ${runner.bib}.`);
    if (options.autoCheckin && mode === "medal") await act("medal", {}, `Đã phát huy chương BIB ${runner.bib}.`);
    return;
  }
  const { results } = await api(`${base}/search?q=${encodeURIComponent(text.trim().slice(0, 100))}`);
  if (results.length === 1) {
    showMatches([]);
    render(await api(`${base}/runner?t=${encodeURIComponent(results[0].token)}`));
  } else {
    $("result").hidden = true;
    showMatches(results);
  }
}

async function scan(text) {
  try { await lookup(text); } catch (error) { beep(false); throw error; }
}

$("find").onsubmit = (e) => {
  e.preventDefault();
  const text = $("find-bib").value;
  $("find-bib").value = "";
  run(() => scan(text)).finally(keepFocus);
};

/* ---------- Máy quét cầm tay: giữ con trỏ ở ô tìm, trừ khi đang nhập ô khác (vd. người nhận thay) ---------- */
function keepFocus() {
  if (!options.scanner || $("desk").hidden || !$("cam").hidden) return;
  const active = document.activeElement;
  if (active && active.id !== "find-bib" && active.matches("input:not([type=checkbox]), textarea, select")) return;
  $("find-bib").focus({ preventScroll: true });
}
document.addEventListener("click", () => setTimeout(keepFocus, 0));
$("find-bib").addEventListener("blur", () => setTimeout(keepFocus, 150));

function loadOptions() {
  try { Object.assign(options, JSON.parse(localStorage.getItem("staff-options") || "{}")); } catch { /* bỏ qua */ }
  $("opt-scanner").checked = options.scanner;
  $("opt-auto-checkin").checked = options.autoCheckin;
  $("opt-beep").checked = options.beep;
}
function saveOptions() {
  options.scanner = $("opt-scanner").checked;
  options.autoCheckin = $("opt-auto-checkin").checked;
  options.beep = $("opt-beep").checked;
  try { localStorage.setItem("staff-options", JSON.stringify(options)); } catch { /* chế độ riêng tư */ }
  keepFocus();
}
for (const id of ["opt-scanner", "opt-auto-checkin", "opt-beep"]) $(id).onchange = saveOptions;

/* ---------- Quét bằng camera ngay trong trang ----------
   Trình duyệt có BarcodeDetector (Chrome Android, macOS) tự đọc QR; máy khác (iPhone, Chrome trên Windows)
   gửi từng khung hình nhỏ lên máy chủ đọc bằng OpenCV. */
let camStream = null;
let camTimer = 0;
const canCamera = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
const nativeQr = "BarcodeDetector" in window;
$("cam-open").hidden = !canCamera;
$("cam-note").textContent = canCamera
  ? "Nút \"Quét camera\" quét mã QR ngay trong trang này, không cần mở tab mới."
  : "Trình duyệt này không mở được camera trong trang: dùng ứng dụng Camera của điện thoại quét mã QR, trang quầy sẽ tự mở đúng VĐV.";

/* Đọc QR của khung hình hiện tại: trả nội dung mã hoặc "". */
async function makeReader(video) {
  if (nativeQr) {
    try {
      const formats = await BarcodeDetector.getSupportedFormats();
      if (formats.includes("qr_code")) {
        const detector = new BarcodeDetector({ formats: ["qr_code"] });
        return async () => ((await detector.detect(video))[0] || {}).rawValue || "";
      }
    } catch { /* không dùng được, chuyển sang máy chủ */ }
  }
  const canvas = document.createElement("canvas");
  return async () => {
    if (!video.videoWidth) return "";
    const scale = Math.min(1, 720 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.8));
    if (!blob) return "";
    const result = await api(`${base}/scan`, { method: "POST", body: blob, headers: { "Content-Type": "image/jpeg" } });
    return result.text || "";
  };
}

function stopCamera() {
  clearTimeout(camTimer);
  if (camStream) camStream.getTracks().forEach((t) => t.stop());
  camStream = null;
  $("cam-video").srcObject = null;
  $("cam").hidden = true;
  keepFocus();
}

async function startCamera() {
  camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
  const video = $("cam-video");
  video.srcObject = camStream;
  $("cam").hidden = false;
  await video.play();
  const read = await makeReader(video);
  const tick = async () => {
    if (!camStream) return;
    let delay = nativeQr ? 250 : 400;
    try {
      const text = await read();
      if (text && tokenFrom(text)) {
        stopCamera();
        run(() => scan(text));
        return;
      }
    } catch (error) {
      if (error.status === 401) { stopCamera(); return; }
      delay = 1500;   // mạng chập chờn hoặc quét quá nhanh: chậm lại
    }
    if (camStream) camTimer = setTimeout(tick, delay);
  };
  tick();
}
$("cam-open").onclick = () => run(async () => {
  try { await startCamera(); } catch (error) {
    stopCamera();
    throw new Error(error.name === "NotAllowedError"
      ? "Chưa cho phép dùng camera. Bật quyền camera cho trang này rồi thử lại." : "Không mở được camera.");
  }
});
$("cam-close").onclick = stopCamera;
loadOptions();

/* Thao tác ghi; 409 (máy khác vừa làm) thì tải lại thông tin VĐV để thấy trạng thái mới. */
async function act(path, body, message) {
  try {
    render(await api(`${base}/${path}`, { json: { token: current.token, ...body } }), false);
    status(message);
  } catch (error) {
    if (error.status === 409) render(await api(`${base}/runner?t=${encodeURIComponent(current.token)}`), false);
    throw error;
  } finally {
    await refreshStats();
  }
}

// ẩn nút, số liệu và tuỳ chọn của các chế độ đang tạm đóng
for (const m of ALL_MODES) $(`mode-${m}`).hidden = !MODES.includes(m);
document.querySelector(".mode-card").hidden = MODES.length < 2;
$("stat-checked").parentElement.hidden = !MODES.includes("checkin");
$("stat-medals").parentElement.hidden = !MODES.includes("medal");
const statCount = [...document.querySelectorAll(".stats > div")].filter((d) => !d.hidden).length;
document.querySelector(".stats").style.gridTemplateColumns = `repeat(${statCount}, 1fr)`;
$("r-checkin").hidden = $("r-checkin").previousElementSibling.hidden = !MODES.includes("checkin");
$("opt-auto-checkin").closest("label").hidden = !MODES.includes("checkin") && !MODES.includes("medal");
$("mode-pickup").onclick = () => setMode("pickup", true);
$("mode-checkin").onclick = () => setMode("checkin", true);
$("mode-medal").onclick = () => setMode("medal", true);

$("give").onclick = () => run(async () => {
  const proxy = $("proxy-on").checked && Boolean(current.proxy_declared);
  const body = { proxy };
  const who = proxy ? ` (nhận thay: ${current.proxy_declared.name})` : "";
  await act("pickup", body, `Đã phát đồ size ${current.shirt_size || "—"} cho BIB ${current.bib}${who}.`);
});
// huỷ là thao tác hiếm, dễ bấm nhầm: hỏi lại một lần, ghi rõ BIB và tên
const sure = (what) => window.confirm(`${what} cho BIB ${current.bib} - ${current.full_name}?`);
$("undo").onclick = () => {
  if (!sure("Huỷ xác nhận đã phát đồ")) return;
  run(() => act("undo", {}, "Đã huỷ xác nhận phát đồ."));
};
$("checkin").onclick = () => run(() => act("checkin", {}, `Đã check-in BIB ${current.bib}.`));
$("checkin-undo").onclick = () => { if (sure("Huỷ check-in")) run(() => act("checkin/undo", {}, "Đã huỷ check-in.")); };
$("medal-give").onclick = () => run(() => act("medal", {}, `Đã phát huy chương BIB ${current.bib}.`));
$("medal-undo").onclick = () => { if (sure("Huỷ phát huy chương")) run(() => act("medal/undo", {}, "Đã huỷ phát huy chương.")); };

$("geo-retry").onclick = () => {
  if (geoWatch === null) startGeo();
  run(openDesk);
};
$("logout").onclick = () => { logout(); $("result").hidden = true; status(""); };

setMode("pickup");
run(start);
