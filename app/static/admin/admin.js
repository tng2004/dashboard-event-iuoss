"use strict";
/* Trang quản trị. Phiên đăng nhập gửi qua header X-Admin-Session; nội dung chèn bằng DOM API (CSP). */

const $ = (id) => document.getElementById(id);
const VIEWS = {
  overview: ["Vận hành", "Tổng quan"], pickup: ["Vận hành", "Phát áo"], medals: ["Vận hành", "Huy chương"],
  runners: ["Dữ liệu", "Vận động viên"], import: ["Dữ liệu", "Nhập dữ liệu"], photos: ["Dữ liệu", "Ảnh"],
  certs: ["Dữ liệu", "E-certificate"], survey: ["Dữ liệu", "Khảo sát"],
  events: ["Hệ thống", "Sự kiện"], landing: ["Hệ thống", "Landing & chức năng"],
  terms: ["Hệ thống", "Quầy phát áo"], waiver: ["Hệ thống", "Miễn trừ trách nhiệm"], smtp: ["Hệ thống", "Email (SMTP)"],
  admins: ["Người dùng", "Người dùng"], roles: ["Người dùng", "Phân quyền"], logs: ["Người dùng", "Nhật ký thao tác"],
};
/* Quyền cần để mở từng trang (có một trong các quyền là đủ); không có trong danh sách thì ai cũng mở được. */
const VIEW_PERMS = {
  pickup: ["pickup"], medals: ["pickup", "runners.view"], runners: ["runners.view"], import: ["runners.import"], photos: ["certs"], certs: ["certs"],
  survey: ["survey.view", "survey.manage"],
  events: ["events"], landing: ["landing"], terms: ["terms"], admins: ["admins"], roles: ["admins"], logs: ["logs"],
};
const can = (...perms) => Boolean(me && perms.some((p) => me.permissions.includes(p)));
/* Trang chỉ vai trò Quản trị viên được vào (không cấp qua ma trận quyền). */
const ADMIN_ONLY = new Set(["waiver", "smtp"]);
const canView = (name) => (ADMIN_ONLY.has(name) ? Boolean(me && me.is_admin) : !VIEW_PERMS[name] || can(...VIEW_PERMS[name]));
const KINDS = { run: "Giải chạy", graduation: "Lễ tốt nghiệp", other: "Sự kiện" };
const fmt = new Intl.NumberFormat("vi-VN");
const n = (v) => fmt.format(v || 0);
const when = (iso) => (iso ? iso.replace("T", " ") : "");
const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);

let session = "";
let me = null;
let events = [];
let slug = "";
let view = "overview";
let refreshTimer = 0;
const rn = { page: 1, pages: 1, q: "", status: "all", current: null };
let pickupCurrent = null;
let photoUrl = "";
const lg = { page: 1, pages: 1 };
let roles = [];          // vai trò (trang Người dùng, Phân quyền)
let catalog = [];        // danh sách quyền
let matrix = {};         // role id -> Set quyền đang tick (chưa lưu)

/* ---------- Tiện ích ---------- */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) node.append(c);
  return node;
}
const tag = (text, kind = "") => el("span", { class: `tag ${kind}`, text });

function toast(text, isError = false) {
  const t = $("toast");
  t.textContent = text;
  t.className = "toast " + (isError ? "err" : "ok");
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, isError ? 6000 : 3500);
}

function stored(key) {
  try { return sessionStorage.getItem(key) || localStorage.getItem(key) || ""; } catch { return ""; }
}
function store(key, value, remember = true) {
  try {
    sessionStorage.removeItem(key);
    localStorage.removeItem(key);
    if (value) (remember ? localStorage : sessionStorage).setItem(key, value);
  } catch { /* chế độ riêng tư */ }
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (session) headers["X-Admin-Session"] = session;
  let { body, method = "GET" } = options;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
    if (method === "GET") method = "POST";
  }
  let response;
  try {
    response = await fetch("/api/admin" + path, { method, body, headers });
  } catch {
    throw new Error("Mất kết nối tới máy chủ.");
  }
  if (response.status === 401 && !path.startsWith("/login")) {
    signOut(false);
    throw new Error("Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.");
  }
  if (!response.ok) {
    let detail = "Có lỗi xảy ra, vui lòng thử lại.";
    try {
      const data = await response.json();
      if (typeof data.detail === "string") detail = data.detail;
      else if (Array.isArray(data.detail)) detail = "Dữ liệu nhập chưa hợp lệ.";
    } catch { /* không phải JSON */ }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return options.raw ? response : response.json();
}

async function busy(button, task) {
  if (button) button.disabled = true;
  try { return await task(); } catch (error) { toast(error.message, true); } finally { if (button) button.disabled = false; }
}

/** Tải file cần header đăng nhập: lấy về dạng blob rồi bấm link tạm. */
async function download(path, fallbackName) {
  const response = await api(path, { raw: true });
  const match = /filename="?([^";]+)"?/.exec(response.headers.get("content-disposition") || "");
  const url = URL.createObjectURL(await response.blob());
  const a = el("a", { href: url, download: match ? match[1] : fallbackName });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const enc = encodeURIComponent;
const ev = () => events.find((e) => e.slug === slug);
const evPath = (p = "") => `/events/${enc(slug)}${p}`;

/* ---------- Đăng nhập ---------- */
function showLogin() {
  $("app").hidden = true;
  $("login-screen").hidden = false;
  $("login-form").hidden = false;
  $("setup-form").hidden = true;
  setTimeout(() => $("login-user").focus(), 50);
}

function signOut(callServer = true) {
  if (callServer && session) api("/logout", { json: {} }).catch(() => {});
  session = "";
  me = null;
  store("admin:session", "");
  clearInterval(refreshTimer);
  showLogin();
}

$("login-eye").onclick = () => {
  const input = $("login-pass");
  input.type = input.type === "password" ? "text" : "password";
};

$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  $("login-error").textContent = "";
  const button = e.submitter || $("login-form").querySelector("button:not([type])");
  button.disabled = true;
  try {
    const data = await api("/login", { json: { username: $("login-user").value.trim(), password: $("login-pass").value } });
    session = data.session;
    store("admin:session", session, $("login-remember").checked);
    $("login-pass").value = "";
    await enter(data.admin);
  } catch (error) {
    $("login-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

async function enter(admin) {
  me = admin;
  $("user-name").textContent = admin.full_name || admin.username;
  $("user-avatar").textContent = (admin.full_name || admin.username).trim().slice(0, 1).toUpperCase();
  $("login-screen").hidden = true;
  $("app").hidden = false;
  applyPermissions();
  await loadEvents();
  $("open-site").href = publicUrl("/");
  const wanted = (location.hash || "").slice(1);
  go(VIEWS[wanted] ? wanted : "overview");
}

/* Ẩn mục menu và nút mà tài khoản không có quyền (máy chủ vẫn kiểm tra lại từng thao tác). */
function applyPermissions() {
  for (const b of document.querySelectorAll(".nav button")) b.hidden = !canView(b.dataset.view);
  for (const group of document.querySelectorAll(".nav-group")) {
    group.hidden = ![...group.querySelectorAll("button")].some((b) => !b.hidden);
  }
  $("rn-export").hidden = !can("runners.export");
  $("rd-save").hidden = !can("runners.edit");
  $("rd-pickup").hidden = !can("pickup");
  for (const b of document.querySelectorAll("[data-add-runner]")) b.hidden = !can("runners.import");
  for (const b of document.querySelectorAll('[data-goto="pickup"]')) b.hidden = !can("pickup");
  for (const b of document.querySelectorAll('[data-goto="events"]')) b.hidden = !can("events");
  for (const b of document.querySelectorAll('[data-goto="survey"]')) b.hidden = !canView("survey");
}

/* ---------- Khung ---------- */
async function loadEvents() {
  const data = await api("/overview");
  events = data.events;
  enter.system = data.system;
  const select = $("event-select");
  // mở từ dashboard tổng: /admin?e=<slug> chọn sẵn sự kiện (một lần, rồi bỏ khỏi địa chỉ)
  const wanted = new URLSearchParams(location.search).get("e");
  if (wanted) {
    store("admin:event", wanted);
    history.replaceState(null, "", location.pathname + location.hash);
  }
  const keep = wanted || slug || stored("admin:event");
  const hub = data.system.hub_host;
  $("hub-link").hidden = !(hub && location.hostname.toLowerCase() === hub.toLowerCase());
  select.replaceChildren(...events.map((e) => el("option", { value: e.slug, text: e.is_active ? e.name : `${e.name} (đã đóng)` })));
  const fallback = events.find((e) => e.landing) || events[0];
  slug = events.some((e) => e.slug === keep) ? keep : (fallback ? fallback.slug : "");
  select.value = slug;
  $("event-select").closest(".event-pick").hidden = !events.length;
  return data;
}

$("event-select").onchange = () => {
  slug = $("event-select").value;
  store("admin:event", slug);
  rn.page = 1;
  pickupCurrent = null;
  go(view);
};

function go(name) {
  if (!canView(name)) name = "overview";
  view = name;
  history.replaceState(null, "", "#" + name);
  for (const section of document.querySelectorAll("[data-page]")) section.hidden = section.dataset.page !== name;
  for (const b of document.querySelectorAll(".nav button")) b.classList.toggle("active", b.dataset.view === name);
  const [group, page] = VIEWS[name];
  $("crumb-group").textContent = group;
  $("crumb-page").textContent = page;
  $("page-title").textContent = page;
  document.title = `${page} · Dashboard HCMIU Run Data`;
  $("app").classList.remove("open");
  $("scrim").hidden = true;
  clearInterval(refreshTimer);
  const loader = LOADERS[name];
  if (loader) busy(null, loader);
  if (name === "overview" || name === "pickup") {
    refreshTimer = setInterval(() => { if (!document.hidden) LOADERS[name](true).catch(() => {}); }, 15000);
  }
}

for (const b of document.querySelectorAll(".nav button")) b.onclick = () => go(b.dataset.view);
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-goto]");
  if (target) go(target.dataset.goto);
  if (!e.target.closest(".user-menu")) { $("user-pop").hidden = true; $("user-btn").setAttribute("aria-expanded", "false"); }
});
$("toggle-sider").onclick = () => {
  if (matchMedia("(max-width: 860px)").matches) {
    const open = !$("app").classList.contains("open");
    $("app").classList.toggle("open", open);
    $("scrim").hidden = !open;
  } else {
    $("app").classList.toggle("collapsed");
  }
};
$("scrim").onclick = () => { $("app").classList.remove("open"); $("scrim").hidden = true; };
$("user-btn").onclick = () => {
  const open = $("user-pop").hidden;
  $("user-pop").hidden = !open;
  $("user-btn").setAttribute("aria-expanded", String(open));
};
$("logout").onclick = () => signOut();
for (const b of document.querySelectorAll("[data-close]")) b.onclick = () => b.closest("dialog").close();

/* ---------- Tổng quan ---------- */
function setBar(id, value, total) {
  $(id).style.width = pct(value, total) + "%";
}

async function loadOverview(quiet = false) {
  const data = quiet ? await api("/overview") : await loadEvents();
  if (quiet) events = data.events;
  enter.system = data.system;
  const e = ev();
  $("no-event").hidden = Boolean(e);
  $("ov").hidden = !e;
  if (!e) return;
  $("ov-name").textContent = e.name.toLocaleUpperCase("vi");
  $("ov-tags").replaceChildren(
    tag(e.is_active ? "Đang mở" : "Đã đóng", e.is_active ? "lime" : ""),
    e.landing ? tag("Trang chủ") : null,
    tag(e.needs_code ? "Có mã truy cập" : "Công khai"),
    e.bib_enabled ? tag("Tìm theo BIB") : null,
    e.pickup_enabled ? tag("Đang phát áo") : null);
  $("st-photos").textContent = n(e.photos);
  $("st-photos-sub").textContent = `${n(e.faces)} khuôn mặt · ${n(e.errors)} lỗi`;
  $("st-runners").textContent = n(e.runners);
  $("st-runners-sub").textContent = e.runners ? "đã nhập danh sách" : "chưa nhập danh sách";
  $("st-shirts").textContent = n(e.shirts_received);
  setBar("st-shirts-bar", e.shirts_received, e.runners);
  $("st-shirts-sub").textContent = `${pct(e.shirts_received, e.runners)}% · còn ${n(e.runners - e.shirts_received)}`;
  $("st-terms").textContent = e.has_terms ? n(e.terms_accepted) : "—";
  setBar("st-terms-bar", e.terms_accepted, e.has_terms ? e.runners : 0);
  $("st-terms-sub").textContent = e.has_terms ? `${pct(e.terms_accepted, e.runners)}% VĐV` : "chưa đặt điều khoản";
  $("st-uploads").textContent = n(e.runner_photos);
  $("st-certs").textContent = n(e.certificates);
  setBar("st-certs-bar", e.certificates, e.runners);
  $("st-certs-sub").textContent = `${pct(e.certificates, e.runners)}% VĐV`;

  const [b, v] = await Promise.all([api(evPath("/breakdown")), api("/visits?days=14")]);
  renderVisits(v, e);
  const emptyRow = (cols, text) => el("tr", {}, el("td", { class: "empty-row", colspan: cols, text }));
  $("ov-dist").replaceChildren(...(b.distances.length ? b.distances.map((d) => {
    const bar = el("div", { class: "bar lime" }, el("i"));
    bar.firstChild.style.width = pct(d.received, d.total) + "%";
    return el("tr", {}, el("td", { class: "strong", text: d.key }), el("td", { class: "num", text: n(d.total) }),
      el("td", { class: "num", text: n(d.received) }), el("td", {}, bar));
  }) : [emptyRow(4, "Chưa có dữ liệu")]));
  const order = (k) => {
    const i = ["XXS", "XS", "S", "M", "L", "XL", "XXL", "2XL", "3XL", "XXXL", "4XL", "5XL"].indexOf(k.toUpperCase());
    return i < 0 ? 99 : i;
  };
  b.sizes.sort((x, y) => order(x.key) - order(y.key) || x.key.localeCompare(y.key));
  $("ov-size").replaceChildren(...(b.sizes.length ? b.sizes.map((s) => el("tr", {},
    el("td", { class: "strong", text: s.key }), el("td", { class: "num", text: n(s.total) }),
    el("td", { class: "num", text: n(s.received) }), el("td", { class: "num", text: n(s.total - s.received) })))
    : [emptyRow(4, "Chưa có dữ liệu")]));
  $("ov-recent").replaceChildren(...(b.recent.length ? b.recent.map((r) => el("li", {},
    el("span", { class: "size", text: r.shirt_size || "—" }),
    el("span", {}, el("b", { text: r.bib }), " · ", r.full_name),
    el("time", { text: when(r.at).slice(5) })))
    : [el("li", { class: "muted", text: "Chưa phát áo cho ai." })]));
}

/* Bộ đếm lượt truy cập: "người truy cập" là số thiết bị khác nhau mở trang chủ / trang VĐV trong ngày. */
function renderVisits(v, e) {
  const today = v.days[0] || { visitors: 0, views: 0, pages: {}, runners: 0 };
  $("st-visitors").textContent = n(today.visitors);
  const pages = Object.entries(today.pages).sort((x, y) => y[1] - x[1])
    .map(([k, c]) => `${v.labels[k] || k} ${n(c)}`).join(" · ");
  $("st-visitors-sub").textContent = `${n(today.views)} lượt xem${pages ? ` (${pages})` : ""} · ${n(today.runners)} VĐV vào Runner`;
  const ever = v.runners_ever[e.slug] || 0;
  $("st-runner-ever").textContent = n(ever);
  setBar("st-runner-ever-bar", ever, e.runners);
  $("st-runner-ever-sub").textContent = `${pct(ever, e.runners)}% VĐV`;
  $("ov-visits-since").textContent = `đếm từ ${v.since.split("-").reverse().join("/")}`;
  $("ov-visits").replaceChildren(...v.days.map((d) => el("tr", {},
    el("td", { class: "strong", text: d.date.split("-").reverse().slice(0, 2).join("/") }),
    el("td", { class: "num", text: n(d.visitors) }), el("td", { class: "num", text: n(d.views) }),
    el("td", { class: "num", text: n(d.runners) }), el("td", { class: "num", text: n(d.logins) }))));
}

/* ---------- Phát áo ---------- */
async function loadPickupCounts() {
  const data = await api("/overview");
  events = data.events;
  const e = ev();
  $("pk-received").textContent = n(e ? e.shirts_received : 0);
  $("pk-total").textContent = n(e ? e.runners : 0);
  enter.system = data.system;
  $("pk-staff-link").textContent = staffUrl();
  $("pk-staff-link").href = staffUrl();
}

function renderPickup(r) {
  pickupCurrent = r;
  const done = Boolean(r.shirt_received_at);
  $("pk-result").hidden = false;
  $("pk-result").classList.toggle("done", done);
  $("pk-state").textContent = done ? `Đã nhận áo lúc ${when(r.shirt_received_at)}` : "Chưa nhận áo";
  $("pk-state").className = "tag " + (done ? "ok" : "warn");
  $("pk-name").textContent = r.full_name;
  $("pk-r-bib").textContent = r.bib;
  $("pk-r-bibname").textContent = r.bib_name || "—";
  $("pk-r-distance").textContent = r.distance || "—";
  $("pk-r-terms").textContent = r.terms_accepted ? "Đã xác nhận" : "Chưa xác nhận";
  $("pk-r-size").textContent = r.shirt_size || "—";
  $("pk-give").hidden = done;
  $("pk-undo").hidden = !done;
  const d = r.proxy_declared;
  const gotByProxy = done && r.proxy_name;
  $("pk-proxy").hidden = !(d || gotByProxy);
  $("pk-proxy-on").checked = false;
  $("pk-proxy-check").hidden = done || !d;
  if (gotByProxy) {
    $("pk-proxy-label").textContent = "Đã phát cho người nhận thay";
    $("pk-proxy-name").textContent = r.proxy_name;
    $("pk-proxy-meta").textContent = r.proxy_phone;
  } else if (d) {
    $("pk-proxy-label").textContent = "VĐV đã uỷ quyền cho";
    $("pk-proxy-name").textContent = d.name;
    $("pk-proxy-meta").textContent = `${d.phone}${d.id_last4 ? ` · CCCD ••••${d.id_last4}` : ""} · khai báo ${when(d.declared_at)}`;
  }
}

$("pk-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const q = $("pk-bib").value.trim();
    const data = await api(evPath(`/runners?q=${enc(q)}`));
    const exact = data.results.find((r) => r.bib.toUpperCase() === q.toUpperCase().replace(/\s/g, ""));
    const one = exact || (data.results.length === 1 ? data.results[0] : null);
    pickupMatches(one ? [] : data.results, data.total);
    if (one) renderPickup(one);
    else if (!data.results.length) throw new Error("Không tìm thấy VĐV với số BIB, số CCCD hay tên này.");
    else $("pk-result").hidden = true;
    $("pk-bib").select();
  });
};

/* Tìm theo tên có thể ra nhiều người: liệt kê để chọn. */
function pickupMatches(results, total = 0) {
  const list = $("pk-matches");
  list.replaceChildren();
  list.hidden = results.length === 0;
  for (const r of results) {
    const button = el("button", { type: "button" });
    button.append(el("strong", {}, `${r.bib} · ${r.full_name}`),
      el("span", {}, [r.bib_name, r.distance, r.shirt_received_at ? "đã nhận áo" : "chưa nhận áo"].filter(Boolean).join(" · ")));
    button.onclick = () => { pickupMatches([]); renderPickup(r); };
    const item = el("li");
    item.append(button);
    list.append(item);
  }
  if (total > results.length && results.length) list.append(el("li", { class: "muted small" }, `Còn ${total - results.length} VĐV khác, gõ cụ thể hơn.`));
}

async function setPickup(received, button) {
  await busy(button, async () => {
    try {
      const proxy = received && $("pk-proxy-on").checked;
      const who = proxy ? ` (nhận thay: ${pickupCurrent.proxy_declared.name})` : "";
      renderPickup(await api(evPath(`/runners/${enc(pickupCurrent.bib)}/pickup?received=${received}&proxy=${proxy}`), { json: {} }));
      toast(received ? `Đã phát áo size ${pickupCurrent.shirt_size || ""} cho BIB ${pickupCurrent.bib}${who}.` : "Đã huỷ xác nhận phát áo.");
    } finally {
      await loadPickupCounts();
    }
  });
}
$("pk-give").onclick = (e) => setPickup(true, e.currentTarget);
$("pk-undo").onclick = (e) => {
  const r = pickupCurrent;
  if (!confirmTwice(r, "huỷ phát đồ", `Huỷ xác nhận đã phát đồ cho BIB ${r.bib} - ${r.full_name}?
VĐV sẽ được tính là CHƯA nhận Race Kit.`)) return;
  setPickup(false, e.currentTarget);
};

/* Người nhận thay: người đã nhận (nếu đã phát) hoặc người VĐV khai báo uỷ quyền. */
function proxyCell(r) {
  if (r.proxy_name) {
    return el("div", {}, el("div", { class: "strong", text: r.proxy_name }),
      el("div", { class: "muted small", text: `${r.proxy_phone} · đã nhận thay` }));
  }
  const d = r.proxy_declared;
  if (!d) return el("span", { class: "muted", text: "—" });
  return el("div", {}, el("div", { class: "strong", text: d.name }),
    el("div", { class: "muted small", text: `${d.phone}${d.id_last4 ? ` · CCCD ••••${d.id_last4}` : ""}` }));
}

/* ---------- Vận động viên ---------- */
async function loadRunners() {
  if (!slug) return;
  const params = new URLSearchParams({ q: rn.q, status: rn.status, page: rn.page });
  const data = await api(evPath(`/runners?${params}`));
  rn.pages = data.pages;
  const yes = (ok, a, b) => tag(ok ? a : b, ok ? "ok" : "off");
  $("rn-body").replaceChildren(...(data.results.length ? data.results.map((r) => el("tr", { onclick: () => openRunner(r) },
    el("td", { class: "bib", text: r.bib }),
    el("td", {}, el("div", { class: "strong", text: r.full_name }), r.bib_name ? el("div", { class: "muted small", text: r.bib_name }) : null),
    el("td", { text: r.distance || "—" }), el("td", { class: "strong", text: r.shirt_size || "—" }), el("td", { text: r.phone }),
    el("td", {}, r.terms_accepted ? tag("Đã xác nhận", "ok") : tag("Chưa", "warn")),
    el("td", {}, yes(r.shirt_received_at, "Đã nhận", "Chưa")),
    el("td", {}, proxyCell(r)),
    el("td", {}, yes(r.has_photo, "Đã gửi", "Chưa")),
    el("td", {}, yes(r.certificate, "Có", "Chưa"))))
    : [el("tr", {}, el("td", { class: "empty-row", colspan: 10, text: "Không có VĐV phù hợp." }))]));
  $("rn-total").textContent = `${n(data.total)} VĐV`;
  $("rn-page").textContent = `${data.page} / ${data.pages}`;
  $("rn-prev").disabled = data.page <= 1;
  $("rn-next").disabled = data.page >= data.pages;
}

