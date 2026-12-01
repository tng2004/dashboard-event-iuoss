"use strict";
/* Trang quản trị. Phiên đăng nhập gửi qua header X-Admin-Session; nội dung chèn bằng DOM API (CSP). */

const $ = (id) => document.getElementById(id);
const VIEWS = {
  overview: ["Vận hành", "Tổng quan"], pickup: ["Vận hành", "Phát áo"],
  runners: ["Dữ liệu", "Vận động viên"], import: ["Dữ liệu", "Nhập dữ liệu"], photos: ["Dữ liệu", "Ảnh & chứng nhận"],
  events: ["Hệ thống", "Sự kiện"], landing: ["Hệ thống", "Landing & chức năng"],
  terms: ["Hệ thống", "Quầy phát áo"], waiver: ["Hệ thống", "Miễn trừ trách nhiệm"], smtp: ["Hệ thống", "Email (SMTP)"],
  admins: ["Người dùng", "Người dùng"], roles: ["Người dùng", "Phân quyền"], logs: ["Người dùng", "Nhật ký thao tác"],
};
/* Quyền cần để mở từng trang (có một trong các quyền là đủ); không có trong danh sách thì ai cũng mở được. */
const VIEW_PERMS = {
  pickup: ["pickup"], runners: ["runners.view"], import: ["runners.import"], photos: ["certs"],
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
  for (const b of document.querySelectorAll('[data-goto="pickup"]')) b.hidden = !can("pickup");
  for (const b of document.querySelectorAll('[data-goto="events"]')) b.hidden = !can("events");
}

/* ---------- Khung ---------- */
async function loadEvents() {
  const data = await api("/overview");
  events = data.events;
  enter.system = data.system;
  const select = $("event-select");
  const keep = slug || stored("admin:event");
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
  if (!confirmText(`Huỷ xác nhận đã phát đồ cho BIB ${r.bib} - ${r.full_name}?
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
  $("rd-pickup").textContent = r.shirt_received_at ? "Huỷ đã nhận áo" : "Đánh dấu đã nhận áo";
  $("rd-cert").hidden = !r.certificate;
}

async function openRunner(r) {
  fillRunner(r);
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
      distance: $("rd-distance").value, shirt_size: $("rd-size").value };
    fillRunner(await api(evPath(`/runners/${enc(rn.current.bib)}`), { method: "PATCH", json: body }));
    toast("Đã lưu thông tin VĐV.");
    $("rn-dialog").close();
    await loadRunners();
  });
};
$("rd-pickup").onclick = (e) => {
  const r = rn.current;
  if (r.shirt_received_at && !confirmText(`Huỷ đánh dấu đã nhận áo cho BIB ${r.bib} - ${r.full_name}?
VĐV sẽ được tính là CHƯA nhận Race Kit.`)) return;
  rdPickup(e.currentTarget);
};
const rdPickup = (button) => busy(button, async () => {
  const received = !rn.current.shirt_received_at;
  fillRunner(await api(evPath(`/runners/${enc(rn.current.bib)}/pickup?received=${received}`), { json: {} }));
  toast(received ? "Đã đánh dấu nhận áo." : "Đã huỷ đánh dấu nhận áo.");
  await loadRunners();
});
$("rd-cert").onclick = (e) => busy(e.currentTarget, () =>
  download(evPath(`/runners/${enc(rn.current.bib)}/certificate`), `chung-nhan-${rn.current.bib}`));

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

/* ---------- Ảnh & chứng nhận ---------- */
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
  $("ph-source").textContent = e.source_dir;
  $("ph-cmd").textContent = indexCommand(" --watch");
  const errors = await api(evPath("/errors"));
  $("ph-err-body").replaceChildren(...(errors.length ? errors.map((x) => el("tr", {},
    el("td", { class: "strong wrap", text: x.path }), el("td", { class: "muted wrap", text: x.error })))
    : [el("tr", {}, el("td", { class: "empty-row", colspan: 2, text: "Không có ảnh lỗi." }))]));
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Đã chép lệnh."); } catch { toast("Trình duyệt không cho chép, hãy bôi đen và chép tay.", true); }
}
$("ph-copy").onclick = () => copy(indexCommand(" --watch"));
$("ph-retry-copy").onclick = () => copy(indexCommand(" --retry-errors"));

function folderForm(formId, inputId, boxId, path, describe) {
  $(formId).onsubmit = (e) => {
    e.preventDefault();
    busy(e.submitter, async () => {
      const box = $(boxId);
      try {
        const data = await api(evPath(path), { json: { folder: $(inputId).value.trim() } });
        box.className = "result-box";
        box.textContent = describe(data);
        toast("Đã xong.");
      } catch (error) {
        box.className = "result-box err";
        box.textContent = error.message;
      }
      box.hidden = false;
    });
  };
}
folderForm("cert-form", "cert-dir", "cert-result", "/certificates/assign", (s) =>
  `Đã gán ${n(s.assigned)} chứng nhận. Còn ${n(s.no_certificate)} VĐV chưa có.` +
  (s.no_runner.length ? ` Không có VĐV cho: ${s.no_runner.join(", ")}` : ""));
folderForm("exp-form", "exp-dir", "exp-result", "/runner-photos/export", (s) =>
  `Đã chép ${n(s.count)} ảnh vào ${s.folder} (kèm danh-sach.csv).`);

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
  runners: loadRunners, photos: loadPhotos, events: loadEventsPage, terms: () => Promise.all([loadTerms(), loadGeo()]),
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
