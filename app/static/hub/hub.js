"use strict";
/* Dashboard tổng (HUB_HOST, vd. event-dashboard.iuoss.com): đăng nhập một lần, chọn sự kiện để mở dashboard.
   Phiên lưu ở khoá "admin:session" (chung với /admin và /yb-admin trên cùng tên miền). Chèn nội dung bằng DOM API (CSP). */

const $ = (id) => document.getElementById(id);
const KEY = "admin:session";
/* ---------- Ngôn ngữ: tiếng Việt (mặc định) / tiếng Anh, chọn ở nút VI / EN, nhớ trong localStorage.
   Chuỗi gốc tiếng Việt là khoá; lời nhắn từ máy chủ (lỗi, tên sự kiện, vai trò tự đặt) giữ nguyên. ---------- */
const EN = {
  "Tất cả sự kiện": "All events",
  "Tốt nghiệp": "Graduation",
  "Sự kiện khác": "Other events",
  "Mảng sự kiện": "Event areas",
  "Lễ tốt nghiệp & Yearbook": "Graduation & Yearbook",
  "Ảnh kỷ yếu, mã 6 số, ảnh buổi lễ": "Yearbook photos, 6-digit codes, ceremony photos",
  "Trang người dùng": "Public page",
  "Đợt": "Batches",
  "Chứng nhận sự kiện & workshop": "Event & workshop certificates",
  "Dashboard sự kiện — IU": "Event dashboard — IU",
  "Trường Đại học Quốc tế · ĐHQG-HCM": "International University · VNU-HCM",
  "Dashboard sự kiện": "Event dashboard",
  "Đăng nhập một lần để quản lý giải chạy, lễ tốt nghiệp, Yearbook và tuyển sinh.": "Sign in once to manage races, graduation, the Yearbook and admissions.",
  "Tuyển sinh": "Admissions",
  "Tuyển sinh Trường Đại học Quốc tế – Đại học Quốc gia TP. Hồ Chí Minh": "Admissions – International University, VNU-HCM",
  "Mini game chơi game nhận quà · Chatbot Zalo OA": "Play-and-win mini game · Zalo OA chatbot",
  "Quầy đổi quà mini game": "Mini game prize counter",
  "Mở quầy đổi quà": "Open prize counter",
  "Câu hỏi chatbot hôm nay": "Chatbot questions today",
  "Người chơi": "Players",
  "{n} hôm nay": "{n} today",
  "Mã quà đã phát": "Gift codes issued",
  "Đã nhận tại quầy": "Collected at desk",
  "Mini game đang chạy": "Mini game is running",
  "Lỗi kết nối mini game": "Cannot reach the mini game",
  "Chatbot: đang chạy": "Chatbot: running",
  "Chatbot: không chạy": "Chatbot: not running",
  "Chưa đọc được dữ liệu mini game: {error}": "Could not read mini game data: {error}",
  "Trang game": "Game site",
  "Trang tuyển sinh": "Admissions page",
  "Tên đăng nhập": "Username",
  "Mật khẩu": "Password",
  "Ghi nhớ trên máy này": "Remember me on this device",
  "Đăng nhập": "Sign in",
  "Đăng xuất": "Sign out",
  "Làm mới số liệu": "Refresh figures",
  "Chọn sự kiện để mở dashboard quản lý. Có thể quay lại trang này bằng nút \"Tất cả sự kiện\" trong mỗi dashboard.":
    "Choose an event to open its dashboard. The \"Tất cả sự kiện\" (All events) button in each dashboard brings you back here.",
  "Chưa có sự kiện nào bạn được quản lý.": "There are no events you can manage yet.",
  "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.": "Your session has expired, please sign in again.",
  "Có lỗi, vui lòng thử lại.": "Something went wrong, please try again.",
  "Đăng nhập không thành công.": "Sign-in failed.",
  "Đã cập nhật số liệu.": "Figures updated.",
  "Xin chào, {name}": "Hello, {name}",
  "Giải chạy": "Races",
  "Lễ tốt nghiệp": "Graduation",
  "Sự kiện": "Event",
  "Đang mở": "Open",
  "Đã đóng": "Closed",
  "Ảnh buổi lễ Yearbook": "Yearbook ceremony photos",
  "Vận động viên": "Runners",
  "Đã nhận racekit": "Race kits collected",
  "Đã nhận huy chương": "Medals handed out",
  "Chứng nhận": "Certificates",
  "Ảnh đã xử lý": "Photos processed",
  "Khuôn mặt": "Faces",
  "Ảnh lỗi": "Failed photos",
  "Mở dashboard": "Open dashboard",
  "Trang": "Site",
  "Trang người dùng": "Public site",
  "Ảnh kỷ yếu": "Yearbook photos",
  "Sinh viên có ảnh": "Students with photos",
  "Chưa có ảnh": "Without photos",
  "Ảnh buổi lễ": "Ceremony photos",
  "{n} khuôn mặt": "{n} faces",
  "Yearbook đang hoạt động": "Yearbook is running",
  "Lỗi kết nối Yearbook": "Cannot reach Yearbook",
  "Tìm ảnh buổi lễ: đang mở": "Ceremony photo search: open",
  "Tìm ảnh buổi lễ: đã đóng": "Ceremony photo search: closed",
  "Lễ tốt nghiệp & Yearbook 2026": "Graduation & Yearbook 2026",
  "Ảnh kỷ yếu sinh viên, mã 6 số, ảnh buổi lễ": "Student yearbook photos, 6-digit codes, ceremony photos",
  "Chưa đọc được dữ liệu Yearbook: {error}": "Could not read Yearbook data: {error}",
  "Trang Yearbook": "Yearbook site",
  "Đợt chứng nhận": "Certificate batches",
  "Người nhận": "Recipients",
  "Đã tạo": "Generated",
  "Đã gửi email": "Emailed",
  "Workshop · hội thảo · sự kiện": "Workshops · seminars · events",
  "{n} trang tra cứu đang mở": "{n} lookup pages open",
  "Gần đây: {list}": "Recent: {list}",
  "Tạo đợt chứng nhận cho workshop / sự kiện: tải mẫu PDF, nhập danh sách, tạo hàng loạt, tải ZIP, gửi email.":
    "Create certificate batches for workshops and events: upload a PDF template, import a list, generate in bulk, download a ZIP, send emails.",
  "Chứng nhận sự kiện & workshop": "Event & workshop certificates",
  "E-certificate theo mẫu, danh sách tuỳ ý": "Template-based e-certificates, any recipient list",
  "Lễ tốt nghiệp & Yearbook": "Graduation & Yearbook",
  "Sự kiện khác": "Other events",
  // vai trò mặc định (app/permissions.py); vai trò tự đặt giữ nguyên tên
  "Quản trị viên": "Administrator",
  "Điều hành": "Operator",
  "Nhân viên quầy": "Desk staff",
  "Chỉ xem": "Viewer",
  "Yearbook – Quản lý": "Yearbook – Manager",
  "Yearbook – Biên tập ảnh": "Yearbook – Photo editor",
  "Yearbook – Chỉ xem": "Yearbook – Viewer",
};
// ngôn ngữ chung của mọi dashboard: static/shared/ed.js (khoá "ed:lang"); nút VI / EN do ed.js vẽ
const lang = window.ED ? window.ED.lang : "vi";
function t(vi, vars = {}) {
  const text = lang === "en" && EN[vi] ? EN[vi] : vi;
  return text.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
}
let fmt = new Intl.NumberFormat("vi-VN");
const n = (v) => fmt.format(v || 0);
let lastData = null;