$("rn-filter").onsubmit = (e) => {
  e.preventDefault();
  rn.q = $("rn-q").value.trim();
  rn.status = $("rn-status").value;
  rn.page = 1;
  busy(e.submitter, loadRunners);
};
$("rn-status").onchange = () => $("rn-filter").requestSubmit();
$("rn-prev").onclick = () => { rn.page -= 1; busy(null, loadRunners); };
$("rn-next").onclick = () => { rn.page += 1; busy(null, loadRunners); };
$("rn-export").onclick = (e) => busy(e.currentTarget, () =>
  download(evPath(`/runners.csv?${new URLSearchParams({ q: rn.q, status: rn.status })}`), `vdv-${slug}.csv`));

function fillRunner(r) {
  if (!rn.current || rn.current.bib !== r.bib) hideRunnerEmergency();   // VĐV khác: ẩn thông tin khẩn cấp đang mở
  $("rd-emg").hidden = !can("emergency");
  rn.current = r;
  $("rd-title").textContent = `BIB ${r.bib} · ${r.full_name}`;
  $("rd-name").value = r.full_name;
  $("rd-bibname").value = r.bib_name;
  $("rd-phone").value = r.phone;
  $("rd-distance").value = r.distance;
  $("rd-size").value = r.shirt_size;
  $("rd-status").replaceChildren(
    el("dt", { text: "Điều khoản" }), el("dd", { text: r.terms_accepted ? `Đã xác nhận ${when(r.terms_accepted_at)}` : "Chưa xác nhận" }),
    el("dt", { text: "Đối tượng" }), el("dd", { text: r.category || "—" }),
    el("dt", { text: "Email" }), el("dd", { text: r.email ? `${r.email}${r.email_sent_at ? ` (đã gửi ${when(r.email_sent_at)})` : " (chưa gửi)"}` : "—" }),
    el("dt", { text: "Ngày sinh" }), el("dd", { text: r.birth_date || "—" }),
    el("dt", { text: "CCCD" }), el("dd", { text: r.has_id_number ? "Đã có" : "Chưa có" }),
    el("dt", { text: "Uỷ quyền" }), el("dd", { text: r.proxy_declared
      ? `${r.proxy_declared.name} (${r.proxy_declared.phone}, CCCD ••••${r.proxy_declared.id_last4 || "—"}) · khai báo ${when(r.proxy_declared.declared_at)}` : "Không" }),
    el("dt", { text: "Nhận đồ" }), el("dd", { text: r.shirt_received_at
      ? when(r.shirt_received_at) + (r.proxy_name ? ` · nhận thay: ${r.proxy_name} (${r.proxy_phone})` : "") : "Chưa nhận" }),
    el("dt", { text: "Check-in" }), el("dd", { text: r.checked_in_at ? when(r.checked_in_at) : "Chưa" }),
    el("dt", { text: "Ảnh gửi lên" }), el("dd", { text: r.photo_at ? when(r.photo_at) : "Chưa gửi" }),
    el("dt", { text: "Chứng nhận" }), el("dd", { text: r.certificate ? "Đã gán" : "Chưa có" }));
  $("rd-birth").value = isoDate(r.birth_date);
  $("rd-email").value = r.email;
  $("rd-category").value = r.category;
  $("rd-id").value = "";
  $("rd-id").placeholder = r.has_id_number ? "Đã lưu (nhập số mới để thay)" : "Chưa có";
  $("rd-id-clear").checked = false;
  $("rd-id-clear-wrap").hidden = !r.has_id_number || !can("runners.edit");
  $("rd-pickup").textContent = r.shirt_received_at ? "Huỷ đã nhận áo" : "Đánh dấu đã nhận áo";
  $("rd-cert").hidden = !r.certificate;
  $("rd-cert-view").hidden = !r.certificate || !can("certs");
  $("rd-cert-make").hidden = !can("certs");
  $("rd-cert-make").lastChild.textContent = r.certificate_auto ? "Tạo lại chứng nhận theo mẫu" : "Tạo chứng nhận theo mẫu";
  $("rd-delete").hidden = !can("runners.import");
}

/* "31/12/2000" -> "2000-12-31" cho ô nhập ngày */
function isoDate(text) {
  const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(text || "");
  return m ? `${m[3]}-${m[2]}-${m[1]}` : "";
}

/* Gợi ý cự ly, size áo, đối tượng đã có trong sự kiện */
async function loadRunnerOptions() {
  if (!slug) return;
  try {
    const o = await api(evPath("/runners/options"));
    const fill = (id, values) => $(id).replaceChildren(...values.map((v) => el("option", { value: v })));
    fill("dl-distances", o.distances);
    fill("dl-sizes", o.sizes);
    fill("dl-categories", o.categories);
  } catch { /* chỉ là gợi ý */ }
}

const warnText = (r) => (r.warnings && r.warnings.length ? ` Lưu ý: ${r.warnings.join(" ")}` : "");

async function openRunner(r) {
  hideRunnerEmergency();   // mỗi lần mở chi tiết VĐV: thông tin khẩn cấp đóng, phải bấm xem lại
  fillRunner(r);
  loadRunnerOptions();
  if (photoUrl) URL.revokeObjectURL(photoUrl);
  photoUrl = "";
  $("rd-photo").hidden = true;
  $("rd-nophoto").hidden = false;
  $("rn-dialog").showModal();
  if (r.has_photo) {
    try {
      const response = await api(evPath(`/runners/${enc(r.bib)}/photo`), { raw: true });
      photoUrl = URL.createObjectURL(await response.blob());
      $("rd-photo").src = photoUrl;
      $("rd-photo").hidden = false;
      $("rd-nophoto").hidden = true;
    } catch { /* không có ảnh */ }
  }
}

$("rn-edit").onsubmit = (e) => {
  e.preventDefault();
  busy($("rd-save"), async () => {
    const body = { full_name: $("rd-name").value, bib_name: $("rd-bibname").value, phone: $("rd-phone").value,
      distance: $("rd-distance").value, shirt_size: $("rd-size").value, birth_date: $("rd-birth").value,
      email: $("rd-email").value, category: $("rd-category").value, id_number: $("rd-id").value,
      clear_id_number: $("rd-id-clear").checked };
    const saved = await api(evPath(`/runners/${enc(rn.current.bib)}`), { method: "PATCH", json: body });
    fillRunner(saved);
    toast("Đã lưu thông tin VĐV." + warnText(saved), Boolean(saved.warnings && saved.warnings.length));
    $("rn-dialog").close();
    await loadRunners();
  });
};
$("rd-delete").onclick = (e) => {
  const r = rn.current;
  if (!confirmTwice(r, "xoá VĐV", `Xoá VĐV BIB ${r.bib} - ${r.full_name} khỏi danh sách?
Chỉ dùng cho VĐV thêm nhầm. Không xoá được VĐV đã nhận đồ, check-in, gửi ảnh hoặc có chứng nhận.`)) return;
  busy(e.currentTarget, async () => {
    await api(evPath(`/runners/${enc(r.bib)}`), { method: "DELETE" });
    toast(`Đã xoá VĐV BIB ${r.bib}.`);
    $("rn-dialog").close();
    await loadRunners();
  });
};

/* ---------- Thêm VĐV thủ công ---------- */
const RA_FIELDS = { bib: "ra-bib", full_name: "ra-name", bib_name: "ra-bibname", phone: "ra-phone", distance: "ra-distance",
  shirt_size: "ra-size", birth_date: "ra-birth", id_number: "ra-id", email: "ra-email", category: "ra-category" };
const RA_KEEP = new Set(["distance", "shirt_size", "category"]);   // giữ lại khi "thêm tiếp"

function openAddRunner() {
  if (!slug) { toast("Chưa chọn sự kiện.", true); return; }
  for (const id of Object.values(RA_FIELDS)) $(id).value = "";
  $("ra-result").hidden = true;
  $("ra-event").textContent = ev() ? `· ${ev().name}` : "";
  loadRunnerOptions();
  $("ra-dialog").showModal();
  $("ra-bib").focus();
}
for (const b of document.querySelectorAll("[data-add-runner]")) b.onclick = openAddRunner;

$("ra-form").onsubmit = (e) => {
  e.preventDefault();
  busy($("ra-save"), async () => {
    const body = {};
    for (const [key, id] of Object.entries(RA_FIELDS)) body[key] = $(id).value;
    const box = $("ra-result");
    let r;
    try {
      r = await api(evPath("/runners"), { json: body });
    } catch (error) {
      box.className = "result-box err";
      box.textContent = error.message;
      box.hidden = false;
      return;
    }
    const text = `Đã thêm BIB ${r.bib} - ${r.full_name}${r.distance ? ` (${r.distance})` : ""}.`;
    toast(text);
    if (view === "runners") await loadRunners();
    if ($("ra-more").checked) {
      for (const [key, id] of Object.entries(RA_FIELDS)) if (!RA_KEEP.has(key)) $(id).value = "";
      box.className = r.warnings.length ? "result-box err" : "result-box";
      box.textContent = text + (r.warnings.length ? `\nLưu ý: ${r.warnings.join(" ")}` : "");
      box.hidden = false;
      loadRunnerOptions();
      $("ra-bib").focus();
    } else {
      $("ra-dialog").close();
      if (r.warnings.length) toast(text + warnText(r), true);
      openRunner(r);
    }
  });
};
$("rd-pickup").onclick = (e) => {
  const r = rn.current;
  if (r.shirt_received_at && !confirmTwice(r, "huỷ phát đồ", `Huỷ đánh dấu đã nhận áo cho BIB ${r.bib} - ${r.full_name}?
VĐV sẽ được tính là CHƯA nhận Race Kit.`)) return;
  rdPickup(e.currentTarget);
};
const rdPickup = (button) => busy(button, async () => {
  const received = !rn.current.shirt_received_at;
  fillRunner(await api(evPath(`/runners/${enc(rn.current.bib)}/pickup?received=${received}`), { json: {} }));
  toast(received ? "Đã đánh dấu nhận áo." : "Đã huỷ đánh dấu nhận áo.");
  await loadRunners();
});
const EMG_SHOW = "⚠ Xem liên hệ khẩn cấp";
function hideRunnerEmergency() {
  $("rd-emg-info").hidden = true;
  $("rd-emg-info").replaceChildren();
  $("rd-emg-show").textContent = EMG_SHOW;
}
$("rd-emg-show").onclick = (e) => busy(e.currentTarget, async () => {
  const box = $("rd-emg-info");
  if (!box.hidden) { hideRunnerEmergency(); return; }
  const data = await api(evPath(`/runners/${enc(rn.current.bib)}/emergency`));
  const c = data.contact;
  box.replaceChildren(...(c ? [
    el("b", { text: `${c.name || "—"}${c.relation ? ` (${c.relation})` : ""}` }),
    c.phone ? el("a", { href: `tel:${c.phone.replace(/[^0-9+]/g, "")}`, text: c.phone }) : el("span", { text: "Không có số điện thoại" }),
    el("span", { class: "muted small", text: `${c.source === "runner" ? "VĐV tự khai" : "Từ file đăng ký"} · cập nhật ${when(c.updated_at)}` }),
  ] : [el("span", { class: "muted", text: "VĐV chưa có thông tin người liên hệ khẩn cấp." })]));
  box.hidden = false;
  $("rd-emg-show").textContent = "Ẩn liên hệ khẩn cấp";
});
$("rd-cert-view").onclick = () => {
  const r = rn.current;
  openCertViewer({ bib: r.bib, full_name: r.full_name, distance: r.distance, email: r.email,
    email_valid: /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(r.email || ""), mail: "none",
    cert: r.certificate_auto ? "auto" : "manual", cert_at: r.certificate_file || String(Date.now()) }, true);
};
$("rd-cert").onclick = (e) => busy(e.currentTarget, () =>
  download(evPath(`/runners/${enc(rn.current.bib)}/certificate`), `chung-nhan-${rn.current.bib}`));

$("rd-cert-make").onclick = (e) => {
  const r = rn.current;
  if (r.certificate && !r.certificate_auto &&
      !confirmText(`BIB ${r.bib} đã có chứng nhận gán tay. Tạo theo mẫu sẽ THAY file đó. Tiếp tục?`)) return;
  busy(e.currentTarget, async () => {
    await api(evPath(`/runners/${enc(r.bib)}/certificate/generate`), { method: "POST" });
    fillRunner({ ...r, certificate: true, certificate_auto: true });
    if (view === "runners") loadRunners().catch(() => {});
    toast(`Đã tạo chứng nhận cho BIB ${r.bib}.`);
  });
};

/* ---------- Nhập dữ liệu ---------- */
$("im-file").onchange = () => { $("im-name").textContent = $("im-file").files[0]?.name || "Chọn file CSV"; };
$("im-form").onsubmit = (e) => {
  e.preventDefault();
  const file = $("im-file").files[0];
  if (!file || !slug) return;
  busy(e.submitter, async () => {
    const box = $("im-result");
    const form = new FormData();
    form.append("file", file);
    try {
      const s = await api(evPath("/runners/import"), { method: "POST", body: form });
      box.className = "result-box";
      box.textContent = `Đã thêm ${n(s.new)} VĐV, cập nhật ${n(s.updated)}.` +
        (s.not_in_file ? ` ${n(s.not_in_file)} VĐV có trong hệ thống nhưng không có trong file (giữ nguyên).` : "") +
        (s.warnings && s.warnings.length ? `\n${s.warnings.length} cảnh báo (vẫn đã nhập):\n` + s.warnings.join("\n") : "");
      toast("Đã nhập danh sách VĐV.");
    } catch (error) {
      box.className = "result-box err";
      box.textContent = error.message;
    }
    box.hidden = false;
  });
};

/* ---------- Ảnh giải chạy ---------- */
function indexCommand(extra = "") {
  return `.\\.venv\\Scripts\\python.exe manage.py index ${slug}${extra}`;
}
async function loadPhotos() {
  const data = await api("/overview");
  events = data.events;
  const e = ev();
  if (!e) return;
  $("ph-photos").textContent = n(e.photos);
  $("ph-last").textContent = e.last_photo_at ? `mới nhất ${when(e.last_photo_at)}` : "chưa có ảnh";
  $("ph-faces").textContent = n(e.faces);
  $("ph-bibs").textContent = e.bib_enabled ? n(e.bibs) : "tắt";
  $("ph-errors").textContent = n(e.errors);
  const errors = await api(evPath("/errors"));
  $("ph-err-body").replaceChildren(...(errors.length ? errors.map((x) => el("tr", {},
    el("td", { class: "strong wrap", text: x.path }), el("td", { class: "muted wrap", text: x.error })))
    : [el("tr", {}, el("td", { class: "empty-row", colspan: 2, text: "Không có ảnh lỗi." }))]));
  pollDrive();
  loadGallery().catch((err) => toast(err.message, true));
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Đã chép lệnh."); } catch { toast("Trình duyệt không cho chép, hãy bôi đen và chép tay.", true); }
}
/* Nhập ảnh từ Google Drive (app/photo_drive.py): việc nền trên máy chủ, trang hỏi tiến độ mỗi 2 giây khi đang chạy. */
let pdTimer = 0;
let pdWatched = 0;   // việc đang theo dõi: xong thì nạp lại số liệu ảnh một lần
function renderDriveJob(job) {
  const running = job.state === "running";
  const mine = job.state !== "idle" && job.slug === slug;
  $("pd-job").hidden = !mine && !running;
  $("pd-start").disabled = running;
  $("pd-cancel").hidden = !(running && mine);
  if (running && !mine) {
    $("pd-text").textContent = `Máy chủ đang tải ảnh Drive cho sự kiện ${job.slug}, hãy chờ xong.`;
    setBar("pd-bar", 0, 1);
    $("pd-dest").textContent = "";
    $("pd-errors").replaceChildren();
    return running;
  }
  if (!mine) return running;
  setBar("pd-bar", job.done, job.total || 1);
  const counts = job.total ? ` · ${n(job.done)}/${n(job.total)} · mới ${n(job.new)}, đã có ${n(job.skipped)}, lỗi ${n(job.failed)}` : "";
  const end = { done: "Xong.", cancelled: "Đã dừng.", error: "Lỗi." }[job.state] || "";
  $("pd-text").textContent = `${end ? end + " " : ""}${job.note}${counts}`;
  $("pd-dest").textContent = job.dest;
  $("pd-errors").replaceChildren(...job.errors.map((t) => el("li", { text: t })));
  return running;
}
async function pollDrive() {
  clearTimeout(pdTimer);
  let job;
  try { job = await api(evPath("/drive-import")); } catch { return; }
  const running = renderDriveJob(job);
  if (running) pdWatched = job.started;
  if (running && !document.querySelector('[data-page="photos"]').hidden) pdTimer = setTimeout(pollDrive, 2000);
  else if (!running && pdWatched && pdWatched === job.started) { pdWatched = 0; loadPhotos().catch(() => {}); }
}
$("pd-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    renderDriveJob(await api(evPath("/drive-import"), { json: { link: $("pd-link").value.trim() } }));
    toast("Đã bắt đầu tải ảnh từ Drive.");
    pollDrive();
  } catch (err) { toast(err.message, true); }
};
$("pd-cancel").onclick = async () => {
  try { await api(evPath("/drive-import/cancel"), { method: "POST" }); toast("Đang dừng…"); } catch (err) { toast(err.message, true); }
};

/* Thư viện ảnh đã xử lý: lưới ảnh thu nhỏ, mới nhất trước, xem lớn lật ← → (ảnh từ /media, token là chìa khoá). */
const pg = { items: [], total: 0, index: 0, loading: false };
const pgLabel = (x) => `${x.faces ? `${x.faces} mặt` : "không thấy mặt"}${x.bibs.length ? ` · BIB ${x.bibs.join(", ")}` : ""}`;
async function loadGallery(more = false) {
  if (pg.loading) return;
  pg.loading = true;
  try {
    if (!more) { pg.items = []; $("pg-grid").replaceChildren(); }
    const qs = new URLSearchParams({ offset: pg.items.length, limit: 48, q: $("pg-q").value.trim(), faces: $("pg-faces").value });
    const data = await api(evPath(`/photos?${qs}`));
    const start = pg.items.length;
    pg.items.push(...data.items);
    pg.total = data.total;
    $("pg-grid").append(...data.items.map((x, i) => {
      const img = el("img", { alt: "", loading: "lazy" });
      img.src = x.thumb;
      const tile = el("button", { type: "button", class: "pg-tile", "aria-label": `Xem ảnh ${start + i + 1}` }, img,
        el("span", {}, el("b", { text: pgLabel(x) })));
      tile.onclick = () => openGallery(start + i);
      return tile;
    }));
    $("pg-count").textContent = `${n(pg.items.length)}/${n(pg.total)} ảnh`;
    $("pg-empty").hidden = pg.total > 0;
    $("pg-more").hidden = pg.items.length >= pg.total;
  } finally { pg.loading = false; }
}
function openGallery(index) {
  if (!pg.items.length) return;
  pg.index = (index + pg.items.length) % pg.items.length;
  const x = pg.items[pg.index];
  $("pg-img").src = x.preview;
  $("pg-open").href = x.preview;
  $("pg-cap").textContent = `${pg.index + 1}/${pg.items.length} · ${x.faces ? `${x.faces} mặt` : "không thấy mặt"}`
    + (x.bibs.length ? "" : " · không đọc được số BIB");
  // từng số BIB trong ảnh kèm VĐV; bấm để lọc mọi ảnh có BIB đó
  $("pg-bibs").hidden = !x.runners.length;
  $("pg-bibs").replaceChildren(...x.runners.map((r) => el("button", {
    type: "button", class: "pg-bib", title: `Xem mọi ảnh có BIB ${r.bib}`,
    onclick: () => { closeGallery(); $("pg-q").value = r.bib; $("pg-faces").value = "all"; loadGallery().catch((err) => toast(err.message, true)); },
  }, el("b", { text: r.bib }), el("span", { text: [r.name, r.bib_name && r.bib_name !== r.name ? `(${r.bib_name})` : "", r.distance].filter(Boolean).join(" · ") }))));
  $("pg-viewer").hidden = false;
}
const closeGallery = () => { $("pg-viewer").hidden = true; };
$("pg-form").onsubmit = (e) => { e.preventDefault(); loadGallery().catch((err) => toast(err.message, true)); };
$("pg-faces").onchange = () => loadGallery().catch((err) => toast(err.message, true));
$("pg-more").onclick = () => loadGallery(true).catch((err) => toast(err.message, true));
$("pg-prev").onclick = () => openGallery(pg.index - 1);
$("pg-next").onclick = () => openGallery(pg.index + 1);
$("pg-close").onclick = closeGallery;
$("pg-viewer").onclick = (e) => { if (e.target === $("pg-viewer")) closeGallery(); };
document.addEventListener("keydown", (e) => {
  if ($("pg-viewer").hidden) return;
  if (e.key === "Escape") closeGallery();
  if (e.key === "ArrowLeft") openGallery(pg.index - 1);
  if (e.key === "ArrowRight") openGallery(pg.index + 1);
});

$("ph-retry-copy").onclick = () => copy(indexCommand(" --retry-errors"));

/* ---------- E-certificate theo mẫu ---------- */
/* Chứng nhận ghi họ tên VĐV, tuỳ chọn thêm số BIB và cự ly: mỗi loại một dòng (cg.fields), cg.field là dòng đang chỉnh.
   Toạ độ, cỡ chữ, bề rộng là tỉ lệ 0..1 của trang (giống máy chủ, app/certgen.py). Chữ được vẽ ngay trên trình duyệt
   (canvas, cùng file font và cùng cách đặt đường chân chữ như máy chủ) lên ảnh nền của mẫu, nên kéo thả thấy ngay;
   "So với bản thật" hiện ảnh máy chủ dựng. Mọi thay đổi tự lưu sau ~0,8 giây, có hoàn tác. */
const CERT_KEYS = { ho_ten: "Họ tên VĐV", bib: "Số BIB", cu_ly: "Cự ly" };
const cg = { slug: "", conf: null, field: null, fields: [], fonts: [], fontGroups: {}, stats: null, sample: "demo",
  values: null, bgUrl: "", bgFor: "", real: false, realUrl: "", boxes: {}, drawSeq: 0, saveTimer: 0, saving: null,
  pending: false, poll: 0, seq: 0, wasRunning: false, undo: [], redo: [], snap: "", lastPush: 0 };
const clamp01 = (v) => Math.min(1, Math.max(0, v));
const toPct = (v) => Math.round(v * 1000) / 10;
const cgLayout = () => ({ fields: cg.fields, output: $("cg-output").value });

async function loadCerts(quiet = false) {
  if (!slug) return;
  const s = await api(evPath("/certificates/template"));
  if (quiet && view !== "certs") return;
  showCertState(s);
  if (!quiet) loadCertDistances();
}

async function loadCertDistances() {
  const box = $("cg-distance");
  const current = box.value;
  try {
    const o = await api(evPath("/runners/options"));
    box.replaceChildren(el("option", { value: "", text: "Mọi cự ly" }), ...o.distances.map((d) => el("option", { value: d, text: d })));
    box.value = o.distances.includes(current) ? current : "";
  } catch { /* không có quyền xem VĐV: chỉ còn "Mọi cự ly" */ }
}

