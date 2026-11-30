"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const slug = params.get("e") || "";
const base = `/api/events/${encodeURIComponent(slug)}/staff`;
let accessCode = "";
let session = "";
let current = null;   // VĐV đang hiển thị
let mode = "pickup";  // quầy đang làm: "pickup" nhận đồ hoặc "checkin" check-in chạy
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
  if (response.ok) return response.json();
  let detail = "Có lỗi xảy ra, vui lòng thử lại.";
  try {
    const body = await response.json();
    if (typeof body.detail === "string") detail = body.detail;
  } catch { /* không phải JSON */ }
  if (response.status === 401) logout();
  if (response.status === 403 && !path.endsWith("/login")) show("code");
  const error = new Error(detail);
  error.status = response.status;
  throw error;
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

function setMode(next) {
  mode = next;
  store("mode", mode);
  for (const [id, on] of [["mode-pickup", mode === "pickup"], ["mode-checkin", mode === "checkin"]]) {
    $(id).classList.toggle("active", on);
    $(id).setAttribute("aria-pressed", String(on));
  }
  $("pickup-panel").hidden = mode !== "pickup";
  $("checkin-panel").hidden = mode !== "checkin";
}

function resetProxy() {
  $("proxy-on").checked = false;
  $("proxy-box").hidden = true;
  $("proxy-name").value = "";
  $("proxy-phone").value = "";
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
  $("r-terms").textContent = runner.terms_accepted ? "Đã xác nhận" : "CHƯA XÁC NHẬN";
  $("r-terms").className = runner.terms_accepted ? "" : "warn";
  $("r-received").textContent = received
    ? `Đã nhận lúc ${when(runner.shirt_received_at)}${runner.proxy_name ? ` · nhận thay: ${runner.proxy_name} (${runner.proxy_phone})` : ""}`
    : "Chưa nhận";
  $("r-checkin").textContent = checked ? `Đã check-in lúc ${when(runner.checked_in_at)}` : "Chưa";
  $("r-shirt").textContent = runner.shirt_size || "—";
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
  $("stat-total").textContent = s.total;
}

function logout() {
  session = "";
  store("staff", "");
  store("staff-user", "");
  show("login");
}

async function openDesk() {
  show("desk");
  $("who").textContent = stored("staff-user") ? `Đang đăng nhập: ${stored("staff-user")}` : "";
  await refreshStats();
  const token = params.get("t");
  if (token) {
    history.replaceState(null, "", `/staff?e=${encodeURIComponent(slug)}`);   // không giữ mã trong lịch sử
    render(await api(`${base}/runner?t=${encodeURIComponent(token)}`));
  }
}

async function start() {
  if (!slug) { status("Thiếu tên sự kiện trong đường dẫn.", true); return; }
  const [site, events] = await Promise.all([api("/api/site").catch(() => ({})), api("/api/events")]);
  // trang này ở tên miền quản trị: "Trang chủ" dẫn về tên miền công khai (PUBLIC_URL)
  const home = (site.public_url || "") + (site.landing_event === slug ? "/" : "/?e=" + encodeURIComponent(slug));
  $("back").href = home;
  $("back-logos").href = home;
  const event = events.find((e) => e.slug === slug);
  if (!event) { status("Không tìm thấy sự kiện.", true); return; }
  $("title").textContent = event.name;
  document.title = "Quầy VĐV · " + event.name;
  accessCode = event.needs_code ? stored("code") : "";
  if (event.needs_code && !accessCode) { show("code"); return; }
  session = stored("staff");
  if (!session) { show("login"); return; }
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
    store("staff-user", result.full_name ? `${result.full_name} (${result.username})` : result.username);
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
    meta.textContent = [r.bib_name, r.distance, r.received ? "đã nhận đồ" : "chưa nhận đồ"].filter(Boolean).join(" · ");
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
    beep(true);
    if (options.autoCheckin && mode === "checkin") await act("checkin", {}, `Đã check-in BIB ${runner.bib}.`);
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

/* ---------- Quét bằng camera ngay trong trang (trình duyệt có BarcodeDetector, vd. Chrome Android) ---------- */
let camStream = null;
let camTimer = 0;
const canDetect = "BarcodeDetector" in window && Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
$("cam-open").hidden = !canDetect;
$("cam-note").textContent = canDetect
  ? "Nút \"Quét camera\" quét mã QR ngay trong trang này, không cần mở tab mới."
  : "Trình duyệt này không quét được trong trang: dùng ứng dụng Camera của điện thoại quét mã QR, trang quầy sẽ tự mở đúng VĐV.";

function stopCamera() {
  clearTimeout(camTimer);
  if (camStream) camStream.getTracks().forEach((t) => t.stop());
  camStream = null;
  $("cam-video").srcObject = null;
  $("cam").hidden = true;
  keepFocus();
}

async function startCamera() {
  const detector = new BarcodeDetector({ formats: ["qr_code"] });
  camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
  const video = $("cam-video");
  video.srcObject = camStream;
  $("cam").hidden = false;
  await video.play();
  const tick = async () => {
    if (!camStream) return;
    try {
      const [code] = await detector.detect(video);
      if (code && tokenFrom(code.rawValue)) {
        stopCamera();
        run(() => scan(code.rawValue));
        return;
      }
    } catch { /* khung hình chưa sẵn sàng */ }
    camTimer = setTimeout(tick, 250);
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

$("mode-pickup").onclick = () => setMode("pickup");
$("mode-checkin").onclick = () => setMode("checkin");
$("proxy-on").onchange = () => {
  $("proxy-box").hidden = !$("proxy-on").checked;
  if ($("proxy-on").checked) $("proxy-name").focus();
};

$("give").onclick = () => run(async () => {
  const proxy = $("proxy-on").checked;
  const body = proxy ? { proxy_name: $("proxy-name").value.trim(), proxy_phone: $("proxy-phone").value.trim() } : {};
  if (proxy && (!body.proxy_name || !body.proxy_phone)) throw new Error("Nhập họ tên và SĐT của người nhận thay.");
  const who = proxy ? ` (nhận thay: ${body.proxy_name})` : "";
  await act("pickup", body, `Đã phát đồ size ${current.shirt_size || "—"} cho BIB ${current.bib}${who}.`);
});
$("undo").onclick = () => run(() => act("undo", {}, "Đã huỷ xác nhận phát đồ."));
$("checkin").onclick = () => run(() => act("checkin", {}, `Đã check-in BIB ${current.bib}.`));
$("checkin-undo").onclick = () => run(() => act("checkin/undo", {}, "Đã huỷ check-in."));

$("logout").onclick = () => { logout(); $("result").hidden = true; status(""); };

setMode(stored("mode") === "checkin" ? "checkin" : "pickup");
run(start);
