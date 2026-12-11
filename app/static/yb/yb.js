/* Dashboard Yearbook. Mở qua yearbook.iuoss.com/admin (server yearbook chuyển tiếp /api/yb về Album).
   Phiên gửi qua header X-Admin-Session. Ảnh tải bằng fetch (có header) rồi hiện bằng blob: URL.
   Nội dung chèn bằng DOM API (CSP không cho script/style inline). */
"use strict";

const API = "/api/yb";
const KEY = "yb_session";
let ME = null;
let PERMS = new Set();
let BUST = Date.now();          // đổi sau mỗi lần sửa ảnh để không dùng ảnh thu nhỏ cũ trong cache trình duyệt
const can = (p) => PERMS.has(p);
const $ = (s, root = document) => root.querySelector(s);

/* ---------------- Tiện ích ---------------- */

// replaceChildren bỏ qua null/false/mảng lồng (bản gốc của trình duyệt sẽ in ra chữ "null")
const nativeReplace = Element.prototype.replaceChildren;
Element.prototype.replaceChildren = function (...kids) {
  return nativeReplace.apply(this, kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
};

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function ico(name, cls = "ico") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", cls);
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

const num = (n) => Number(n || 0).toLocaleString("vi-VN");
function bytes(n) {
  n = Number(n || 0);
  if (n < 1024) return n + " B";
  const u = ["KB", "MB", "GB", "TB"];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return n.toFixed(n < 10 ? 1 : 0) + " " + u[i];
}
function dt(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  const p = (x) => String(x).padStart(2, "0");
  return `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
function debounce(fn, ms = 300) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

let toastTimer;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (err ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = "toast" + (err ? " err" : ""); }, err ? 6000 : 3200);
}

/* ---------------- Phiên & gọi API ---------------- */

/* Mở thẳng ở dashboard tổng (/yb-admin, không qua server yearbook): dùng chung phiên đăng nhập của trang tổng
   (khoá "admin:session") và hiện nút về trang chọn sự kiện. Qua yearbook.iuoss.com/admin thì như cũ. */
const ON_HUB = location.pathname === "/yb-admin";
const HUB_KEY = "admin:session";
function getSession() {
  try {
    return sessionStorage.getItem(KEY) || localStorage.getItem(KEY)
      || (ON_HUB ? sessionStorage.getItem(HUB_KEY) || localStorage.getItem(HUB_KEY) : "") || "";
  } catch { return ""; }
}
if (ON_HUB) document.getElementById("hubLink").hidden = false;
else document.getElementById("edBrand").removeAttribute("href");   // yearbook.iuoss.com/admin: "/" là trang yearbook công khai
function setSession(v, remember) {
  try {
    sessionStorage.removeItem(KEY); localStorage.removeItem(KEY);
    if (ON_HUB && !v) { sessionStorage.removeItem(HUB_KEY); localStorage.removeItem(HUB_KEY); }   // hết hạn / đăng xuất
    if (v) (remember ? localStorage : sessionStorage).setItem(KEY, v);
  } catch { /* trình duyệt chặn lưu trữ */ }
}

class ApiError extends Error {}

function detailText(d, status) {
  if (typeof d.detail === "string") return d.detail;
  if (Array.isArray(d.detail)) return "Dữ liệu không hợp lệ: " + d.detail.map((x) => (x.loc || []).slice(-1)[0] + " " + x.msg).join("; ");
  if (status === 413) return "Tải lên quá lớn.";
  if (status === 404) return "Không tìm thấy.";
  return "Có lỗi xảy ra (mã " + status + ").";
}

async function api(path, { method = "GET", json, body, raw = false } = {}) {
  const headers = { "X-Admin-Session": getSession() };
  if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  let r;
  try { r = await fetch(API + path, { method, headers, body }); }
  catch { throw new ApiError("Không kết nối được máy chủ."); }
  if (r.status === 401) { setSession(""); showLogin("Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại."); throw new ApiError("Phiên đã hết hạn."); }
  if (raw && r.ok) return r;
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(detailText(d, r.status));
  return d;
}

async function download(path) {
  const r = await api(path, { raw: true });
  const cd = r.headers.get("content-disposition") || "";
  let name = "tai-ve";
  const star = cd.match(/filename\*=utf-8''([^;]+)/i);
  const plain = cd.match(/filename="?([^";]+)"?/i);
  if (star) name = decodeURIComponent(star[1]); else if (plain) name = plain[1];
  const url = URL.createObjectURL(await r.blob());
  const a = h("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

async function guard(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { toast(e.message || String(e), true); return undefined; }
}

/* ---------------- Ảnh: tải dần bằng fetch -> blob ---------------- */

const blobUrls = new Set();
const queue = [];
let active = 0;
function pump() {
  while (active < 6 && queue.length) {
    const { img, path } = queue.shift();
    if (!img.isConnected) continue;
    active++;
    api(path, { raw: true }).then((r) => r.blob()).then((b) => {
      const u = URL.createObjectURL(b); blobUrls.add(u); img.src = u;
    }).catch(() => { img.alt = "Không tải được"; }).finally(() => { active--; pump(); });
  }
}
const seen = new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    seen.unobserve(e.target);
    queue.push({ img: e.target, path: e.target.dataset.src });
    pump();
  }
}, { rootMargin: "300px" });
function lazyImg(path, alt = "") {
  const img = h("img", { alt, loading: "lazy", dataset: { src: path } });
  seen.observe(img);
  return img;
}
function clearBlobs() { queue.length = 0; for (const u of blobUrls) URL.revokeObjectURL(u); blobUrls.clear(); }
const thumbPath = (id, w = 480) => `/photos/${id}/thumb?w=${w}&t=${BUST}`;

let lbUrl = "";
async function openLb(path, caption) {
  const lb = $("#lb");
  $("#lbImg").removeAttribute("src");
  $("#lbCap").textContent = "Đang tải…";
  lb.hidden = false;
  try {
    const b = await (await api(path, { raw: true })).blob();
    if (lbUrl) URL.revokeObjectURL(lbUrl);
    lbUrl = URL.createObjectURL(b);
    $("#lbImg").src = lbUrl;
    $("#lbCap").textContent = caption || "";
  } catch (e) { $("#lbCap").textContent = e.message; }
}
function closeLb() { $("#lb").hidden = true; $("#lbImg").removeAttribute("src"); if (lbUrl) { URL.revokeObjectURL(lbUrl); lbUrl = ""; } }

/* ---------------- Hộp thoại ---------------- */

function dialog({ title, body = [], actions = [], wide = false }) {
  const dlg = $("#dlg");
  $("#dlgTitle").textContent = title;
  $("#dlgBody").replaceChildren(...body);
  $("#dlgErr").textContent = "";
  dlg.style.width = wide ? "min(820px, calc(100vw - 24px))" : "";
  return new Promise((resolve) => {
    let result;
    const foot = $("#dlgFoot");
    foot.replaceChildren(h("button", { class: "btn ghost", value: "cancel" }, "Huỷ"));
    for (const a of actions) {
      const b = h("button", { class: "btn " + (a.cls || "primary"), type: "submit" }, a.label);
      b.addEventListener("click", async (ev) => {
        ev.preventDefault();
        $("#dlgErr").textContent = "";
        b.disabled = true;
        try {
          const r = a.run ? await a.run() : true;
          if (r !== false) { result = r === undefined ? true : r; dlg.close(); }
        } catch (e) { $("#dlgErr").textContent = e.message || String(e); }
        finally { b.disabled = false; }
      });
      foot.append(b);
    }
    dlg.addEventListener("close", () => resolve(result), { once: true });
    dlg.showModal();
    const first = $("#dlgBody input, #dlgBody select, #dlgBody textarea");
    if (first) first.focus();
  });
}
function confirmBox(title, text, okLabel = "Đồng ý", danger = false) {
  return dialog({ title, body: [h("p", { text })], actions: [{ label: okLabel, cls: danger ? "danger" : "primary" }] }).then(Boolean);
}
const field = (label, input, hint) => h("label", { class: "field" }, h("span", {}, label), input, hint ? h("small", {}, hint) : null);

/* ---------------- Đăng nhập ---------------- */

function showLogin(msg = "") {
  $("#app").hidden = true;
  $("#login").hidden = false;
  $("#loginErr").textContent = msg;
  $("#lu").focus();
}

$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#loginErr").textContent = "";
  try {
    const r = await fetch(API + "/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("#lu").value, password: $("#lp").value }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { $("#loginErr").textContent = detailText(d, r.status); return; }
    setSession(d.session, $("#lr").checked);
    $("#lp").value = "";
    start(d.admin);
  } catch { $("#loginErr").textContent = "Không kết nối được máy chủ."; }
});

$("#logout").onclick = async () => {
  await fetch(API + "/logout", { method: "POST", headers: { "X-Admin-Session": getSession() } }).catch(() => {});
  setSession("");
  showLogin();
};

$("#me").onclick = () => {
  const pw = h("input", { type: "password", autocomplete: "new-password", minlength: 8 });
  const pw2 = h("input", { type: "password", autocomplete: "new-password" });
  dialog({
    title: "Tài khoản của tôi",
    body: [h("dl", { class: "kv" }, h("dt", {}, "Tên đăng nhập"), h("dd", {}, ME.username), h("dt", {}, "Họ tên"), h("dd", {}, ME.full_name || "—"),
      h("dt", {}, "Vai trò"), h("dd", {}, ME.role)), field("Mật khẩu mới", pw, "Ít nhất 8 ký tự"), field("Nhập lại mật khẩu mới", pw2)],
    actions: [{ label: "Đổi mật khẩu", run: async () => {
      if (pw.value !== pw2.value) throw new Error("Hai lần nhập mật khẩu không khớp.");
      await api(`/admins/${ME.id}`, { method: "PATCH", json: { password: pw.value } });
      toast("Đã đổi mật khẩu.");
    } }],
  });
};

$("#lbX").onclick = closeLb;
$("#lb").addEventListener("click", (e) => { if (e.target.id === "lb") closeLb(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#lb").hidden) closeLb(); });
$("#menuBtn").onclick = () => $("#side").classList.toggle("open");
$("#side").addEventListener("click", (e) => { if (e.target.closest("a")) $("#side").classList.remove("open"); });

/* ---------------- Điều hướng ---------------- */

const VIEWS = [
  { id: "tong-quan", label: "Tổng quan", icon: "home", perm: "yb.view", group: "Yearbook", render: viewOverview },
  { id: "sinh-vien", label: "Sinh viên & ảnh", icon: "users", perm: "yb.view", render: viewStudents },
  { id: "anh", label: "Tất cả ảnh", icon: "image", perm: "yb.view", render: viewPhotos },
  { id: "tai-len", label: "Tải ảnh lên", icon: "upload", perm: "yb.photos", render: viewUpload },
  { id: "ma-6-so", label: "Danh sách & mã 6 số", icon: "key", perm: "yb.refs", render: viewRefs },
  { id: "kiem-tra", label: "Kiểm tra dữ liệu", icon: "check", perm: "yb.view", render: viewIntegrity },
  { id: "thung-rac", label: "Thùng rác", icon: "trash", perm: "yb.delete", render: viewTrash },
  { id: "buoi-le", label: "Ảnh buổi lễ", icon: "cap", perm: "yb.view", group: "Buổi lễ & hoạt động", render: viewCeremony },
  { id: "khao-sat", label: "Phiếu khảo sát", icon: "check", perm: "yb.view", render: viewSurvey },
  { id: "hoat-dong", label: "Tra cứu & tải ảnh", icon: "pulse", perm: "yb.view", render: viewActivity },
  { id: "nhat-ky", label: "Nhật ký thao tác", icon: "history", perm: "logs", render: viewLogs },
  { id: "tai-khoan", label: "Tài khoản", icon: "user", perm: "admins", group: "Phân quyền", render: viewAdmins },
  { id: "phan-quyen", label: "Vai trò & ma trận quyền", icon: "shield", perm: "admins", render: viewRoles },
];

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, qs] = raw.split("?");
  const [id, ...rest] = path.split("/");
  return { id, arg: decodeURIComponent(rest.join("/")), query: new URLSearchParams(qs || "") };
}
const go = (hash) => { location.hash = hash; };

function buildNav() {
  const nav = $("#nav");
  nav.replaceChildren();
  let group = "";
  for (const v of VIEWS) {
    if (!can(v.perm)) continue;
    if (v.group && v.group !== group) { group = v.group; nav.append(h("div", { class: "grp" }, group)); }
    nav.append(h("a", { href: "#/" + v.id, dataset: { id: v.id } }, ico(v.icon), v.label));
  }
}

let renderSeq = 0;
async function render() {
  const { id, arg, query } = parseHash();
  const allowed = VIEWS.filter((v) => can(v.perm));
  const v = allowed.find((x) => x.id === id) || allowed[0];
  if (!v) { $("#view").replaceChildren(h("p", { class: "note err" }, "Tài khoản chưa được cấp quyền nào trong dashboard Yearbook.")); return; }
  if (v.id !== id) { go("#/" + v.id); return; }
  for (const a of document.querySelectorAll("#nav a")) a.classList.toggle("on", a.dataset.id === v.id);
  $("#title").textContent = v.label;
  clearBlobs();
  const seq = ++renderSeq;
  const view = $("#view");
  view.replaceChildren(h("p", { class: "muted" }, "Đang tải…"));
  try {
    const nodes = await v.render(arg, query);
    if (seq === renderSeq) view.replaceChildren(...[].concat(nodes));
  } catch (e) {
    if (seq === renderSeq) view.replaceChildren(h("p", { class: "note err" }, e.message || String(e)));
  }
}
window.addEventListener("hashchange", render);
const rerender = () => render();

async function start(admin) {
  ME = admin;
  PERMS = new Set(admin.permissions);
  $("#meName").textContent = admin.full_name || admin.username;
  $("#meRole").textContent = admin.role;
  $("#login").hidden = true;
  $("#app").hidden = false;
  buildNav();
  await render();
  pollJob();
}

(async function boot() {
  if (!getSession()) return showLogin();
  try { start(await api("/me")); } catch { if ($("#app").hidden) showLogin(); }
})();

/* ---------------- Việc nhập ảnh chạy nền ---------------- */

let jobTimer = null;
let lastJob = { state: "idle" };
async function pollJob(force = false) {
  clearTimeout(jobTimer);
  if (!ME) return;
  try { lastJob = await api("/import/status"); } catch { return; }
  const pill = $("#jobPill");
  const running = lastJob.state === "running";
  pill.hidden = !running;
  if (running) {
    pill.textContent = `Đang nhập ảnh: ${num(lastJob.done)}/${num(lastJob.total || "?")}`;
    pill.onclick = () => go("#/tai-len");
  }
  document.dispatchEvent(new CustomEvent("yb-job", { detail: lastJob }));
  if (running || force) jobTimer = setTimeout(() => pollJob(), running ? 2000 : 4000);
}

/* ================= Tổng quan ================= */

function stat(label, value, sub, opts = {}) {
  return h("div", { class: "stat" + (opts.warn ? " warn" : "") + (opts.href ? " link" : ""), onclick: opts.href ? () => go(opts.href) : null },
    h("p", { class: "kicker" }, label), h("b", {}, value), sub ? h("small", {}, sub) : null,
    opts.bar !== undefined ? h("div", { class: "bar" }, barFill(opts.bar)) : null);
}
function barFill(p) { const i = h("i"); i.style.width = Math.max(0, Math.min(100, p)) + "%"; return i; }

async function viewOverview() {
  const d = await api("/overview");
  const c = d.ceremony;
  const cards = [
    stat("Ảnh cá nhân", num(d.photos), `${num(d.owners)} MSSV · ${bytes(d.disk.bytes)}`, { href: "#/anh" }),
    stat("Đại học / Cao học", `${num(d.svOwners)} / ${num(d.chOwners)}`, "số MSSV có ảnh"),
    stat("Danh sách mã 6 số", num(d.students), `${num(d.codes)} mã`, { href: can("yb.refs") ? "#/ma-6-so" : "#/sinh-vien" }),
    stat("Trong danh sách nhưng chưa có ảnh", num(d.studentsMissingPhotos), "cần bổ sung ảnh",
      { warn: d.studentsMissingPhotos > 0, href: "#/sinh-vien?f=missing" }),
    stat("Có ảnh nhưng chưa có mã", num(d.photosWithoutCodes), "sinh viên chưa xem được ảnh",
      { warn: d.photosWithoutCodes > 0, href: "#/sinh-vien?f=nocode" }),
    stat("Đã tra cứu ảnh", `${num(d.viewed)} / ${num(d.owners)}`, `${pct(d.viewed, d.owners)}% MSSV có ảnh`,
      { bar: pct(d.viewed, d.owners), href: "#/sinh-vien?f=notviewed" }),
    stat("Đã tải ảnh về", num(d.downloadedOwners), `${num(d.downloads)} lượt · 24 giờ: ${num(d.downloads24h)}`,
      { bar: pct(d.downloadedOwners, d.owners), href: "#/sinh-vien?f=downloaded" }),
    stat("Tra cứu 24 giờ qua", num(d.lookups24h), `${num(d.lookupsOk24h)} thành công`, { href: "#/hoat-dong" }),
  ];
  if (can("yb.delete")) cards.push(stat("Thùng rác", num(d.trash), "ảnh đã xoá, khôi phục được", { href: "#/thung-rac" }));
  const out = [h("div", { class: "stats" }, cards)];
  const cer = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, "Ảnh buổi lễ"), h("span", { class: "sp" }),
    h("a", { class: "btn sm", href: "#/buoi-le" }, "Chi tiết")));
  if (!c) cer.append(h("p", { class: "muted" }, "Chưa có sự kiện ảnh buổi lễ trong Album."));
  else {
    cer.append(h("div", { class: "stats" },
      stat("Ảnh đã nhận diện", num(c.photos), c.errors ? `${num(c.errors)} ảnh lỗi` : "không có ảnh lỗi", { warn: c.errors > 0 }),
      stat("Khuôn mặt", num(c.faces), "đã lưu mã nhận diện"),
      stat("Tìm ảnh bằng selfie", c.search_on ? "Đang mở" : "Đang tắt", c.name),
      stat("Phiếu khảo sát", `${num(d.surveyDone)} / ${num(d.surveyTickets)}`, "đã nộp / đã mở phiếu", { href: "#/khao-sat" })));
  }
  out.push(cer);
  if (d.job && d.job.state === "running") out.unshift(h("p", { class: "note" }, `Đang nhập ảnh (${d.job.note}): ${num(d.job.done)}/${num(d.job.total)}.`));
  return out;
}

/* ================= Sinh viên ================= */

const FILTERS = [["all", "Tất cả"], ["has", "Có ảnh"], ["missing", "Chưa có ảnh"], ["nocode", "Có ảnh, chưa có mã"],
  ["notviewed", "Chưa tra cứu"], ["downloaded", "Đã tải ảnh"]];

async function viewStudents(arg, query) {
  if (arg) return viewStudent(arg);
  const state = { q: query.get("q") || "", f: query.get("f") || "all", level: query.get("level") || "", page: +query.get("p") || 1 };
  const tbody = h("tbody");
  const info = h("span", { class: "muted" });
  const pager = h("div", { class: "pager" });
  const sync = () => {
    const p = new URLSearchParams();
    if (state.q) p.set("q", state.q); if (state.f !== "all") p.set("f", state.f);
    if (state.level) p.set("level", state.level); if (state.page > 1) p.set("p", state.page);
    history.replaceState(null, "", "#/sinh-vien" + (p.toString() ? "?" + p : ""));
  };
  const load = async () => {
    sync();
    const qs = new URLSearchParams({ q: state.q, filter: state.f, level: state.level, page: state.page, size: 50 });
    const d = await api("/students?" + qs);
    info.textContent = `${num(d.total)} sinh viên`;
    tbody.replaceChildren(...d.results.map((r) => h("tr", { class: "click", onclick: () => go("#/sinh-vien/" + r.mssv) },
      h("td", { class: "mono" }, r.mssv), h("td", {}, r.name || h("span", { class: "muted" }, "—")),
      h("td", {}, h("span", { class: "badge" + (r.level === "ch" ? " gold" : "") }, r.level === "ch" ? "Cao học" : "Đại học")),
      h("td", { class: "num" }, r.photos ? num(r.photos) : h("span", { class: "badge warn" }, "0")),
      h("td", {}, r.codes && r.codes.length ? h("div", { class: "codes" }, r.codes.map((c) => h("span", {}, c)))
        : h("span", { class: "badge " + (r.has_code ? "ok" : "err") }, r.has_code ? "Có" : "Chưa có")),
      h("td", { class: "num" }, num(r.lookups)), h("td", { class: "small" }, dt(r.last_lookup)),
      h("td", { class: "num" }, num(r.downloads)))));
    if (!d.results.length) tbody.append(h("tr", {}, h("td", { colspan: 8, class: "empty" }, "Không có sinh viên nào khớp.")));
    pager.replaceChildren(
      h("button", { class: "btn sm", disabled: state.page <= 1, onclick: () => { state.page--; guard(load); } }, "‹ Trước"),
      `Trang ${d.page}/${d.pages}`,
      h("button", { class: "btn sm", disabled: state.page >= d.pages, onclick: () => { state.page++; guard(load); } }, "Sau ›"));
  };
  const chips = h("div", { class: "chips" }, FILTERS.map(([k, label]) => h("button", {
    class: "chip" + (state.f === k ? " on" : ""), type: "button",
    onclick: (e) => { state.f = k; state.page = 1; for (const c of chips.children) c.classList.toggle("on", c === e.target); guard(load); },
  }, label)));
  const search = h("input", { type: "search", placeholder: "Tìm MSSV hoặc họ tên…", value: state.q,
    oninput: debounce((e) => { state.q = e.target.value.trim(); state.page = 1; guard(load); }) });
  const level = h("select", { onchange: (e) => { state.level = e.target.value; state.page = 1; guard(load); } },
    h("option", { value: "" }, "Mọi bậc"), h("option", { value: "sv" }, "Đại học"), h("option", { value: "ch" }, "Cao học"));
  level.value = state.level;
  const tools = h("div", { class: "toolbar" }, h("div", { class: "search" }, ico("search", "ico sm"), search), level,
    can("yb.export") ? h("button", { class: "btn", onclick: () => guard(() => download("/students.csv?" +
      new URLSearchParams({ q: state.q, filter: state.f, level: state.level }))) }, ico("download", "ico sm"), "Xuất CSV") : null,
    can("yb.refs") ? h("button", { class: "btn primary", onclick: () => editRef(null, rerender) }, "+ Thêm sinh viên") : null);
  await load();
  return h("div", { class: "card" }, tools, h("div", { class: "toolbar" }, chips, h("span", { class: "grow" }), info),
    h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["MSSV", "Họ tên", "Bậc", "Ảnh", "Mã 6 số", "Tra cứu", "Tra cứu gần nhất", "Lượt tải"]
      .map((t, i) => h("th", { class: [3, 5, 7].includes(i) ? "num" : "" }, t)))), tbody)), pager);
}

async function viewStudent(mssv) {
  const d = await api("/students/" + encodeURIComponent(mssv));
  $("#title").textContent = `${d.name || "Sinh viên"} · ${d.mssv}`;
  const selected = new Set();
  const head = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("a", { class: "btn sm ghost", href: "#/sinh-vien" }, "‹ Danh sách"), h("span", { class: "sp" }),
      can("yb.refs") ? h("button", { class: "btn sm", onclick: () => editRef({ mssv: d.mssv, name: d.name, codes: d.codes || [] }, rerender) },
        d.in_list ? "Sửa tên / mã 6 số" : "Thêm vào danh sách mã") : null),
    h("dl", { class: "kv" },
      h("dt", {}, "MSSV"), h("dd", { class: "mono" }, d.mssv),
      h("dt", {}, "Họ tên"), h("dd", {}, d.name || "—"),
      h("dt", {}, "Bậc"), h("dd", {}, d.level === "ch" ? "Cao học" : "Đại học"),
      h("dt", {}, "Mã 6 số"), h("dd", {}, d.codes ? (d.codes.length ? h("div", { class: "codes" }, d.codes.map((c) => h("span", {}, c)))
        : h("span", { class: "badge err" }, "Chưa có mã")) : h("span", { class: "badge " + (d.has_code ? "ok" : "err") }, d.has_code ? "Đã có (cần quyền xem mã)" : "Chưa có mã")),
      h("dt", {}, "Tra cứu / tải"), h("dd", {}, `${num(d.lookups.filter((x) => x.ok).length)} lượt tra cứu · ${num(d.downloads.length)} lượt tải (gần nhất)`)));
  if (!d.in_list) head.append(h("p", { class: "note" }, "MSSV này chưa có trong danh sách mã 6 số nên sinh viên chưa tra cứu được ảnh."));

  const grid = h("div", { class: "photos" });
  const bulk = h("div", { class: "row" });
  const refreshBulk = () => {
    bulk.replaceChildren(...[h("span", { class: "muted" }, selected.size ? `Đã chọn ${selected.size} ảnh` : "Chọn ảnh để thao tác hàng loạt"),
      can("yb.photos") && selected.size ? h("button", { class: "btn sm", onclick: () => moveMany([...selected], d.mssv) }, "Chuyển sang MSSV khác") : null,
      can("yb.delete") && selected.size ? h("button", { class: "btn sm danger", onclick: () => deleteMany([...selected]) }, "Xoá ảnh đã chọn") : null].filter(Boolean));
  };
  for (const p of d.photos) {
    const box = h("input", { type: "checkbox", class: "pick", "aria-label": "Chọn " + p.name,
      onchange: (e) => { e.target.checked ? selected.add(p.id) : selected.delete(p.id); card.classList.toggle("sel", e.target.checked); refreshBulk(); } });
    const card = h("div", { class: "ph" },
      p.missing ? h("div", { class: "missing" }, "Mất file trên ổ đĩa") : h("button", { class: "img", type: "button", onclick: () => openLb(thumbPath(p.id, 1200), `${d.mssv} · ${p.name}`) }, lazyImg(thumbPath(p.id), p.name)),
      (can("yb.photos") || can("yb.delete")) && !p.missing ? box : null,
      h("div", { class: "cap" }, h("b", {}, p.name), `${bytes(p.size)} · ${dt(p.created_at)}`),
      h("div", { class: "acts" },
        p.missing ? null : h("button", { class: "btn sm ghost", onclick: () => guard(() => download(`/photos/${p.id}/original`)) }, "Tải gốc"),
        can("yb.photos") && !p.missing ? h("button", { class: "btn sm ghost", onclick: () => replacePhoto(p) }, "Thay") : null,
        can("yb.photos") && !p.missing ? h("button", { class: "btn sm ghost", onclick: () => movePhoto(p, d.mssv) }, "Đổi tên / chuyển") : null,
        can("yb.delete") && !p.missing ? h("button", { class: "btn sm ghost danger", onclick: () => deleteOne(p, d.mssv) }, "Xoá") : null,
        can("yb.delete") && p.missing ? h("button", { class: "btn sm danger", onclick: () => forgetMissing(p) }, "Bỏ khỏi danh sách") : null));
    grid.append(card);
  }
  if (!d.photos.length) grid.append(h("p", { class: "empty" }, "Chưa có ảnh nào."));
  refreshBulk();

  const photosCard = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, `Ảnh (${d.photos.length})`), h("span", { class: "sp" }), bulk), grid);
  if (can("yb.photos")) {
    photosCard.append(h("div", { class: "stack" }, h("p", {}),
      dropZone({ multiple: true, label: `Thêm ảnh cho ${d.mssv}`, hint: "Kéo thả hoặc bấm để chọn ảnh JPG/PNG/WEBP. Ảnh sẽ được đặt tên theo MSSV này.",
        onFiles: async (files) => { const r = await uploadFiles(files, d.mssv, false); if (r) { BUST = Date.now(); rerender(); } } })));
  }
  const acts = h("div", { class: "card" }, h("h3", {}, "Hoạt động gần đây"),
    h("div", { class: "grid2" },
      miniTable("Tra cứu", ["Thời gian", "IP", "Kết quả"], d.lookups.map((x) => [dt(x.at), x.ip, x.ok ? "Thành công" : "Sai mã / chưa có ảnh"])),
      miniTable("Tải ảnh", ["Thời gian", "Loại", "IP"], d.downloads.map((x) => [dt(x.at), kindName(x.kind), x.ip]))));
  return [head, photosCard, acts];
}

const kindName = (k) => ({ original: "Ảnh gốc", mobile: "Bản điện thoại", zip: "Zip ảnh gốc", "zip-mobile": "Zip bản điện thoại" }[k] || k);

function miniTable(title, cols, rows) {
  return h("div", {}, h("p", { class: "kicker" }, title),
    rows.length ? h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", { class: "small" }, c)))))))
      : h("p", { class: "muted" }, "Chưa có."));
}

function replacePhoto(p) {
  const input = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
  input.onchange = () => {
    if (!input.files[0]) return;
    const fd = new FormData(); fd.append("file", input.files[0]);
    guard(async () => { await api(`/photos/${p.id}/replace`, { method: "POST", body: fd }); BUST = Date.now(); rerender(); }, "Đã thay ảnh.");
  };
  input.click();
}

function movePhoto(p, mssv) {
  const m = h("input", { value: mssv, maxlength: 20, autocapitalize: "characters" });
  const n = h("input", { value: p.name, maxlength: 200 });
  dialog({ title: "Đổi tên / chuyển ảnh", body: [field("MSSV", m, "Đổi MSSV để chuyển ảnh sang sinh viên khác"), field("Tên file", n)],
    actions: [{ label: "Lưu", run: async () => {
      const body = {};
      if (m.value.trim().toUpperCase() !== mssv) body.mssv = m.value.trim();
      if (n.value.trim() !== p.name) body.name = n.value.trim();
      if (!body.mssv && !body.name) return true;
      const r = await api(`/photos/${p.id}`, { method: "PATCH", json: body });
      BUST = Date.now();
      toast(`Đã lưu: ${r.mssv}/${r.name}`);
      if (r.mssv !== mssv) go("#/sinh-vien/" + r.mssv); else rerender();
    } }] });
}

async function deleteOne(p, mssv) {
  if (!await confirmBox("Xoá ảnh?", `Chuyển ${mssv}/${p.name} vào thùng rác. Sinh viên sẽ không thấy ảnh này nữa; khôi phục được trong Thùng rác.`, "Xoá", true)) return;
  guard(async () => { await api(`/photos/${p.id}`, { method: "DELETE" }); rerender(); }, "Đã chuyển vào thùng rác.");
}
async function deleteMany(ids) {
  if (!await confirmBox("Xoá ảnh đã chọn?", `Chuyển ${ids.length} ảnh vào thùng rác.`, "Xoá", true)) return;
  guard(async () => { const r = await api("/photos/bulk-delete", { method: "POST", json: { ids } }); if (r.errors.length) toast(r.errors.join("; "), true); rerender(); });
}
function moveMany(ids, from) {
  const m = h("input", { maxlength: 20, autocapitalize: "characters", placeholder: "VD: ITITIU21001" });
  dialog({ title: `Chuyển ${ids.length} ảnh`, body: [h("p", { class: "muted" }, `Từ ${from} sang MSSV:`), field("MSSV mới", m)],
    actions: [{ label: "Chuyển", run: async () => {
      const r = await api("/photos/bulk-move", { method: "POST", json: { ids, mssv: m.value } });
      BUST = Date.now();
      toast(`Đã chuyển ${r.done} ảnh.` + (r.errors.length ? " Lỗi: " + r.errors.join("; ") : ""), r.errors.length > 0);
      rerender();
    } }] });
}
async function forgetMissing(p) {
  if (!await confirmBox("Bỏ ảnh mất file?", `File ${p.name} không còn trên ổ đĩa. Bỏ dòng này khỏi danh sách ảnh?`, "Bỏ", true)) return;
  guard(async () => { await api(`/photos/${p.id}/forget`, { method: "POST" }); rerender(); }, "Đã bỏ khỏi danh sách.");
}

/* ================= Tất cả ảnh ================= */

async function viewPhotos(_arg, query) {
  const state = { q: query.get("q") || "", page: +query.get("p") || 1 };
  const grid = h("div", { class: "photos" });
  const info = h("span", { class: "muted" });
  const pager = h("div", { class: "pager" });
  const load = async () => {
    clearBlobs();
    const d = await api("/photos?" + new URLSearchParams({ q: state.q, page: state.page }));
    info.textContent = `${num(d.total)} ảnh`;
    grid.replaceChildren(...d.results.map((p) => h("div", { class: "ph" },
      h("button", { class: "img", type: "button", onclick: () => openLb(thumbPath(p.id, 1200), `${p.mssv} · ${p.name}`) }, lazyImg(thumbPath(p.id), p.name)),
      h("div", { class: "cap" }, h("b", {}, h("a", { href: "#/sinh-vien/" + p.mssv }, p.mssv)), p.name, h("br"), h("span", { class: "muted" }, dt(p.created_at))))));
    if (!d.results.length) grid.append(h("p", { class: "empty" }, "Không có ảnh nào."));
    pager.replaceChildren(
      h("button", { class: "btn sm", disabled: state.page <= 1, onclick: () => { state.page--; guard(load); } }, "‹ Trước"), `Trang ${d.page}/${d.pages}`,
      h("button", { class: "btn sm", disabled: state.page >= d.pages, onclick: () => { state.page++; guard(load); } }, "Sau ›"));
  };
  const search = h("input", { type: "search", placeholder: "Lọc theo MSSV hoặc tên file…", value: state.q,
    oninput: debounce((e) => { state.q = e.target.value.trim(); state.page = 1; guard(load); }) });
  await load();
  return h("div", { class: "card" }, h("div", { class: "toolbar" }, h("div", { class: "search" }, ico("search", "ico sm"), search), info), grid, pager);
}

/* ================= Tải ảnh lên ================= */

function dropZone({ multiple, accept = "image/jpeg,image/png,image/webp", label, hint, onFiles }) {
  const input = h("input", { type: "file", multiple, accept, hidden: true });
  const zone = h("div", { class: "drop", tabindex: 0, role: "button" }, h("b", {}, label), h("span", { class: "muted" }, hint), input);
  zone.onclick = (e) => { if (e.target !== input) input.click(); };
  zone.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } };
  zone.ondragover = (e) => { e.preventDefault(); zone.classList.add("over"); };
  zone.ondragleave = () => zone.classList.remove("over");
  zone.ondrop = (e) => { e.preventDefault(); zone.classList.remove("over"); if (e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]); };
  input.onchange = () => { if (input.files.length) onFiles([...input.files]); input.value = ""; };
  return zone;
}

// Tải nhiều ảnh theo từng đợt 15 ảnh; trả kết quả gộp
async function uploadFiles(files, mssv, overwrite, onProgress) {
  const all = [];
  for (let i = 0; i < files.length; i += 15) {
    const fd = new FormData();
    for (const f of files.slice(i, i + 15)) fd.append("files", f, f.name);
    fd.append("mssv", mssv || "");
    fd.append("overwrite", overwrite ? "true" : "false");
    try {
      const r = await api("/photos", { method: "POST", body: fd });
      all.push(...r.results);
    } catch (e) {
      for (const f of files.slice(i, i + 15)) all.push({ file: f.name, status: "error", reason: e.message });
    }
    if (onProgress) onProgress(Math.min(files.length, i + 15), files.length);
  }
  const count = (s) => all.filter((r) => r.status === s).length;
  toast(`Mới ${count("new")}, thay ${count("replaced")}, bỏ qua ${count("skip")}, lỗi ${count("error")}.`, count("error") > 0);
  return all;
}

const STATUS = { new: ["Đã thêm", "ok"], replaced: ["Đã thay", "ok"], skip: ["Bỏ qua", "warn"], error: ["Lỗi", "err"] };

async function viewUpload() {
  const mssv = h("input", { maxlength: 20, placeholder: "Để trống: lấy MSSV từ tên file / thư mục", autocapitalize: "characters" });
  const over = h("input", { type: "checkbox" });
  const opts = h("div", { class: "grid2" }, field("Gán tất cả cho MSSV (tuỳ chọn)", mssv),
    h("label", { class: "check" }, over, h("span", {}, "Ghi đè ảnh trùng tên (mặc định: bỏ qua ảnh đã có)")));

  const progress = h("div", { class: "progress", hidden: true }, h("i"));
  const results = h("div");
  const setBar = (bar, a, b) => { bar.hidden = false; bar.firstChild.style.width = pct(a, b) + "%"; };
  const files = h("div", { class: "card" }, h("h3", {}, "Ảnh lẻ (nhiều file)"),
    null,
    dropZone({ multiple: true, label: "Kéo thả ảnh vào đây hoặc bấm để chọn", hint: "JPG, PNG, WEBP · tối đa 40 MB mỗi ảnh",
      onFiles: async (list) => {
        results.replaceChildren(h("p", { class: "muted" }, `Đang tải ${list.length} ảnh…`));
        const r = await uploadFiles(list, mssv.value.trim(), over.checked, (a, b) => setBar(progress, a, b));
        BUST = Date.now();
        results.replaceChildren(h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["File", "MSSV", "Kết quả", "Ghi chú"].map((t) => h("th", {}, t)))),
          h("tbody", {}, r.map((x) => h("tr", {}, h("td", { class: "small" }, x.file),
            h("td", {}, x.mssv ? h("a", { href: "#/sinh-vien/" + x.mssv, class: "mono" }, x.mssv) : "—"),
            h("td", {}, h("span", { class: "badge " + STATUS[x.status][1] }, STATUS[x.status][0])),
            h("td", { class: "small" }, x.reason || (x.known === false ? "MSSV chưa có trong danh sách mã 6 số" : x.name || ""))))))));
      } }), progress, results);

  const zipBar = h("div", { class: "progress", hidden: true }, h("i"));
  const zipNote = h("p", { class: "muted" });
  const zip = h("div", { class: "card" }, h("h3", {}, "File zip"),
    null,
    dropZone({ multiple: false, accept: ".zip,application/zip", label: "Chọn file .zip", hint: "Tối đa 1 GB mỗi lần",
      onFiles: (list) => {
        const f = list[0];
        if (!/\.zip$/i.test(f.name)) return toast("Hãy chọn file .zip", true);
        const fd = new FormData(); fd.append("file", f, f.name); fd.append("mssv", mssv.value.trim()); fd.append("overwrite", over.checked ? "true" : "false");
        const xhr = new XMLHttpRequest();
        xhr.open("POST", API + "/import/zip");
        xhr.setRequestHeader("X-Admin-Session", getSession());
        xhr.upload.onprogress = (e) => { if (e.lengthComputable) { setBar(zipBar, e.loaded, e.total); zipNote.textContent = `Đang gửi ${bytes(e.loaded)} / ${bytes(e.total)}…`; } };
        xhr.onload = () => {
          let d = {}; try { d = JSON.parse(xhr.responseText); } catch { /* không phải JSON */ }
          if (xhr.status >= 400) { zipNote.textContent = detailText(d, xhr.status); toast(zipNote.textContent, true); return; }
          zipNote.textContent = "Đã gửi xong, đang xử lý trên máy chủ…"; pollJob(true);
        };
        xhr.onerror = () => { zipNote.textContent = "Mất kết nối khi gửi file."; };
        xhr.send(fd);
      } }), zipBar, zipNote);

  const link = h("input", { type: "url", placeholder: "https://drive.google.com/drive/folders/…" });
  const drive = h("div", { class: "card" }, h("h3", {}, "Thư mục Google Drive"),
    h("p", { class: "muted" }, "Thư mục phải chia sẻ \"Bất kỳ ai có đường liên kết\". Lưu ý: Drive giới hạn lượng tải bằng API, thư mục rất lớn có thể bị chặn giữa chừng (thử lại sau ~24 giờ, ảnh đã có sẽ được bỏ qua)."),
    h("div", { class: "row" }, h("div", { class: "grow" }, link),
      h("button", { class: "btn primary", onclick: () => guard(async () => {
        await api("/import/drive", { method: "POST", json: { link: link.value.trim(), mssv: mssv.value.trim(), overwrite: over.checked } });
        pollJob(true);
      }, "Đã bắt đầu nhập từ Drive.") }, "Bắt đầu nhập")));

  const jobBox = h("div", { class: "card" });
  const drawJob = (j) => {
    if (!jobBox.isConnected && jobBox.parentNode) return;
    if (!j || j.state === "idle") { jobBox.replaceChildren(h("h3", {}, "Việc nhập ảnh"), h("p", { class: "muted" }, "Chưa có việc nào kể từ khi máy chủ khởi động.")); return; }
    const states = { running: ["Đang chạy", "warn"], done: ["Xong", "ok"], cancelled: ["Đã dừng", "warn"], error: ["Lỗi", "err"] };
    const bar = h("div", { class: "progress" }, barFill(pct(j.done, j.total)));
    jobBox.replaceChildren(
      h("div", { class: "card-head" }, h("h3", {}, "Việc nhập ảnh"), h("span", { class: "badge " + states[j.state][1] }, states[j.state][0]), h("span", { class: "sp" }),
        j.state === "running" ? h("button", { class: "btn sm danger", onclick: () => guard(() => api("/import/cancel", { method: "POST" }), "Đang dừng…") }, "Dừng") : null),
      h("p", {}, j.note, h("span", { class: "muted" }, ` · bởi ${j.by}`)), bar,
      h("p", { class: "muted" }, `${num(j.done)}/${num(j.total)} · mới ${num(j.new)} · thay ${num(j.replaced)} · bỏ qua ${num(j.skipped)} · lỗi ${num(j.failed)}`),
      j.unknown_mssv && j.unknown_mssv.length ? h("p", { class: "note" }, `MSSV chưa có trong danh sách mã 6 số (${j.unknown_mssv.length}): ${j.unknown_mssv.slice(0, 40).join(", ")}${j.unknown_mssv.length > 40 ? "…" : ""}`) : null,
      j.errors && j.errors.length ? h("ol", { class: "log-list" }, j.errors.slice(-100).map((e) => h("li", {}, e))) : null);
  };
  drawJob(lastJob);
  const onJob = (e) => { if (!jobBox.isConnected) { document.removeEventListener("yb-job", onJob); return; } drawJob(e.detail); };
  document.addEventListener("yb-job", onJob);
  pollJob(true);
  return [h("div", { class: "card" }, h("h3", {}, "Tuỳ chọn chung"), h("p", {}), opts), files, zip, drive, jobBox];
}

/* ================= Danh sách & mã 6 số ================= */

function editRef(r, after) {
  const isNew = !r;
  const m = h("input", { value: r ? r.mssv : "", maxlength: 20, disabled: !isNew, autocapitalize: "characters" });
  const n = h("input", { value: r ? r.name : "", maxlength: 200 });
  const c = h("input", { value: r ? r.codes.join(" ") : "", placeholder: "VD: 123456 (để trống: tạo mã ngẫu nhiên)" });
  return dialog({ title: isNew ? "Thêm sinh viên" : `Sửa ${r.mssv}`,
    body: [field("MSSV", m), field("Họ tên", n), field("Mã 6 số", c, "Nhiều mã cách nhau bằng dấu cách. Mã đổi thì mã cũ không dùng được nữa."),
      isNew ? null : h("button", { class: "btn sm", type: "button", onclick: () => { c.value = ""; } }, "Xoá mã cũ để tạo mã mới")],
    actions: [{ label: "Lưu", run: async () => {
      const codes = c.value.split(/[\s,;]+/).filter(Boolean);
      const d = await api("/refs/" + encodeURIComponent(m.value.trim()), { method: "PUT", json: { name: n.value.trim(), codes } });
      toast(`Đã lưu ${d.mssv}: mã ${d.codes.join(", ")}`);
      if (after) after();
    } }] });
}

async function viewRefs() {
  const all = (await api("/refs")).results;
  const state = { q: "", page: 1 };
  const tbody = h("tbody");
  const info = h("span", { class: "muted" });
  const pager = h("div", { class: "pager" });
  const draw = () => {
    const q = state.q.toLowerCase();
    const rows = q ? all.filter((r) => r.mssv.toLowerCase().includes(q) || r.name.toLowerCase().includes(q) || r.codes.some((c) => c.includes(q))) : all;
    const pages = Math.max(1, Math.ceil(rows.length / 100));
    state.page = Math.min(state.page, pages);
    info.textContent = `${num(rows.length)} sinh viên`;
    tbody.replaceChildren(...rows.slice((state.page - 1) * 100, state.page * 100).map((r) => h("tr", {},
      h("td", {}, h("a", { class: "mono", href: "#/sinh-vien/" + r.mssv }, r.mssv)), h("td", {}, r.name || "—"),
      h("td", {}, h("div", { class: "codes" }, r.codes.map((c) => h("span", {}, c)))),
      h("td", { class: "num" }, r.photos ? num(r.photos) : h("span", { class: "badge warn" }, "0")),
      h("td", {}, h("div", { class: "row" },
        h("button", { class: "btn sm ghost", onclick: () => editRef(r, rerender) }, "Sửa"),
        h("button", { class: "btn sm ghost danger", onclick: async () => {
          if (!await confirmBox("Xoá khỏi danh sách?", `Xoá ${r.mssv} ${r.name} khỏi danh sách mã 6 số. Ảnh vẫn giữ nguyên nhưng sinh viên sẽ không tra cứu được.`, "Xoá", true)) return;
          guard(async () => { await api("/refs/" + r.mssv, { method: "DELETE" }); rerender(); }, "Đã xoá khỏi danh sách.");
        } }, "Xoá"))))));
    pager.replaceChildren(h("button", { class: "btn sm", disabled: state.page <= 1, onclick: () => { state.page--; draw(); } }, "‹ Trước"), `Trang ${state.page}/${pages}`,
      h("button", { class: "btn sm", disabled: state.page >= pages, onclick: () => { state.page++; draw(); } }, "Sau ›"));
  };
  draw();
  const missingCount = (await api("/overview")).photosWithoutCodes;
  const tools = h("div", { class: "toolbar" },
    h("div", { class: "search" }, ico("search", "ico sm"), h("input", { type: "search", placeholder: "Tìm MSSV, họ tên hoặc mã…", oninput: debounce((e) => { state.q = e.target.value.trim(); state.page = 1; draw(); }, 150) })),
    h("button", { class: "btn primary", onclick: () => editRef(null, rerender) }, "+ Thêm"),
    h("button", { class: "btn", onclick: importRefs }, ico("upload", "ico sm"), "Nhập CSV"),
    can("yb.export") ? h("button", { class: "btn", onclick: () => guard(() => download("/refs.csv")) }, ico("download", "ico sm"), "Xuất CSV") : null);
  const head = [];
  if (missingCount) {
    head.push(h("p", { class: "note" }, `${num(missingCount)} MSSV đã có ảnh nhưng chưa có mã 6 số. `,
      h("button", { class: "btn sm gold", onclick: async () => {
        if (!await confirmBox("Tạo mã 6 số?", `Tạo mã ngẫu nhiên cho ${missingCount} MSSV có ảnh mà chưa có mã. Họ tên để trống, có thể sửa sau.`, "Tạo mã")) return;
        guard(async () => { const r = await api("/refs/generate", { method: "POST", json: { missing: true } }); toast(`Đã tạo mã cho ${r.created} MSSV.`); rerender(); });
      } }, "Tạo mã cho các MSSV này")));
  }
  return [...head, h("div", { class: "card" }, tools, h("div", { class: "toolbar" }, h("span", { class: "grow" }), info),
    h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["MSSV", "Họ tên", "Mã 6 số", "Ảnh", ""].map((t, i) => h("th", { class: i === 3 ? "num" : "" }, t)))), tbody)), pager),
    null];
}

function importRefs() {
  const file = h("input", { type: "file", accept: ".csv,text/csv" });
  const mode = h("select", {}, h("option", { value: "merge" }, "Gộp: thêm mới, cập nhật tên, giữ người cũ"), h("option", { value: "replace" }, "Thay toàn bộ danh sách bằng file này"));
  const preview = h("div");
  let checked = null;
  const send = async (dry) => {
    if (!file.files[0]) throw new Error("Hãy chọn file CSV.");
    const fd = new FormData(); fd.append("file", file.files[0]); fd.append("mode", mode.value); fd.append("dry_run", dry ? "true" : "false");
    return api("/refs/import", { method: "POST", body: fd });
  };
  const show = (r) => preview.replaceChildren(h("dl", { class: "kv" },
    h("dt", {}, "Số dòng đọc được"), h("dd", {}, num(r.rows)), h("dt", {}, "Sinh viên mới"), h("dd", {}, num(r.added)),
    h("dt", {}, "Đổi họ tên"), h("dd", {}, num(r.updated)), h("dt", {}, "Mã tạo mới"), h("dd", {}, num(r.new_codes)),
    h("dt", {}, "Bị bỏ khỏi danh sách"), h("dd", {}, num(r.removed)), h("dt", {}, "Tổng sau khi nhập"), h("dd", {}, num(r.total_after))),
    r.problems.length ? h("ol", { class: "log-list" }, r.problems.map((p) => h("li", {}, p))) : null);
  file.onchange = mode.onchange = () => { checked = null; preview.replaceChildren(); };
  dialog({ title: "Nhập danh sách sinh viên & mã", wide: true,
    body: [h("p", { class: "muted" }, "File CSV 3 cột: Họ tên, MSSV, Mã 6 số (mã để trống thì tự tạo). Có hoặc không có dòng tiêu đề; phân cách bằng dấu phẩy, chấm phẩy hoặc tab. Bấm Kiểm tra để xem trước, chưa ghi gì."),
      field("File CSV", file), field("Cách nhập", mode), preview],
    actions: [
      { label: "Kiểm tra", cls: "", run: async () => { checked = await send(true); show(checked); return false; } },
      { label: "Nhập", run: async () => {
        if (!checked) throw new Error("Hãy bấm Kiểm tra trước để xem kết quả.");
        if (checked.removed && !confirm(`Thao tác sẽ bỏ ${checked.removed} sinh viên khỏi danh sách. Tiếp tục?`)) return false;
        const r = await send(false);
        toast(`Đã nhập: thêm ${r.added}, đổi tên ${r.updated}, tạo mã ${r.new_codes}.`);
        rerender();
      } }] });
}

/* ================= Kiểm tra dữ liệu ================= */

async function viewIntegrity() {
  const d = await api("/integrity");
  const missing = h("div", { class: "card" }, h("h3", {}, `Có trong danh sách nhưng mất file (${num(d.missing_total)})`),
    h("p", { class: "muted" }, "Sinh viên sẽ thấy ảnh lỗi. Tải lại ảnh cho MSSV đó, hoặc bỏ dòng này khỏi danh sách."),
    d.missing.length ? h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "MSSV"), h("th", {}, "Tên file"), h("th", {}, ""))),
      h("tbody", {}, d.missing.map((p) => h("tr", {}, h("td", {}, h("a", { class: "mono", href: "#/sinh-vien/" + p.mssv }, p.mssv)), h("td", {}, p.name),
        h("td", {}, can("yb.delete") ? h("button", { class: "btn sm danger", onclick: () => forgetMissing(p) }, "Bỏ khỏi danh sách") : null))))))
      : h("p", { class: "badge ok" }, "Không có"));
  const extra = h("div", { class: "card" }, h("h3", {}, `File trên ổ đĩa chưa có trong danh sách (${num(d.extra_total)})`),
    h("p", { class: "muted" }, "Ảnh nằm trong thư mục MSSV nhưng sinh viên chưa thấy được."),
    d.extra.length ? h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "MSSV"), h("th", {}, "Tên file"), h("th", { class: "num" }, "Dung lượng"), h("th", {}, ""))),
      h("tbody", {}, d.extra.map((p) => h("tr", {}, h("td", { class: "mono" }, p.mssv), h("td", {}, p.name), h("td", { class: "num" }, bytes(p.size)),
        h("td", {}, can("yb.photos") ? h("button", { class: "btn sm", onclick: () => guard(async () => {
          await api("/integrity/register", { method: "POST", json: { mssv: p.mssv, name: p.name } }); rerender();
        }, "Đã đưa vào danh sách ảnh.") }, "Đưa vào danh sách") : null))))))
      : h("p", { class: "badge ok" }, "Không có"));
  return [missing, extra];
}

/* ================= Thùng rác ================= */

async function viewTrash() {
  const rows = await api("/trash");
  const total = rows.reduce((s, r) => s + (r.size || 0), 0);
  const purge = async (days) => {
    const text = days ? `Xoá hẳn các ảnh đã nằm trong thùng rác hơn ${days} ngày. Không khôi phục được nữa.` : "Xoá hẳn toàn bộ ảnh trong thùng rác. Không khôi phục được nữa.";
    if (!await confirmBox("Dọn thùng rác?", text, "Xoá hẳn", true)) return;
    guard(async () => { const r = await api("/trash/purge", { method: "POST", json: { older_than_days: days ?? null } }); toast(`Đã xoá hẳn ${r.purged} ảnh.`); rerender(); });
  };
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h3", {}, `${num(rows.length)} ảnh · ${bytes(total)}`), h("span", { class: "sp" }),
      h("button", { class: "btn sm", disabled: !rows.length, onclick: () => purge(30) }, "Xoá hẳn ảnh cũ hơn 30 ngày"),
      h("button", { class: "btn sm danger", disabled: !rows.length, onclick: () => purge(null) }, "Dọn sạch")),
    rows.length ? h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["MSSV", "Tên file", "Dung lượng", "Người xoá", "Lúc xoá", ""].map((t, i) => h("th", { class: i === 2 ? "num" : "" }, t)))),
      h("tbody", {}, rows.map((r) => h("tr", {},
        h("td", {}, h("a", { class: "mono", href: "#/sinh-vien/" + r.mssv }, r.mssv)), h("td", {}, r.name, r.missing ? h("span", { class: "badge err" }, " mất file") : null),
        h("td", { class: "num" }, bytes(r.size)), h("td", {}, r.deleted_by), h("td", { class: "small" }, dt(r.deleted_at)),
        h("td", {}, h("div", { class: "row" },
          r.missing ? null : h("button", { class: "btn sm ghost", onclick: () => openLb(`/trash/${r.id}/file`, `${r.mssv} · ${r.name} (trong thùng rác)`) }, "Xem"),
          r.missing ? null : h("button", { class: "btn sm", onclick: () => guard(async () => { const x = await api(`/trash/${r.id}/restore`, { method: "POST" }); toast(`Đã khôi phục ${x.mssv}/${x.name}`); rerender(); }) }, "Khôi phục"),
          h("button", { class: "btn sm ghost danger", onclick: async () => {
            if (!await confirmBox("Xoá hẳn?", `Xoá hẳn ${r.mssv}/${r.name}. Không khôi phục được nữa.`, "Xoá hẳn", true)) return;
            guard(async () => { await api(`/trash/${r.id}`, { method: "DELETE" }); rerender(); }, "Đã xoá hẳn.");
          } }, "Xoá hẳn"))))))))
      : h("p", { class: "empty" }, "Thùng rác trống."));
}

/* ================= Ảnh buổi lễ ================= */

async function viewCeremony() {
  const d = await api("/ceremony");
  const e = d.event;
  if (!e) return h("p", { class: "note" }, "Chưa có sự kiện ảnh buổi lễ trong Album (YB_EVENT).");
  const sw = h("input", { type: "checkbox", checked: e.search_on, disabled: !can("yb.ceremony") });
  sw.onchange = async () => {
    const on = sw.checked;
    if (!await confirmBox(on ? "Mở tìm ảnh?" : "Tắt tìm ảnh?", on ? "Sinh viên (đã làm khảo sát) sẽ tìm được ảnh buổi lễ bằng selfie." : "Sinh viên sẽ không tìm được ảnh buổi lễ cho tới khi mở lại.", on ? "Mở" : "Tắt", !on)) { sw.checked = !on; return; }
    guard(async () => { await api("/ceremony/search", { method: "PUT", json: { on } }); rerender(); }, on ? "Đã mở tìm ảnh." : "Đã tắt tìm ảnh.");
  };
  return [
    ...matchSection(),
    h("div", { class: "stats" },
      stat("Ảnh đã nhận diện", num(e.photos), `mới nhất ${dt(e.last_photo_at)}`),
      stat("Khuôn mặt", num(e.faces), e.photos ? `~${(e.faces / e.photos).toFixed(1)} mặt mỗi ảnh` : ""),
      stat("Ảnh lỗi", num(e.errors), "không đọc được", { warn: e.errors > 0 }),
      stat("Phiếu khảo sát", `${num(d.survey.done)} / ${num(d.survey.tickets)}`, "đã nộp / đã mở phiếu", { bar: pct(d.survey.done, d.survey.tickets), href: "#/khao-sat" })),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, e.name), h("span", { class: "sp" }),
      h("label", { class: "switch" }, sw, h("span", {}, "Cho tìm ảnh bằng selfie"))),
      h("dl", { class: "kv" }, h("dt", {}, "Mã sự kiện"), h("dd", { class: "mono" }, e.slug), h("dt", {}, "Thư mục ảnh gốc"), h("dd", { class: "mono" }, e.source_dir),
        h("dt", {}, "Cho tải ảnh gốc"), h("dd", {}, e.allow_original ? "Có" : "Không (chỉ bản xem trước)"),
        h("dt", {}, "Sự kiện"), h("dd", {}, e.is_active ? "Đang mở" : "Đã đóng")),
      null),
    h("div", { class: "card" }, h("h3", {}, `Ảnh lỗi (${num(d.errors.length)})`), d.errors.length
      ? h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "File"), h("th", {}, "Lỗi"))), h("tbody", {}, d.errors.map((x) => h("tr", {}, h("td", { class: "mono" }, x.path), h("td", { class: "small" }, x.error || ""))))))
      : h("p", { class: "muted" }, "Không có ảnh lỗi.")),
  ];
}

/* Khớp ảnh kỷ yếu với ảnh buổi lễ: quét khuôn mặt chạy nền trên máy chủ (app/yb_match.py) */
function matchSection() {
  const st = { q: "", status: "all", page: 1 };
  const statsBox = h("div", { class: "stats" });
  const jobBox = h("div", { class: "match-job" });
  const tbody = h("tbody");
  const info = h("span", { class: "muted" });
  const pager = h("div", { class: "pager" });
  const detail = h("div", { class: "card", hidden: true });
  let timer = null;

  const run = async (mssv) => {
    const all = !mssv;
    if (all && !await confirmBox("Quét lại toàn bộ?", "Nhận diện khuôn mặt trong ảnh kỷ yếu của mọi sinh viên rồi tìm trong ảnh buổi lễ. Kết quả cũ của từng sinh viên được thay bằng kết quả mới. Chạy nền vài phút, có thể đóng trang.", "Bắt đầu quét")) return;
    await guard(async () => { await api("/ceremony/matches/run", { method: "POST", json: { mssv: all ? [] : [mssv] } }); await load(); },
      all ? "Đã bắt đầu quét." : `Đang quét lại ${mssv}…`);
  };

  const showPhotos = async (r) => {
    const d = await api("/ceremony/matches/" + encodeURIComponent(r.mssv));
    detail.hidden = false;
    detail.replaceChildren(
      h("div", { class: "card-head" }, h("h3", {}, `${d.mssv} · ${d.name || "—"}: ${num(d.photos.length)} ảnh buổi lễ`), h("span", { class: "sp" }),
        h("button", { class: "btn sm ghost", onclick: () => { detail.hidden = true; } }, "Đóng")),
      d.photos.length ? h("div", { class: "photos" }, d.photos.map((x) => h("div", { class: "ph" },
        h("button", { class: "img", type: "button", onclick: () => openLb(`/ceremony/matched-photo/${x.id}?size=p`, `${d.mssv} · ${x.name} · độ giống ${Math.round(x.score * 100)}%`) },
          lazyImg(`/ceremony/matched-photo/${x.id}?size=t`, x.name)),
        h("div", { class: "cap" }, h("b", {}, x.name), `Độ giống ${Math.round(x.score * 100)}%`))))
        : h("p", { class: "empty" }, "Không tìm thấy ảnh buổi lễ nào có sinh viên này."));
    detail.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const drawJob = (j) => {
    if (j.state === "running") {
      jobBox.replaceChildren(h("p", {}, h("b", {}, `Đang quét (${j.scope}): ${num(j.done)}/${num(j.total)} sinh viên`),
        ` · ${num(j.matched)} có ảnh · ${num(j.no_match)} không thấy · ${num(j.no_face)} không nhận ra mặt · ${num(j.failed)} lỗi`),
        h("div", { class: "progress" }, barFill(pct(j.done, j.total))),
        can("yb.ceremony") ? h("div", { class: "row" }, h("button", { class: "btn sm ghost danger", onclick: () => guard(async () => { await api("/ceremony/matches/cancel", { method: "POST" }); await load(); }, "Đã yêu cầu dừng.") }, "Dừng")) : null);
      return;
    }
    const last = j.last;
    const lines = [];
    if (j.state && j.state !== "idle") lines.push(h("p", { class: "small" }, `Đợt vừa chạy (${j.scope}): ${{ done: "xong", cancelled: "đã dừng", error: "lỗi" }[j.state] || j.state}, ${num(j.done)}/${num(j.total)} sinh viên, ${num(j.matched)} có ảnh.`));
    lines.push(h("p", { class: "muted small" }, last
      ? `Quét toàn bộ gần nhất: ${dt(last.at)} (${last.by}) · ${num(last.matched)}/${num(last.total)} sinh viên có ảnh buổi lễ · ${num(last.no_face)} ảnh kỷ yếu không nhận ra mặt · ${num(last.failed)} lỗi.`
      : "Chưa quét toàn bộ lần nào."));
    if (j.errors && j.errors.length) lines.push(h("details", {}, h("summary", {}, `${num(j.errors.length)} lỗi`), h("ul", { class: "log-list" }, j.errors.map((e) => h("li", {}, e)))));
    jobBox.replaceChildren(...lines);
  };

  const load = async () => {
    clearTimeout(timer);
    const d = await api("/ceremony/matches?" + new URLSearchParams({ q: st.q, status: st.status, page: st.page }));
    const s = d.stats;
    statsBox.replaceChildren(
      stat("Sinh viên có ảnh kỷ yếu", num(s.students)),
      stat("Đã thấy trong ảnh buổi lễ", num(s.matched), `${pct(s.matched, s.students)}%`, { bar: pct(s.matched, s.students) }),
      stat("Chưa thấy", num(s.none), "không khớp hoặc chưa quét", { warn: false }),
      stat("Ảnh buổi lễ đã khớp", num(s.ceremony_photos), `${num(s.photos)} lượt sinh viên – ảnh`));
    drawJob(d.job);
    const pages = Math.max(1, Math.ceil(d.total / d.size));
    info.textContent = `${num(d.total)} sinh viên`;
    tbody.replaceChildren(...(d.items.length ? d.items.map((r) => h("tr", {},
      h("td", {}, h("a", { class: "mono", href: "#/sinh-vien/" + r.mssv }, r.mssv)), h("td", {}, r.name || "—"),
      h("td", { class: "num" }, num(r.yb_photos)),
      h("td", { class: "num" }, r.matches ? h("b", {}, num(r.matches)) : h("span", { class: "badge warn" }, "0")),
      h("td", { class: "small" }, r.matched_at ? dt(r.matched_at) : "—"),
      h("td", {}, h("div", { class: "row" },
        r.matches ? h("button", { class: "btn sm", onclick: () => guard(() => showPhotos(r)) }, "Xem ảnh") : null,
        can("yb.ceremony") ? h("button", { class: "btn sm ghost", disabled: d.job.state === "running", onclick: () => run(r.mssv) }, "Quét lại") : null))))
      : [h("tr", {}, h("td", { colspan: 6, class: "empty" }, "Không có sinh viên nào."))]));
    pager.replaceChildren(h("button", { class: "btn sm", disabled: st.page <= 1, onclick: () => { st.page--; guard(load); } }, "‹ Trước"), `Trang ${st.page}/${pages}`,
      h("button", { class: "btn sm", disabled: st.page >= pages, onclick: () => { st.page++; guard(load); } }, "Sau ›"));
    if (d.job.state === "running") timer = setTimeout(() => { if (card.isConnected) guard(load); }, 3000);
  };

  const status = h("select", { onchange: (e) => { st.status = e.target.value; st.page = 1; guard(load); } },
    [["all", "Tất cả sinh viên"], ["matched", "Đã thấy ảnh buổi lễ"], ["none", "Chưa thấy"]].map(([v, l]) => h("option", { value: v }, l)));
  const card = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h3", {}, "Khớp ảnh kỷ yếu với ảnh buổi lễ"), h("span", { class: "sp" }),
      can("yb.export") ? h("button", { class: "btn sm", onclick: () => guard(() => download("/ceremony/matches.csv?" + new URLSearchParams({ q: st.q, status: st.status }))) }, ico("download", "ico sm"), "Xuất CSV") : null,
      can("yb.ceremony") ? h("button", { class: "btn sm primary", onclick: () => run() }, "Quét lại toàn bộ") : null),
    null,
    statsBox, jobBox,
    h("div", { class: "toolbar" },
      h("div", { class: "search" }, ico("search", "ico sm"), h("input", { type: "search", placeholder: "Tìm MSSV hoặc họ tên…", oninput: debounce((e) => { st.q = e.target.value.trim(); st.page = 1; guard(load); }, 300) })),
      status, info),
    h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "MSSV"), h("th", {}, "Họ tên"), h("th", { class: "num" }, "Ảnh kỷ yếu"),
      h("th", { class: "num" }, "Ảnh buổi lễ"), h("th", {}, "Quét lúc"), h("th", {}))), tbody)),
    pager);
  guard(load);
  return [card, detail];
}

/* ================= Phiếu khảo sát buổi lễ ================= */

const SURVEY_Q = [
  ["viec_lam", "1. Tình hình việc làm"], ["khu_vuc", "2.1 Khu vực làm việc"], ["linh_vuc", "2.2 Lĩnh vực"],
  ["kenh", "2.3 Kênh tìm được việc"], ["kenh_truong", "2.3 Kênh thông tin của Trường"], ["ly_do", "3. Lý do chưa có việc"],
  ["hoc_tiep", "3. Hình thức học tiếp"], ["ho_tro", "4. Mong muốn Nhà trường hỗ trợ (tối đa 2)"],
];

function barList(title, items, total) {
  return h("div", { class: "card" }, h("h3", {}, title), items.length
    ? h("div", { class: "hbars" }, items.map((x) => h("div", { class: "hbar" },
      h("div", { class: "hbar-l" }, h("span", {}, x.label), h("b", {}, `${num(x.n)} · ${pct(x.n, total)}%`)),
      h("div", { class: "bar" }, barFill(pct(x.n, total))))))
    : h("p", { class: "muted" }, "Chưa có câu trả lời."));
}

async function viewSurvey() {
  const d = await api("/survey");
  const s = d.stats, cfg = d.settings;
  const manage = can("yb.ceremony");
  const SW = [
    ["open", "Hiện khối Ảnh buổi lễ trên trang chủ", "Tắt: trang yearbook hiện “Sắp mở”, không ai làm phiếu hay tìm ảnh được.",
      ["Mở khối Ảnh buổi lễ?", "Trang chủ yearbook sẽ hiện phiếu khảo sát và tìm ảnh bằng selfie."], ["Đóng khối Ảnh buổi lễ?", "Trang chủ sẽ hiện “Sắp mở”; người đã nộp phiếu cũng không tìm được ảnh cho tới khi mở lại."]],
    ["accepting", "Nhận phiếu mới", "Tắt: không nhận phiếu mới hay sửa phiếu; người đã nộp vẫn tìm ảnh được.",
      ["Mở nhận phiếu?", "Sinh viên lại nộp được phiếu khảo sát."], ["Ngừng nhận phiếu?", "Người chưa nộp sẽ không vào được bước tìm ảnh (trừ khi tắt “Bắt buộc khảo sát”)."]],
    ["required", "Bắt buộc nộp phiếu trước khi tìm ảnh", "Tắt: ai vào trang cũng tìm ảnh bằng selfie ngay, không cần phiếu.",
      ["Bắt buộc khảo sát?", "Sinh viên phải nộp phiếu rồi mới tìm được ảnh buổi lễ."], ["Bỏ bắt buộc khảo sát?", "Mọi người tìm ảnh được ngay mà không cần nộp phiếu."]],
  ];
  const switches = SW.map(([key, label, hint, onTxt, offTxt]) => {
    const input = h("input", { type: "checkbox", checked: !!cfg[key], disabled: !manage });
    input.onchange = async () => {
      const on = input.checked;
      const [t, txt] = on ? onTxt : offTxt;
      if (!await confirmBox(t, txt, on ? "Bật" : "Tắt", !on)) { input.checked = !on; return; }
      guard(async () => { await api("/survey/settings", { method: "PUT", json: { [key]: on } }); rerender(); }, "Đã lưu. Trang yearbook áp dụng trong vài giây.");
    };
    return h("div", { class: "sw-row" }, h("label", { class: "switch" }, input, h("span", {}, label)),
      key === "open" && cfg.open === null ? h("small", { class: "muted" }, "Đang theo GRAD_OPEN trong .env") : null);
  });
  const settingsCard = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h3", {}, "Điều khiển"), h("span", { class: "sp" }),
      cfg.updated_at ? h("small", { class: "muted" }, `Sửa lần cuối ${dt(cfg.updated_at)} · ${cfg.updated_by || ""}`) : null),
    h("div", { class: "sw-list" }, switches),
    manage ? null : h("p", { class: "muted small" }, "Cần quyền “Ảnh buổi lễ” (yb.ceremony) để thay đổi."));

  const co = (s.charts.viec_lam.find((x) => x.label === "Đã có việc làm") || {}).n || 0;
  const out = [
    h("div", { class: "stats" },
      stat("Phiếu đã nộp", num(s.total), `${num(s.inList)} / ${num(s.students)} sinh viên trong danh sách`, { bar: pct(s.inList, s.students) }),
      stat("Đã có việc làm", num(co), `${pct(co, s.total)}% số phiếu`),
      stat("Chưa có việc làm", num(s.total - co), `${pct(s.total - co, s.total)}% số phiếu`),
      stat("Trình duyệt đã nộp", `${num(s.ticketsDone)} / ${num(s.tickets)}`, "đã nộp / đã mở phiếu")),
    settingsCard,
  ];
  if (s.byDay.length) {
    const max = Math.max(...s.byDay.map((x) => x.n));
    out.push(h("div", { class: "card" }, h("h3", {}, "Số phiếu theo ngày"), h("div", { class: "hbars" }, s.byDay.slice(-30).map((x) => h("div", { class: "hbar" },
      h("div", { class: "hbar-l" }, h("span", {}, x.day.split("-").reverse().join("/")), h("b", {}, num(x.n))), h("div", { class: "bar" }, barFill(pct(x.n, max))))))));
  }
  out.push(h("div", { class: "grid2" }, SURVEY_Q.map(([k, t]) => barList(t, s.charts[k], k === "ho_tro" ? s.total : s.charts[k].reduce((a, x) => a + x.n, 0)))));
  if (can("yb.survey")) out.push(surveyTable());
  else out.push(h("p", { class: "muted small" }, "Cần quyền “Phiếu khảo sát” (yb.survey) để xem từng phiếu."));
  return out;
}

function surveyTable() {
  const st = { q: "", viec_lam: "", page: 1 };
  const tbody = h("tbody");
  const info = h("span", { class: "muted" });
  const pager = h("div", { class: "pager" });

  const showOne = async (mssv) => {
    const d = await api("/survey/responses/" + encodeURIComponent(mssv));
    const r = d.row;
    const rows = Object.entries(d.labels).filter(([k]) => r[k] !== null && r[k] !== "").flatMap(([k, l]) => [h("dt", {}, l), h("dd", { class: k === "gop_y" || k === "ho_tro" ? "pre" : "" }, k === "ho_tro" ? r[k].split(" | ").join("\n") : r[k])]);
    rows.push(h("dt", {}, "Nộp lúc"), h("dd", {}, dt(r.created_at)), h("dt", {}, "Sửa lúc"), h("dd", {}, dt(r.updated_at)));
    dialog({ title: `Phiếu của ${r.mssv}`, wide: true, body: [h("dl", { class: "kv" }, rows)] });
  };
  const remove = async (r) => {
    const reset = h("input", { type: "checkbox", checked: true });
    const ok = await dialog({ title: `Xoá phiếu của ${r.mssv}?`, body: [
      h("p", {}, `${r.ho_ten} · ${r.email}. Câu trả lời bị xoá hẳn, không khôi phục được.`),
      h("label", { class: "check" }, reset, h("span", {}, "Bắt làm lại: trình duyệt đã nộp phiếu này phải nộp lại mới tìm được ảnh")),
    ], actions: [{ label: "Xoá phiếu", cls: "danger", run: () => api(`/survey/responses/${encodeURIComponent(r.mssv)}/delete`, { method: "POST", json: { reset_ticket: reset.checked } }) }] });
    if (ok) { toast("Đã xoá phiếu."); guard(load); }
  };

  const load = async () => {
    const d = await api("/survey/responses?" + new URLSearchParams({ q: st.q, viec_lam: st.viec_lam, page: st.page }));
    const pages = Math.max(1, Math.ceil(d.total / d.size));
    info.textContent = `${num(d.total)} phiếu`;
    tbody.replaceChildren(...(d.items.length ? d.items.map((r) => h("tr", {},
      h("td", {}, h("a", { class: "mono", href: "#/sinh-vien/" + r.mssv }, r.mssv)), h("td", {}, r.ho_ten),
      h("td", { class: "small" }, r.email), h("td", { class: "small mono" }, r.phone),
      h("td", {}, h("span", { class: "badge " + (r.viec_lam === "Đã có việc làm" ? "ok" : "gold") }, r.viec_lam)),
      h("td", { class: "small" }, dt(r.updated_at)),
      h("td", {}, h("div", { class: "row" },
        h("button", { class: "btn sm", onclick: () => guard(() => showOne(r.mssv)) }, "Xem"),
        h("button", { class: "btn sm ghost danger", onclick: () => remove(r) }, "Xoá")))))
      : [h("tr", {}, h("td", { colspan: 7, class: "empty" }, "Chưa có phiếu nào."))]));
    pager.replaceChildren(h("button", { class: "btn sm", disabled: st.page <= 1, onclick: () => { st.page--; guard(load); } }, "‹ Trước"), `Trang ${st.page}/${pages}`,
      h("button", { class: "btn sm", disabled: st.page >= pages, onclick: () => { st.page++; guard(load); } }, "Sau ›"));
  };
  const filter = h("select", { onchange: (e) => { st.viec_lam = e.target.value; st.page = 1; guard(load); } },
    [["", "Tất cả"], ["co", "Đã có việc làm"], ["chua", "Chưa có việc làm"]].map(([v, l]) => h("option", { value: v }, l)));
  guard(load);
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h3", {}, "Từng phiếu"), h("span", { class: "sp" }),
      can("yb.export") ? h("button", { class: "btn sm", onclick: () => guard(() => download("/survey.csv?" + new URLSearchParams({ q: st.q, viec_lam: st.viec_lam }))) }, ico("download", "ico sm"), "Xuất CSV") : null),
    h("div", { class: "toolbar" },
      h("div", { class: "search" }, ico("search", "ico sm"), h("input", { type: "search", placeholder: "Tìm MSSV, họ tên, email, SĐT…", oninput: debounce((e) => { st.q = e.target.value.trim(); st.page = 1; guard(load); }, 300) })),
      filter, info),
    h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["MSSV", "Họ tên", "Email", "SĐT", "Việc làm", "Nộp / sửa lúc", ""].map((t) => h("th", {}, t)))), tbody)),
    pager);
}

/* ================= Tra cứu & tải ảnh ================= */

async function viewActivity(_arg, query) {
  const mssv = h("input", { placeholder: "Lọc theo MSSV", value: query.get("mssv") || "", maxlength: 20 });
  const body = h("div");
  let tab = "lookups";
  const tabs = h("div", { class: "tabs" });
  let data = null;
  const draw = () => {
    tabs.replaceChildren(...[["lookups", "Tra cứu"], ["downloads", "Tải ảnh"]].map(([k, l]) => h("button", { class: tab === k ? "on" : "", type: "button", onclick: () => { tab = k; draw(); } }, l)));
    const rows = data[tab];
    body.replaceChildren(rows.length ? h("div", { class: "tbl-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, (tab === "lookups" ? ["Thời gian", "MSSV", "IP", "Kết quả"] : ["Thời gian", "MSSV", "Loại", "IP"]).map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", { class: "small" }, dt(r.at)),
        h("td", {}, r.mssv ? h("a", { class: "mono", href: "#/sinh-vien/" + r.mssv }, r.mssv) : "—"),
        tab === "lookups" ? [h("td", { class: "small" }, r.ip), h("td", {}, h("span", { class: "badge " + (r.ok ? "ok" : "err") }, r.ok ? "Thành công" : "Không thành công"))]
          : [h("td", {}, kindName(r.kind)), h("td", { class: "small" }, r.ip)])))))
      : h("p", { class: "empty" }, "Chưa có."));
  };
  const load = async () => { data = await api("/activity?" + new URLSearchParams({ mssv: mssv.value.trim() })); draw(); };
  mssv.oninput = debounce(() => guard(load), 400);
  await load();
  return h("div", { class: "card" }, h("div", { class: "toolbar" }, h("div", { class: "grow" }, mssv), h("span", { class: "muted" }, "300 lượt gần nhất")), tabs, body);
}

/* ================= Nhật ký thao tác ================= */

async function viewLogs() {
  const st = { username: "", q: "", since: "", until: "", page: 1 };
  const user = h("select", { onchange: (e) => { st.username = e.target.value; st.page = 1; guard(load); } });
  const q = h("input", { type: "search", placeholder: "Tìm trong thao tác / chi tiết", oninput: debounce((e) => { st.q = e.target.value; st.page = 1; guard(load); }) });
  const since = h("input", { type: "date", onchange: (e) => { st.since = e.target.value; st.page = 1; guard(load); } });
  const until = h("input", { type: "date", onchange: (e) => { st.until = e.target.value; st.page = 1; guard(load); } });
  const tbody = h("tbody");
  const pager = h("div", { class: "pager" });
  let usersLoaded = false;
  const load = async () => {
    const d = await api("/logs?" + new URLSearchParams({ ...st, limit: 100 }));
    if (!usersLoaded) { user.replaceChildren(h("option", { value: "" }, "Mọi tài khoản"), ...d.usernames.map((u) => h("option", { value: u }, u))); usersLoaded = true; }
    tbody.replaceChildren(...d.results.map((r) => h("tr", {}, h("td", { class: "small" }, dt(r.at)), h("td", {}, r.username),
      h("td", {}, r.action.replace(/^Yearbook: /, "")), h("td", { class: "small" }, r.detail))));
    if (!d.results.length) tbody.append(h("tr", {}, h("td", { colspan: 4, class: "empty" }, "Không có thao tác nào.")));
    pager.replaceChildren(h("span", {}, `${num(d.total)} dòng`),
      h("button", { class: "btn sm", disabled: st.page <= 1, onclick: () => { st.page--; guard(load); } }, "‹ Trước"), `Trang ${d.page}/${d.pages}`,
      h("button", { class: "btn sm", disabled: st.page >= d.pages, onclick: () => { st.page++; guard(load); } }, "Sau ›"));
  };
  await load();
  return h("div", { class: "card" }, h("div", { class: "toolbar" }, user, h("div", { class: "search" }, ico("search", "ico sm"), q), since, until,
    h("button", { class: "btn", onclick: () => guard(() => download("/logs.csv?" + new URLSearchParams(st))) }, ico("download", "ico sm"), "Xuất CSV")),
    h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Thời gian", "Tài khoản", "Thao tác", "Chi tiết"].map((t) => h("th", {}, t)))), tbody)), pager);
}

/* ================= Tài khoản ================= */

async function viewAdmins() {
  const [admins, roleData] = await Promise.all([api("/admins"), api("/roles")]);
  const roles = roleData.roles;
  const roleSelect = (value) => {
    const s = h("select", {}, roles.map((r) => h("option", { value: r.id }, r.name + (r.is_system ? " (toàn quyền)" : ""))));
    if (value) s.value = value; else { const yb = roles.find((r) => r.name === "Yearbook – Chỉ xem"); if (yb) s.value = yb.id; }
    return s;
  };
  const create = () => {
    const u = h("input", { maxlength: 64, autocomplete: "off", placeholder: "vd: nguyenvana" });
    const n = h("input", { maxlength: 200 });
    const p = h("input", { type: "password", autocomplete: "new-password" });
    const r = roleSelect();
    dialog({ title: "Thêm tài khoản", body: [field("Tên đăng nhập", u, "3-64 ký tự: chữ thường không dấu, số, . _ -"), field("Họ tên", n), field("Mật khẩu", p, "Ít nhất 8 ký tự"), field("Vai trò", r)],
      actions: [{ label: "Tạo tài khoản", run: async () => {
        await api("/admins", { method: "POST", json: { username: u.value.trim(), full_name: n.value.trim(), password: p.value, role_id: +r.value } });
        toast("Đã tạo tài khoản."); rerender();
      } }] });
  };
  const edit = (a) => {
    const n = h("input", { value: a.full_name, maxlength: 200 });
    const r = roleSelect(a.role_id);
    const act = h("input", { type: "checkbox", checked: a.is_active, disabled: a.id === ME.id });
    const p = h("input", { type: "password", autocomplete: "new-password", placeholder: "Để trống nếu không đổi" });
    dialog({ title: `Sửa ${a.username}`, body: [field("Họ tên", n), field("Vai trò", r),
      h("label", { class: "check" }, act, h("span", {}, "Cho phép đăng nhập (bỏ chọn để khoá)")), field("Đặt lại mật khẩu", p, "Đặt lại thì mọi phiên đang đăng nhập của tài khoản bị đăng xuất")],
      actions: [{ label: "Lưu", run: async () => {
        const body = {};
        if (n.value.trim() !== a.full_name) body.full_name = n.value.trim();
        if (+r.value !== a.role_id) body.role_id = +r.value;
        if (act.checked !== a.is_active) body.is_active = act.checked;
        if (p.value) body.password = p.value;
        if (!Object.keys(body).length) return true;
        await api(`/admins/${a.id}`, { method: "PATCH", json: body });
        toast("Đã lưu."); rerender();
      } }] });
  };
  return [h("p", { class: "note" }, "Tài khoản dùng chung với dashboard giải chạy (run-dashboard). Quyền vào dashboard này do vai trò quyết định — xem Vai trò & ma trận quyền."),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, `${admins.length} tài khoản`), h("span", { class: "sp" }), h("button", { class: "btn primary", onclick: create }, "+ Thêm tài khoản")),
      h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Tài khoản", "Họ tên", "Vai trò", "Vào Yearbook", "Trạng thái", "Đăng nhập gần nhất", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, admins.map((a) => h("tr", {},
          h("td", { class: "mono" }, a.username, a.id === ME.id ? h("span", { class: "badge gold" }, " bạn") : null), h("td", {}, a.full_name || "—"),
          h("td", {}, a.role), h("td", {}, h("span", { class: "badge " + (a.permissions.includes("yb.view") ? "ok" : "") }, a.permissions.includes("yb.view") ? "Được" : "Không")),
          h("td", {}, h("span", { class: "badge " + (a.is_active ? (a.pending_setup ? "warn" : "ok") : "err") }, a.is_active ? (a.pending_setup ? "Chờ đặt mật khẩu" : "Hoạt động") : "Đã khoá")),
          h("td", { class: "small" }, dt(a.last_login_at)),
          h("td", {}, h("button", { class: "btn sm", onclick: () => edit(a) }, "Sửa"))))))))];
}

/* ================= Vai trò & ma trận quyền ================= */

async function viewRoles() {
  const d = await api("/roles");
  const roles = d.roles.map((r) => ({ ...r, perms: new Set(r.permissions) }));
  const dirty = new Set();
  let onlyYb = true;
  const isYbRow = (p) => p.group === "Yearbook" || p.key === "admins" || p.key === "logs";
  const saveBtn = h("button", { class: "btn primary", disabled: true }, "Lưu thay đổi");
  const table = h("table", { class: "matrix" });
  const drawMatrix = () => {
    const perms = d.permissions.filter((p) => !onlyYb || isYbRow(p));
    const head = h("tr", {}, h("th", {}, "Quyền"), roles.map((r) => h("th", { class: "role" }, r.name, h("small", {}, `${r.members} tài khoản`),
      r.is_system ? h("small", {}, "luôn đủ quyền") : h("div", { class: "row" },
        h("button", { class: "btn sm ghost", type: "button", onclick: () => editRole(r) }, "Sửa"),
        h("button", { class: "btn sm ghost danger", type: "button", onclick: () => deleteRole(r) }, "Xoá")))));
    const rows = [];
    let group = "";
    for (const p of perms) {
      if (p.group !== group) { group = p.group; rows.push(h("tr", { class: "grp" }, h("td", { colspan: roles.length + 1 }, group))); }
      rows.push(h("tr", { class: roles.some((r) => dirty.has(r.id)) ? "" : "" }, h("td", { class: "p" }, p.name, h("small", { class: "mono" }, p.key)),
        roles.map((r) => h("td", { class: "c" }, h("input", { type: "checkbox", checked: r.is_system || r.perms.has(p.key), disabled: r.is_system,
          "aria-label": `${r.name}: ${p.name}`,
          onchange: (e) => { e.target.checked ? r.perms.add(p.key) : r.perms.delete(p.key); dirty.add(r.id); saveBtn.disabled = false; saveBtn.textContent = `Lưu thay đổi (${dirty.size} vai trò)`; } })))));
    }
    table.replaceChildren(h("thead", {}, head), h("tbody", {}, rows));
  };
  saveBtn.onclick = () => guard(async () => {
    for (const r of roles.filter((x) => dirty.has(x.id))) {
      await api(`/roles/${r.id}`, { method: "PUT", json: { name: r.name, description: r.description, permissions: [...r.perms] } });
    }
    toast("Đã lưu ma trận quyền.");
    rerender();
  });
  const editRole = (r) => {
    const n = h("input", { value: r ? r.name : "", maxlength: 100 });
    const desc = h("textarea", { maxlength: 300 }); desc.value = r ? r.description : "";
    const copy = h("select", {}, h("option", { value: "" }, "Không quyền nào"), roles.map((x) => h("option", { value: x.id }, "Như " + x.name)));
    dialog({ title: r ? `Sửa vai trò ${r.name}` : "Thêm vai trò", body: [field("Tên vai trò", n), field("Mô tả", desc), r ? null : field("Quyền ban đầu", copy)],
      actions: [{ label: "Lưu", run: async () => {
        if (r) await api(`/roles/${r.id}`, { method: "PUT", json: { name: n.value.trim(), description: desc.value.trim(), permissions: [...r.perms] } });
        else {
          const src = roles.find((x) => String(x.id) === copy.value);
          await api("/roles", { method: "POST", json: { name: n.value.trim(), description: desc.value.trim(), permissions: src ? (src.is_system ? d.permissions.map((p) => p.key) : [...src.perms]) : [] } });
        }
        toast("Đã lưu vai trò."); rerender();
      } }] });
  };
  const deleteRole = async (r) => {
    if (!await confirmBox("Xoá vai trò?", `Xoá vai trò "${r.name}". Chỉ xoá được khi không còn tài khoản nào dùng vai trò này.`, "Xoá", true)) return;
    guard(async () => { await api(`/roles/${r.id}`, { method: "DELETE" }); rerender(); }, "Đã xoá vai trò.");
  };
  const toggle = h("input", { type: "checkbox", checked: true, onchange: (e) => { onlyYb = e.target.checked; drawMatrix(); } });
  drawMatrix();
  return [h("p", { class: "note" }, "Mỗi tài khoản có một vai trò; vai trò quyết định quyền. Ma trận này dùng chung với dashboard giải chạy. Vai trò Quản trị viên luôn đủ quyền."),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("label", { class: "check" }, toggle, h("span", {}, "Chỉ hiện quyền Yearbook & hệ thống")), h("span", { class: "sp" }),
      h("button", { class: "btn", onclick: () => editRole(null) }, "+ Thêm vai trò"), saveBtn),
      h("div", { class: "tbl-wrap" }, table)),
    h("div", { class: "card" }, h("h3", {}, "Vai trò"), h("p", {}), h("div", { class: "tbl-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Vai trò"), h("th", {}, "Mô tả"), h("th", { class: "num" }, "Tài khoản"))),
      h("tbody", {}, roles.map((r) => h("tr", {}, h("td", {}, h("b", {}, r.name)), h("td", { class: "small" }, r.description || "—"), h("td", { class: "num" }, num(r.members))))))))];
}