function showCertState(s) {
  if (cg.slug !== slug) {
    Object.assign(cg, { slug, conf: null, field: null, fields: [], pending: false, values: null, bgFor: "", real: false,
      undo: [], redo: [], snap: "" });
    clearTimeout(cg.saveTimer);
    $("cg-img").removeAttribute("src");
    $("cg-stage").classList.remove("real");
  }
  const st = cg.stats = s.stats;
  const has = st.auto + st.manual;
  $("cg-st-total").textContent = n(st.runners);
  $("cg-st-has").textContent = n(has);
  $("cg-st-missing").textContent = n(st.missing);
  $("cg-st-auto").textContent = n(st.auto);
  $("cg-st-manual").textContent = n(st.manual);
  setBar("cg-st-bar", has, st.runners);
  $("cg-st-sub").textContent = st.runners ? `${pct(has, st.runners)}% VĐV đã có chứng nhận` +
    (st.manual ? ` (${n(st.auto)} tạo theo mẫu, ${n(st.manual)} gán tay)` : "") : "Sự kiện chưa có VĐV.";
  $("cg-pdf-warn").hidden = s.pdf_supported;
  cg.fonts = s.fonts;
  cg.fontGroups = s.font_groups || { system: "Font" };
  const conf = s.config;
  cg.conf = conf;
  $("cg-upload").hidden = Boolean(conf);
  $("cg-editor").hidden = !conf;
  $("cg-gen").hidden = !conf;
  if (conf) {
    if (!cg.pending) {          // đang có thay đổi chờ lưu thì giữ bản trên trang
      const active = cg.field ? cg.field.key : "ho_ten";
      cg.fields = conf.fields.map((f) => ({ ...f }));
      cg.field = cg.fields.find((f) => f.key === active) || cg.fields[0];
      cg.snap = JSON.stringify(cg.fields);
      $("cg-output").value = conf.output;
    }
    $("cg-stage").style.aspectRatio = `${conf.width} / ${conf.height}`;
    $("cg-stage").style.maxWidth = `calc(68vh * ${conf.width / conf.height})`;   // mẫu vừa màn hình, thanh chỉnh luôn thấy
    renderCertFonts();
    fillCertField();
    certOutputHint();
    updateUndo();
    if (cg.bgFor !== conf.template) loadCertBackground();
    if (!cg.values) loadCertSample();
  } else {
    cg.bgFor = "";
  }
  certSteps(s.job);
  showCertJob(s.job, s.busy);
}

function certSteps(job) {
  const st = cg.stats || { auto: 0, manual: 0, runners: 0 };
  const mc = cm.state ? cm.state.counts : null;
  const done = [Boolean(cg.conf), Boolean(cg.conf), Boolean(st.runners) && st.auto + st.manual >= st.runners,
    Boolean(mc && mc.with_email && !mc.unsent && !mc.old)];
  const current = !cg.conf ? 1 : job && job.running ? 3 : done[2] ? 4 : 2;
  [1, 2, 3, 4].forEach((i) => {
    const li = $(`cg-step-${i}`);
    li.classList.toggle("on", i === current);
    li.classList.toggle("done", done[i - 1] && i !== current);
  });
  const missing = st.missing || 0;
  $("cg-start-text").textContent = scopeIsDefault() && missing
    ? `Tạo chứng nhận cho ${n(missing)} VĐV chưa có` : "Tạo chứng nhận";
}

function scopeIsDefault() {
  return document.querySelector('input[name="cg-scope"]:checked').value === "missing" &&
    !$("cg-distance").value && !$("cg-checked").checked && !$("cg-bibs").value.trim();
}
for (const id of ["cg-distance", "cg-checked", "cg-bibs"]) $(id).addEventListener("input", () => certSteps(null));
document.querySelectorAll('input[name="cg-scope"]').forEach((r) => r.addEventListener("change", () => certSteps(null)));

/* Chứng nhận xuất ra luôn nét nhất: ảnh tối thiểu 4K (3840 px cạnh dài), PDF từ mẫu PDF là chữ vector. */
function certOutSize(conf) {
  const out = $("cg-output").value;
  if (conf.kind === "pdf" && out === "pdf") return "xuất PDF vector";
  const w = conf.kind === "pdf" ? conf.width * Math.max(300, 3840 * 72 / Math.max(conf.width, conf.height)) / 72 : conf.width;
  const h = conf.kind === "pdf" ? conf.height * w / conf.width : conf.height;
  const k = Math.max(1, 3840 / Math.max(w, h));
  return `xuất ${Math.round(w * k)}×${Math.round(h * k)} px (4K)`;
}

function certOutputHint() {
  const conf = cg.conf;
  if (!conf) return;
  const out = $("cg-output").value;
  $("cg-output-hint").textContent = conf.kind === "pdf" && out === "pdf"
    ? "Chữ được chèn dạng vector vào chính file PDF mẫu: nét ở mọi cỡ in, giữ nguyên thiết kế."
    : "Chứng nhận được xuất ở độ nét tối thiểu 4K (3840 px cạnh dài); mẫu nhỏ hơn được phóng lên, chữ vẽ ở độ phân giải đầy đủ.";
  const size = conf.kind === "pdf"
    ? `PDF ${Math.round(conf.width)}×${Math.round(conf.height)} pt` + (conf.pages > 1 ? `, ${conf.pages} trang (dùng trang 1)` : "")
    : `ảnh ${conf.width}×${conf.height} px`;
  $("cg-info").textContent = `${conf.name} · ${size} · ${certOutSize(conf)}`;
}

/* ---- Nền mẫu, dữ liệu xem thử, font ---- */
async function loadCertBackground() {
  const key = cg.conf.template;
  cg.bgFor = key;
  $("cg-loading").hidden = false;
  try {
    const r = await api(evPath("/certificates/background"), { raw: true });
    const url = URL.createObjectURL(await r.blob());
    if (cg.bgFor !== key) { URL.revokeObjectURL(url); return; }
    if (cg.bgUrl) URL.revokeObjectURL(cg.bgUrl);
    cg.bgUrl = url;
    if (!cg.real) $("cg-img").src = url;
  } catch (error) {
    cg.bgFor = "";
    toast(error.message, true);
  } finally {
    $("cg-loading").hidden = true;
  }
}

function certSampleBody() {
  return { bib: cg.sample === "bib" ? $("cg-bib").value.trim() : "", longest: cg.sample === "longest" };
}

async function loadCertSample() {
  const seq = ++cg.seq;
  try {
    const r = await api(evPath(`/certificates/sample?${new URLSearchParams(certSampleBody())}`));
    if (seq !== cg.seq) return;
    cg.values = r.values;
    if (cg.sample === "longest") $("cg-bib").placeholder = r.bib !== "mau" ? `BIB ${r.bib}` : "Số BIB…";
    $("cg-img").alt = `Mẫu chứng nhận, xem thử với ${r.values.ho_ten}`;
    renderCertFields();
    drawCert();
    if (cg.real) loadCertReal();
  } catch (error) {
    if (seq === cg.seq) toast(error.message, true);
  }
}

function setCertSample(sample) {
  cg.sample = sample;
  document.querySelectorAll("[data-sample]").forEach((b) => b.classList.toggle("on", b.dataset.sample === sample));
  $("cg-bib").classList.toggle("on", sample === "bib");
  if (sample !== "bib") $("cg-bib").value = "";
  loadCertSample();
}
document.querySelectorAll("[data-sample]").forEach((b) => { b.onclick = () => setCertSample(b.dataset.sample); });
$("cg-bib").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); if ($("cg-bib").value.trim()) setCertSample("bib"); }
});
$("cg-bib").addEventListener("change", () => { if ($("cg-bib").value.trim()) setCertSample("bib"); });

/* Font nạp từ máy chủ (FontFace từ dữ liệu, không qua URL nên hợp CSP), kèm ascent/descent máy chủ dùng. */
const certFaces = new Map();
function certFont(key) {
  if (!certFaces.has(key)) {
    certFaces.set(key, (async () => {
      const r = await api(`/certificates/fonts/${enc(key)}/file`, { raw: true });
      const asc = Number(r.headers.get("X-Font-Ascent")) || 800;
      const desc = Number(r.headers.get("X-Font-Descent")) || 200;
      const family = "cgf-" + key.replace(/[^a-z0-9]/gi, "_");
      const face = new FontFace(family, await r.arrayBuffer());
      await face.load();
      document.fonts.add(face);
      return { family, asc, desc };
    })().catch(() => null));
  }
  return certFaces.get(key);
}

/* Chữ của một dòng, giống certgen.field_text: chữ trước + giá trị + chữ sau, gộp khoảng trắng, đổi kiểu viết. */
function certText(f) {
  const value = (cg.values || {})[f.key] || "";
  let text = `${f.prefix || ""}${value}${f.suffix || ""}`.normalize("NFC").split(/\s+/).filter(Boolean).join(" ");
  if (f.transform === "upper") text = text.toUpperCase();
  else if (f.transform === "title") text = text.split(" ").map((w) => w.slice(0, 1).toUpperCase() + w.slice(1).toLowerCase()).join(" ");
  return text;
}

/* Vẽ chữ lên canvas phủ trên ảnh nền, đúng như certgen._layout: cỡ = size × cao trang, tên quá bề rộng tối đa thì thu nhỏ,
   đường chân chữ = y + (ascent − descent)/2. */
/* Hiệu ứng chữ: giống hệt certgen.effect_layers (lệch x, lệch y, màu tô, màu viền, độ dày nét theo cỡ chữ). */
const CERT_EFFECTS = { inner: 0.055, outer: 0.05, dx: 0.035, dy: 0.075 };
function effectLayers(f) {
  const { inner, outer, dx, dy } = CERT_EFFECTS;
  const c1 = f.effect_color || "#1800AD";
  const c2 = f.effect_color2 || "#FFFFFF";
  const main = [0, 0, f.color, null, 0];
  if (f.effect === "outline") return [[0, 0, c1, c1, 2 * inner], main];
  if (f.effect === "shadow") return [[dx, dy, c1, null, 0], main];
  if (f.effect === "sticker") {
    const both = 2 * (inner + outer);
    return [[dx, dy, c1, c1, both], [0, 0, c2, c2, both], [0, 0, c1, c1, 2 * inner], main];
  }
  return [main];
}

/* Từng đoạn chữ và độ lệch x: giống certgen.glyph_runs (không giãn = cả dòng; có giãn = từng ký tự). */
function runsFor(ctx, f, text, size) {
  const sp = f.spacing || 0;
  if (!sp) return [[text, 0]];
  const parts = text.match(/\P{M}\p{M}*/gu) || [];
  let before = "";
  return parts.map((part, i) => {
    const off = ctx.measureText(before).width + i * sp * size;
    before += part;
    return [part, off];
  });
}
const gapsOf = (f, text) => Math.max((text.match(/\P{M}\p{M}*/gu) || []).length - 1, 0) * (f.spacing || 0);

async function drawCert() {
  if (!cg.conf || $("cg-editor").hidden) return;
  const seq = ++cg.drawSeq;
  const faces = await Promise.all(cg.fields.map((f) => certFont(f.font)));
  if (seq !== cg.drawSeq) return;
  const canvas = $("cg-canvas");
  const rect = $("cg-stage").getBoundingClientRect();
  const W = rect.width;
  const H = rect.height;
  if (!W || !H) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";
  cg.boxes = {};
  cg.fields.forEach((f, i) => {
    const face = faces[i] || { family: "serif", asc: 800, desc: 200 };
    const text = certText(f);
    let size = f.size * H;
    ctx.font = `${size}px "${face.family}"`;
    let w = text ? ctx.measureText(text).width + gapsOf(f, text) * size : 0;
    const maxW = (f.max_width || 1) * W;
    if (w > maxW && maxW > 0) {
      size *= maxW / w;
      w = maxW;
      ctx.font = `${size}px "${face.family}"`;
    }
    const base = f.y * H + (face.asc - face.desc) / 2000 * size;
    const x = f.x * W - (f.align === "left" ? 0 : f.align === "right" ? w : w / 2);
    if (text) {
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      const runs = runsFor(ctx, f, text, size);
      for (const [dx, dy, fill, stroke, width] of effectLayers(f)) {
        for (const [part, off] of runs) {
          if (stroke) {
            ctx.strokeStyle = stroke;
            ctx.lineWidth = width * size;
            ctx.strokeText(part, x + off + dx * size, base + dy * size);
          }
          ctx.fillStyle = fill;
          ctx.fillText(part, x + off + dx * size, base + dy * size);
        }
      }
    }
    cg.boxes[f.key] = { top: (base - face.asc / 1000 * size) / H, h: (face.asc + face.desc) / 1000 * size / H,
      shrunk: size < f.size * H - 0.5 };
  });
  renderCertBox();
}
new ResizeObserver(() => drawCert()).observe($("cg-stage"));

/* ---- So với bản thật (ảnh do máy chủ dựng) ---- */
async function loadCertReal() {
  const seq = ++cg.seq;
  $("cg-loading").hidden = false;
  try {
    const r = await api(evPath("/certificates/preview"), { json: { ...cgLayout(), ...certSampleBody() }, raw: true });
    const url = URL.createObjectURL(await r.blob());
    if (seq !== cg.seq || !cg.real) { URL.revokeObjectURL(url); return; }
    if (cg.realUrl) URL.revokeObjectURL(cg.realUrl);
    cg.realUrl = url;
    $("cg-img").src = url;
  } catch (error) {
    toast(error.message, true);
  } finally {
    if (seq === cg.seq) $("cg-loading").hidden = true;
  }
}
function setCertReal(on) {
  cg.real = on;
  $("cg-stage").classList.toggle("real", on);
  $("cg-real").setAttribute("aria-pressed", on ? "true" : "false");
  $("cg-real").classList.toggle("on", on);
  $("cg-real-note").hidden = !on;
  if (on) loadCertReal();
  else if (cg.bgUrl) $("cg-img").src = cg.bgUrl;
}
$("cg-real").onclick = () => setCertReal(!cg.real);

/* ---- Font ---- */
function renderCertFonts() {
  const sel = $("cf-font");
  const current = cg.field ? cg.field.font : "";
  const opts = [];
  for (const [group, label] of Object.entries(cg.fontGroups)) {   // nhóm: viết tay, có chân, cơ bản, tải lên
    const items = cg.fonts.filter((f) => (f.group || "system") === group);
    if (items.length) opts.push(el("optgroup", { label }, ...items.map((f) => el("option", { value: f.key, text: f.name }))));
  }
  if (current && !cg.fonts.some((f) => f.key === current)) opts.unshift(el("option", { value: current, text: `${current} (không có trên máy chủ)` }));
  sel.replaceChildren(...opts);
  if (current) sel.value = current;
  const uploaded = cg.fonts.filter((f) => f.uploaded);
  $("cg-font-list").replaceChildren(...uploaded.map((f) => el("li", {},
    el("span", { text: f.name }),
    el("button", { type: "button", class: "btn danger sm", text: "Xoá", onclick: (e) => deleteCertFont(f, e.currentTarget) }))));
}

/* Bảng font sang trọng: mỗi ô là ảnh tên mẫu viết bằng chính font đó (ảnh lấy một lần rồi giữ). */
const fontSamples = new Map();
async function fontSampleUrl(key) {
  if (!fontSamples.has(key)) {
    fontSamples.set(key, api(`/certificates/fonts/${enc(key)}/sample`, { raw: true })
      .then(async (r) => URL.createObjectURL(await r.blob())).catch(() => ""));
  }
  return fontSamples.get(key);
}

function renderFontGallery() {
  const box = $("cg-font-gallery");
  const lux = cg.fonts.filter((f) => f.group === "script" || f.group === "serif");
  if (box.dataset.keys !== lux.map((f) => f.key).join()) {
    box.dataset.keys = lux.map((f) => f.key).join();
    const nodes = [];
    for (const group of ["script", "serif"]) {
      const items = lux.filter((f) => f.group === group);
      if (!items.length) continue;
      nodes.push(el("h4", { text: group === "script" ? "Chữ viết tay" : "Chữ có chân" }));
      for (const f of items) {
        const img = el("img", { alt: f.name });
        fontSampleUrl(f.key).then((url) => { if (url) img.src = url; });
        nodes.push(el("button", { type: "button", role: "option", "data-key": f.key, title: f.name,
          onclick: () => { setCertFont(f.key); toggleFontPop(false); } }, img, el("small", { text: f.name })));
      }
    }
    box.replaceChildren(...nodes);
  }
  for (const b of box.querySelectorAll("button")) {
    const on = Boolean(cg.field) && b.dataset.key === cg.field.font;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  }
}

