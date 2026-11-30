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
  show("login");
}

async function openDesk() {
  show("desk");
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
    session = (await api(`${base}/login`, { json: { code: $("staff-code").value } })).session;
    $("staff-code").value = "";
    store("staff", session);
    await openDesk();
  });
};

$("find").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    render(await api(`${base}/runner?bib=${encodeURIComponent($("find-bib").value.trim())}`));
    $("find-bib").value = "";
  });
};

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