/* Chữ cố định trong HTML: phần tử có data-i18n (nội dung) và data-i18n-attr (thuộc tính, vd. "aria-label title"). */
function applyLang() {
  document.documentElement.lang = lang;
  fmt = new Intl.NumberFormat(lang === "en" ? "en-US" : "vi-VN");
  document.title = "Event Dashboard";
  for (const node of document.querySelectorAll("[data-i18n]")) {
    if (!node.dataset.vi) node.dataset.vi = node.textContent.trim();
    node.textContent = t(node.dataset.vi);
  }
  for (const node of document.querySelectorAll("[data-i18n-attr]")) {
    for (const attr of node.dataset.i18nAttr.split(" ")) {
      const key = "vi" + attr.replace(/(^|-)(\w)/g, (m, d, c) => c.toUpperCase());
      if (!(key in node.dataset)) node.dataset[key] = node.getAttribute(attr) || "";
      node.setAttribute(attr, t(node.dataset[key]));
    }
  }
  if (lastData) render(lastData);
}

const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
let session = "";

function stored() {
  try { return sessionStorage.getItem(KEY) || localStorage.getItem(KEY) || ""; } catch { return ""; }
}
function store(value, remember = true) {
  try {
    sessionStorage.removeItem(KEY);
    localStorage.removeItem(KEY);
    if (value) (remember ? localStorage : sessionStorage).setItem(KEY, value);
  } catch { /* chế độ riêng tư */ }
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...children.filter((c) => c != null && c !== false));
  return node;
}
function icon(name, cls = "ico") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", cls);
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function toast(text, isError = false) {
  const t = $("toast");
  t.textContent = text;
  t.className = "toast" + (isError ? " err" : "");
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 4000);
}