function toggleFontPop(show) {
  $("cg-font-pop").hidden = !show;
  $("cg-font-open").setAttribute("aria-expanded", show ? "true" : "false");
  if (show) {
    renderFontGallery();
    const ctl = $("cg-controls");
    $("cg-font-pop").style.top = ctl.offsetTop + ctl.offsetHeight + 6 + "px";
    $("cg-font-pop").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}
$("cg-font-open").onclick = () => toggleFontPop($("cg-font-pop").hidden);
$("cg-font-close").onclick = () => toggleFontPop(false);
document.addEventListener("pointerdown", (e) => {
  if (!$("cg-font-pop").hidden && !e.target.closest("#cg-font-pop, #cg-font-open")) toggleFontPop(false);
});

/* Đậm / nghiêng: chuyển sang biến thể cùng họ font (vd. playfair ↔ playfair-i, times ↔ times-b / times-bi). */
function fontStyle(key) {
  const base = key.replace(/-(bi|b|i|l)$/, "");
  const style = key.slice(base.length);
  return { base, bold: /b/.test(style), italic: /i/.test(style) };
}
function fontVariant(key, bold, italic) {
  const { base } = fontStyle(key);
  const target = base + (bold && italic ? "-bi" : bold ? "-b" : italic ? "-i" : "");
  return cg.fonts.some((f) => f.key === target) ? target : "";
}

/* ---- Dòng chữ (tab), khung trên mẫu ---- */
function renderCertFields() {
  const tabs = Object.entries(CERT_KEYS).map(([key, label]) => {
    const f = cg.fields.find((x) => x.key === key);
    const on = Boolean(f) && f === cg.field;
    const tab = el("div", { class: `cg-tab k-${key}` + (on ? " on" : "") + (f ? "" : " off"), role: "tab", tabindex: "0",
      "aria-selected": on ? "true" : "false", title: f ? `Chỉnh dòng ${label}` : `Bấm để ghi thêm ${label} lên chứng nhận` });
    if (key !== "ho_ten") {
      const box = el("input", { type: "checkbox", "aria-label": `Ghi ${label} lên chứng nhận` });
      box.checked = Boolean(f);
      box.onclick = (e) => e.stopPropagation();
      box.onchange = () => (box.checked ? addCertField(key) : removeCertField(key));
      tab.append(box);
    }
    tab.append(el("span", { text: label }), el("small", { text: f ? (certText(f) || "—") : "không ghi" }));
    const pick = () => (f ? selectCertField(f) : addCertField(key));
    tab.onclick = pick;
    tab.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
    return tab;
  });
  $("cg-fields").replaceChildren(...tabs);
}

function selectCertField(f) {
  cg.field = f;
  fillCertField();
}

function addCertField(key) {
  const name = cg.fields.find((f) => f.key === "ho_ten") || cg.fields[0];
  const below = Math.max(...cg.fields.map((f) => f.y + f.size));
  const plain = cg.fonts.some((f) => f.key === "playfair") ? "playfair" : name.font;
  const f = { key, prefix: key === "bib" ? "BIB " : "Cự ly ", suffix: "", x: name.x, y: clamp01(below + 0.07),
    size: Math.max(0.02, Math.round(name.size * 0.55 * 1000) / 1000), font: plain, color: name.color,
    align: name.align, transform: "none", max_width: Math.min(name.max_width, 0.4) };
  const order = Object.keys(CERT_KEYS);
  cg.fields = [...cg.fields, f].sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  selectCertField(f);
  certChanged();
}

function removeCertField(key) {
  cg.fields = cg.fields.filter((f) => f.key !== key);
  if (!cg.fields.includes(cg.field)) cg.field = cg.fields[0];
  fillCertField();
  certChanged();
}

function setSeg(id, value) {
  for (const b of $(id).children) b.classList.toggle("on", b.dataset.v === value);
}

const certUnit = () => (cg.conf && cg.conf.kind === "pdf" ? "pt" : "px");
const keepFocus = (id, value) => { if (document.activeElement !== $(id)) $(id).value = value; };

/* Đưa thông số của dòng đang chỉnh lên các ô, rồi vẽ lại. */
function fillCertField() {
  const f = cg.field;
  if (!f) return;
  $("cg-controls").className = `cg-controls k-${f.key}`;
  renderCertFields();
  $("cf-font").value = f.font;
  const st = fontStyle(f.font);
  for (const [id, on, target] of [["cf-bold", st.bold, fontVariant(f.font, !st.bold, st.italic)],
    ["cf-italic", st.italic, fontVariant(f.font, st.bold, !st.italic)]]) {
    $(id).setAttribute("aria-pressed", on ? "true" : "false");
    $(id).disabled = !target;
  }
  if (!$("cg-font-pop").hidden) renderFontGallery();
  keepFocus("cf-size-n", Math.round(f.size * cg.conf.height));
  $("cf-size-unit").textContent = certUnit();
  $("cf-color").value = f.color.toLowerCase();
  keepFocus("cf-color-hex", f.color.toUpperCase());
  let preset = false;
  for (const b of $("cg-swatches").querySelectorAll("button")) {
    b.style.background = b.dataset.color;
    const on = b.dataset.color.toUpperCase() === f.color.toUpperCase();
    b.classList.toggle("on", on);
    preset ||= on;
  }
  $("cg-swatches").querySelector(".cg-pick").classList.toggle("on", !preset);
  setSeg("cf-align", f.align);
  setSeg("cf-transform", f.transform);
  setSeg("cf-effect", f.effect || "none");
  keepFocus("cf-sp", Math.round((f.spacing || 0) * 100));
  $("cf-effect-c1").value = (f.effect_color || "#1800AD").toLowerCase();
  $("cf-effect-c2").value = (f.effect_color2 || "#FFFFFF").toLowerCase();
  $("cf-effect-c1-wrap").style.background = f.effect_color || "#1800AD";
  $("cf-effect-c2-wrap").style.background = f.effect_color2 || "#FFFFFF";
  $("cf-effect-c1-wrap").hidden = !f.effect || f.effect === "none";
  $("cf-effect-c2-wrap").hidden = f.effect !== "sticker";
  keepFocus("cf-prefix", f.prefix || "");
  keepFocus("cf-suffix", f.suffix || "");
  keepFocus("cf-x", toPct(f.x));
  keepFocus("cf-y", toPct(f.y));
  keepFocus("cf-maxw", Math.round(f.max_width * 100));
  drawCert();
}

function boxGeometry(f) {
  const w = f.max_width;
  const drawn = cg.boxes[f.key];
  const ok = drawn && drawn.h > 0.005;
  const h = ok ? drawn.h : Math.max(f.size * 1.3, 0.03);
  const top = ok ? drawn.top : f.y - h / 2;
  const left = f.align === "left" ? f.x : f.align === "right" ? f.x - w : f.x - w / 2;
  return { left, top, w, h };
}

function placeBox(box, f) {
  const g = boxGeometry(f);
  box.style.left = g.left * 100 + "%";
  box.style.top = g.top * 100 + "%";
  box.style.width = g.w * 100 + "%";
  box.style.height = g.h * 100 + "%";
  box.querySelector("i").style.left = ((f.x - g.left) / g.w) * 100 + "%";
}

function renderCertBox() {
  const marks = $("cg-marks");
  const keys = cg.fields.map((f) => f.key);
  for (const box of [...marks.children]) if (!keys.includes(box.dataset.key)) box.remove();
  for (const f of cg.fields) {
    let box = marks.querySelector(`[data-key="${f.key}"]`);
    if (!box) {
      box = el("div", { class: `cg-box k-${f.key}`, "data-key": f.key,
        title: "Bấm để chọn, kéo để di chuyển, kéo hai mép để đổi bề rộng" },
        el("i"), el("span", { class: "h l" }), el("span", { class: "h r" }));
      box.addEventListener("pointerdown", dragCertBox);
      marks.append(box);
    }
    const drawn = cg.boxes[f.key];
    box.dataset.label = CERT_KEYS[f.key] + (drawn && drawn.shrunk ? " · đã thu nhỏ cho vừa" : "");
    box.classList.toggle("on", f === cg.field);
    placeBox(box, f);
  }
}

/* Kéo khung (di chuyển, dính vào giữa trang) hoặc kéo mép (đổi bề rộng tối đa, đối xứng khi căn giữa). */
function dragCertBox(e) {
  e.preventDefault();
  e.stopPropagation();
  const box = e.currentTarget;
  const f = cg.fields.find((x) => x.key === box.dataset.key);
  if (!f) return;
  if (f !== cg.field) selectCertField(f);
  const rect = $("cg-stage").getBoundingClientRect();
  const edge = e.target.classList.contains("h") ? (e.target.classList.contains("l") ? "l" : "r") : "";
  const start = { x: e.clientX, y: e.clientY, fx: f.x, fy: f.y, w: f.max_width };
  let moved = false;
  box.setPointerCapture(e.pointerId);
  box.onpointermove = (m) => {
    moved = true;
    const dx = (m.clientX - start.x) / rect.width;
    const dy = (m.clientY - start.y) / rect.height;
    if (edge) {
      const grow = edge === "r" ? dx : -dx;
      const factor = f.align === "center" ? 2 : 1;
      f.max_width = Math.min(1, Math.max(0.05, start.w + grow * factor));
      if (f.align === "left" && edge === "l") f.x = clamp01(start.fx + dx);
      if (f.align === "right" && edge === "r") f.x = clamp01(start.fx + dx);
    } else {
      let x = clamp01(start.fx + dx);
      const snap = Math.abs(x - 0.5) < 6 / rect.width && f.align === "center";
      if (snap) x = 0.5;
      $("cg-guide").hidden = !snap;
      f.x = x;
      f.y = clamp01(start.fy + dy);
    }
    $("cf-x").value = toPct(f.x);
    $("cf-y").value = toPct(f.y);
    $("cf-maxw").value = Math.round(f.max_width * 100);
    drawCert();
  };
  box.onpointerup = box.onpointercancel = () => {
    box.onpointermove = box.onpointerup = box.onpointercancel = null;
    $("cg-guide").hidden = true;
    if (moved) certChanged();
  };
  $("cg-stage").focus({ preventScroll: true });
}

$("cg-stage").addEventListener("keydown", (e) => {
  const f = cg.field;
  const moves = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  if (!f || !moves[e.key] || cg.real) return;
  e.preventDefault();
  const step = e.shiftKey ? 0.01 : 0.001;
  f.x = clamp01(f.x + moves[e.key][0] * step);
  f.y = clamp01(f.y + moves[e.key][1] * step);
  fillCertField();
  certChanged();
});

/* ---- Lưu tự động, hoàn tác ---- */
function certSaveState(text, kind = "") {
  $("cg-save-state").textContent = text;
  $("cg-save-state").className = "cg-save-state " + kind;
}

function updateUndo() {
  $("cg-undo").disabled = !cg.undo.length;
  $("cg-redo").disabled = !cg.redo.length;
}

function certChanged(record = true) {
  const now = JSON.stringify(cg.fields);
  if (record && now !== cg.snap) {
    if (Date.now() - cg.lastPush > 700 || !cg.undo.length) cg.undo.push(cg.snap);   // gõ liên tục: gộp thành một bước
    if (cg.undo.length > 100) cg.undo.shift();
    cg.redo = [];
    cg.lastPush = Date.now();
  }
  cg.snap = now;
  updateUndo();
  if (cg.real) setCertReal(false);
  cg.pending = true;
  certSaveState("Chưa lưu…");
  clearTimeout(cg.saveTimer);
  cg.saveTimer = setTimeout(() => saveCertLayout().catch(() => {}), 800);
}

function applyCertSnap(from, to) {
  if (!from.length) return;
  to.push(cg.snap);
  const active = cg.field ? cg.field.key : "ho_ten";
  cg.fields = JSON.parse(from.pop());
  cg.field = cg.fields.find((f) => f.key === active) || cg.fields[0];
  cg.lastPush = 0;
  fillCertField();
  certChanged(false);
}
$("cg-undo").onclick = () => applyCertSnap(cg.undo, cg.redo);
$("cg-redo").onclick = () => applyCertSnap(cg.redo, cg.undo);
document.addEventListener("keydown", (e) => {
  if (view !== "certs" || !cg.conf || !(e.ctrlKey || e.metaKey)) return;
  if (e.target.matches("input, textarea, select")) return;
  const key = e.key.toLowerCase();
  if (key === "z" && !e.shiftKey) { e.preventDefault(); $("cg-undo").click(); }
  else if (key === "y" || (key === "z" && e.shiftKey)) { e.preventDefault(); $("cg-redo").click(); }
});

async function saveCertLayout() {
  clearTimeout(cg.saveTimer);
  if (cg.saving) await cg.saving.catch(() => {});
  if (!cg.pending) return;
  cg.pending = false;
  certSaveState("Đang lưu…");
  cg.saving = api(evPath("/certificates/template"), { method: "PUT", json: cgLayout() });
  try {
    const s = await cg.saving;
    if (!cg.pending) certSaveState("✓ Đã lưu", "ok");
    cg.conf = s.config;
  } catch (error) {
    cg.pending = true;
    certSaveState("Lưu chưa được: " + error.message, "err");
    throw error;
  } finally {
    cg.saving = null;
  }
}

/* ---- Các ô chỉnh ---- */
function editCert(apply) {
  if (!cg.field) return;
  apply(cg.field);
  fillCertField();
  certChanged();
}
function setCertFont(key) { editCert((f) => { f.font = key; }); }
function setCertSize(units) {
  if (!Number.isFinite(units) || units <= 0) return;
  editCert((f) => { f.size = Math.min(0.5, Math.max(0.004, units / cg.conf.height)); });
}
const sizeStep = () => Math.max(1, Math.round(cg.field.size * cg.conf.height * 0.05));
$("cf-font").onchange = () => setCertFont($("cf-font").value);
$("cf-bold").onclick = () => { const s = fontStyle(cg.field.font); const k = fontVariant(cg.field.font, !s.bold, s.italic); if (k) setCertFont(k); };
$("cf-italic").onclick = () => { const s = fontStyle(cg.field.font); const k = fontVariant(cg.field.font, s.bold, !s.italic); if (k) setCertFont(k); };
$("cf-size-n").addEventListener("input", () => setCertSize(Number($("cf-size-n").value)));
$("cf-size-n").addEventListener("change", () => fillCertField());
$("cf-size-dn").onclick = () => setCertSize(Math.round(cg.field.size * cg.conf.height) - sizeStep());
$("cf-size-up").onclick = () => setCertSize(Math.round(cg.field.size * cg.conf.height) + sizeStep());
$("cf-color").addEventListener("input", () => editCert((f) => { f.color = $("cf-color").value.toUpperCase(); }));
$("cf-color-hex").addEventListener("change", () => {
  const hex = $("cf-color-hex").value.trim().replace(/^#?/, "#").toUpperCase();
  if (/^#[0-9A-F]{6}$/.test(hex)) editCert((f) => { f.color = hex; });
  else fillCertField();
});
$("cg-swatches").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-color]");
  if (b) editCert((f) => { f.color = b.dataset.color; });
});
const setSpacing = (pct) => {
  if (!Number.isFinite(pct)) return;
  editCert((f) => { f.spacing = Math.min(50, Math.max(-5, Math.round(pct))) / 100; });
};
$("cf-sp").addEventListener("input", () => setSpacing(parseFloat($("cf-sp").value)));
$("cf-sp-dn").onclick = () => setSpacing(Math.round((cg.field?.spacing || 0) * 100) - 1);
$("cf-sp-up").onclick = () => setSpacing(Math.round((cg.field?.spacing || 0) * 100) + 1);
for (const [id, key] of [["cf-effect-c1", "effect_color"], ["cf-effect-c2", "effect_color2"]]) {
  $(id).addEventListener("input", () => editCert((f) => { f[key] = $(id).value.toUpperCase(); }));
}
for (const [id, key] of [["cf-align", "align"], ["cf-transform", "transform"], ["cf-effect", "effect"]]) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]");
    if (b) editCert((f) => { f[key] = b.dataset.v; });
  });
}
for (const [id, key] of [["cf-prefix", "prefix"], ["cf-suffix", "suffix"]]) {
  $(id).addEventListener("input", () => editCert((f) => { f[key] = $(id).value.replace(/[{}]/g, ""); }));
}
for (const [id, apply] of [
  ["cf-x", (f, v) => { f.x = clamp01(v / 100); }],
  ["cf-y", (f, v) => { f.y = clamp01(v / 100); }],
  ["cf-maxw", (f, v) => { f.max_width = Math.min(1, Math.max(0.05, v / 100)); }],
]) {
  $(id).addEventListener("input", () => {
    const v = Number($(id).value);
    if ($(id).value !== "" && Number.isFinite(v)) editCert((f) => apply(f, v));
  });
  $(id).addEventListener("change", () => fillCertField());
}
$("cf-center").onclick = () => editCert((f) => { f.x = 0.5; f.align = "center"; });
$("cf-lineup").onclick = () => {
  if (cg.fields.length < 2) { toast("Chỉ có một dòng chữ: bật thêm Số BIB hoặc Cự ly trước.", true); return; }
  editCert((f) => {
    for (const o of cg.fields) if (o !== f) Object.assign(o, { x: f.x, align: f.align, max_width: f.max_width });
  });
  toast(`Các dòng đã thẳng hàng với dòng ${CERT_KEYS[cg.field.key]}.`);
};
$("cg-output").onchange = () => { certOutputHint(); certChanged(false); };

$("cg-sample-dl").onclick = (e) => busy(e.currentTarget, async () => {
  const response = await api(evPath("/certificates/preview"),
    { json: { ...cgLayout(), ...certSampleBody(), download: true }, raw: true });
  const match = /filename="?([^";]+)"?/.exec(response.headers.get("content-disposition") || "");
  const url = URL.createObjectURL(await response.blob());
  const a = el("a", { href: url, download: match ? match[1] : "chung-nhan-mau" });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
});

/* ---- Mẫu ---- */
async function uploadCertTemplate(file) {
  if (!file) return;
  if (!/\.(png|jpe?g|pdf)$/i.test(file.name)) { toast("Mẫu phải là file PNG, JPG hoặc PDF.", true); return; }
  if (file.size > 40 * 1024 * 1024) { toast("File mẫu quá lớn (tối đa 40 MB).", true); return; }
  await busy(null, async () => {
    toast("Đang tải mẫu lên…");
    const body = new FormData();
    body.append("file", file);
    const s = await api(evPath("/certificates/template"), { method: "POST", body });
    showCertState(s);
    toast("Đã tải mẫu. Kéo khung “Họ tên VĐV” tới chỗ ghi tên.");
  });
}
$("cg-file").onchange = (e) => { const file = e.target.files[0]; e.target.value = ""; uploadCertTemplate(file); };
for (const type of ["dragenter", "dragover"]) {
  $("cg-drop").addEventListener(type, (e) => { e.preventDefault(); $("cg-drop").classList.add("over"); });
}
for (const type of ["dragleave", "drop"]) {
  $("cg-drop").addEventListener(type, () => $("cg-drop").classList.remove("over"));
}
$("cg-drop").addEventListener("drop", (e) => { e.preventDefault(); uploadCertTemplate(e.dataTransfer.files[0]); });
$("cg-upload").onsubmit = (e) => e.preventDefault();
$("cg-replace").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (file && confirmText(`Thay mẫu bằng “${file.name}”? Vị trí và kiểu chữ của tên được giữ. Chứng nhận đã tạo không đổi cho tới khi tạo lại.`)) {
    uploadCertTemplate(file);
  }
};
$("cg-delete").onclick = (e) => {
  if (!confirmText("Xoá mẫu chứng nhận này? Chứng nhận đã tạo cho VĐV vẫn giữ nguyên.")) return;
  busy(e.currentTarget, async () => {
    const s = await api(evPath("/certificates/template"), { method: "DELETE" });
    cg.pending = false;
    certSaveState("");
    $("cg-img").removeAttribute("src");
    cg.undo = [];
    cg.redo = [];
    showCertState(s);
    toast("Đã xoá mẫu chứng nhận.");
  });
};

$("cg-font-file").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  busy(null, async () => {
    const body = new FormData();
    body.append("file", file);
    const r = await api("/certificates/fonts", { method: "POST", body });
    cg.fonts = r.fonts;
    renderCertFonts();
    setCertFont(r.font.key);
    toast(`Đã thêm và dùng font ${r.font.name}.`);
  });
};
function deleteCertFont(font, button) {
  if (cg.fields.some((f) => f.font === font.key)) { toast("Font đang được dùng trên chứng nhận: chọn font khác trước.", true); return; }
  if (!confirmText(`Xoá font ${font.name}?`)) return;
  busy(button, async () => {
    const r = await api(`/certificates/fonts/${enc(font.key.slice(3))}`, { method: "DELETE" });
    cg.fonts = r.fonts;
    renderCertFonts();
  });
}

/* ---- Tạo hàng loạt ---- */
function showCertJob(job, otherEvent) {
  const running = Boolean(job && job.running);
  $("cg-job").hidden = !job && !otherEvent;
  $("cg-stop").hidden = !running;
  $("cg-start").disabled = running || otherEvent;
  $("cg-remove-auto").disabled = running;
  if (job) {
    const processed = job.done + job.skipped + job.failed;
    setBar("cg-job-bar", processed, job.total);
    $("cg-job-text").textContent = running
      ? `Đang tạo… ${n(processed)}/${n(job.total)} VĐV${job.failed ? ` (lỗi ${n(job.failed)})` : ""}`
      : `${job.stopped ? "Đã dừng" : "✓ Hoàn tất"} lúc ${when(job.finished_at)}: đã tạo ${n(job.done)}/${n(job.total)} chứng nhận` +
        (job.skipped ? `, bỏ qua ${n(job.skipped)} (đã có sẵn)` : "") + (job.failed ? `, lỗi ${n(job.failed)}` : "");
    $("cg-job-errors").replaceChildren(...job.errors.map((t) => el("li", { text: t })));
    if (cg.wasRunning && !running) {
      toast(job.stopped ? "Đã dừng tạo chứng nhận." : `Đã tạo xong ${n(job.done)} chứng nhận.`, job.failed > 0);
      loadCertRunners().catch(() => {});
      loadCertMail(true).catch(() => {});
    }
  } else if (otherEvent) {
    setBar("cg-job-bar", 0, 1);
    $("cg-job-text").textContent = "Máy chủ đang tạo chứng nhận cho sự kiện khác, hãy chờ xong.";
    $("cg-job-errors").replaceChildren();
  }
  cg.wasRunning = running;
  clearTimeout(cg.poll);
  if ((running || otherEvent) && view === "certs") cg.poll = setTimeout(() => loadCerts(true).catch(() => {}), running ? 1500 : 5000);
}

$("cg-gen").onsubmit = (e) => {
  e.preventDefault();
  busy($("cg-start"), async () => {
    const scope = document.querySelector('input[name="cg-scope"]:checked').value;
    if (scope === "all" && cg.stats.manual &&
        !confirmText(`Tạo cho TẤT CẢ VĐV sẽ THAY cả ${n(cg.stats.manual)} chứng nhận gán tay. Tiếp tục?`)) return;
    if (cg.pending) await saveCertLayout();
    const s = await api(evPath("/certificates/generate"), { json: {
      scope, distance: $("cg-distance").value, only_checked_in: $("cg-checked").checked, bibs: $("cg-bibs").value,
    } });
    showCertState(s);
  });
};
$("cg-stop").onclick = (e) => busy(e.currentTarget, async () => showCertState(await api(evPath("/certificates/generate/stop"), { method: "POST" })));
$("cg-remove-auto").onclick = (e) => {
  if (!confirmText("Gỡ TOÀN BỘ chứng nhận đã tạo theo mẫu của sự kiện này? VĐV sẽ không tải được cho tới khi tạo lại. Bản gán tay giữ nguyên.")) return;
  if (!confirmText("XÁC NHẬN LẦN 2: chắc chắn gỡ toàn bộ chứng nhận đã tạo theo mẫu?")) return;
  busy(e.currentTarget, async () => {
    const s = await api(evPath("/certificates/auto"), { method: "DELETE" });
    showCertState(s);
    toast(`Đã gỡ ${n(s.removed)} chứng nhận.`);
  });
};
window.addEventListener("beforeunload", (e) => { if (cg.pending) { saveCertLayout().catch(() => {}); e.preventDefault(); } });

/* ---------- E-certificate: gửi email (SMTP dùng chung với email báo BIB) và từng VĐV ---------- */
const cm = { state: null, dirty: false, timer: 0, poll: 0, wasRunning: false, smtpLoaded: false };
const cr = { page: 1, pages: 1, q: "", status: "all", items: [], picked: new Set(), timer: 0, view: "table" };

async function loadCertMail(quiet = false) {
  if (!slug) return;
  const s = await api(evPath("/certificates/mail"));
  if (quiet && view !== "certs") return;
  showCertMail(s);
}

function showCertMail(s) {
  cm.state = s;
  $("cm-wrap").hidden = false;
  if (!cm.dirty) {
    $("cm-subject").value = s.template.subject;
    $("cm-body").value = s.template.body;
    $("cm-attach").checked = s.template.attach;
    $("cm-noreply").checked = s.template.no_reply;
    $("cm-noreply-to").value = s.template.no_reply_to;
    syncNoReply();
    scheduleMailPreview(0);
  }
  $("cm-fields").replaceChildren(...s.fields.map((f) => el("button", {
    type: "button", text: `+ ${f.label}`, title: `Chèn {${f.key}}`, onclick: () => insertMailField(f.key),
  })));
  $("cm-url-warn").hidden = s.public_url;
  $("cm-noreply-to").placeholder = s.smtp.no_reply_default || "no-reply@ten-mien-cua-ban.vn";
  const smtp = s.smtp;
  $("cm-smtp-status").className = "cm-status " + (smtp.ready ? "ok" : "warn");
  $("cm-smtp-status").textContent = smtp.ready
    ? `✓ Gửi từ ${smtp.from_name ? `${smtp.from_name} <${smtp.from}>` : smtp.from} qua ${smtp.host}`
    : smtp.can_edit ? "Chưa cấu hình SMTP: bấm “Cấu hình SMTP” để nhập máy chủ gửi mail."
      : "Chưa cấu hình SMTP. Nhờ tài khoản Quản trị viên cấu hình.";
  $("cm-smtp-toggle").hidden = !smtp.can_edit;
  if (smtp.can_edit && !smtp.ready && $("cm-smtp-form").hidden) openSmtpForm();
  const c = s.counts;
  $("cm-c-sent").textContent = n(c.sent);
  $("cm-c-unsent").textContent = n(c.unsent);
  $("cm-c-old").textContent = n(c.old);
  $("cm-c-noemail").textContent = n(c.no_email);
  $("cm-c-sub").textContent = `${n(c.with_cert)} VĐV có chứng nhận, ${n(c.with_email)} người có email hợp lệ.` +
    (c.locked ? ` ${n(c.locked)} VĐV chưa được nhận (${[pf.required ? "chờ duyệt minh chứng" : "",
      s.survey_required ? "chưa gửi khảo sát" : ""].filter(Boolean).join(" / ") || "chưa đủ điều kiện"}) nên chưa gửi.` : "") +
    (c.old ? " “Bản cũ”: chứng nhận đã được tạo lại sau khi gửi." : "");
  $("cert-sv-note").hidden = !s.survey_required;   // khảo sát bắt buộc: nhắc lý do khoá, dẫn sang mục Khảo sát
  updateMailButton();
  showMailJob(s.job, s.busy);
  certSteps(null);
}

function updateMailButton() {
  if (!cm.state) return;
  const c = cm.state.counts;
  const todo = $("cm-resend").checked ? c.with_email : c.unsent + c.old;
  $("cm-send-text").textContent = todo ? `Gửi email cho ${n(todo)} VĐV` : "Không còn ai cần gửi";
  $("cm-send").disabled = !todo || !cm.state.smtp.ready || Boolean(cm.state.job && cm.state.job.running) || cm.state.busy;
}
$("cm-resend").onchange = updateMailButton;

function insertMailField(key) {
  const target = document.activeElement === $("cm-subject") ? $("cm-subject") : $("cm-body");
  const token = `{${key}}`;
  const start = target.selectionStart ?? target.value.length;
  const end = target.selectionEnd ?? target.value.length;
  target.value = target.value.slice(0, start) + token + target.value.slice(end);
  target.focus();
  target.setSelectionRange(start + token.length, start + token.length);
  mailChanged();
}

function mailChanged() {
  cm.dirty = true;
  $("cm-dirty").hidden = false;
  scheduleMailPreview();
}
for (const id of ["cm-subject", "cm-body"]) $(id).addEventListener("input", mailChanged);
$("cm-attach").onchange = mailChanged;
function syncNoReply() {
  $("cm-noreply-field").hidden = !$("cm-noreply").checked;
  $("cm-noreply-hint").hidden = !$("cm-noreply").checked;
}
$("cm-noreply").onchange = () => { syncNoReply(); mailChanged(); };
$("cm-noreply-to").addEventListener("input", mailChanged);

function mailTemplate() {
  return { subject: $("cm-subject").value, body: $("cm-body").value, attach: $("cm-attach").checked,
    no_reply: $("cm-noreply").checked, no_reply_to: $("cm-noreply-to").value.trim() };
}

function scheduleMailPreview(delay = 400) {
  clearTimeout(cm.timer);
  cm.timer = setTimeout(refreshMailPreview, delay);
}

async function refreshMailPreview() {
  const t = mailTemplate();
  if (!t.subject.trim() || !t.body.trim()) return;
  try {
    const p = await api(evPath("/certificates/mail/preview"), { json: t });
    $("cm-prev-subject").textContent = p.subject + (p.reply_to ? `  ·  Trả lời → ${p.reply_to}` : "");
    $("cm-prev-text").textContent = p.text + (t.attach ? "\n\n📎 Đính kèm: Chung-nhan-6001 (file chứng nhận)" : "");
    $("cm-prev-text").classList.remove("err");
  } catch (error) {
    $("cm-prev-subject").textContent = "";
    $("cm-prev-text").textContent = error.message;
  }
}

async function saveMailTemplate() {
  const s = await api(evPath("/certificates/mail"), { method: "PUT", json: mailTemplate() });
  cm.dirty = false;
  $("cm-dirty").hidden = true;
  showCertMail(s);
}
$("cm-save").onclick = (e) => busy(e.currentTarget, async () => { await saveMailTemplate(); toast("Đã lưu mẫu email chứng nhận."); });
$("cm-reset").onclick = (e) => {
  if (!confirmText("Khôi phục tiêu đề và nội dung email về mẫu mặc định?")) return;
  busy(e.currentTarget, async () => {
    cm.dirty = false;
    $("cm-dirty").hidden = true;
    showCertMail(await api(evPath("/certificates/mail"), { method: "DELETE" }));
    toast("Đã khôi phục mẫu mặc định.");
  });
};

