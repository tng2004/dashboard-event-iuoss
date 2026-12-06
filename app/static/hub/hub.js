"use strict";
/* Dashboard tổng (HUB_HOST, vd. event-dashboard.iuoss.com): đăng nhập một lần, chọn sự kiện để mở dashboard.
   Phiên lưu ở khoá "admin:session" (chung với /admin và /yb-admin trên cùng tên miền). Chèn nội dung bằng DOM API (CSP). */

const $ = (id) => document.getElementById(id);
const KEY = "admin:session";
const fmt = new Intl.NumberFormat("vi-VN");
const n = (v) => fmt.format(v || 0);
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
    throw new Error("Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Có lỗi, vui lòng thử lại.");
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
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Đăng nhập không thành công.");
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

$("refresh").onclick = () => load().then(() => toast("Đã cập nhật số liệu.")).catch((er) => toast(er.message, true));

/* ---------- Thẻ ---------- */
const KIND = {
  run: ["Giải chạy", "run", "run"], graduation: ["Lễ tốt nghiệp", "graduation", "cap"], other: ["Sự kiện", "other", "calendar"],
};

function stat(label, value, sub) {
  return el("div", {}, el("dt", { text: label }), el("dd", {}, value, sub ? el("small", { text: ` ${sub}` }) : null));
}

function eventCard(e, publicUrl) {
  const [kindName, kindClass, kindIcon] = KIND[e.kind] || KIND.other;
  const tags = [el("span", { class: `tag ${e.is_active ? "ok" : "off"}`, text: e.is_active ? "Đang mở" : "Đã đóng" })];
  if (e.yearbook_ceremony) tags.push(el("span", { class: "tag info", text: "Ảnh buổi lễ Yearbook" }));
  let stats;
  if (e.kind === "run") {
    stats = [
      stat("Vận động viên", n(e.runners)),
      stat("Đã nhận racekit", n(e.shirts_received), `${pct(e.shirts_received, e.runners)}%`),
      stat("Đã nhận huy chương", n(e.medals)),
      stat("Chứng nhận", n(e.certificates)),
    ];
  } else {
    stats = [
      stat("Ảnh đã xử lý", n(e.photos)),
      stat("Khuôn mặt", n(e.faces)),
      e.errors ? stat("Ảnh lỗi", n(e.errors)) : null,
    ].filter(Boolean);
  }
  const open = `/admin?e=${encodeURIComponent(e.slug)}`;
  const site = publicUrl ? `${publicUrl}/?e=${encodeURIComponent(e.slug)}` : `/?e=${encodeURIComponent(e.slug)}`;
  return el("article", { class: "card" },
    el("div", { class: "card-head" },
      el("span", { class: `badge ${kindClass}` }, icon(kindIcon)),
      el("div", {}, el("h3", { text: e.name }), el("p", { text: `${kindName} · ${e.slug}` }))),
    el("div", { class: "tags" }, ...tags),
    el("dl", { class: "stats" }, ...stats),
    el("div", { class: "actions" },
      el("a", { class: "btn primary", href: open }, "Mở dashboard", icon("arrow", "ico sm")),
      el("a", { class: "btn ghost", href: site, target: "_blank", rel: "noopener", title: "Trang người dùng" }, icon("external", "ico sm"), "Trang")));
}

function yearbookCard(y) {
  const body = y.ok
    ? el("dl", { class: "stats" },
      stat("Ảnh", n(y.photos)), stat("Sinh viên có ảnh", n(y.owners)),
      stat("Sinh viên trong danh sách", n(y.students)), stat("Chưa có ảnh", n(y.missing)))
    : el("p", { class: "note", text: `Chưa đọc được dữ liệu Yearbook: ${y.error}` });
  return el("article", { class: "card" },
    el("div", { class: "card-head" },
      el("span", { class: "badge yearbook" }, icon("book")),
      el("div", {}, el("h3", { text: "Yearbook Class of 2026" }), el("p", { text: "Ảnh kỷ yếu sinh viên · mã 6 số" }))),
    el("div", { class: "tags" }, el("span", { class: `tag ${y.ok ? "ok" : "err"}`, text: y.ok ? "Đang hoạt động" : "Lỗi kết nối" })),
    body,
    el("div", { class: "actions" },
      el("a", { class: "btn primary", href: y.url }, "Mở dashboard", icon("arrow", "ico sm")),
      el("a", { class: "btn ghost", href: "https://yearbook.iuoss.com", target: "_blank", rel: "noopener", title: "Trang Yearbook" },
        icon("external", "ico sm"), "Trang")));
}

async function load() {
  const data = await api("/hub");
  $("login").hidden = true;
  $("app").hidden = false;
  const name = data.me.full_name || data.me.username;
  $("who").textContent = `${name} · ${data.me.role}`;
  $("hello").textContent = `Xin chào, ${name}`;
  // giải chạy trước, rồi lễ tốt nghiệp / sự kiện khác; trong mỗi nhóm sự kiện đang mở lên đầu
  const order = { run: 0, graduation: 1 };
  const events = [...data.events].sort((a, b) => (order[a.kind] ?? 2) - (order[b.kind] ?? 2) || b.is_active - a.is_active);
  const cards = events.map((e) => eventCard(e, data.public_url));
  if (data.yearbook) cards.push(yearbookCard(data.yearbook));
  $("cards").replaceChildren(...cards);
  $("empty").hidden = cards.length > 0;
}

session = stored();
if (session) load().catch((error) => { if (!$("login").hidden) return; toast(error.message, true); });
else showLogin();