async function api(path, options = {}) {
  const headers = { "X-Admin-Session": session };
  let body;
  if (options.json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(options.json); }
  const res = await fetch(`/api/admin${path}`, { method: options.json ? "POST" : options.method || "GET", headers, body });
  if (res.status === 401) {
    store("");
    session = "";
    showLogin();
    throw new Error(t("Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại."));
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("Có lỗi, vui lòng thử lại."));
  return data;
}

function showLogin() {
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-user").focus();
}

$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  const button = e.submitter;
  button.disabled = true;
  $("login-error").textContent = "";
  try {
    const res = await fetch("/api/admin/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("login-user").value.trim(), password: $("login-pass").value }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("Đăng nhập không thành công."));
    session = data.session;
    store(session, $("login-remember").checked);
    $("login-pass").value = "";
    await load();
  } catch (error) {
    $("login-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

$("logout").onclick = async () => {
  await fetch("/api/admin/logout", { method: "POST", headers: { "X-Admin-Session": session } }).catch(() => {});
  store("");
  session = "";
  showLogin();
};

$("refresh").onclick = () => load().then(() => toast(t("Đã cập nhật số liệu."))).catch((er) => toast(er.message, true));

/* ---------- Thẻ: gọn, tối đa 3 số liệu, một nút mở dashboard + một nút mở trang người dùng ---------- */
const KIND = {
  run: ["Giải chạy", "run"], graduation: ["Lễ tốt nghiệp", "cap"], other: ["Sự kiện", "calendar"],
};

function stat(label, value, sub) {
  return el("div", {}, el("dt", { text: t(label), title: t(label) }), el("dd", {}, value, sub ? el("small", { text: ` ${sub}` }) : null));
}
function card({ icon: ic, title, meta, tags = [], stats = [], note, open, openText = "Mở dashboard", site }) {
  return el("article", { class: "card" },
    el("div", { class: "card-head" },
      el("span", { class: "badge" }, icon(ic)),
      el("div", {}, el("h3", { text: title }), meta ? el("p", { text: meta }) : null)),
    tags.length ? el("div", { class: "tags" }, ...tags) : null,
    stats.length ? el("dl", { class: "stats" }, ...stats.slice(0, 3)) : null,
    note ? el("p", { class: "note", text: note }) : null,
    el("div", { class: "actions" },
      el("a", { class: "btn primary", href: open }, t(openText), icon("arrow", "ico sm")),
      site ? el("a", { class: "btn ghost", href: site, target: "_blank", rel: "noopener", title: t("Trang người dùng"), "aria-label": t("Trang người dùng") },
        icon("external", "ico sm")) : null));
}
const tag = (ok, text) => el("span", { class: `tag ${ok === true ? "ok" : ok === false ? "off" : ok}`, text: t(text) });

function eventCard(e, publicUrl) {
  const [kindName, kindIcon] = KIND[e.kind] || KIND.other;
  const stats = e.kind === "run"
    ? [stat("Vận động viên", n(e.runners)), stat("Đã nhận racekit", n(e.shirts_received), `${pct(e.shirts_received, e.runners)}%`),
      stat("Chứng nhận", n(e.certificates))]
    : [stat("Ảnh đã xử lý", n(e.photos)), stat("Khuôn mặt", n(e.faces)), e.errors ? stat("Ảnh lỗi", n(e.errors)) : null].filter(Boolean);
  return card({
    icon: kindIcon, title: e.name, meta: `${t(kindName)} · ${e.slug}`,
    tags: [tag(e.is_active, e.is_active ? "Đang mở" : "Đã đóng")], stats,
    open: `/admin?e=${encodeURIComponent(e.slug)}`,
    site: publicUrl ? `${publicUrl}/?e=${encodeURIComponent(e.slug)}` : `/?e=${encodeURIComponent(e.slug)}`,
  });
}

/* Lễ tốt nghiệp và Yearbook là một: một thẻ, mở dashboard Yearbook (có cả ảnh buổi lễ, sự kiện YB_EVENT). */
function yearbookCard(y, ceremony) {
  const stats = y.ok ? [stat("Ảnh kỷ yếu", n(y.photos)), stat("Sinh viên có ảnh", n(y.owners), `/ ${n(y.students)}`)] : [];
  if (ceremony) stats.push(stat("Ảnh buổi lễ", n(ceremony.photos)));
  const tags = [tag(y.ok ? true : "err", y.ok ? "Yearbook đang hoạt động" : "Lỗi kết nối Yearbook")];
  if (ceremony) tags.push(tag(ceremony.is_active, ceremony.is_active ? "Tìm ảnh buổi lễ: đang mở" : "Tìm ảnh buổi lễ: đã đóng"));
  return card({
    icon: "cap", title: t("Lễ tốt nghiệp & Yearbook 2026"), meta: t("Ảnh kỷ yếu, mã 6 số, ảnh buổi lễ"), tags, stats,
    note: y.ok ? "" : t("Chưa đọc được dữ liệu Yearbook: {error}", { error: y.error }),
    open: y.url, site: "https://yearbook.iuoss.com",
  });
}

/* Chứng nhận sự kiện / workshop: module riêng (/cert-admin). */
function certCard(c) {
  const tags = c.public ? [tag(true, t("{n} trang tra cứu đang mở", { n: n(c.public) }))] : [];
  return card({
    icon: "award", title: t("Chứng nhận sự kiện & workshop"), meta: t("Workshop · hội thảo · sự kiện"), tags,
    stats: [stat("Đợt", n(c.batches)), stat("Người nhận", n(c.recipients)),
      stat("Đã tạo", n(c.made), c.recipients ? `${pct(c.made, c.recipients)}%` : "")],
    open: c.url,
  });
}

/* Tuyển sinh IU: mini game + chatbot Zalo OA (/ts-admin). Tài khoản chỉ có quyền quầy: mở thẳng quầy đổi quà. */
function admissionsCard(a) {
  const title = t("Tuyển sinh Trường Đại học Quốc tế – Đại học Quốc gia TP. Hồ Chí Minh");
  if (a.redeem_only) return card({ icon: "gift", title, meta: t("Quầy đổi quà mini game"), open: a.url, openText: "Mở quầy đổi quà" });
  const stats = a.ok
    ? [stat("Người chơi", n(a.players), t("{n} hôm nay", { n: n(a.today) })), stat("Mã quà đã phát", n(a.gifts)),
      stat("Đã nhận tại quầy", n(a.redeemed), a.gifts ? `${pct(a.redeemed, a.gifts)}%` : "")]
    : [];
  const tags = [tag(a.ok ? true : "err", a.ok ? "Mini game đang chạy" : "Lỗi kết nối mini game")];
  if (a.bot) tags.push(tag(a.bot.ok, a.bot.ok ? "Chatbot: đang chạy" : "Chatbot: không chạy"));
  return card({
    icon: "gift", title, meta: t("Mini game chơi game nhận quà · Chatbot Zalo OA"), tags, stats,
    note: a.ok ? "" : t("Chưa đọc được dữ liệu mini game: {error}", { error: a.error }),
    open: a.url, site: "/tuyen-sinh",
  });
}

async function load() {
  const data = await api("/hub");
  $("login").hidden = true;
  $("app").hidden = false;
  lastData = data;
  render(data);
}

/* Ba mảng: Tuyển sinh, Tốt nghiệp (Yearbook + lễ tốt nghiệp), Sự kiện khác (giải chạy, chứng nhận, sự kiện khác).
   Menu trái lọc theo mảng (#tuyen-sinh, #tot-nghiep, #su-kien-khac); không có # là tất cả. */
const AREAS = [
  ["tuyen-sinh", "Tuyển sinh", "gift"], ["tot-nghiep", "Tốt nghiệp", "cap"], ["su-kien-khac", "Sự kiện khác", "star"],
];
function render(data) {
  const name = data.me.full_name || data.me.username;
  $("who").textContent = name;
  $("who").title = t(data.me.role);
  $("avatar").textContent = (name || "?").trim().charAt(0).toUpperCase();
  const byActive = (a, b) => b.is_active - a.is_active;
  const ceremony = data.yearbook ? data.events.find((e) => e.yearbook_ceremony) : null;
  const events = data.events.filter((e) => e !== ceremony).sort(byActive);
  const cards = {
    "tuyen-sinh": data.admissions ? [admissionsCard(data.admissions)] : [],
    "tot-nghiep": [...(data.yearbook ? [yearbookCard(data.yearbook, ceremony)] : []),
      ...events.filter((e) => e.kind === "graduation").map((e) => eventCard(e, data.public_url))],
    "su-kien-khac": [...events.filter((e) => e.kind === "run").map((e) => eventCard(e, data.public_url)),
      ...(data.certificates ? [certCard(data.certificates)] : []),
      ...events.filter((e) => e.kind !== "run" && e.kind !== "graduation").map((e) => eventCard(e, data.public_url))],
  };
  const pick = location.hash.slice(1);
  const current = AREAS.some(([id]) => id === pick) ? pick : "";
  const total = AREAS.reduce((a, [id]) => a + cards[id].length, 0);
  $("nav").replaceChildren(
    el("a", { href: "#", class: current ? "" : "on" }, icon("grid"), el("span", { text: t("Tất cả sự kiện") }), el("span", { class: "count", text: n(total) })),
    el("p", { class: "ed-nav-head", text: t("Mảng sự kiện") }),
    ...AREAS.map(([id, label, ic]) => el("a", { href: `#${id}`, class: current === id ? "on" : "" },
      icon(ic), el("span", { text: t(label) }), el("span", { class: "count", text: n(cards[id].length) }))));
  const title = current ? t(AREAS.find(([id]) => id === current)[1]) : t("Tất cả sự kiện");
  $("page-title").textContent = title;
  $("top-title").textContent = title;
  const shown = AREAS.filter(([id]) => (!current || id === current) && cards[id].length);
  $("cards").replaceChildren(...shown.map(([id, label]) =>
    el("section", { class: "group", id: `g-${id}` }, el("h2", { class: "group-title", text: t(label) }), el("div", { class: "cards" }, ...cards[id]))));
  $("empty").hidden = shown.length > 0;
}
window.addEventListener("hashchange", () => { if (lastData) render(lastData); });

applyLang();
session = stored();
if (session) load().catch((error) => { if (!$("login").hidden) return; toast(error.message, true); });
else showLogin();