/* ---- SMTP (chỉ Quản trị viên; cùng API với trang Email (SMTP)) ---- */
async function openSmtpForm() {
  $("cm-smtp-form").hidden = false;
  $("cm-smtp-toggle").textContent = "Ẩn cấu hình";
  if (cm.smtpLoaded) return;
  const c = await api("/smtp");
  cm.smtpLoaded = true;
  $("cm-host").value = c.host;
  $("cm-port").value = c.port;
  $("cm-ssl").checked = c.ssl;
  $("cm-user").value = c.user;
  $("cm-pass").value = "";
  $("cm-pass").placeholder = c.has_password ? "Đã lưu · để trống = giữ mật khẩu cũ" : "Chưa có mật khẩu";
  $("cm-from").value = c.from;
  $("cm-from-name").value = c.from_name;
  $("cm-reply").value = c.reply_to;
}
$("cm-smtp-toggle").onclick = () => {
  if ($("cm-smtp-form").hidden) busy(null, openSmtpForm);
  else { $("cm-smtp-form").hidden = true; $("cm-smtp-toggle").textContent = "Cấu hình SMTP"; }
};
$("cm-ssl").onchange = () => {
  const port = $("cm-port");
  if ($("cm-ssl").checked && port.value === "587") port.value = "465";
  if (!$("cm-ssl").checked && port.value === "465") port.value = "587";
};
$("cm-smtp-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const pass = $("cm-pass").value;
    await api("/smtp", { method: "PUT", json: {
      host: $("cm-host").value.trim(), port: Number($("cm-port").value) || 587, ssl: $("cm-ssl").checked,
      user: $("cm-user").value.trim(), password: pass, keep_password: !pass, from: $("cm-from").value.trim(),
      from_name: $("cm-from-name").value.trim(), reply_to: $("cm-reply").value.trim(),
    } });
    cm.smtpLoaded = false;
    $("cm-smtp-form").hidden = true;
    $("cm-smtp-toggle").textContent = "Cấu hình SMTP";
    await loadCertMail();
    toast("Đã lưu cấu hình SMTP. Hãy gửi thử một email.");
  });
};
$("cm-test").onclick = (e) => {
  const to = $("cm-test-to").value.trim();
  if (!to) { $("cm-test-to").focus(); toast("Nhập email nhận thử.", true); return; }
  busy(e.currentTarget, async () => {
    await api(evPath("/certificates/mail/test"), { json: { ...mailTemplate(), to } });
    toast(`Đã gửi email thử tới ${to}.`);
  });
};

/* ---- Gửi hàng loạt ---- */
function showMailJob(job, otherEvent) {
  const running = Boolean(job && job.running);
  $("cm-job").hidden = !job && !otherEvent;
  $("cm-stop").hidden = !running;
  if (job) {
    const done = job.sent + job.failed;
    setBar("cm-job-bar", done, job.total);
    $("cm-job-text").textContent = running
      ? `Đang gửi… ${n(done)}/${n(job.total)} (đã gửi ${n(job.sent)}${job.failed ? `, lỗi ${n(job.failed)}` : ""})`
      : `${job.error ? "⚠ " + job.error : job.stopped ? "Đã dừng" : "✓ Hoàn tất"} · đã gửi ${n(job.sent)}/${n(job.total)}` +
        (job.failed ? `, lỗi ${n(job.failed)}` : "") + (job.finished_at ? ` · ${when(job.finished_at)}` : "");
    $("cm-job-errors").replaceChildren(...job.errors.map((t) => el("li", { text: t })));
    if (cm.wasRunning && !running) {
      toast(job.error || `Đã gửi ${n(job.sent)} email chứng nhận.`, Boolean(job.error || job.failed));
      loadCertRunners().catch(() => {});
    }
  } else if (otherEvent) {
    setBar("cm-job-bar", 0, 1);
    $("cm-job-text").textContent = "Máy chủ đang gửi chứng nhận cho sự kiện khác, hãy chờ xong.";
  }
  cm.wasRunning = running;
  clearTimeout(cm.poll);
  if ((running || otherEvent) && view === "certs") cm.poll = setTimeout(() => loadCertMail(true).catch(() => {}), running ? 2000 : 6000);
}

async function startMail(body, button, label) {
  if (cm.dirty) await saveMailTemplate();
  const s = await api(evPath("/certificates/mail/send"), { json: body });
  showCertMail(s);
  toast(`Bắt đầu gửi email chứng nhận cho ${label}.`);
}
$("cm-send").onclick = (e) => {
  const c = cm.state.counts;
  const all = $("cm-resend").checked;
  const todo = all ? c.with_email : c.unsent + c.old;
  if (!confirmText(`Gửi email chứng nhận cho ${n(todo)} VĐV${all ? " (kể cả người đã nhận)" : ""}?`)) return;
  busy(e.currentTarget, () => startMail({ scope: all ? "all" : "unsent" }, e.currentTarget, `${n(todo)} VĐV`));
};
$("cm-stop").onclick = (e) => busy(e.currentTarget, async () => showCertMail(await api(evPath("/certificates/mail/stop"), { method: "POST" })));

/* ---- Từng VĐV ---- */
const PF_LABEL = { none: "chưa gửi", pending: "chờ duyệt", approved: "đã duyệt", rejected: "bị từ chối",
  medal: "không cần (đã nhận huy chương)" };
const CERT_KIND = { none: ["Chưa có", "off"], auto: ["Theo mẫu", "ok"], manual: ["Gán tay", "lime"] };
const MAIL_KIND = { none: ["Chưa gửi", "off"], sent: ["Đã gửi", "ok"], old: ["Đã gửi bản cũ", "warn"] };

async function loadCertRunners() {
  if (!slug) return;
  const params = new URLSearchParams({ q: cr.q, status: cr.status, page: cr.page });
  const data = await api(evPath(`/certificates/runners?${params}`));
  cr.items = data.items;
  cr.pages = data.pages;
  cr.page = data.page;
  $("cr-card").hidden = false;
  $("cr-total").textContent = `${n(data.total)} VĐV`;
  $("cr-page").textContent = `Trang ${cr.page}/${cr.pages}`;
  $("cr-prev").disabled = cr.page <= 1;
  $("cr-next").disabled = cr.page >= cr.pages;
  $("cr-body").replaceChildren(...(data.items.length ? data.items.map(certRunnerRow) :
    [el("tr", {}, el("td", { colspan: 7, class: "muted", text: "Không có VĐV phù hợp." }))]));
  renderCertGrid();
  syncPicked();
  if (cv.open && !cv.single) {        // đang xem lớn: cập nhật theo dữ liệu mới (vd vừa tạo lại / gửi)
    const now = cr.items.find((x) => x.bib === cv.open.bib);
    if (now && now.cert !== "none") { cv.open = now; showCertViewer(); } else closeCertViewer();
  }
}

/* ---------- Xem lại chứng nhận đã tạo: ảnh dựng từ chính file của VĐV (máy chủ lưu đệm) ---------- */
const cv = { blobs: new Map(), queue: [], active: 0, open: null };
document.body.append($("cv-viewer"));   // mở được cả từ trang Vận động viên (mục E-certificate đang ẩn)
const certKey = (r, size) => `${r.bib}|${r.cert_at}|${size}`;

/* Ảnh xem lại (blob URL). Ảnh nhỏ tải tối đa 3 cái cùng lúc để máy chủ dựng lần lượt. */
function certImage(r, size) {
  const key = certKey(r, size);
  if (cv.blobs.has(key)) return cv.blobs.get(key);
  const job = new Promise((resolve, reject) => {
    const run = () => {
      cv.active += 1;
      api(evPath(`/runners/${enc(r.bib)}/certificate/view?size=${size}`), { raw: true })
        .then((res) => res.blob()).then((b) => resolve(URL.createObjectURL(b)))
        .catch((er) => { cv.blobs.delete(key); reject(er); })
        .finally(() => { cv.active -= 1; const next = cv.queue.shift(); if (next) next(); });
    };
    if (size === "l" || cv.active < 3) run(); else cv.queue.push(run);
  });
  cv.blobs.set(key, job);
  return job;
}

function downloadCert(r, button) {
  busy(button, () => download(evPath(`/runners/${enc(r.bib)}/certificate`), `chung-nhan-${r.bib}`));
}

function certTile(r) {
  const [ct, ck] = CERT_KIND[r.cert];
  const thumb = el("button", { type: "button", class: "cr-thumb", title: "Bấm để xem lớn" });
  if (r.cert === "none") {
    thumb.className = "cr-thumb empty";
    thumb.disabled = true;
    thumb.textContent = "Chưa có chứng nhận";
  } else {
    thumb.classList.add("loading");
    const img = el("img", { alt: `Chứng nhận BIB ${r.bib}` });
    thumb.append(img);
    thumb.onclick = () => openCertViewer(r);
    certImage(r, "s").then((url) => { img.src = url; thumb.classList.remove("loading"); })
      .catch(() => { thumb.classList.remove("loading"); thumb.classList.add("empty"); thumb.textContent = "Không dựng được ảnh"; });
  }
  return el("div", { class: "cr-tile" }, thumb,
    el("div", {}, el("b", { text: `${r.bib} · ${r.full_name}` }),
      el("span", { class: "sub", text: [r.distance, r.cert_at ? `tạo ${when(r.cert_at)}` : ""].filter(Boolean).join(" · ") })),
    el("div", { class: "actions" }, tag(ct, ck),
      r.cert !== "none" ? el("button", { type: "button", class: "btn ghost sm", text: "Xem", onclick: () => openCertViewer(r) }) : null,
      r.cert !== "none" ? el("button", { type: "button", class: "btn ghost sm", text: "Tải", onclick: (e) => downloadCert(r, e.currentTarget) }) : null));
}

function renderCertGrid() {
  const grid = cr.view === "grid";
  $("cr-grid").hidden = !grid;
  $("cr-table-wrap").hidden = grid;
  setSeg("cr-view", cr.view);
  if (grid) {
    cv.queue.length = 0;
    $("cr-grid").replaceChildren(...(cr.items.length ? cr.items.map(certTile)
      : [el("p", { class: "muted", text: "Không có VĐV phù hợp." })]));
  }
}

$("cr-view").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b || b.dataset.v === cr.view) return;
  cr.view = b.dataset.v;
  if (cr.view === "grid" && (cr.status === "all" || cr.status === "no_cert")) {   // lưới ảnh: mặc định chỉ VĐV đã có
    cr.status = "cert";
    $("cr-status").value = "cert";
    cr.page = 1;
    busy(null, loadCertRunners);
  } else {
    renderCertGrid();
  }
});

/* Xem lớn: ‹ › (hoặc phím ← →) chuyển sang VĐV có chứng nhận trước / sau trong trang, Esc đóng. */
const withCert = () => (cv.single ? [cv.open] : cr.items.filter((r) => r.cert !== "none"));
function openCertViewer(r, single = false) {
  cv.single = single;
  cv.open = r;
  $("cv-viewer").hidden = false;
  showCertViewer();
}
function showCertViewer() {
  const r = cv.open;
  const list = withCert();
  const i = list.findIndex((x) => x.bib === r.bib);
  $("cv-cap").textContent = `${r.bib} · ${r.full_name}${r.distance ? ` · ${r.distance}` : ""}` +
    (r.cert === "manual" ? " · gán tay" : "") + (list.length > 1 ? `  (${i + 1}/${list.length} trong trang)` : "");
  $("cv-prev").hidden = $("cv-next").hidden = list.length < 2;
  $("cv-make").hidden = !cg.conf || cv.single;
  $("cv-send").hidden = cv.single;
  $("cv-send").disabled = !r.email_valid;
  $("cv-send").title = r.email_valid ? `Gửi tới ${r.email}` : "Chưa có email hợp lệ";
  $("cv-img").alt = `Chứng nhận BIB ${r.bib}`;
  const small = cv.blobs.get(certKey(r, "s"));
  $("cv-loading").hidden = false;
  if (small) small.then((url) => { if (cv.open === r && $("cv-loading").hidden === false) $("cv-img").src = url; }).catch(() => {});
  else $("cv-img").removeAttribute("src");
  certImage(r, "l").then((url) => {
    if (cv.open !== r) return;
    $("cv-img").src = url;
    $("cv-loading").hidden = true;
  }).catch((er) => { if (cv.open === r) { $("cv-loading").hidden = true; toast(er.message, true); } });
  for (const d of [-1, 1]) {        // dựng sẵn ảnh lớn của VĐV kế bên
    const near = list[(i + d + list.length) % list.length];
    if (near && near !== r) certImage(near, "l").catch(() => {});
  }
}
function stepCertViewer(d) {
  const list = withCert();
  if (list.length < 2) return;
  const i = list.findIndex((x) => x.bib === cv.open.bib);
  cv.open = list[(i + d + list.length) % list.length];
  showCertViewer();
}
const closeCertViewer = () => { $("cv-viewer").hidden = true; cv.open = null; };
$("cv-close").onclick = closeCertViewer;
$("cv-prev").onclick = () => stepCertViewer(-1);
$("cv-next").onclick = () => stepCertViewer(1);
$("cv-viewer").addEventListener("click", (e) => { if (e.target === $("cv-viewer") || e.target === $("cv-img")) closeCertViewer(); });
$("cv-dl").onclick = (e) => downloadCert(cv.open, e.currentTarget);
$("cv-make").onclick = (e) => { const r = cv.open; closeCertViewer(); makeOneCert(r, e.currentTarget); };
$("cv-send").onclick = (e) => sendOneCert(cv.open, e.currentTarget);
document.addEventListener("keydown", (e) => {
  if (!cv.open) return;
  if (e.key === "Escape") closeCertViewer();
  else if (e.key === "ArrowLeft") stepCertViewer(-1);
  else if (e.key === "ArrowRight") stepCertViewer(1);
});


function certRunnerRow(r) {
  const box = el("input", { type: "checkbox", "aria-label": `Chọn BIB ${r.bib}` });
  box.checked = cr.picked.has(r.bib);
  box.onchange = () => { box.checked ? cr.picked.add(r.bib) : cr.picked.delete(r.bib); syncPicked(); };
  const [ct, ck] = CERT_KIND[r.cert];
  const [mt, mk] = MAIL_KIND[r.mail];
  const canSend = r.cert !== "none" && r.email_valid;
  return el("tr", {},
    el("td", {}, box),
    el("td", { class: "strong", text: r.bib }),
    el("td", {}, el("span", { text: r.full_name }), el("span", { class: "sub", text: r.distance || "" })),
    el("td", { class: r.email_valid ? "" : "muted", text: r.email || "— chưa có —" }),
    el("td", {}, tag(ct, ck), r.proof ? el("span", { class: "sub", text: `Minh chứng: ${PF_LABEL[r.proof]}` }) : null,
      r.survey ? el("span", { class: "sub", text: `Khảo sát: ${r.survey === "done" ? "đã gửi" : "chưa gửi"}` }) : null),
    el("td", {}, tag(mt, mk), r.mail_at ? el("span", { class: "sub", text: when(r.mail_at) }) : null),
    el("td", { class: "actions" },
      r.cert !== "none" ? el("button", { type: "button", class: "btn ghost sm", text: "Xem", title: "Xem chứng nhận ngay trên trang",
        onclick: () => openCertViewer(r) }) : null,
      r.cert !== "none" ? el("button", { type: "button", class: "btn ghost sm", text: "Tải", title: "Tải file chứng nhận về máy",
        onclick: (e) => downloadCert(r, e.currentTarget) }) : null,
      cg.conf ? el("button", { type: "button", class: "btn ghost sm", text: r.cert === "none" ? "Tạo" : "Tạo lại",
        onclick: (e) => makeOneCert(r, e.currentTarget) }) : null,
      el("button", { type: "button", class: "btn primary sm", text: r.mail === "none" ? "Gửi" : "Gửi lại", disabled: !canSend,
        title: canSend ? `Gửi tới ${r.email}` : r.cert === "none" ? "Chưa có chứng nhận" : "Chưa có email hợp lệ",
        onclick: (e) => sendOneCert(r, e.currentTarget) })));
}

function makeOneCert(r, button) {
  if (r.cert === "manual" && !confirmText(`BIB ${r.bib} đang có chứng nhận gán tay. Tạo theo mẫu sẽ THAY file đó. Tiếp tục?`)) return;
  busy(button, async () => {
    await api(evPath(`/runners/${enc(r.bib)}/certificate/generate`), { method: "POST" });
    toast(`Đã tạo chứng nhận cho BIB ${r.bib}.`);
    await Promise.all([loadCertRunners(), loadCerts(true), loadCertMail(true)]);
  });
}

function sendOneCert(r, button) {
  if (r.mail !== "none" && !confirmText(`BIB ${r.bib} đã được gửi trước đó. Gửi lại tới ${r.email}?`)) return;
  busy(button, async () => {
    if (cm.dirty) await saveMailTemplate();
    const res = await api(evPath(`/runners/${enc(r.bib)}/certificate/send`), { method: "POST" });
    toast(`Đã gửi chứng nhận BIB ${r.bib} tới ${res.to}.`);
    await Promise.all([loadCertRunners(), loadCertMail(true)]);
  });
}

function syncPicked() {
  const count = cr.picked.size;
  $("cr-bulk").hidden = !count;
  $("cr-count").textContent = `Đã chọn ${n(count)} VĐV`;
  const boxes = cr.items.map((r) => cr.picked.has(r.bib));
  $("cr-all").checked = boxes.length > 0 && boxes.every(Boolean);
  $("cr-make").hidden = !cg.conf;
}
$("cr-all").onchange = () => {
  for (const r of cr.items) $("cr-all").checked ? cr.picked.add(r.bib) : cr.picked.delete(r.bib);
  for (const box of $("cr-body").querySelectorAll("input[type=checkbox]")) box.checked = $("cr-all").checked;
  syncPicked();
};
$("cr-clear").onclick = () => { cr.picked.clear(); loadCertRunners().catch(() => {}); };
$("cr-make").onclick = (e) => {
  const bibs = [...cr.picked];
  if (!confirmText(`Tạo (lại) chứng nhận theo mẫu cho ${n(bibs.length)} VĐV đã chọn? Chứng nhận gán tay của họ (nếu có) sẽ bị thay.`)) return;
  busy(e.currentTarget, async () => {
    if (cg.pending) await saveCertLayout();
    showCertState(await api(evPath("/certificates/generate"), { json: { scope: "all", bibs: bibs.join(",") } }));
    toast(`Đang tạo chứng nhận cho ${n(bibs.length)} VĐV.`);
  });
};
$("cr-mail").onclick = (e) => {
  const bibs = [...cr.picked];
  if (!confirmText(`Gửi email chứng nhận cho ${n(bibs.length)} VĐV đã chọn? (Bỏ qua người chưa có chứng nhận hoặc thiếu email.)`)) return;
  busy(e.currentTarget, () => startMail({ scope: "all", bibs }, e.currentTarget, `${n(bibs.length)} VĐV đã chọn`));
};
$("cr-q").addEventListener("input", () => {
  clearTimeout(cr.timer);
  cr.timer = setTimeout(() => { cr.q = $("cr-q").value.trim(); cr.page = 1; loadCertRunners().catch((er) => toast(er.message, true)); }, 300);
});
$("cr-status").onchange = () => { cr.status = $("cr-status").value; cr.page = 1; busy(null, loadCertRunners); };
$("cr-prev").onclick = () => { cr.page -= 1; busy(null, loadCertRunners); };
$("cr-next").onclick = () => { cr.page += 1; busy(null, loadCertRunners); };

/* ---------- E-certificate: minh chứng hoàn thành (app/proofs.py) ----------
   Bật "Bắt buộc": VĐV gửi 1–3 ảnh ở Không gian Runner, admin duyệt (tạo chứng nhận + email kèm file) hoặc từ chối
   (ghi lý do, email báo, VĐV gửi lại). Chưa duyệt thì máy chủ không cho tải / gửi chứng nhận. */
const pf = { status: "pending", q: "", page: 1, pages: 1, items: [], reasons: [], required: false, timer: 0,
  thumbs: new Map(), viewer: null };

async function loadProofs() {
  if (!slug) return;
  const params = new URLSearchParams({ status: pf.status, q: pf.q, page: pf.page });
  const data = await api(evPath(`/proofs?${params}`));
  if (view !== "certs") return;
  showProofs(data);
}

function showProofs(data) {
  pf.required = data.required;
  pf.reasons = data.reasons || pf.reasons;
  $("pf-card").hidden = false;
  $("pf-required").checked = data.required;
  $("pf-body").hidden = !data.required && !(data.counts.pending + data.counts.approved + data.counts.rejected);
  const c = data.counts;
  $("pf-help").textContent = data.required
    ? `Đang bật: ${n(c.pending)} chờ duyệt, ${n(c.approved)} đã duyệt, ${n(c.rejected)} bị từ chối, ` +
      `${n(c.medal || 0)} đã nhận huy chương (không cần minh chứng), ${n(c.none)} VĐV chưa gửi. ` +
      "Duyệt thì hệ thống tạo chứng nhận theo mẫu (nếu chưa có) và gửi email kèm file; từ chối thì VĐV thấy lý do và gửi lại. " +
      "VĐV nhận huy chương ở vạch đích được mở chứng nhận ngay (tự tạo theo mẫu nếu chưa có)."
    : "Đang tắt: VĐV nhận chứng nhận ngay khi có, không cần minh chứng. Bật lên thì Không gian Runner hiện mục gửi minh chứng (1–3 ảnh).";
  for (const k of ["pending", "approved", "rejected"]) $(`pf-n-${k}`).textContent = n(c[k]);
  setSeg("pf-tabs", pf.status);
  pf.items = data.items || [];
  pf.pages = data.pages || 1;
  pf.page = data.page || 1;
  $("pf-page").textContent = `Trang ${pf.page}/${pf.pages}`;
  $("pf-prev").disabled = pf.page <= 1;
  $("pf-next").disabled = pf.page >= pf.pages;
  $("pf-approve-page").hidden = pf.status !== "pending" || !pf.items.length;
  $("pf-none-note").textContent = pf.items.length ? "" : pf.status === "pending" ? "Không có minh chứng nào đang chờ duyệt." : "Không có mục nào.";
  for (const url of pf.thumbs.values()) URL.revokeObjectURL(url);
  pf.thumbs.clear();
  $("pf-list").replaceChildren(...pf.items.map(proofItem));
}

const PF_TAG = { pending: ["Chờ duyệt", "warn"], approved: ["Đã duyệt", "ok"], rejected: ["Từ chối", "off"] };

function proofThumb(r, i) {
  const img = el("img", { alt: `Minh chứng ${i + 1} của BIB ${r.bib}`, loading: "lazy" });
  const key = `${r.bib}/${i}/${r.submitted_at}`;
  api(evPath(`/proofs/${enc(r.bib)}/${i}`), { raw: true }).then(async (res) => {
    const url = URL.createObjectURL(await res.blob());
    pf.thumbs.set(key, url);
    img.src = url;
  }).catch(() => {});
  return el("button", { type: "button", title: "Bấm để xem lớn", onclick: () => openProofViewer(r, i) }, img);
}

function proofItem(r) {
  const [label, kind] = PF_TAG[r.status];
  const meta = [`Gửi ${when(r.submitted_at)}`];
  if (r.medal && r.status !== "approved") meta.push("đã nhận huy chương: chứng nhận đã mở, không cần duyệt");
  if (r.reviewed_at && r.status !== "pending") meta.push(`${r.status === "approved" ? "duyệt" : "từ chối"} ${when(r.reviewed_at)}${r.by ? ` bởi ${r.by}` : ""}`);
  const actions = el("div", { class: "pf-actions" });
  const box = el("div", { class: `pf-item ${r.status}` },
    el("div", { class: "pf-thumbs" }, ...Array.from({ length: r.count }, (_, i) => proofThumb(r, i))),
    el("div", { class: "pf-who" },
      el("div", {}, el("b", { text: `${r.bib} · ${r.full_name}` }),
        el("span", { text: [r.distance, r.email || "chưa có email"].filter(Boolean).join(" · ") })),
      tag(label, kind)),
    el("span", { class: "muted small", text: meta.join(" · ") }),
    r.status === "rejected" && r.reason ? el("p", { class: "pf-reason", text: `Lý do: ${r.reason}` }) : null,
    actions);
  if (r.status !== "approved") {
    actions.append(el("button", { type: "button", class: "btn primary sm", text: "✓ Duyệt",
      onclick: (e) => reviewProof(r, "approve", "", e.currentTarget) }));
  }
  if (r.status === "pending") {
    actions.append(el("button", { type: "button", class: "btn ghost sm", text: "✕ Từ chối",
      onclick: () => openRejectForm(box, r) }));
  }
  if (r.status !== "pending") {
    actions.append(el("button", { type: "button", class: "btn ghost sm", text: "Đặt lại chờ duyệt",
      title: r.status === "approved" ? "VĐV sẽ không tải được chứng nhận cho tới khi duyệt lại" : "",
      onclick: (e) => {
        if (r.status === "approved" && !confirmText(`Đặt BIB ${r.bib} về chờ duyệt? VĐV sẽ không tải được chứng nhận cho tới khi được duyệt lại.`)) return;
        reviewProof(r, "reopen", "", e.currentTarget);
      } }));
  }
  return box;
}

function openRejectForm(box, r) {
  if (box.querySelector(".pf-reject")) return;
  const input = el("input", { maxlength: 200, placeholder: "Lý do (VĐV sẽ thấy và nhận qua email)…" });
  const form = el("div", { class: "pf-reject" },
    el("div", { class: "cg-chips" }, ...pf.reasons.map((t) => el("button", { type: "button", text: t,
      onclick: () => { input.value = t; input.focus(); } }))),
    input,
    el("div", { class: "pf-actions" },
      el("button", { type: "button", class: "btn danger sm", text: "Xác nhận từ chối", onclick: (e) => {
        if (!input.value.trim()) { input.focus(); toast("Chọn hoặc nhập lý do từ chối.", true); return; }
        reviewProof(r, "reject", input.value.trim(), e.currentTarget);
      } }),
      el("button", { type: "button", class: "btn ghost sm", text: "Huỷ", onclick: () => form.remove() })));
  box.append(form);
  input.focus();
}

function reviewProof(r, action, reason, button) {
  busy(button, async () => {
    const res = await api(evPath(`/proofs/${enc(r.bib)}`), { json: { action, reason, notify: $("pf-notify").checked } });
    const done = { approve: "Đã duyệt", reject: "Đã từ chối", reopen: "Đã đặt lại chờ duyệt" }[action];
    toast(`${done} BIB ${r.bib}${res.notes.length ? ` (${res.notes.join("; ")})` : ""}.`);
    await Promise.all([loadProofs(), loadCertRunners().catch(() => {}), loadCertMail(true).catch(() => {}), loadCerts(true).catch(() => {})]);
  });
}

$("pf-required").onchange = (e) => {
  const on = e.target.checked;
  if (!confirmText(on
    ? "Bật bắt buộc minh chứng? VĐV chưa được duyệt sẽ KHÔNG tải được chứng nhận (kể cả bản đã tạo), và không được gửi email chứng nhận."
    : "Tắt bắt buộc minh chứng? Mọi VĐV có chứng nhận sẽ tải được ngay.")) { e.target.checked = !on; return; }
  busy(null, async () => {
    await api(evPath("/proofs/settings"), { method: "PUT", json: { required: on } });
    toast(on ? "Đã bật: VĐV cần gửi minh chứng và được duyệt." : "Đã tắt yêu cầu minh chứng.");
    await Promise.all([loadProofs(), loadCertMail(true).catch(() => {}), loadCertRunners().catch(() => {})]);
  });
};
$("pf-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b) return;
  pf.status = b.dataset.v;
  pf.page = 1;
  busy(null, loadProofs);
});
$("pf-q").addEventListener("input", () => {
  clearTimeout(pf.timer);
  pf.timer = setTimeout(() => { pf.q = $("pf-q").value.trim(); pf.page = 1; loadProofs().catch((er) => toast(er.message, true)); }, 300);
});
$("pf-prev").onclick = () => { pf.page -= 1; busy(null, loadProofs); };
$("pf-next").onclick = () => { pf.page += 1; busy(null, loadProofs); };
$("pf-approve-page").onclick = (e) => {
  const bibs = pf.items.filter((r) => r.status === "pending").map((r) => r.bib);
  if (!bibs.length || !confirmText(`Duyệt ${n(bibs.length)} minh chứng đang hiện trong trang này?` +
    ($("pf-notify").checked ? " Mỗi VĐV sẽ nhận email kèm chứng nhận." : ""))) return;
  busy(e.currentTarget, async () => {
    const res = await api(evPath("/proofs-approve"), { json: { bibs, notify: $("pf-notify").checked } });
    toast(`Đã duyệt ${n(res.approved.length)} VĐV.`);
    await Promise.all([loadProofs(), loadCertRunners().catch(() => {}), loadCertMail(true).catch(() => {}), loadCerts(true).catch(() => {})]);
  });
};

/* Xem ảnh lớn: phím ← → chuyển ảnh, Esc đóng. */
function openProofViewer(r, i) {
  pf.viewer = { r, i };
  $("pf-viewer").hidden = false;
  showProofViewer();
}
function showProofViewer() {
  const { r, i } = pf.viewer;
  const url = pf.thumbs.get(`${r.bib}/${i}/${r.submitted_at}`);
  $("pf-viewer-img").src = url || "";
  $("pf-viewer-img").alt = `Minh chứng ${i + 1} của BIB ${r.bib}`;
  $("pf-viewer-cap").textContent = `${r.bib} · ${r.full_name} · ảnh ${i + 1}/${r.count}`;
  $("pf-viewer-prev").hidden = r.count < 2;
  $("pf-viewer-next").hidden = r.count < 2;
}
function stepProofViewer(d) {
  const v = pf.viewer;
  v.i = (v.i + d + v.r.count) % v.r.count;
  showProofViewer();
}
const closeProofViewer = () => { $("pf-viewer").hidden = true; pf.viewer = null; };
$("pf-viewer-close").onclick = closeProofViewer;
$("pf-viewer-prev").onclick = () => stepProofViewer(-1);
$("pf-viewer-next").onclick = () => stepProofViewer(1);
$("pf-viewer").addEventListener("click", (e) => { if (e.target === $("pf-viewer")) closeProofViewer(); });
document.addEventListener("keydown", (e) => {
  if (!pf.viewer) return;
  if (e.key === "Escape") closeProofViewer();
  else if (e.key === "ArrowLeft") stepProofViewer(-1);
  else if (e.key === "ArrowRight") stepProofViewer(1);
});

/* ---------- Mục Khảo sát: khảo sát VĐV trước khi nhận chứng nhận (app/surveys.py) ----------
   Bật "Bắt buộc": VĐV làm khảo sát ở Không gian Runner, gửi xong mới xem / tải / được gửi email chứng nhận.
   Tab Kết quả: thống kê từng câu, lọc theo cự ly (lưới điểm: phân bố 1..N + điểm trung bình, có bảng số; chọn một / nhiều:
   tỉ lệ người chọn; tự luận và ý kiến "Khác": danh sách). Tab Từng VĐV: đã / chưa gửi, xem phiếu trả lời, cho làm lại.
   Tab Bộ câu hỏi: soạn riêng cho sự kiện, lựa chọn / tiêu chí mỗi dòng một mục. Quyền: survey.view xem, survey.manage
   bật/tắt, soạn câu hỏi, cho làm lại (máy chủ kiểm tra lại). */
const sv = { slug: "", tab: "results", data: null, draft: null, dirty: false, distance: "", open: null,
  list: { page: 1, pages: 1, q: "", status: "all", distance: "", items: [], loaded: false } };
const svCanManage = () => can("survey.manage");
const SV_TYPE = { grid: "Lưới chấm điểm", single: "Chọn một", multi: "Chọn nhiều", text: "Tự luận" };
/* Phân bố điểm: hai đầu đỏ (thấp) / xanh (cao), giữa xám. Thang 5 (mặc định) là #a61e22 #e8605f #d9d9d9 #519ced #1757ac:
   các màu kề nhau phân biệt được cả khi mù màu đỏ-lục; xám và xanh nhạt tương phản thấp với nền trắng nên luôn có
   chú giải, số trung bình, tooltip từng đoạn và "Bảng số liệu". */
const SV_RED = ["#7f1619", "#a61e22", "#c8393a", "#e8605f", "#f08a8a"];    // xa -> gần giữa
const SV_BLUE = ["#84b9f3", "#519ced", "#2370cd", "#1757ac", "#0f4a96"];   // gần giữa -> xa
const svAvg = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 1, maximumFractionDigits: 2 });

function svColors(points) {
  const arm = Math.floor(points / 2);
  const pick = (list) => {
    if (arm === 2) return [list[1], list[3]];
    const start = Math.max(0, Math.floor((5 - arm) / 2));
    return list.slice(start, start + arm);
  };
  return [...pick(SV_RED), ...(points % 2 ? ["#d9d9d9"] : []), ...pick(SV_BLUE)];
}
function svSwatch(color) {
  const s = el("i", { class: "sv-sw" });
  s.style.background = color;   // CSSOM, hợp CSP
  return s;
}

async function loadSurvey() {
  if (!slug) return;
  if (sv.slug !== slug) {   // đổi sự kiện: bỏ bộ lọc và bản soạn dở của sự kiện trước
    Object.assign(sv, { slug, dirty: false, distance: "", open: null });
    Object.assign(sv.list, { page: 1, q: "", status: "all", distance: "", items: [], loaded: false });
    $("sv-q").value = "";
    $("sv-status").value = "all";
  }
  const query = sv.distance ? `?distance=${enc(sv.distance)}` : "";
  const [data] = await Promise.all([api(evPath(`/survey${query}`)), sv.tab === "people" ? loadSurveyPeople() : null]);
  if (view !== "survey") return;
  showSurvey(data);
}

function svDistanceOptions(id, value, list) {
  $(id).replaceChildren(el("option", { value: "", text: "Mọi cự ly" }),
    ...list.filter((d) => d.distance).map((d) => el("option", { value: d.distance, text: d.distance })));
  $(id).value = list.some((d) => d.distance === value) ? value : "";
}

function showSurvey(data) {
  sv.data = data;
  const r = data.results;
  const total = data.distances.reduce((a, d) => a + d.total, 0);
  const done = data.distances.reduce((a, d) => a + d.done, 0);
  const manage = svCanManage();
  $("sv-s-done").textContent = n(done);
  setBar("sv-s-bar", done, total);
  $("sv-s-done-sub").textContent = `${pct(done, total)}% trên ${n(total)} VĐV`;
  $("sv-s-none").textContent = n(total - done);
  $("sv-s-none-sub").textContent = data.required ? "chứng nhận đang khoá đến khi gửi" : "khảo sát đang tắt, không bị khoá";
  $("sv-s-state").textContent = data.required ? "Đang bật" : "Đang tắt";
  $("sv-s-state-sub").textContent = `${n(data.config.questions.length)} câu hỏi · ` +
    (data.saved ? `soạn riêng${data.config.updated_at ? `, sửa ${when(data.config.updated_at)}` : ""}` : "bộ mẫu HCMIU Run 2026");
  $("sv-required").checked = data.required;
  $("sv-required").disabled = !manage;
  $("sv-required").closest("label").title = manage ? "" : "Cần quyền “Khảo sát: bật/tắt, soạn bộ câu hỏi”";
  $("sv-help").textContent = (data.required
    ? "VĐV chưa gửi khảo sát không xem / tải được chứng nhận (kể cả bản đã tạo, kể cả VĐV đã nhận huy chương) và không " +
      "được gửi email chứng nhận; gửi xong là mở ngay ở Không gian Runner."
    : "VĐV nhận chứng nhận không cần khảo sát. Bật lên thì Không gian Runner hiện mục Khảo sát và khoá chứng nhận đến khi gửi.") +
    (data.saved ? "" : " Chưa soạn riêng: đang dùng bộ câu hỏi mẫu HCMIU Run 2026.");
  $("sv-dist").replaceChildren(...(data.distances.length ? data.distances.map((d) => {
    const bar = el("div", { class: "bar" }, el("i"));
    bar.firstChild.style.width = pct(d.done, d.total) + "%";
    return el("tr", {}, el("td", { class: "strong", text: d.distance || "Không ghi cự ly" }), el("td", { class: "num", text: n(d.total) }),
      el("td", { class: "num", text: n(d.done) }), el("td", { class: "num", text: `${pct(d.done, d.total)}%` }), el("td", {}, bar));
  }) : [svEmpty(5, "Sự kiện chưa có VĐV.")]));
  svDistanceOptions("sv-r-distance", sv.distance, data.distances);
  svDistanceOptions("sv-distance", sv.list.distance, data.distances);
  $("sv-r-sub").textContent = `${r.distance ? `Cự ly ${r.distance}: ` : ""}${n(r.done)}/${n(r.total)} VĐV đã gửi (${pct(r.done, r.total)}%)`;
  $("sv-csv").disabled = !r.done;
  $("sv-results").replaceChildren(...(r.done
    ? r.questions.map((q, i) => el("section", { class: "sv-res" },
      el("div", { class: "sv-res-head" }, el("b", { text: `Câu ${i + 1}. ${q.text}` }),
        el("span", { class: "muted small", text: `${SV_TYPE[q.type]} · ${n(q.n)} người trả lời` })),
      q.type === "grid" ? svGridResult(q) : q.type === "text" ? svAnswers("", q.answers, q.answers_total, true) : svChoiceResult(q)))
    : [el("p", { class: "muted small", text: r.distance ? `Chưa có VĐV cự ly ${r.distance} gửi khảo sát.` : "Chưa có VĐV nào gửi khảo sát." })]));
  if (!sv.dirty) fillSurveyEditor(data.config);
  $("sv-e-warn").hidden = !done || !manage;
  $("sv-e-warn").textContent = `Đã có ${n(done)} VĐV gửi khảo sát. Sửa bộ câu hỏi không bắt họ làm lại; câu trả lời cũ giữ nguyên ` +
    "chữ đã chọn, lựa chọn / tiêu chí bị đổi chữ hoặc xoá được thống kê riêng là “lựa chọn cũ”.";
  showSurveyTab();
}

function showSurveyTab() {
  setSeg("sv-tabs", sv.tab);
  $("sv-pane-results").hidden = sv.tab !== "results";
  $("sv-pane-people").hidden = sv.tab !== "people";
  $("sv-editor").hidden = sv.tab !== "edit";
}

const svEmpty = (cols, text) => el("tr", {}, el("td", { class: "empty-row", colspan: cols, text }));
const SV_CERT = { none: ["Chưa có", "off"], locked: ["Đang khoá", "warn"], open: ["Đã mở", "ok"] };

/* ---------- Từng VĐV ---------- */
async function loadSurveyPeople() {
  const L = sv.list;
  const params = new URLSearchParams({ status: L.status, page: L.page });
  if (L.q) params.set("q", L.q);
  if (L.distance) params.set("distance", L.distance);
  const data = await api(evPath(`/survey/runners?${params}`));
  if (view !== "survey") return;
  Object.assign(L, { page: data.page, pages: data.pages, items: data.results, loaded: true });
  const manage = svCanManage();
  $("sv-body").replaceChildren(...(data.results.length ? data.results.map((r) => {
    const [ct, ck] = SV_CERT[r.certificate];
    return el("tr", {},
      el("td", { class: "bib", text: r.bib }),
      el("td", {}, el("div", { class: "strong", text: r.full_name }), r.bib_name ? el("div", { class: "muted small", text: r.bib_name }) : null),
      el("td", { text: r.distance || "—" }),
      el("td", {}, r.submitted_at ? tag("Đã gửi", "ok") : tag("Chưa gửi", "off")),
      el("td", { class: "muted", text: when(r.submitted_at) || "—" }),
      el("td", {}, tag(ct, ck)),
      el("td", { class: "actions" },
        r.submitted_at ? el("button", { type: "button", class: "btn ghost sm", text: "Xem câu trả lời",
          onclick: (e) => busy(e.currentTarget, () => openSurveySheet(r.bib)) }) : null,
        r.submitted_at && manage ? el("button", { type: "button", class: "btn ghost sm", text: "Cho làm lại",
          onclick: (e) => busy(e.currentTarget, () => svReset(r)) }) : null));
  }) : [svEmpty(7, L.status === "done" ? "Chưa có VĐV phù hợp đã gửi khảo sát." : "Không có VĐV phù hợp.")]));
  $("sv-total").textContent = `${n(data.total)} VĐV`;
  $("sv-page").textContent = `${data.page} / ${data.pages}`;
  $("sv-prev").disabled = data.page <= 1;
  $("sv-next").disabled = data.page >= data.pages;
}

/* Phiếu trả lời của một VĐV (hộp thoại); ‹ › lật qua người đã gửi trong trang danh sách đang xem. */
async function openSurveySheet(bib) {
  const data = await api(evPath(`/survey/runners/${enc(bib)}`));
  sv.open = data;
  $("sv-d-title").textContent = `BIB ${data.bib} · ${data.full_name}`;
  $("sv-d-sub").textContent = [data.distance, data.submitted_at ? `Gửi lúc ${when(data.submitted_at)}` : ""].filter(Boolean).join(" · ") +
    (data.removed ? ` · ${n(data.removed)} câu trả lời thuộc câu hỏi đã xoá khỏi bộ câu hỏi (không hiện)` : "");
  $("sv-d-list").replaceChildren(...data.questions.map(svSheetItem));
  $("sv-d-reset").hidden = !svCanManage();
  const done = sv.list.items.filter((r) => r.submitted_at);
  const at = done.findIndex((r) => r.bib === data.bib);
  $("sv-d-prev").disabled = at <= 0;
  $("sv-d-next").disabled = at < 0 || at >= done.length - 1;
  if (!$("sv-dialog").open) $("sv-dialog").showModal();
}

function svSheetItem(q) {
  const body = [];
  if (q.empty) body.push(el("p", { class: "muted small", text: "Không trả lời." }));
  else if (q.type === "grid") {
    const colors = svColors(q.points);
    body.push(el("div", { class: "sv-sheet-grid" }, ...q.rows.map((r) => {
      const label = r.score === 1 && q.low ? ` · ${q.low}` : r.score === q.points && q.high ? ` · ${q.high}` : "";
      return el("div", { class: `sv-sheet-row${r.old ? " old" : ""}` },
        el("span", { text: r.old ? `${r.text} (tiêu chí cũ)` : r.text }),
        r.score ? el("b", {}, svSwatch(colors[r.score - 1]), `${r.score}/${q.points}${label}`) : el("span", { class: "muted", text: "—" }));
    })));
  } else if (q.type === "text") {
    body.push(el("p", { class: "sv-sheet-text", text: q.answer }));
  } else {
    body.push(el("div", { class: "sv-sheet-tags" }, ...q.choices.map((c) => tag(c.old ? `${c.text} (lựa chọn cũ)` : c.text, c.old ? "off" : ""))));
    if (q.other) body.push(el("p", { class: "sv-sheet-text" }, el("span", { class: "muted", text: `${sv.data ? sv.data.other : "Khác"}: ` }), q.other));
  }
  return el("section", { class: "sv-sheet-q" }, el("h4", { text: `Câu ${q.n}. ${q.text}` }), ...body);
}

function svStep(d) {
  const done = sv.list.items.filter((r) => r.submitted_at);
  const next = done[done.findIndex((r) => sv.open && r.bib === sv.open.bib) + d];
  if (next) busy(null, () => openSurveySheet(next.bib));
}

/* Cho VĐV làm lại: hỏi 2 lần (nhắc lại BIB và tên), máy chủ xoá câu trả lời và ghi nhật ký. */
async function svReset(r) {
  const lock = sv.data && sv.data.required ? " và chứng nhận của VĐV bị khoá lại đến khi gửi khảo sát mới" : "";
  if (!confirmTwice(r, "mở lại khảo sát", `Cho BIB ${r.bib} - ${r.full_name} làm lại khảo sát? Câu trả lời đã gửi sẽ bị xoá${lock}.`)) return;
  await api(evPath(`/survey/runners/${enc(r.bib)}`), { method: "DELETE" });
  toast(`Đã cho BIB ${r.bib} làm lại khảo sát.`);
  if ($("sv-dialog").open) $("sv-dialog").close();
  await loadSurvey();
  if (sv.tab !== "people") await loadSurveyPeople();
}

/* Lưới chấm điểm: mỗi tiêu chí một thanh 100% chia theo số người chọn từng điểm, kèm điểm trung bình; có bảng số. */
function svGridResult(q) {
  const colors = svColors(q.points);
  const label = (p) => (p === 1 && q.low ? `1 · ${q.low}` : p === q.points && q.high ? `${p} · ${q.high}` : String(p));
  const legend = el("div", { class: "sv-legend", "aria-hidden": "true" },
    ...colors.map((c, k) => el("span", {}, svSwatch(c), label(k + 1))));
  const rows = q.rows.map((r) => {
    const stack = el("div", { class: "sv-stack", role: "img",
      "aria-label": `${r.text}: ${r.counts.map((c, k) => `${k + 1} điểm ${c} người`).join(", ")}` });
    r.counts.forEach((c, k) => {
      if (!c) return;
      const seg = el("i", { title: `${label(k + 1)}: ${n(c)} người (${pct(c, r.n)}%)` });
      seg.style.background = colors[k];
      seg.style.flexGrow = String(c);
      stack.append(seg);
    });
    return el("div", { class: `sv-grid-row${r.old ? " old" : ""}` },
      el("span", { class: "sv-crit", text: r.old ? `${r.text} (tiêu chí cũ)` : r.text }), stack,
      el("span", { class: "sv-num" }, el("b", { text: r.avg == null ? "—" : svAvg.format(r.avg) }),
        el("small", { text: ` / ${q.points} · ${n(r.n)} người` })));
  });
  const table = el("details", { class: "sv-more" }, el("summary", { text: "Bảng số liệu" }),
    el("div", { class: "table-wrap" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, el("th", { text: "Tiêu chí" }), ...colors.map((_, k) => el("th", { text: `${k + 1} điểm` })),
        el("th", { text: "Trung bình" }), el("th", { text: "Số người" }))),
      el("tbody", {}, ...q.rows.map((r) => el("tr", {}, el("td", { class: "wrap", text: r.old ? `${r.text} (tiêu chí cũ)` : r.text }),
        ...r.counts.map((c) => el("td", { text: n(c) })), el("td", { text: r.avg == null ? "—" : svAvg.format(r.avg) }),
        el("td", { text: n(r.n) })))))));
  return [legend, el("div", { class: "sv-rows" }, ...rows), table];
}

/* Chọn một / chọn nhiều: mỗi lựa chọn một thanh, dài theo tỉ lệ người trả lời câu đó đã chọn. */
function svChoiceResult(q) {
  const rows = q.options.map((o) => {
    const bar = el("i", { title: `${o.text}: ${n(o.count)} người (${pct(o.count, q.n)}%)` });
    bar.style.width = `${q.n ? (o.count / q.n) * 100 : 0}%`;
    return el("div", { class: `sv-bar-row${o.old ? " old" : ""}` },
      el("span", { class: "sv-crit", text: o.old ? `${o.text} (lựa chọn cũ)` : o.text }), el("span", { class: "sv-bar" }, bar),
      el("span", { class: "sv-num" }, el("b", { text: n(o.count) }), el("small", { text: ` · ${pct(o.count, q.n)}%` })));
  });
  const parts = [el("div", { class: "sv-rows" }, ...rows)];
  if (q.type === "multi") parts.unshift(el("p", { class: "muted small", text: "Mỗi người chọn được nhiều đáp án: tỉ lệ tính trên số người trả lời câu này." }));
  if (q.others_total) parts.push(svAnswers(`Ý kiến ở mục “${sv.data.other}” (${n(q.others_total)})`, q.others, q.others_total, false));
  return parts;
}

function svAnswers(title, items, total, open) {
  if (!items.length) return el("p", { class: "muted small", text: "Chưa có câu trả lời." });
  const list = el("ul", { class: "sv-answers" }, ...items.map((a) => el("li", {}, el("p", { text: a.text }),
    el("span", { class: "muted small", text: `${a.bib} · ${a.name}${a.at ? ` · ${when(a.at)}` : ""}` }))));
  const more = total > items.length ? el("p", { class: "muted small", text: `Hiện ${n(items.length)}/${n(total)} ý kiến mới nhất, xem đủ trong file CSV.` }) : null;
  return open ? [list, more] : el("details", { class: "sv-more" }, el("summary", { text: title }), list, more);
}

/* ---------- Soạn bộ câu hỏi ---------- */
const svLines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);

function fillSurveyEditor(conf) {
  sv.draft = JSON.parse(JSON.stringify(conf));
  $("sv-e-title").value = sv.draft.title || "";
  $("sv-e-intro").value = sv.draft.intro || "";
  $("sv-e-thanks").value = sv.draft.thanks || "";
  renderSurveyEditor();
  setSurveyDirty(false);
}
function setSurveyDirty(on) {
  sv.dirty = on;
  $("sv-e-dirty").hidden = !on;
}
function svChangeType(q, type) {
  q.type = type;
  if (type === "grid") {
    q.rows = q.rows || q.options || [];
    q.points = q.points || 5;
    if (q.low === undefined) q.low = "Rất không hài lòng";
    if (q.high === undefined) q.high = "Rất hài lòng";
  } else if (type === "text") {
    if (q.long === undefined) q.long = true;
  } else {
    q.options = q.options || q.rows || [];
    if (q.other === undefined) q.other = false;
  }
}

function renderSurveyEditor() {
  $("sv-e-list").replaceChildren(...sv.draft.questions.map(svEditorItem));
  // không có quyền sửa: vẫn xem được bộ câu hỏi, mọi ô bị khoá, không có nút thêm / lưu
  const ro = !svCanManage();
  $("sv-e-readonly").hidden = !ro;
  for (const c of $("sv-editor").querySelectorAll("input, textarea, select, button")) if (ro) c.disabled = true;
  for (const c of [$("sv-e-save").parentElement, document.querySelector("[data-add]").parentElement]) c.hidden = ro;
}

function svEditorItem(q, i) {
  const qs = sv.draft.questions;
  const dirty = () => setSurveyDirty(true);
  const area = (value, rows, max, label, set) => {
    const t = el("textarea", { rows, maxlength: max, "aria-label": label, oninput: (e) => { set(e.target.value); dirty(); } });
    t.value = value;
    return t;
  };
  const field = (label, control) => el("label", { class: "field" }, el("span", { text: label }), control);
  const check = (label, on, set) => el("label", { class: "check" },
    el("input", { type: "checkbox", checked: on, onchange: (e) => { set(e.target.checked); dirty(); } }), el("span", { text: label }));
  const move = (d) => {
    [qs[i], qs[i + d]] = [qs[i + d], qs[i]];
    renderSurveyEditor();
    dirty();
  };
  const head = el("div", { class: "sv-e-head" },
    el("b", { text: `Câu ${i + 1}` }),
    el("select", { "aria-label": `Loại câu ${i + 1}`, onchange: (e) => { svChangeType(q, e.target.value); renderSurveyEditor(); dirty(); } },
      ...Object.entries(SV_TYPE).map(([v, t]) => el("option", { value: v, text: t, selected: v === q.type }))),
    check("Bắt buộc", q.required, (v) => { q.required = v; }),
    el("span", { class: "row" },
      el("button", { type: "button", class: "btn ghost sm icon-only", text: "↑", title: "Đưa lên", "aria-label": `Đưa câu ${i + 1} lên`,
        disabled: i === 0, onclick: () => move(-1) }),
      el("button", { type: "button", class: "btn ghost sm icon-only", text: "↓", title: "Đưa xuống", "aria-label": `Đưa câu ${i + 1} xuống`,
        disabled: i === qs.length - 1, onclick: () => move(1) }),
      el("button", { type: "button", class: "btn ghost sm", text: "Xoá", onclick: () => {
        if (qs.length === 1) { toast("Khảo sát cần ít nhất một câu hỏi.", true); return; }
        if (!confirmText(`Xoá câu ${i + 1}?`)) return;
        qs.splice(i, 1);
        renderSurveyEditor();
        dirty();
      } })));
  const body = [head, field("Nội dung câu hỏi", area(q.text || "", 2, 500, `Nội dung câu ${i + 1}`, (v) => { q.text = v; }))];
  if (q.type === "grid") {
    const points = el("input", { type: "number", min: 2, max: 10, value: q.points || 5,
      oninput: (e) => { q.points = Number(e.target.value); dirty(); } });
    const text = (value, label, set) => el("input", { value: value || "", maxlength: 60, "aria-label": label,
      oninput: (e) => { set(e.target.value); dirty(); } });
    body.push(field("Tiêu chí (mỗi dòng một tiêu chí)", area((q.rows || []).join("\n"), Math.max(3, (q.rows || []).length), 6000,
      "Tiêu chí", (v) => { q.rows = svLines(v); })),
    el("div", { class: "sv-e-scale" }, field("Thang điểm (1 đến…)", points),
      field("Nhãn điểm thấp nhất", text(q.low, "Nhãn điểm thấp nhất", (v) => { q.low = v; })),
      field("Nhãn điểm cao nhất", text(q.high, "Nhãn điểm cao nhất", (v) => { q.high = v; }))));
  } else if (q.type === "text") {
    body.push(check("Ô nhập nhiều dòng", q.long !== false, (v) => { q.long = v; }));
  } else {
    body.push(field("Lựa chọn (mỗi dòng một lựa chọn)", area((q.options || []).join("\n"), Math.max(3, (q.options || []).length), 6000,
      "Lựa chọn", (v) => { q.options = svLines(v); })),
    check(`Thêm mục “${sv.data ? sv.data.other : "Khác"}” có ô ghi ý kiến`, Boolean(q.other), (v) => { q.other = v; }));
  }
  return el("div", { class: "sv-e-q" }, ...body);
}

$("sv-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b) return;
  sv.tab = b.dataset.v;
  showSurveyTab();
  if (sv.tab === "people") busy(null, loadSurveyPeople);
});
$("sv-r-distance").onchange = () => { sv.distance = $("sv-r-distance").value; busy(null, loadSurvey); };
$("sv-filter").onsubmit = (e) => {
  e.preventDefault();
  Object.assign(sv.list, { q: $("sv-q").value.trim(), status: $("sv-status").value, distance: $("sv-distance").value, page: 1 });
  busy(e.submitter, loadSurveyPeople);
};
$("sv-status").onchange = $("sv-distance").onchange = () => $("sv-filter").requestSubmit();
$("sv-prev").onclick = () => { sv.list.page -= 1; busy(null, loadSurveyPeople); };
$("sv-next").onclick = () => { sv.list.page += 1; busy(null, loadSurveyPeople); };
$("sv-d-prev").onclick = () => svStep(-1);
$("sv-d-next").onclick = () => svStep(1);
$("sv-d-reset").onclick = (e) => { if (sv.open) busy(e.currentTarget, () => svReset(sv.open)); };
for (const id of ["sv-e-title", "sv-e-intro", "sv-e-thanks"]) $(id).addEventListener("input", () => setSurveyDirty(true));
for (const b of document.querySelectorAll("[data-add]")) {
  b.onclick = () => {
    const q = { id: "", type: b.dataset.add, text: "", required: true };
    svChangeType(q, q.type);
    sv.draft.questions.push(q);
    renderSurveyEditor();
    setSurveyDirty(true);
    const last = $("sv-e-list").lastElementChild;
    if (last) last.querySelector("textarea").focus();
  };
}
$("sv-e-default").onclick = () => {
  if (!sv.data || !confirmText("Thay nội dung đang soạn bằng bộ câu hỏi mẫu HCMIU Run 2026? Bấm “Lưu bộ câu hỏi” để áp dụng.")) return;
  fillSurveyEditor(sv.data.default);
  setSurveyDirty(true);
};
$("sv-e-save").onclick = (e) => busy(e.currentTarget, async () => {
  const conf = { ...sv.draft, title: $("sv-e-title").value, intro: $("sv-e-intro").value, thanks: $("sv-e-thanks").value };
  const done = sv.data ? sv.data.distances.reduce((a, d) => a + d.done, 0) : 0;
  if (done && !confirmText(`Đã có ${n(done)} VĐV gửi khảo sát. Lưu bộ câu hỏi mới? Câu trả lời đã gửi vẫn được giữ.`)) return;
  await api(evPath("/survey"), { method: "PUT", json: { config: conf } });
  setSurveyDirty(false);
  await loadSurvey();
  toast("Đã lưu bộ câu hỏi khảo sát.");
});
$("sv-required").onchange = (e) => {
  const on = e.target.checked;
  const text = on
    ? "Bật khảo sát bắt buộc? VĐV chưa gửi khảo sát sẽ KHÔNG xem / tải được chứng nhận (kể cả bản đã tạo) và không được gửi email chứng nhận." +
      (sv.dirty ? " Lưu ý: bộ câu hỏi đang có thay đổi CHƯA LƯU, VĐV sẽ thấy bản đã lưu." : "")
    : "Tắt khảo sát? Mọi VĐV có chứng nhận sẽ xem / tải được ngay, không cần khảo sát.";
  if (!confirmText(text)) { e.target.checked = !on; return; }
  busy(null, async () => {
    try {
      await api(evPath("/survey/settings"), { method: "PUT", json: { required: on } });
    } catch (error) {
      e.target.checked = !on;
      throw error;
    }
    toast(on ? "Đã bật: VĐV cần gửi khảo sát để nhận chứng nhận." : "Đã tắt khảo sát trước khi nhận chứng nhận.");
    await loadSurvey();
  });
};
$("sv-csv").onclick = (e) => busy(e.currentTarget, () =>
  download(evPath(`/survey.csv${sv.distance ? `?distance=${enc(sv.distance)}` : ""}`), "khao-sat.csv"));

/* ---------- Sự kiện ---------- */
let editing = null;
async function loadEventsPage() {
  await loadEvents();
  $("ev-body").replaceChildren(...(events.length ? events.map((e) => el("tr", {},
    el("td", {}, el("div", { class: "strong", text: e.name }), el("div", { class: "muted small", text: `/${e.slug} · ${KINDS[e.kind] || ""}` })),
    el("td", {}, tag(e.is_active ? "Đang mở" : "Đã đóng", e.is_active ? "ok" : "off"), e.landing ? " " : null, e.landing ? tag("Trang chủ", "lime") : null),
    el("td", { class: "num", text: n(e.photos) }), el("td", { class: "num", text: n(e.runners) }),
    el("td", { text: e.needs_code ? "Có mã" : "Công khai" }),
    el("td", { class: "actions" },
      el("button", { type: "button", class: "btn ghost sm", text: "Sửa", onclick: () => openEvent(e) }),
      el("button", { type: "button", class: "btn ghost sm", text: e.is_active ? "Đóng" : "Mở", onclick: (x) => toggleEvent(e, x.currentTarget) }))))
    : [el("tr", {}, el("td", { class: "empty-row", colspan: 6, text: "Chưa có sự kiện." }))]));
}

async function toggleEvent(e, button) {
  if (e.is_active && !confirmText(`Đóng "${e.name}"? Người dùng sẽ không tìm ảnh, đăng nhập VĐV hay phát áo được nữa.`)) return;
  await busy(button, async () => {
    await api(`/events/${enc(e.slug)}`, { method: "PATCH", json: { is_active: !e.is_active } });
    toast(e.is_active ? "Đã đóng sự kiện." : "Đã mở sự kiện.");
    await loadEventsPage();
  });
}

/* Hỏi xác nhận bằng hộp thoại của trình duyệt cho thao tác ảnh hưởng người dùng. */
function confirmText(text) {
  return window.confirm(text);
}

/* Thao tác huỷ / xoá với một VĐV: hỏi 2 lần, lần 2 nhắc lại đúng BIB và tên. */
function confirmTwice(r, what, text) {
  return confirmText(text) &&
    confirmText(`XÁC NHẬN LẦN 2: chắc chắn ${what} cho BIB ${r.bib} - ${r.full_name}?`);
}

function openEvent(e) {
  editing = e || null;
  $("ev-title").textContent = e ? `Sửa: ${e.name}` : "Tạo sự kiện";
  $("ev-name").value = e ? e.name : "";
  $("ev-slug").value = e ? e.slug : "";
  $("ev-slug").disabled = Boolean(e);
  $("ev-kind").value = e ? e.kind : "run";
  $("ev-kind").disabled = Boolean(e);
  $("ev-source").value = e ? e.source_dir : "";
  $("ev-source").disabled = Boolean(e);
  $("ev-code").value = "";
  $("ev-code-hint").textContent = e ? (e.needs_code ? "(đang có mã; nhập để đổi)" : "(đang công khai; nhập để đặt mã)") : "(bỏ trống = công khai)";
  $("ev-active").checked = e ? e.is_active : true;
  $("ev-active").closest("label").hidden = !e;
  $("ev-bib").checked = e ? e.bib_enabled : true;
  $("ev-original").checked = e ? e.allow_original : false;
  $("ev-clear").checked = false;
  $("ev-clear-wrap").hidden = !(e && e.needs_code);
  $("ev-dialog").showModal();
}
$("ev-new").onclick = () => openEvent(null);
$("ev-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const code = $("ev-code").value;
    if (editing) {
      const body = { name: $("ev-name").value, is_active: $("ev-active").checked, bib_enabled: $("ev-bib").checked,
        allow_original: $("ev-original").checked };
      if (code) body.access_code = code;
      else if ($("ev-clear").checked) body.access_code = "";
      await api(`/events/${enc(editing.slug)}`, { method: "PATCH", json: body });
      toast("Đã lưu sự kiện.");
    } else {
      const created = await api("/events", { json: { slug: $("ev-slug").value.trim(), name: $("ev-name").value,
        kind: $("ev-kind").value, source_dir: $("ev-source").value, bib_enabled: $("ev-bib").checked,
        allow_original: $("ev-original").checked, access_code: code } });
      slug = created.slug;
      store("admin:event", slug);
      toast("Đã tạo sự kiện.");
    }
    $("ev-dialog").close();
    await loadEventsPage();
  });
};

/* ---------- Quầy phát áo: mở/đóng nhận racekit ---------- */
function staffLink() {
  return `/staff?e=${enc(slug)}`;
}
/** Trang nhân viên nằm cùng tên miền quản trị (run-dashboard), không ở tên miền công khai. */
const staffUrl = () => location.origin + staffLink();
/** Trang người dùng nằm ở tên miền công khai (PUBLIC_URL), không phải tên miền quản trị. */
function publicUrl(path) {
  const base = (enter.system && enter.system.public_url) || location.origin;
  return base + path;
}
async function loadTerms() {
  if (!slug) return;
  const t = await api(evPath("/terms"));
  pickupOpen = t.pickup_open;
  $("code-state").textContent = !t.secret_key ? "Thiếu SECRET_KEY" : t.pickup_open ? "Đang mở" : "Đang đóng";
  $("code-state").className = "tag " + (t.pickup_open ? "ok" : "warn");
  $("code-warn").hidden = Boolean(t.text) || t.pickup_open;
  $("pickup-toggle").textContent = t.pickup_open ? "Đóng nhận racekit" : "Mở nhận racekit";
  $("pickup-toggle").className = "btn " + (t.pickup_open ? "ghost" : "primary");
  $("code-link").textContent = staffUrl();
  $("code-link").href = staffUrl();
}
/* ---------- Đơn miễn trừ trách nhiệm (chỉ Quản trị viên) ---------- */
async function loadWaiver() {
  if (!slug) return;
  const [t, data] = await Promise.all([api(evPath("/terms")), api("/overview")]);
  events = data.events;
  const e = ev();
  $("terms-text").value = t.text || "";
  $("terms-updated").textContent = t.updated_at ? `Cập nhật ${when(t.updated_at)}` : "Chưa có nội dung";
  $("wv-accepted").textContent = n(e ? e.terms_accepted : 0);
  $("wv-total").textContent = n(e ? e.runners : 0);
  setBar("wv-bar", e ? e.terms_accepted : 0, e && e.has_terms ? e.runners : 0);
}
$("terms-form").onsubmit = (e) => {
  e.preventDefault();
  if (!$("terms-text").value.trim()) { toast("Nội dung đơn miễn trừ đang trống.", true); return; }
  if (!confirmText("Lưu đơn miễn trừ trách nhiệm? Mọi VĐV đã xác nhận bản cũ sẽ phải xác nhận lại.")) return;
  busy(e.submitter, async () => {
    await api(evPath("/terms"), { method: "PUT", json: { text: $("terms-text").value } });
    toast("Đã lưu đơn miễn trừ trách nhiệm.");
    await loadWaiver();
  });
};

/* ---------- Email (SMTP) (chỉ Quản trị viên) ---------- */
async function loadSmtp() {
  const c = await api("/smtp");
  $("smtp-host").value = c.host || "";
  $("smtp-port").value = c.port || 587;
  $("smtp-ssl").checked = Boolean(c.ssl);
  $("smtp-user").value = c.user || "";
  $("smtp-pass").value = "";
  $("smtp-pass-hint").textContent = c.has_password ? "(đã lưu; để trống nếu không đổi)" : "(chưa có)";
  $("smtp-from").value = c.from || "";
  $("smtp-name").value = c.from_name || "";
  $("smtp-reply").value = c.reply_to || "";
  const ready = c.host && c.from;
  $("smtp-state").textContent = ready ? (c.source === "env" ? "Đang dùng cấu hình trong .env" : "Đã cấu hình") : "Chưa cấu hình";
  $("smtp-state").className = "tag " + (ready ? "ok" : "warn");
  $("smtp-result").hidden = true;
}
$("smtp-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const password = $("smtp-pass").value;
    await api("/smtp", { method: "PUT", json: {
      host: $("smtp-host").value.trim(), port: Number($("smtp-port").value) || 587, ssl: $("smtp-ssl").checked,
      user: $("smtp-user").value.trim(), password, keep_password: !password,
      from: $("smtp-from").value.trim(), from_name: $("smtp-name").value.trim(), reply_to: $("smtp-reply").value.trim() } });
    toast("Đã lưu cấu hình SMTP.");
    await loadSmtp();
  });
};
$("smtp-port").onchange = () => {
  if ($("smtp-port").value === "465") $("smtp-ssl").checked = true;
  if ($("smtp-port").value === "587") $("smtp-ssl").checked = false;
};
/* ---------- Mẫu email báo số BIB (chỉ Quản trị viên) ---------- */
let tplTimer = 0;
let lastTplBox = null;   // ô (tiêu đề / nội dung) đang soạn gần nhất, để chèn trường vào đúng chỗ con trỏ
async function loadTemplate() {
  const t = await api("/mail-template");
  $("tpl-subject").value = t.subject;
  $("tpl-body").value = t.body;
  $("tpl-state").textContent = t.custom ? "Mẫu đã soạn" : "Mẫu mặc định";
  $("tpl-state").className = "tag " + (t.custom ? "ok" : "");
  $("tpl-fields").replaceChildren(...t.fields.map((f) => {
    const chip = el("button", { type: "button", class: "chip", title: f.label }, `{${f.key}}`);
    chip.onclick = () => insertField(`{${f.key}}`);
    return chip;
  }));
  $("tpl-result").hidden = true;
  await previewTemplate();
}
function insertField(text) {
  const box = lastTplBox || $("tpl-body");
  const start = box.selectionStart ?? box.value.length;
  box.setRangeText(text, start, box.selectionEnd ?? start, "end");
  box.focus();
  schedulePreview();
}
async function previewTemplate() {
  try {
    const p = await api("/mail-template/preview", { json: { subject: $("tpl-subject").value, body: $("tpl-body").value } });
    $("tpl-p-subject").textContent = p.subject;
    $("tpl-p-body").textContent = p.body;
    $("tpl-error").hidden = true;
  } catch (error) {
    $("tpl-error").textContent = error.message;
    $("tpl-error").hidden = false;
  }
}
function schedulePreview() {
  clearTimeout(tplTimer);
  tplTimer = setTimeout(previewTemplate, 400);
}
for (const id of ["tpl-subject", "tpl-body"]) $(id).addEventListener("focus", () => { lastTplBox = $(id); });
$("tpl-subject").oninput = schedulePreview;
$("tpl-body").oninput = schedulePreview;
$("tpl-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    await api("/mail-template", { method: "PUT", json: { subject: $("tpl-subject").value, body: $("tpl-body").value } });
    toast("Đã lưu mẫu email.");
    await loadTemplate();
  });
};
$("tpl-reset").onclick = (e) => {
  busy(e.currentTarget, async () => {
    await api("/mail-template", { method: "DELETE" });
    toast("Đã khôi phục mẫu mặc định.");
    await loadTemplate();
  });
};
$("tpl-test").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const box = $("tpl-result");
    const to = $("tpl-to").value.trim();
    try {
      await api("/mail-template/test", { json: { to, subject: $("tpl-subject").value, body: $("tpl-body").value } });
      box.className = "result-box";
      box.textContent = `Đã gửi mẫu thử tới ${to}. Kiểm tra hộp thư (cả mục Spam).`;
    } catch (error) {
      box.className = "result-box err";
      box.textContent = error.message;
    }
    box.hidden = false;
  });
};

/* ---------- Gửi email thẻ pass cho VĐV (chạy nền trên máy chủ) ---------- */
let msTimer = 0;
async function loadSendStatus() {
  clearTimeout(msTimer);
  if (!slug) return;
  const s = await api(evPath("/emails"));
  $("ms-with").textContent = n(s.with_email);
  $("ms-sent").textContent = n(s.sent);
  $("ms-unsent").textContent = n(s.unsent);
  const job = s.job;
  const running = Boolean(job && job.running);
  $("ms-send").hidden = running;
  $("ms-send").disabled = s.unsent === 0;
  $("ms-send").textContent = s.unsent ? `Gửi cho ${n(s.unsent)} VĐV chưa nhận email` : "Đã gửi cho tất cả VĐV có email";
  $("ms-stop").hidden = !running;
  $("ms-progress").hidden = !job;
  $("ms-error").hidden = !(job && job.error);
  $("ms-state").textContent = running ? "Đang gửi" : job ? (job.stopped ? "Đã dừng" : "Đã xong") : "";
  $("ms-state").className = "tag " + (running ? "warn" : job ? "ok" : "");
  if (job) {
    setBar("ms-bar", job.sent, job.total);
    const failed = job.failed.length ? ` · lỗi ${job.failed.length}: ${job.failed.slice(0, 3).join("; ")}` : "";
    $("ms-progress-text").textContent = `${n(job.sent)} / ${n(job.total)} email · bắt đầu ${when(job.started_at)} bởi ${job.by}${failed}`;
    $("ms-error").textContent = job.error || "";
  }
  if (running && view === "smtp") msTimer = setTimeout(() => loadSendStatus().catch(() => {}), 2000);
}
$("ms-send").onclick = (e) => {
  const count = $("ms-unsent").textContent;
  if (!confirmText(`Gửi email thẻ pass cho ${count} VĐV chưa nhận email? Email sẽ được gửi thật, mỗi email cách nhau 1 giây.`)) return;
  busy(e.currentTarget, async () => {
    await api(evPath("/emails/send"), { json: { resend: false } });
    toast("Đã bắt đầu gửi email.");
    await loadSendStatus();
  });
};
$("ms-stop").onclick = (e) => {
  busy(e.currentTarget, async () => {
    await api(evPath("/emails/stop"), { json: {} });
    toast("Đang dừng sau email hiện tại.");
    setTimeout(() => loadSendStatus().catch(() => {}), 1500);
  });
};

$("smtp-test").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const box = $("smtp-result");
    try {
      await api("/smtp/test", { json: { to: $("smtp-to").value.trim() } });
      box.className = "result-box";
      box.textContent = `Đã gửi email thử tới ${$("smtp-to").value.trim()}. Kiểm tra hộp thư (cả mục Spam).`;
    } catch (error) {
      box.className = "result-box err";
      box.textContent = error.message;
    }
    box.hidden = false;
  });
};
let pickupOpen = false;
$("pickup-toggle").onclick = (e) => {
  busy(e.currentTarget, async () => {
    await api(evPath("/pickup"), { method: "PUT", json: { open: !pickupOpen } });
    toast(pickupOpen ? "Đã đóng nhận racekit." : "Đã mở nhận racekit.");
    await loadTerms();
  });
};
$("pickup-accounts").onclick = () => go("admins");

/* ---------- Giới hạn vị trí trang quầy ---------- */
function showGeo(g) {
  $("geo-on").checked = g.on;
  $("geo-lat").value = g.lat ?? "";
  $("geo-lng").value = g.lng ?? "";
  $("geo-radius").value = g.radius_m / 1000;
  $("geo-state").textContent = g.on ? `Đang bật · ${g.radius_m / 1000} km` : "Đang tắt";
  $("geo-state").className = "tag " + (g.on ? "ok" : "warn");
  geoMapLink();
}
function geoMapLink() {
  const lat = parseFloat($("geo-lat").value), lng = parseFloat($("geo-lng").value);
  const ok = Number.isFinite(lat) && Number.isFinite(lng);
  $("geo-map").hidden = !ok;
  if (ok) $("geo-map").href = `https://www.google.com/maps?q=${lat},${lng}`;
}
async function loadGeo() {
  if (!slug) return;
  showGeo(await api(evPath("/geo")));
}
// dán "vĩ độ, kinh độ" copy từ Google Maps vào ô vĩ độ thì tự tách
$("geo-lat").addEventListener("input", () => {
  const parts = $("geo-lat").value.split(",").map((s) => s.trim());
  if (parts.length === 2 && parts[1]) { $("geo-lat").value = parts[0]; $("geo-lng").value = parts[1]; }
  geoMapLink();
});
$("geo-lng").addEventListener("input", geoMapLink);
$("geo-here").onclick = (e) => {
  if (!navigator.geolocation) { toast("Trình duyệt này không lấy được vị trí.", true); return; }
  const button = e.currentTarget;
  button.disabled = true;
  navigator.geolocation.getCurrentPosition((p) => {
    button.disabled = false;
    $("geo-lat").value = p.coords.latitude.toFixed(6);
    $("geo-lng").value = p.coords.longitude.toFixed(6);
    geoMapLink();
    toast(`Đã lấy vị trí máy này (sai số khoảng ${Math.round(p.coords.accuracy)} m). Bấm Lưu để áp dụng.`);
  }, (error) => {
    button.disabled = false;
    toast(error.code === 1 ? "Chưa cho phép truy cập vị trí trên trình duyệt này." : "Không lấy được vị trí.", true);
  }, { enableHighAccuracy: true, timeout: 20000 });
};
$("geo-form").onsubmit = (e) => {
  e.preventDefault();
  const num = (id) => ($(id).value.trim() === "" ? null : Number($(id).value));
  const body = { on: $("geo-on").checked, lat: num("geo-lat"), lng: num("geo-lng"),
                 radius_m: Math.round(Number($("geo-radius").value) * 1000) };
  if (body.on && !confirmText(`Bật giới hạn vị trí ${body.radius_m / 1000} km? Máy quầy ở ngoài bán kính hoặc không cho phép vị trí sẽ không quét được.`)) return;
  busy(e.submitter || e.currentTarget.querySelector(".btn.primary"), async () => {
    showGeo(await api(evPath("/geo"), { method: "PUT", json: body }));
    toast(body.on ? "Đã bật giới hạn vị trí quầy." : "Đã lưu (giới hạn vị trí đang tắt).");
  });
};

/* ---------- Tài khoản admin ---------- */
let pwTarget = null;
async function loadRoles() {
  const data = await api("/roles");
  roles = data.roles;
  catalog = data.permissions;
  const keep = $("ad-role").value;
  $("ad-role").replaceChildren(...roles.map((r) => el("option", { value: r.id, text: r.name })));
  const viewer = roles.find((r) => r.name === "Chỉ xem");
  $("ad-role").value = roles.some((r) => String(r.id) === keep) ? keep : String((viewer || roles[roles.length - 1]).id);
}

function rolePicker(a) {
  const select = el("select", { class: "role-pick", "aria-label": `Vai trò của ${a.username}` },
    ...roles.map((r) => el("option", { value: r.id, text: r.name })));
  select.value = String(a.role_id);
  select.onchange = () => busy(select, async () => {
    const role = roles.find((r) => String(r.id) === select.value);
    try {
      await api(`/admins/${a.id}`, { method: "PATCH", json: { role_id: Number(select.value) } });
      toast(`Đã đổi vai trò của ${a.username} thành ${role.name}.`);
      if (a.id === me.id) { me = await api("/me"); applyPermissions(); if (!canView(view)) go("overview"); }
    } finally {
      if (canView("admins")) await loadAdmins();
    }
  });
  return select;
}

async function loadAdmins() {
  const [list] = await Promise.all([api("/admins"), loadRoles()]);
  $("ad-body").replaceChildren(...list.map((a) => el("tr", {},
    el("td", { class: "strong", text: a.username + (me && a.id === me.id ? " (bạn)" : "") }),
    el("td", { text: a.full_name || "—" }),
    el("td", {}, rolePicker(a)),
    el("td", {}, a.pending_setup ? tag("Chờ đặt mật khẩu", "warn")
      : tag(a.is_active ? "Hoạt động" : "Đã khoá", a.is_active ? "ok" : "err")),
    el("td", { class: "muted", text: when(a.last_login_at) || "chưa đăng nhập" }),
    el("td", { class: "actions" },
      el("button", { type: "button", class: "btn ghost sm", text: "Đặt mật khẩu", onclick: () => openPassword(a) }),
      me && a.id === me.id ? null : el("button", { type: "button", class: a.is_active ? "btn danger sm" : "btn ghost sm",
        text: a.is_active ? "Khoá" : "Mở khoá", onclick: (x) => toggleAdmin(a, x.currentTarget) })))));
}
async function toggleAdmin(a, button) {
  if (a.is_active && !confirmText(`Khoá tài khoản "${a.username}"? Tài khoản này bị đăng xuất ngay.`)) return;
  await busy(button, async () => {
    await api(`/admins/${a.id}`, { method: "PATCH", json: { is_active: !a.is_active } });
    toast(a.is_active ? "Đã khoá tài khoản." : "Đã mở khoá tài khoản.");
    await loadAdmins();
  });
}
$("ad-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    await api("/admins", { json: { username: $("ad-user").value.trim(), full_name: $("ad-name").value,
      password: $("ad-pass").value, role_id: Number($("ad-role").value) } });
    $("ad-user").value = $("ad-name").value = $("ad-pass").value = "";
    toast("Đã tạo tài khoản.");
    await loadAdmins();
  });
};
function openPassword(a) {
  pwTarget = a;
  $("pw-title").textContent = a.id === me.id ? "Đổi mật khẩu của bạn" : `Đặt mật khẩu cho ${a.username}`;
  $("pw-form").reset();
  $("pw-dialog").showModal();
}
$("change-pass").onclick = () => { $("user-pop").hidden = true; openPassword(me); };
$("pw-form").onsubmit = (e) => {
  e.preventDefault();
  if ($("pw-new").value !== $("pw-again").value) { toast("Hai lần nhập mật khẩu không khớp.", true); return; }
  busy(e.submitter, async () => {
    await api(`/admins/${pwTarget.id}`, { method: "PATCH", json: { password: $("pw-new").value } });
    $("pw-dialog").close();
    toast(pwTarget.id === me.id ? "Đã đổi mật khẩu." : `Đã đặt mật khẩu mới cho ${pwTarget.username}; tài khoản đó phải đăng nhập lại.`);
    if (view === "admins") await loadAdmins();
  });
};

/* ---------- Nhật ký ---------- */
function logParams() {
  return new URLSearchParams({ q: $("lg-q").value.trim(), username: $("lg-user").value,
    since: $("lg-since").value, until: $("lg-until").value });
}
async function loadLogs() {
  const params = logParams();
  params.set("page", lg.page);
  const data = await api(`/logs?${params}`);
  lg.pages = data.pages;
  const keep = $("lg-user").value;
  $("lg-user").replaceChildren(el("option", { value: "", text: "Mọi tài khoản" }),
    ...data.usernames.map((u) => el("option", { value: u, text: u })));
  $("lg-user").value = keep;
  $("lg-body").replaceChildren(...(data.results.length ? data.results.map((r) => el("tr", {},
    el("td", { class: "muted", text: when(r.at) }), el("td", { class: "strong", text: r.username }),
    el("td", { text: r.action }), el("td", { class: "muted wrap", text: r.detail })))
    : [el("tr", {}, el("td", { class: "empty-row", colspan: 4, text: "Không có thao tác nào khớp bộ lọc." }))]));
  $("lg-total").textContent = `${n(data.total)} dòng`;
  $("lg-page").textContent = `Trang ${data.page}/${data.pages}`;
  $("lg-prev").disabled = data.page <= 1;
  $("lg-next").disabled = data.page >= data.pages;
}
$("lg-filter").onsubmit = (e) => { e.preventDefault(); lg.page = 1; busy(e.submitter, loadLogs); };
$("lg-prev").onclick = () => { lg.page = Math.max(1, lg.page - 1); busy(null, loadLogs); };
$("lg-next").onclick = () => { lg.page = Math.min(lg.pages, lg.page + 1); busy(null, loadLogs); };
$("lg-export").onclick = (e) => busy(e.currentTarget, () => download(`/logs.csv?${logParams()}`, "nhat-ky.csv"));

/* ---------- Huy chương: VĐV có huy chương và tình trạng phát ở vạch đích ---------- */
const md = { page: 1, pages: 1, q: "", status: "given", distance: "" };
const mdParams = () => new URLSearchParams({ q: md.q, status: md.status, distance: md.distance });
const mdEmpty = (cols, text) => el("tr", {}, el("td", { class: "empty-row", colspan: cols, text }));

async function loadMedals() {
  if (!slug) return;
  const params = mdParams();
  params.set("page", md.page);
  const data = await api(evPath(`/medals?${params}`));
  if (view !== "medals") return;
  md.pages = data.pages;
  $("md-given").textContent = n(data.given);
  setBar("md-given-bar", data.given, data.eligible);
  $("md-given-sub").textContent = `${pct(data.given, data.eligible)}% · còn ${n(data.pending)}`;
  $("md-pending").textContent = n(data.pending);
  $("md-eligible").textContent = n(data.eligible);
  $("md-dist").replaceChildren(...(data.by_distance.length ? data.by_distance.map((d) => {
    const bar = el("div", { class: "bar lime" }, el("i"));
    bar.firstChild.style.width = pct(d.given, d.eligible) + "%";
    return el("tr", {}, el("td", { class: "strong", text: d.distance || "—" }), el("td", { class: "num", text: n(d.eligible) }),
      el("td", { class: "num", text: n(d.given) }), el("td", { class: "num", text: n(d.eligible - d.given) }), el("td", {}, bar));
  }) : [mdEmpty(5, "Chưa có VĐV đăng ký có huy chương")]));
  const keep = md.distance;
  $("md-distance").replaceChildren(el("option", { value: "", text: "Mọi cự ly" }),
    ...data.by_distance.filter((d) => d.distance).map((d) => el("option", { value: d.distance, text: d.distance })));
  $("md-distance").value = keep;
  $("md-body").replaceChildren(...(data.results.length ? data.results.map((r) => el("tr", {},
    el("td", { class: "bib", text: r.bib }),
    el("td", {}, el("div", { class: "strong", text: r.full_name }), r.bib_name ? el("div", { class: "muted small", text: r.bib_name }) : null),
    el("td", { text: r.distance || "—" }),
    el("td", {}, r.given_at ? tag("Đã nhận", "ok") : tag("Chưa", "off")),
    el("td", { class: "muted", text: when(r.given_at) || "—" }),
    el("td", { text: r.given_by || "—" }),
    el("td", {}, r.certificate ? tag("Có", "ok") : tag("Chưa", "off"))))
    : [mdEmpty(7, md.status === "given" ? "Chưa phát huy chương cho VĐV nào." : "Không có VĐV phù hợp.")]));
  $("md-total").textContent = `${n(data.total)} VĐV`;
  $("md-page").textContent = `${data.page} / ${data.pages}`;
  $("md-prev").disabled = data.page <= 1;
  $("md-next").disabled = data.page >= data.pages;
}
$("md-filter").onsubmit = (e) => {
  e.preventDefault();
  Object.assign(md, { q: $("md-q").value.trim(), status: $("md-status").value, distance: $("md-distance").value, page: 1 });
  busy(e.submitter, loadMedals);
};
$("md-status").onchange = $("md-distance").onchange = () => $("md-filter").requestSubmit();
$("md-prev").onclick = () => { md.page -= 1; busy(null, loadMedals); };
$("md-next").onclick = () => { md.page += 1; busy(null, loadMedals); };
$("md-export").onclick = (e) => busy(e.currentTarget, () => download(evPath(`/medals.csv?${mdParams()}`), `huy-chuong-${slug}.csv`));

/* ---------- Landing & chức năng ---------- */
async function loadFeatures() {
  if (!slug) return;
  const data = await api(evPath("/features"));
  const e = ev();
  $("ft-open").href = publicUrl(e && e.landing ? "/" : `/?e=${enc(slug)}`);
  for (const [box, group] of [["ft-function", "function"], ["ft-landing", "landing"]]) {
    $(box).replaceChildren(...data.catalog.filter((f) => f.group === group).map((f) => {
      const input = el("input", { type: "checkbox", role: "switch", "aria-label": f.name });
      input.checked = data.values[f.key];
      input.onchange = () => toggleFeature(f, input);
      return el("label", { class: "toggle" },
        el("b", {}, f.name, " ", tag(input.checked ? "Đang bật" : "Đang tắt", input.checked ? "ok" : "off")),
        el("small", { text: f.description }),
        el("span", { class: "switch" }, input, el("i")));
    }));
  }
}
async function toggleFeature(f, input) {
  const on = input.checked;
  if (!on && f.group === "function" && !confirmText(`Tạm đóng "${f.name}"? Người dùng sẽ không thấy và không dùng được chức năng này cho tới khi bật lại.`)) {
    input.checked = true;
    return;
  }
  await busy(input, async () => {
    try {
      await api(evPath("/features"), { method: "PUT", json: { [f.key]: on } });
      toast(`${on ? "Đã bật" : "Đã tắt"} ${f.name}.`);
    } finally {
      await loadFeatures();
    }
  });
}

/* ---------- Phân quyền (ma trận) ---------- */
async function loadMatrix() {
  await loadRoles();
  matrix = Object.fromEntries(roles.map((r) => [r.id, new Set(r.permissions)]));
  renderMatrix();
}
function matrixDirty() {
  return roles.some((r) => !r.is_system && (matrix[r.id].size !== r.permissions.length
    || r.permissions.some((p) => !matrix[r.id].has(p))));
}
function renderMatrix() {
  $("rl-head").replaceChildren(el("tr", {}, el("th", { text: "Quyền" }), ...roles.map((r) => el("th", {},
    el("span", { class: "role-name", text: r.name }),
    el("span", { class: "role-meta", text: `${n(r.members)} người dùng` }),
    r.is_system ? tag("Hệ thống", "lime") : el("button", { type: "button", class: "btn ghost sm", text: "Sửa", onclick: () => openRole(r) })))));
  const rows = [];
  let group = "";
  for (const p of catalog) {
    if (p.group !== group) {
      group = p.group;
      rows.push(el("tr", { class: "group-row" }, el("td", { colspan: roles.length + 1, text: group })));
    }
    rows.push(el("tr", {}, el("td", { text: p.name }), ...roles.map((r) => {
      const box = el("input", { type: "checkbox", "aria-label": `${r.name}: ${p.name}` });
      box.checked = matrix[r.id].has(p.key);
      box.disabled = r.is_system;
      const cell = el("td", {}, box);
      cell.classList.toggle("changed", !r.is_system && box.checked !== r.permissions.includes(p.key));
      box.onchange = () => {
        if (box.checked) matrix[r.id].add(p.key); else matrix[r.id].delete(p.key);
        cell.classList.toggle("changed", box.checked !== r.permissions.includes(p.key));
        $("rl-save").disabled = !matrixDirty();
      };
      return cell;
    })));
  }
  $("rl-body").replaceChildren(...rows);
  $("rl-save").disabled = !matrixDirty();
}
$("rl-save").onclick = (e) => busy(e.currentTarget, async () => {
  const changed = roles.filter((r) => !r.is_system && (matrix[r.id].size !== r.permissions.length
    || r.permissions.some((p) => !matrix[r.id].has(p))));
  try {
    for (const r of changed) {
      await api(`/roles/${r.id}`, { method: "PUT", json: { name: r.name, description: r.description, permissions: [...matrix[r.id]] } });
    }
    toast(`Đã lưu quyền của ${changed.length} vai trò.`);
  } finally {
    me = await api("/me");
    applyPermissions();
    if (canView("roles")) await loadMatrix(); else go("overview");
  }
});

let roleEditing = null;
function openRole(r) {
  roleEditing = r || null;
  $("rl-title").textContent = r ? `Sửa vai trò: ${r.name}` : "Thêm vai trò";
  $("rl-name").value = r ? r.name : "";
  $("rl-desc").value = r ? r.description : "";
  $("rl-delete").hidden = !r;
  $("rl-dialog").showModal();
}
$("rl-new").onclick = () => openRole(null);
$("rl-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const body = { name: $("rl-name").value.trim(), description: $("rl-desc").value.trim() };
    if (roleEditing) {
      await api(`/roles/${roleEditing.id}`, { method: "PUT", json: { ...body, permissions: [...matrix[roleEditing.id]] } });
      toast("Đã lưu vai trò.");
    } else {
      await api("/roles", { json: { ...body, permissions: [] } });
      toast("Đã thêm vai trò. Tick quyền cho vai trò trong ma trận rồi bấm Lưu.");
    }
    $("rl-dialog").close();
    await loadMatrix();
  });
};
$("rl-delete").onclick = (e) => {
  if (!roleEditing || !confirmText(`Xoá vai trò "${roleEditing.name}"?`)) return;
  busy(e.currentTarget, async () => {
    await api(`/roles/${roleEditing.id}`, { method: "DELETE" });
    $("rl-dialog").close();
    toast("Đã xoá vai trò.");
    await loadMatrix();
  });
};

const LOADERS = {
  overview: loadOverview,
  pickup: async (quiet) => { await loadPickupCounts(); if (!quiet && !pickupCurrent) $("pk-result").hidden = true; },
  medals: loadMedals, runners: loadRunners, photos: loadPhotos, survey: loadSurvey, certs: async () => { cr.picked.clear(); await Promise.all([loadCerts(), loadProofs(), loadCertMail(), loadCertRunners()]); }, events: loadEventsPage, terms: () => Promise.all([loadTerms(), loadGeo()]),
  admins: loadAdmins, roles: loadMatrix, waiver: loadWaiver, smtp: async () => { await loadSmtp(); await loadTemplate(); await loadSendStatus(); }, landing: loadFeatures, logs: async () => { lg.page = 1; await loadLogs(); },
  import: async () => { $("im-result").hidden = true; },
};

/* ---------- Đặt mật khẩu lần đầu (link #setup=<mã> do manage.py add-admin --link tạo) ---------- */
let setupToken = "";
for (const b of document.querySelectorAll("[data-eye]")) {
  b.onclick = () => { const i = $(b.dataset.eye); i.type = i.type === "password" ? "text" : "password"; };
}
$("setup-form").onsubmit = async (e) => {
  e.preventDefault();
  $("setup-error").textContent = "";
  if ($("setup-pass").value !== $("setup-again").value) { $("setup-error").textContent = "Hai lần nhập không khớp."; return; }
  const button = $("setup-form").querySelector("button:not([type])");
  button.disabled = true;
  try {
    const data = await api("/setup", { json: { token: setupToken, password: $("setup-pass").value } });
    session = data.session;
    store("admin:session", session, true);
    $("setup-form").reset();
    $("setup-form").hidden = true;
    $("login-form").hidden = false;
    history.replaceState(null, "", "/admin");
    toast("Đã đặt mật khẩu. Chào mừng bạn!");
    await enter(data.admin);
  } catch (error) {
    $("setup-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

/* ---------- Khởi động ---------- */
(async () => {
  const setup = /^#setup=([\w-]{10,64})$/.exec(location.hash);
  if (setup) {
    setupToken = setup[1];
    history.replaceState(null, "", "/admin");   // không để mã trong thanh địa chỉ / lịch sử
    $("login-form").hidden = true;
    $("setup-form").hidden = false;
    $("login-screen").hidden = false;
    $("app").hidden = true;
    setTimeout(() => $("setup-pass").focus(), 50);
    return;
  }
  session = stored("admin:session");
  if (!session) { showLogin(); return; }
  try {
    await enter(await api("/me"));
  } catch {
    signOut(false);
  }
})();
