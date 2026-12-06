"use strict";
/* Module Chứng nhận (/cert-admin): đợt chứng nhận cho workshop / sự kiện khác (app/certbatch.py, app/cert_admin.py).
   Dùng chung tài khoản, phiên (khoá "admin:session") và giao diện với /admin; chèn nội dung bằng DOM API (CSP).
   Trình chỉnh mẫu giống E-certificate của giải chạy (admin.js) nhưng dòng chữ tuỳ ý: mỗi dòng có "text" chứa chữ cố định
   và / hoặc trường {cot}; vẽ chữ trên canvas đúng như certgen._layout trên máy chủ. */

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("vi-VN");
const n = (v) => fmt.format(v || 0);
const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
const when = (iso) => (iso ? iso.replace("T", " ") : "");
const enc = encodeURIComponent;
const KEY = "admin:session";
let session = "";
let me = null;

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

async function api(path, options = {}) {
  const headers = {};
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

async function saveBlob(response, fallback) {
  const cd = response.headers.get("content-disposition") || "";
  const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  const plain = /filename="?([^";]+)"?/.exec(cd);
  const name = star ? decodeURIComponent(star[1]) : plain ? plain[1] : fallback;
  const url = URL.createObjectURL(await response.blob());
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

const confirmText = (text) => window.confirm(text);

/* ---------- Đăng nhập ---------- */
function showLogin() {
  $("app").hidden = true;
  $("login-screen").hidden = false;
  setTimeout(() => $("login-user").focus(), 50);
}
function signOut(callServer = true) {
  if (callServer && session) api("/logout", { json: {} }).catch(() => {});
  session = "";
  me = null;
  store("");
  showLogin();
}
$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  $("login-error").textContent = "";
  const button = e.submitter;
  button.disabled = true;
  try {
    const data = await api("/login", { json: { username: $("login-user").value.trim(), password: $("login-pass").value } });
    session = data.session;
    store(session, $("login-remember").checked);
    $("login-pass").value = "";
    await enter(data.admin);
  } catch (error) {
    $("login-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};
$("logout").onclick = () => signOut();

async function enter(admin) {
  me = admin;
  $("who").textContent = `${admin.full_name || admin.username} · ${admin.role}`;
  $("login-screen").hidden = true;
  $("app").hidden = false;
  if (!admin.permissions.includes("cert.batches")) {
    $("list-view").hidden = false;
    $("batches").replaceChildren(el("div", { class: "card empty" },
      el("p", { text: "Tài khoản của bạn chưa có quyền “Chứng nhận sự kiện / workshop”. Hãy nhờ Quản trị viên cấp quyền." })));
    $("new-batch").hidden = true;
    return;
  }
  route();
}

/* ---------- Điều hướng: #<id>/<bước> ---------- */
const TABS = ["design", "people", "make", "mail", "share", "settings"];
const st = { id: 0, tab: "design", state: null, poll: 0 };

function route() {
  const m = /^#(\d+)(?:\/(\w+))?$/.exec(location.hash);
  if (m) openBatch(Number(m[1]), TABS.includes(m[2]) ? m[2] : null);
  else showList();
}
window.addEventListener("hashchange", () => { if (me) route(); });
$("back").onclick = () => { location.hash = ""; };

/* ---------- Danh sách đợt ---------- */
let batchList = [];
async function showList() {
  st.id = 0;
  clearTimeout(st.poll);
  $("batch-view").hidden = true;
  $("list-view").hidden = false;
  $("back").hidden = true;
  document.title = "Chứng nhận sự kiện & workshop";
  try {
    const data = await api("/cert-batches");
    batchList = data.batches;
    $("no-batch").hidden = batchList.length > 0;
    $("batches").replaceChildren(...batchList.map(batchCard));
    const job = data.job;
    $("cb-job-global").hidden = !(job && job.running);
    if (job && job.running) {
      $("cb-job-global").replaceChildren(el("p", { text: `Máy chủ đang ${job.kind === "make" ? "tạo" : "gửi email"} chứng nhận cho đợt “${job.batch}”: ${n(job.done + job.skipped + job.failed)}/${n(job.total)}` }));
      st.poll = setTimeout(() => { if (!st.id) showList(); }, 3000);
    }
  } catch (error) {
    toast(error.message, true);
  }
}

function batchCard(b) {
  const tags = [
    tag(b.has_template ? "Đã có mẫu" : "Chưa có mẫu", b.has_template ? "ok" : "off"),
    b.is_public ? tag("Đang mở tra cứu", "lime") : null,
  ];
  const card = el("article", { class: "card cb-batch", tabindex: "0", role: "link" },
    el("div", {}, el("h3", { text: b.name }), el("p", { class: "muted small", text: `Tạo ${when(b.created_at)}${b.created_by ? ` · ${b.created_by}` : ""}` })),
    b.description ? el("p", { class: "muted", text: b.description }) : null,
    el("dl", {},
      el("div", {}, el("dt", { text: "Người nhận" }), el("dd", { text: n(b.recipients) })),
      el("div", {}, el("dt", { text: "Đã tạo" }), el("dd", { text: n(b.made) })),
      el("div", {}, el("dt", { text: "Đã gửi email" }), el("dd", { text: n(b.mailed) }))),
    el("div", { class: "bar" }, el("i", { style: `width:${pct(b.made, b.recipients)}%` })),
    el("div", { class: "tags" }, ...tags));
  const open = () => { location.hash = `#${b.id}`; };
  card.onclick = open;
  card.onkeydown = (e) => { if (e.key === "Enter") open(); };
  return card;
}

$("new-batch").onclick = () => {
  $("nb-name").value = "";
  $("nb-desc").value = "";
  $("nb-copy").replaceChildren(el("option", { value: "", text: "Không, bắt đầu từ đầu" }),
    ...batchList.filter((b) => b.has_template).map((b) => el("option", { value: b.id, text: b.name })));
  $("nb-dialog").showModal();
  $("nb-name").focus();
};
$("nb-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const s = await api("/cert-batches", { json: { name: $("nb-name").value, description: $("nb-desc").value,
      copy_from: $("nb-copy").value ? Number($("nb-copy").value) : null } });
    $("nb-dialog").close();
    location.hash = `#${s.batch.id}/design`;
  });
};
for (const b of document.querySelectorAll("[data-close]")) b.onclick = () => b.closest("dialog").close();

/* ---------- Một đợt ---------- */
const bPath = (p = "") => `/cert-batches/${st.id}${p}`;

async function openBatch(id, tab) {
  const changed = st.id !== id;
  if (changed) resetEditor();
  st.id = id;
  $("list-view").hidden = true;
  $("batch-view").hidden = false;
  $("back").hidden = false;
  try {
    applyState(await api(bPath()));
  } catch (error) {
    toast(error.message, true);
    if (error.status === 404) location.hash = "";
    return;
  }
  showTab(tab || (changed ? defaultTab() : st.tab));
}

function defaultTab() {
  const b = st.state.batch;
  if (!b.has_template) return "design";
  if (!b.recipients) return "people";
  if (b.made < b.recipients) return "make";
  return "mail";
}

function showTab(tab) {
  st.tab = tab;
  for (const b of $("tabs").children) b.classList.toggle("on", b.dataset.tab === tab);
  for (const page of document.querySelectorAll("[data-tab-page]")) page.hidden = page.dataset.tabPage !== tab;
  const want = `#${st.id}/${tab}`;
  if (location.hash !== want) history.replaceState(null, "", want);
  if (tab === "people") loadPeople();
  if (tab === "design") requestAnimationFrame(() => drawCert());
  if (tab === "mail") refreshMailPreview();
}
for (const b of $("tabs").children) b.onclick = () => showTab(b.dataset.tab);

function applyState(s) {
  st.state = s;
  const b = s.batch;
  document.title = `${b.name} · Chứng nhận`;
  $("b-name").textContent = b.name;
  $("b-crumb").textContent = b.name;
  $("b-desc").textContent = b.description || "";
  $("b-tags").replaceChildren(tag(`${n(b.recipients)} người nhận`), tag(`${n(b.made)} đã tạo`, b.made ? "ok" : "off"),
    b.is_public ? tag("Đang mở tra cứu", "lime") : tag("Tra cứu đang đóng", "off"));
  const done = { design: b.has_template, people: b.recipients > 0, make: b.recipients > 0 && b.made >= b.recipients,
    mail: b.mailed > 0, share: b.is_public };
  for (const t of $("tabs").children) t.classList.toggle("done", Boolean(done[t.dataset.tab]) && !t.classList.contains("on"));
  showDesign(s);
  showMake(s);
  showMail(s);
  showShare(s);
  if (document.activeElement !== $("st-name")) $("st-name").value = b.name;
  if (document.activeElement !== $("st-desc")) $("st-desc").value = b.description || "";
  renderColumns();
}

async function reloadState() {
  applyState(await api(bPath()));
}

/* ======================================================================
   1. Mẫu & nội dung: trình chỉnh (giống E-certificate của giải chạy)
   ====================================================================== */
const cg = { conf: null, field: null, fields: [], fonts: [], fontGroups: {}, sample: "first", person: "", values: null,
  bgUrl: "", bgFor: "", real: false, realUrl: "", boxes: {}, drawSeq: 0, saveTimer: 0, saving: null, pending: false,
  seq: 0, undo: [], redo: [], snap: "", lastPush: 0 };
const clamp01 = (v) => Math.min(1, Math.max(0, v));
const toPct = (v) => Math.round(v * 1000) / 10;
const cgLayout = () => ({ fields: cg.fields, output: $("cg-output").value });
const PALETTE = 6;
const colorOf = (f) => `p${Math.max(0, cg.fields.indexOf(f)) % PALETTE}`;
const columns = () => (st.state ? st.state.batch.columns : []);
const fieldNames = () => ({ ...Object.fromEntries(columns().map((c) => [c.key, c.label])), ...(st.state ? st.state.builtin : {}) });

function resetEditor() {
  clearTimeout(cg.saveTimer);
  Object.assign(cg, { conf: null, field: null, fields: [], values: null, bgFor: "", real: false, pending: false,
    undo: [], redo: [], snap: "", sample: "first", person: "" });
  $("cg-img").removeAttribute("src");
  $("cg-stage").classList.remove("real");
  $("cb-located").hidden = true;
  $("cg-save-state").textContent = "";
  for (const b of document.querySelectorAll("[data-sample]")) b.classList.toggle("on", b.dataset.sample === "first");
  $("cg-person").value = "";
}

function showDesign(s) {
  $("cg-pdf-warn").hidden = s.pdf_supported;
  cg.fonts = s.fonts;
  cg.fontGroups = s.font_groups || { system: "Font" };
  const conf = s.config;
  cg.conf = conf;
  $("cg-upload").hidden = Boolean(conf);
  $("cg-editor").hidden = !conf;
  if (!conf) { cg.bgFor = ""; return; }
  if (!cg.pending) {
    const active = cg.field ? cg.field.id : null;
    cg.fields = conf.fields.map((f) => ({ ...f, id: f.id || f.key }));
    cg.field = cg.fields.find((f) => f.id === active) || cg.fields[0] || null;
    cg.snap = JSON.stringify(cg.fields);
    $("cg-output").value = conf.output || "pdf";
  }
  $("cg-stage").style.aspectRatio = `${conf.width} / ${conf.height}`;
  $("cg-stage").style.maxWidth = `calc(68vh * ${conf.width / conf.height})`;
  $("cb-unknown").hidden = !s.unknown.length;
  $("cb-unknown").textContent = s.unknown.length
    ? `Chứng nhận dùng ${s.unknown.map((k) => `{${k}}`).join(", ")} nhưng danh sách chưa có cột này: thêm cột ở bước 2, nếu không chỗ đó sẽ in nguyên “{…}”.`
    : "";
  renderAddMenu();
  renderCertFonts();
  fillCertField();
  certOutputHint();
  updateUndo();
  if (cg.bgFor !== conf.template) loadCertBackground();
  if (!cg.values) loadCertSample();
}

/* Kết quả tự định vị khi nạp mẫu */
const METHOD = { placeholder: "Tìm thấy mã giữ chỗ", dots: "Theo dòng chấm", anchor: "Theo câu dẫn", line: "Theo đường kẻ",
  blank: "Theo khoảng trống", none: "Chưa tìm được", kept: "Giữ bố cục cũ" };
function showLocated(found) {
  const box = $("cb-located");
  if (!found) { box.hidden = true; return; }
  const exact = found.method === "placeholder";
  box.className = "cb-located" + (exact && !found.warnings.length ? "" : " warn");
  box.replaceChildren(el("p", {}, el("b", { text: `Tự định vị: ${METHOD[found.method] || found.method}. ` }),
    ...found.notes.map((t) => el("span", { text: t + " " }))),
    ...found.warnings.map((t) => el("p", { text: "⚠ " + t })),
    el("button", { type: "button", class: "btn ghost sm", text: "Đã hiểu", onclick: () => { box.hidden = true; } }));
  box.hidden = false;
}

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
    : "Chứng nhận được xuất ở độ nét tối thiểu 4K (3840 px cạnh dài).";
  const size = conf.kind === "pdf"
    ? `PDF ${Math.round(conf.width)}×${Math.round(conf.height)} pt` + (conf.pages > 1 ? `, ${conf.pages} trang (dùng trang 1)` : "")
    : `ảnh ${conf.width}×${conf.height} px`;
  $("cg-info").textContent = `${conf.name} · ${size} · ${certOutSize(conf)}`;
}

/* ---- Nền mẫu, dữ liệu xem thử ---- */
async function loadCertBackground() {
  const key = cg.conf.template;
  cg.bgFor = key;
  $("cg-loading").hidden = false;
  try {
    const r = await api(bPath("/certificates/background"), { raw: true });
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

function sampleQuery() {
  if (cg.sample === "person" && cg.person) return { recipient: Number(cg.person) };
  return { longest: cg.sample === "longest" };
}
async function loadCertSample() {
  const seq = ++cg.seq;
  try {
    const q = sampleQuery();
    const r = await api(bPath(`/sample?${new URLSearchParams(q.recipient ? { recipient: q.recipient } : { longest: q.longest })}`));
    if (seq !== cg.seq) return;
    cg.values = r.values;
    $("cg-img").alt = `Mẫu chứng nhận, xem thử với ${r.name}`;
    renderCertFields();
    drawCert();
    if (cg.real) loadCertReal();
  } catch (error) {
    if (seq === cg.seq) toast(error.message, true);
  }
}
function setCertSample(sample) {
  cg.sample = sample;
  for (const b of document.querySelectorAll("[data-sample]")) b.classList.toggle("on", b.dataset.sample === sample);
  if (sample !== "person") $("cg-person").value = "";
  loadCertSample();
}
for (const b of document.querySelectorAll("[data-sample]")) b.onclick = () => setCertSample(b.dataset.sample);
$("cg-person").onchange = () => { cg.person = $("cg-person").value; setCertSample(cg.person ? "person" : "first"); };
async function loadPersonOptions() {
  try {
    const r = await api(bPath("/recipients?size=200"));
    const current = $("cg-person").value;
    $("cg-person").replaceChildren(el("option", { value: "", text: r.total ? "Chọn người nhận…" : "Chưa có người nhận" }),
      ...r.items.map((p) => el("option", { value: p.id, text: p.name })));
    $("cg-person").value = current;
  } catch { /* bỏ qua */ }
}

/* Font nạp từ máy chủ (FontFace từ dữ liệu, hợp CSP), kèm ascent/descent máy chủ dùng. */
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

/* Chữ của một dòng, giống certgen.field_text: thay {cot} bằng giá trị, gộp khoảng trắng, đổi kiểu viết. */
function certText(f) {
  const values = cg.values || {};
  let text = (f.text || "").replace(/\{([a-z_]+)\}/g, (m, k) => (k in values ? values[k] : m));
  text = text.normalize("NFC").split(/\s+/).filter(Boolean).join(" ");
  if (f.transform === "upper") text = text.toUpperCase();
  else if (f.transform === "title") text = text.split(" ").map((w) => w.slice(0, 1).toUpperCase() + w.slice(1).toLowerCase()).join(" ");
  return text;
}

const CERT_EFFECTS = { inner: 0.055, outer: 0.05, dx: 0.035, dy: 0.075 };   // giống certgen.effect_layers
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
    cg.boxes[f.id] = { top: (base - face.asc / 1000 * size) / H, h: (face.asc + face.desc) / 1000 * size / H,
      shrunk: size < f.size * H - 0.5 };
  });
  renderCertBox();
}
new ResizeObserver(() => drawCert()).observe($("cg-stage"));

/* ---- So với bản thật ---- */
async function loadCertReal() {
  const seq = ++cg.seq;
  $("cg-loading").hidden = false;
  try {
    const r = await api(bPath("/certificates/preview"), { json: { ...cgLayout(), ...sampleQuery() }, raw: true });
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
  for (const [group, label] of Object.entries(cg.fontGroups)) {
    const items = cg.fonts.filter((f) => (f.group || "system") === group);
    if (items.length) opts.push(el("optgroup", { label }, ...items.map((f) => el("option", { value: f.key, text: f.name }))));
  }
  if (current && !cg.fonts.some((f) => f.key === current)) opts.unshift(el("option", { value: current, text: `${current} (không có trên máy chủ)` }));
  sel.replaceChildren(...opts);
  if (current) sel.value = current;
  $("cg-font-list").replaceChildren(...cg.fonts.filter((f) => f.uploaded).map((f) => el("li", {},
    el("span", { text: f.name }),
    el("button", { type: "button", class: "btn danger sm", text: "Xoá", onclick: (e) => deleteCertFont(f, e.currentTarget) }))));
}
const fontSamples = new Map();
function fontSampleUrl(key) {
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

/* ---- Dòng chữ: tab, thêm, xoá, nội dung ---- */
function fieldLabel(f) {
  if (f.label) return f.label;
  const m = /^\{([a-z_]+)\}$/.exec(f.text || "");
  return m ? fieldNames()[m[1]] || m[1] : (f.text || "Dòng chữ").slice(0, 30);
}

function renderCertFields() {
  const tabs = cg.fields.map((f) => {
    const on = f === cg.field;
    const tab = el("div", { class: `cg-tab ${colorOf(f)}` + (on ? " on" : ""), role: "tab", tabindex: "0",
      "aria-selected": on ? "true" : "false", title: `Chỉnh dòng ${fieldLabel(f)}` },
    el("span", { text: fieldLabel(f) }), el("small", { text: certText(f) || "—" }));
    tab.onclick = () => selectCertField(f);
    tab.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectCertField(f); } };
    return tab;
  });
  $("cg-fields").replaceChildren(...tabs);
}

function renderAddMenu() {
  const used = new Set(cg.fields.map((f) => f.text));
  const cols = columns().filter((c) => c.key !== "email");
  $("cg-add").replaceChildren(el("option", { value: "", text: "Thêm dòng…" }),
    el("optgroup", { label: "Từ danh sách người nhận" }, ...cols.map((c) =>
      el("option", { value: `col:${c.key}`, text: c.label + (used.has(`{${c.key}}`) ? " (đã có)" : "") }))),
    el("optgroup", { label: "Khác" },
      el("option", { value: "text", text: "Chữ tự gõ (ngày cấp, số quyết định, chữ cố định…)" }),
      el("option", { value: "col:ma", text: "Mã tra cứu" }),
      el("option", { value: "col:ten_dot", text: "Tên đợt / sự kiện" })));
}
$("cg-add").onchange = () => {
  const v = $("cg-add").value;
  $("cg-add").value = "";
  if (!v) return;
  if (v === "text") addCertField("", "Chữ tự gõ", "Chữ cố định");
  else {
    const key = v.slice(4);
    addCertField(key, fieldNames()[key] || key, `{${key}}`);
  }
};

function newId(base) {
  const ids = new Set(cg.fields.map((f) => f.id));
  let id = (base || "dong").replace(/[^a-z0-9_]/g, "_").slice(0, 30) || "dong";
  if (!ids.has(id)) return id;
  for (let i = 2; ; i++) if (!ids.has(`${id}_${i}`)) return `${id}_${i}`;
}

function addCertField(key, label, text) {
  if (cg.fields.length >= 20) { toast("Tối đa 20 dòng chữ trên một chứng nhận.", true); return; }
  const ref = cg.field || cg.fields[0];
  const below = cg.fields.length ? Math.max(...cg.fields.map((f) => f.y + f.size)) : 0.45;
  const plain = cg.fonts.some((f) => f.key === "playfair") ? "playfair" : (ref ? ref.font : "times-b");
  const f = { id: newId(key || "chu"), key: "", label, text,
    x: ref ? ref.x : 0.5, y: clamp01(below + 0.06), size: ref ? Math.max(0.02, Math.round(ref.size * 0.55 * 1000) / 1000) : 0.05,
    font: plain, color: ref ? ref.color : "#1F2A44", align: ref ? ref.align : "center", transform: "none",
    max_width: ref ? Math.min(ref.max_width, 0.6) : 0.8, spacing: 0, effect: "none" };
  f.key = f.id;
  cg.fields = [...cg.fields, f];
  selectCertField(f);
  certChanged();
  renderAddMenu();
  if (!key) setTimeout(() => { $("cf-text").focus(); $("cf-text").select(); }, 30);
}

$("cf-remove").onclick = () => {
  if (!cg.field) return;
  if (cg.fields.length === 1 && !confirmText("Xoá dòng chữ cuối cùng? Chứng nhận sẽ không ghi gì lên mẫu.")) return;
  cg.fields = cg.fields.filter((f) => f !== cg.field);
  cg.field = cg.fields[0] || null;
  fillCertField();
  certChanged();
  renderAddMenu();
};

function selectCertField(f) {
  cg.field = f;
  fillCertField();
}

function renderChips() {
  const names = fieldNames();
  $("cf-chips").replaceChildren(el("span", { class: "muted small", text: "Chèn trường:" }),
    ...Object.entries(names).filter(([k]) => k !== "email").map(([k, label]) =>
      el("button", { type: "button", text: label, title: `{${k}}`, onclick: () => insertAtCaret($("cf-text"), `{${k}}`) })));
}
function insertAtCaret(input, text) {
  const start = input.selectionStart ?? input.value.length;
  const end = input.selectionEnd ?? input.value.length;
  input.value = input.value.slice(0, start) + text + input.value.slice(end);
  input.focus();
  input.setSelectionRange(start + text.length, start + text.length);
  input.dispatchEvent(new Event("input"));
}

function setSeg(id, value) {
  for (const b of $(id).children) b.classList.toggle("on", b.dataset.v === value);
}
const certUnit = () => (cg.conf && cg.conf.kind === "pdf" ? "pt" : "px");
const keepFocus = (id, value) => { if (document.activeElement !== $(id)) $(id).value = value; };

function fillCertField() {
  const f = cg.field;
  renderCertFields();
  $("cg-controls").hidden = !f;
  $("cb-content-row").hidden = !f;
  if (!f) { drawCert(); return; }
  const color = colorOf(f);
  $("cg-controls").className = `cg-controls ${color}`;
  $("cb-content-row").className = `cb-content-row ${color}`;
  keepFocus("cf-label", f.label || "");
  keepFocus("cf-text", f.text || "");
  renderChips();
  $("cf-font").value = f.font;
  const s = fontStyle(f.font);
  for (const [id, on, target] of [["cf-bold", s.bold, fontVariant(f.font, !s.bold, s.italic)],
    ["cf-italic", s.italic, fontVariant(f.font, s.bold, !s.italic)]]) {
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
  setSeg("cf-transform", f.transform || "none");
  setSeg("cf-effect", f.effect || "none");
  keepFocus("cf-sp", Math.round((f.spacing || 0) * 100));
  $("cf-effect-c1").value = (f.effect_color || "#1800AD").toLowerCase();
  $("cf-effect-c2").value = (f.effect_color2 || "#FFFFFF").toLowerCase();
  $("cf-effect-c1-wrap").style.background = f.effect_color || "#1800AD";
  $("cf-effect-c2-wrap").style.background = f.effect_color2 || "#FFFFFF";
  $("cf-effect-c1-wrap").hidden = !f.effect || f.effect === "none";
  $("cf-effect-c2-wrap").hidden = f.effect !== "sticker";
  keepFocus("cf-x", toPct(f.x));
  keepFocus("cf-y", toPct(f.y));
  keepFocus("cf-maxw", Math.round(f.max_width * 100));
  drawCert();
}

function boxGeometry(f) {
  const w = f.max_width;
  const drawn = cg.boxes[f.id];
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
  const ids = cg.fields.map((f) => f.id);
  for (const box of [...marks.children]) if (!ids.includes(box.dataset.id)) box.remove();
  for (const f of cg.fields) {
    let box = [...marks.children].find((b) => b.dataset.id === f.id);
    if (!box) {
      box = el("div", { class: "cg-box", "data-id": f.id, title: "Bấm để chọn, kéo để di chuyển, kéo hai mép để đổi bề rộng" },
        el("i"), el("span", { class: "h l" }), el("span", { class: "h r" }));
      box.addEventListener("pointerdown", dragCertBox);
      marks.append(box);
    }
    box.className = `cg-box ${colorOf(f)}` + (f === cg.field ? " on" : "");
    const drawn = cg.boxes[f.id];
    box.dataset.label = fieldLabel(f) + (drawn && drawn.shrunk ? " · đã thu nhỏ cho vừa" : "");
    placeBox(box, f);
  }
}

function dragCertBox(e) {
  e.preventDefault();
  e.stopPropagation();
  const box = e.currentTarget;
  const f = cg.fields.find((x) => x.id === box.dataset.id);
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
      f.max_width = Math.min(1, Math.max(0.05, start.w + grow * (f.align === "center" ? 2 : 1)));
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
    if (Date.now() - cg.lastPush > 700 || !cg.undo.length) cg.undo.push(cg.snap);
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
  const active = cg.field ? cg.field.id : null;
  cg.fields = JSON.parse(from.pop());
  cg.field = cg.fields.find((f) => f.id === active) || cg.fields[0] || null;
  cg.lastPush = 0;
  fillCertField();
  renderAddMenu();
  certChanged(false);
}
$("cg-undo").onclick = () => applyCertSnap(cg.undo, cg.redo);
$("cg-redo").onclick = () => applyCertSnap(cg.redo, cg.undo);
document.addEventListener("keydown", (e) => {
  if (st.tab !== "design" || !cg.conf || !(e.ctrlKey || e.metaKey) || $("batch-view").hidden) return;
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
  cg.saving = api(bPath("/certificates/template"), { method: "PUT", json: cgLayout() });
  try {
    const s = await cg.saving;
    if (!cg.pending) certSaveState("✓ Đã lưu", "ok");
    cg.conf = s.config;
    st.state = s;
    $("cb-unknown").hidden = !s.unknown.length;
    $("cb-unknown").textContent = s.unknown.length
      ? `Chứng nhận dùng ${s.unknown.map((k) => `{${k}}`).join(", ")} nhưng danh sách chưa có cột này: thêm cột ở bước 2, nếu không chỗ đó sẽ in nguyên “{…}”.`
      : "";
  } catch (error) {
    cg.pending = true;
    certSaveState("Lưu chưa được: " + error.message, "err");
    throw error;
  } finally {
    cg.saving = null;
  }
}
window.addEventListener("beforeunload", (e) => { if (cg.pending) { saveCertLayout().catch(() => {}); e.preventDefault(); } });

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
$("cf-label").addEventListener("input", () => editCert((f) => { f.label = $("cf-label").value; }));
$("cf-text").addEventListener("input", () => editCert((f) => { f.text = $("cf-text").value; }));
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
const setSpacing = (v) => { if (Number.isFinite(v)) editCert((f) => { f.spacing = Math.min(50, Math.max(-5, Math.round(v))) / 100; }); };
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
  if (cg.fields.length < 2) { toast("Chỉ có một dòng chữ.", true); return; }
  editCert((f) => { for (const o of cg.fields) if (o !== f) Object.assign(o, { x: f.x, align: f.align, max_width: f.max_width }); });
  toast(`Các dòng đã thẳng hàng với dòng ${fieldLabel(cg.field)}.`);
};
$("cg-output").onchange = () => { certOutputHint(); certChanged(false); };
$("cg-sample-dl").onclick = (e) => busy(e.currentTarget, async () => {
  const r = await api(bPath("/certificates/preview"), { json: { ...cgLayout(), ...sampleQuery(), download: true }, raw: true });
  await saveBlob(r, "chung-nhan-mau");
});

/* ---- Mẫu ---- */
async function uploadTemplate(file) {
  if (!file) return;
  if (!/\.(png|jpe?g|pdf)$/i.test(file.name)) { toast("Mẫu phải là file PDF, PNG hoặc JPG.", true); return; }
  if (file.size > 40 * 1024 * 1024) { toast("File mẫu quá lớn (tối đa 40 MB).", true); return; }
  await busy(null, async () => {
    toast("Đang tải mẫu lên và tự định vị…");
    if (cg.pending) await saveCertLayout().catch(() => {});
    const body = new FormData();
    body.append("file", file);
    const s = await api(bPath("/certificates/template"), { method: "POST", body });
    cg.pending = false;
    cg.undo = [];
    cg.redo = [];
    cg.field = null;
    cg.values = null;
    applyState(s);
    showLocated(s.located);
    toast("Đã tải mẫu.");
  });
}
$("cg-file").onchange = (e) => { const file = e.target.files[0]; e.target.value = ""; uploadTemplate(file); };
for (const type of ["dragenter", "dragover"]) $("cg-drop").addEventListener(type, (e) => { e.preventDefault(); $("cg-drop").classList.add("over"); });
for (const type of ["dragleave", "drop"]) $("cg-drop").addEventListener(type, () => $("cg-drop").classList.remove("over"));
$("cg-drop").addEventListener("drop", (e) => { e.preventDefault(); uploadTemplate(e.dataTransfer.files[0]); });
$("cg-upload").onsubmit = (e) => e.preventDefault();
$("cg-replace").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (file && confirmText(`Thay mẫu bằng “${file.name}”? Nếu mẫu mới có mã giữ chỗ {…} thì các dòng chữ được đặt lại theo mã; không có thì giữ bố cục hiện tại. Chứng nhận đã tạo không đổi cho tới khi tạo lại.`)) {
    uploadTemplate(file);
  }
};
$("cg-delete").onclick = (e) => {
  if (!confirmText("Xoá mẫu chứng nhận này? Chứng nhận đã tạo vẫn giữ nguyên.")) return;
  busy(e.currentTarget, async () => {
    const s = await api(bPath("/certificates/template"), { method: "DELETE" });
    resetEditor();
    applyState(s);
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
  if (cg.fields.some((f) => f.font === font.key)) { toast("Font đang được dùng: chọn font khác trước.", true); return; }
  if (!confirmText(`Xoá font ${font.name}? Font dùng chung cho mọi đợt và cả E-certificate giải chạy.`)) return;
  busy(button, async () => {
    const r = await api(`/certificates/fonts/${enc(font.key.slice(3))}`, { method: "DELETE" });
    cg.fonts = r.fonts;
    renderCertFonts();
  });
}

/* ======================================================================
   2. Người nhận
   ====================================================================== */
const rp = { page: 1, pages: 1, q: "", status: "all", items: [], picked: new Set(), timer: 0 };

function renderColumns() {
  const cols = columns();
  $("col-list").replaceChildren(...cols.map((c) => {
    const input = el("input", { value: c.label, maxlength: "80", "aria-label": `Tên cột ${c.key}` });
    input.onchange = () => saveColumns(cols.map((x) => (x === c ? { ...x, label: input.value.trim() || x.label } : x)));
    return el("span", { class: "cb-col" }, input, el("code", { text: `{${c.key}}` }),
      c.key === "ho_ten" ? null : el("button", { type: "button", title: "Xoá cột (dữ liệu đã nhập vẫn giữ)", text: "✕",
        onclick: () => { if (confirmText(`Xoá cột “${c.label}”?`)) saveColumns(cols.filter((x) => x !== c)); } }));
  }));
}
async function saveColumns(cols) {
  await busy(null, async () => {
    applyState(await api(bPath("/columns"), { method: "PUT", json: { columns: cols } }));
    loadPeople();
  });
}
$("col-add").onsubmit = (e) => {
  e.preventDefault();
  const label = $("col-new").value.trim();
  if (!label) return;
  $("col-new").value = "";
  saveColumns([...columns(), { label }]);
};

async function loadPeople() {
  try {
    const r = await api(bPath(`/recipients?${new URLSearchParams({ q: rp.q, status: rp.status, page: rp.page })}`));
    rp.items = r.items;
    rp.pages = r.pages;
    renderPeople(r);
    loadPersonOptions();
  } catch (error) {
    toast(error.message, true);
  }
}

const MAILTAG = { none: ["Chưa gửi", "off"], sent: ["Đã gửi", "ok"], old: ["Đã gửi bản cũ", "warn"] };
function renderPeople(r) {
  const cols = columns();
  const shown = cols.slice(0, 5);
  const all = el("input", { type: "checkbox", "aria-label": "Chọn cả trang" });
  all.checked = rp.items.length > 0 && rp.items.every((i) => rp.picked.has(i.id));
  all.onchange = () => { for (const i of rp.items) (all.checked ? rp.picked.add(i.id) : rp.picked.delete(i.id)); renderPeople(r); };
  $("rp-head").replaceChildren(el("tr", {}, el("th", { class: "sel" }, all), ...shown.map((c) => el("th", { text: c.label })),
    el("th", { text: "Mã tra cứu" }), el("th", { text: "Tình trạng" }), el("th", { text: "" })));
  if (!rp.items.length) {
    $("rp-body").replaceChildren(el("tr", {}, el("td", { class: "empty-row", colspan: String(shown.length + 4),
      text: r.stats.recipients ? "Không có người nhận phù hợp." : "Chưa có người nhận: bấm “Nhập CSV / Excel” (dòng đầu là tiêu đề cột, cần cột Họ tên) hoặc “Thêm người”." })));
  } else {
    $("rp-body").replaceChildren(...rp.items.map((p) => {
      const box = el("input", { type: "checkbox", "aria-label": `Chọn ${p.name}` });
      box.checked = rp.picked.has(p.id);
      box.onchange = () => { box.checked ? rp.picked.add(p.id) : rp.picked.delete(p.id); syncPicked(); };
      const values = { ...p.data, ho_ten: p.name, email: p.email };
      const [mt, mk] = MAILTAG[p.mail];
      return el("tr", {}, el("td", { class: "sel" }, box),
        ...shown.map((c) => el("td", { class: c.key === "ho_ten" ? "strong" : "", text: values[c.key] || "" })),
        el("td", { class: "cb-code", text: p.code }),
        el("td", {}, el("div", { class: "tags" }, p.cert ? tag("Đã tạo", "ok") : tag("Chưa tạo", "off"),
          p.email ? tag(mt, mk) : tag("Thiếu email", "warn"))),
        el("td", { class: "actions" },
          p.cert ? el("button", { type: "button", class: "btn ghost sm", text: "Xem", onclick: () => viewCert(p) }) : null,
          p.cert ? el("button", { type: "button", class: "btn ghost sm", text: "Tải", onclick: (e) => busy(e.currentTarget, async () =>
            saveBlob(await api(bPath(`/recipients/${p.id}/file`), { raw: true }), "chung-nhan")) }) : null,
          el("button", { type: "button", class: "btn ghost sm", text: p.cert ? "Tạo lại" : "Tạo", onclick: (e) => busy(e.currentTarget, async () => {
            await api(bPath(`/recipients/${p.id}/generate`), { method: "POST" });
            toast(`Đã tạo chứng nhận cho ${p.name}.`);
            loadPeople();
            reloadState();
          }) }),
          p.cert && p.email ? el("button", { type: "button", class: "btn ghost sm", text: "Gửi", onclick: (e) => {
            if (!confirmText(`Gửi email chứng nhận cho ${p.name} (${p.email})?`)) return;
            busy(e.currentTarget, async () => {
              await api(bPath(`/recipients/${p.id}/mail`), { method: "POST" });
              toast(`Đã gửi email cho ${p.email}.`);
              loadPeople();
              reloadState();
            });
          } }) : null,
          el("button", { type: "button", class: "btn ghost sm", text: "Sửa", onclick: () => openRecipient(p) })));
    }));
  }
  $("rp-page").textContent = `Trang ${rp.page}/${rp.pages} · ${n(r.total)} người`;
  $("rp-prev").disabled = rp.page <= 1;
  $("rp-next").disabled = rp.page >= rp.pages;
  syncPicked();
}
function syncPicked() {
  $("rp-selbar").hidden = !rp.picked.size;
  $("rp-selcount").textContent = `Đã chọn ${n(rp.picked.size)} người`;
}
$("rp-q").addEventListener("input", () => { clearTimeout(rp.timer); rp.timer = setTimeout(() => { rp.q = $("rp-q").value.trim(); rp.page = 1; loadPeople(); }, 300); });
$("rp-status").onchange = () => { rp.status = $("rp-status").value; rp.page = 1; loadPeople(); };
$("rp-prev").onclick = () => { rp.page = Math.max(1, rp.page - 1); loadPeople(); };
$("rp-next").onclick = () => { rp.page = Math.min(rp.pages, rp.page + 1); loadPeople(); };
$("rp-sel-clear").onclick = () => { rp.picked.clear(); loadPeople(); };
$("rp-sel-del").onclick = (e) => {
  if (!confirmText(`Xoá ${rp.picked.size} người nhận đã chọn (kèm chứng nhận đã tạo của họ)?`)) return;
  busy(e.currentTarget, async () => {
    const r = await api(bPath("/recipients/delete"), { json: { ids: [...rp.picked] } });
    rp.picked.clear();
    toast(`Đã xoá ${n(r.deleted)} người.`);
    loadPeople();
    reloadState();
  });
};
$("rp-sel-make").onclick = (e) => busy(e.currentTarget, async () => {
  applyState(await api(bPath("/generate"), { json: { scope: "all", ids: [...rp.picked] } }));
  showTab("make");
});
$("rp-sel-zip").onclick = (e) => busy(e.currentTarget, async () => {
  saveBlob(await api(bPath("/zip"), { json: { ids: [...rp.picked] }, raw: true }), "chung-nhan.zip");
});
$("rp-sel-mail").onclick = (e) => {
  if (!confirmText(`Gửi email chứng nhận cho những người đã chọn (có email và đã tạo chứng nhận)?`)) return;
  busy(e.currentTarget, async () => {
    applyState(await api(bPath("/mail/send"), { json: { scope: "all", ids: [...rp.picked] } }));
    showTab("mail");
  });
};
$("rp-export").onclick = (e) => busy(e.currentTarget, async () => saveBlob(await api(bPath("/recipients.csv"), { raw: true }), "nguoi-nhan.csv"));

/* Thêm / sửa một người */
let editingPerson = null;
function openRecipient(p) {
  editingPerson = p;
  $("rc-title").textContent = p ? `Sửa: ${p.name}` : "Thêm người nhận";
  const values = p ? { ...p.data, ho_ten: p.name, email: p.email } : {};
  $("rc-fields").replaceChildren(...columns().map((c) => el("label", { class: "field" + (c.key === "ho_ten" ? " cg-span2" : "") },
    el("span", { text: c.label + (c.key === "ho_ten" ? " *" : "") }),
    el("input", { "data-key": c.key, value: values[c.key] || "", maxlength: "1000", type: c.key === "email" ? "email" : "text",
      required: c.key === "ho_ten" }))));
  $("rc-meta").textContent = p ? `Mã tra cứu: ${p.code}` + (p.cert ? ` · Sửa xong bấm “Tạo lại” để cập nhật chứng nhận.` : "") : "";
  $("rc-dialog").showModal();
}
$("rp-add").onclick = () => openRecipient(null);
$("rc-form").onsubmit = (e) => {
  e.preventDefault();
  const data = {};
  for (const input of $("rc-fields").querySelectorAll("input")) data[input.dataset.key] = input.value;
  busy(e.submitter, async () => {
    if (editingPerson) await api(bPath(`/recipients/${editingPerson.id}`), { method: "PUT", json: { data } });
    else await api(bPath("/recipients"), { json: { data } });
    $("rc-dialog").close();
    toast("Đã lưu.");
    loadPeople();
    reloadState();
  });
};

/* Nhập CSV / Excel: xem trước rồi nhập */
let importFile = null;
$("rp-file").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  busy(null, async () => {
    const body = new FormData();
    body.append("file", file);
    body.append("dry_run", "true");
    const r = await api(bPath("/recipients/import"), { method: "POST", body });
    importFile = file;
    $("im-summary").textContent = `${file.name}: ${n(r.rows)} người nhận, ${r.columns.length} cột` +
      (r.error_count ? `, ${n(r.error_count)} dòng có vấn đề` : "") + ". Các cột: " + r.columns.map((c) => `${c.label} → {${c.key}}`).join(", ");
    $("im-head").replaceChildren(el("tr", {}, ...r.columns.map((c) => el("th", { text: c.label }))));
    $("im-body").replaceChildren(...r.sample.map((row) => el("tr", {}, ...r.columns.map((c) => el("td", { text: row[c.key] || "" })))));
    $("im-errors").replaceChildren(...r.errors.map((t) => el("li", { text: t })));
    $("im-replace").checked = false;
    $("im-dialog").showModal();
  });
};
$("im-form").onsubmit = (e) => {
  e.preventDefault();
  if (!importFile) return;
  if ($("im-replace").checked && !confirmText("Thay toàn bộ danh sách: người nhận hiện có và chứng nhận đã tạo của họ sẽ bị xoá. Tiếp tục?")) return;
  busy(e.submitter, async () => {
    const body = new FormData();
    body.append("file", importFile);
    body.append("replace", $("im-replace").checked ? "true" : "false");
    const r = await api(bPath("/recipients/import"), { method: "POST", body });
    $("im-dialog").close();
    importFile = null;
    toast(`Đã nhập: thêm ${n(r.added)}, cập nhật ${n(r.updated)} người.`);
    applyState(r.state);
    rp.page = 1;
    loadPeople();
  });
};

/* Xem chứng nhận */
let viewing = null;
async function viewCert(p) {
  viewing = p;
  $("cv-viewer").hidden = false;
  $("cv-cap").textContent = `${p.name} · ${p.code}`;
  $("cv-img").removeAttribute("src");
  $("cv-loading").hidden = false;
  try {
    const r = await api(bPath(`/recipients/${p.id}/view?size=l`), { raw: true });
    const url = URL.createObjectURL(await r.blob());
    if (viewing !== p) { URL.revokeObjectURL(url); return; }
    $("cv-img").src = url;
  } catch (error) {
    toast(error.message, true);
  } finally {
    $("cv-loading").hidden = true;
  }
}
$("cv-close").onclick = () => { $("cv-viewer").hidden = true; viewing = null; };
$("cv-dl").onclick = (e) => viewing && busy(e.currentTarget, async () => saveBlob(await api(bPath(`/recipients/${viewing.id}/file`), { raw: true }), "chung-nhan"));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("cv-viewer").hidden) $("cv-close").click(); });

/* ======================================================================
   3. Tạo & tải
   ====================================================================== */
function setBar(id, value, total) { $(id).style.width = `${pct(value, total)}%`; }

function showJob(prefix, job, busyOther, kindWanted) {
  const mine = job && job.kind === kindWanted ? job : null;
  const running = Boolean(mine && mine.running);
  $(`${prefix}-job`).hidden = !mine && !busyOther;
  $(`${prefix}-stop`).hidden = !running;
  if (mine) {
    const processed = mine.done + mine.skipped + mine.failed;
    setBar(`${prefix}-job-bar`, processed, mine.total);
    const verb = kindWanted === "make" ? "tạo" : "gửi";
    $(`${prefix}-job-text`).textContent = running
      ? `Đang ${verb}… ${n(processed)}/${n(mine.total)}${mine.failed ? ` (lỗi ${n(mine.failed)})` : ""}`
      : `${mine.stopped ? "Đã dừng" : "✓ Hoàn tất"} lúc ${when(mine.finished_at)}: đã ${verb} ${n(mine.done)}/${n(mine.total)}` +
        (mine.skipped ? `, bỏ qua ${n(mine.skipped)}` : "") + (mine.failed ? `, lỗi ${n(mine.failed)}` : "");
    $(`${prefix}-job-errors`).replaceChildren(...mine.errors.map((t) => el("li", { text: t })));
  } else if (busyOther) {
    setBar(`${prefix}-job-bar`, 0, 1);
    $(`${prefix}-job-text`).textContent = "Máy chủ đang tạo / gửi chứng nhận cho việc khác, hãy chờ xong.";
    $(`${prefix}-job-errors`).replaceChildren();
  }
  return running;
}

let wasRunning = false;
function showMake(s) {
  const b = s.batch;
  $("mk-made").textContent = n(b.made);
  $("mk-missing").textContent = n(Math.max(0, b.recipients - b.made));
  $("mk-total").textContent = n(b.recipients);
  setBar("mk-bar", b.made, b.recipients);
  $("mk-sub").textContent = !b.has_template ? "Chưa có mẫu: hãy làm bước 1." : !b.recipients ? "Chưa có người nhận: hãy làm bước 2." :
    `${pct(b.made, b.recipients)}% người nhận đã có chứng nhận.`;
  const missing = b.recipients - b.made;
  $("mk-start-text").textContent = scope("mk-scope") === "missing" && missing > 0 ? `Tạo cho ${n(missing)} người chưa có` : "Tạo chứng nhận";
  const job = s.job;
  const running = showJob("mk", job, s.busy, "make") || showJob("ml", job, s.busy, "mail");
  $("mk-start").disabled = running || s.busy || !b.has_template || !b.recipients;
  $("ml-send").disabled = running || s.busy;
  if (wasRunning && !running && job) {
    toast(job.stopped ? "Đã dừng." : job.kind === "make" ? `Đã tạo xong ${n(job.done)} chứng nhận.` : `Đã gửi ${n(job.done)} email.`, job.failed > 0);
    if (st.tab === "people") loadPeople();
  }
  wasRunning = running;
  clearTimeout(st.poll);
  if ((running || s.busy) && st.id) st.poll = setTimeout(() => reloadState().catch(() => {}), running ? 1500 : 5000);
}
const scope = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
document.querySelectorAll('input[name="mk-scope"]').forEach((r) => r.addEventListener("change", () => st.state && showMake(st.state)));
$("mk-form").onsubmit = (e) => {
  e.preventDefault();
  busy($("mk-start"), async () => {
    if (cg.pending) await saveCertLayout();
    applyState(await api(bPath("/generate"), { json: { scope: scope("mk-scope") } }));
  });
};
$("mk-stop").onclick = $("ml-stop").onclick = (e) => busy(e.currentTarget, async () => {
  await api("/cert-batches/job/stop", { method: "POST" });
  await reloadState();
});
$("mk-remove").onclick = (e) => {
  if (!confirmText("Gỡ TOÀN BỘ chứng nhận đã tạo của đợt này? Link đã gửi sẽ không mở được cho tới khi tạo lại.")) return;
  if (!confirmText("XÁC NHẬN LẦN 2: chắc chắn gỡ toàn bộ?")) return;
  busy(e.currentTarget, async () => {
    const s = await api(bPath("/made"), { method: "DELETE" });
    applyState(s);
    toast(`Đã gỡ ${n(s.removed)} chứng nhận.`);
  });
};
$("mk-zip").onclick = (e) => busy(e.currentTarget, async () => {
  toast("Đang đóng gói ZIP…");
  await saveBlob(await api(bPath("/zip"), { json: { ids: [] }, raw: true }), "chung-nhan.zip");
});
$("mk-csv").onclick = (e) => busy(e.currentTarget, async () => saveBlob(await api(bPath("/recipients.csv"), { raw: true }), "nguoi-nhan.csv"));

/* ======================================================================
   4. Email
   ====================================================================== */
const ml = { dirty: false, timer: 0 };
function showMail(s) {
  const t = s.mail;
  if (!ml.dirty) {
    $("ml-subject").value = t.subject;
    $("ml-body").value = t.body;
    $("ml-attach").checked = t.attach;
    $("ml-noreply").checked = t.no_reply;
    $("ml-noreply-to").value = t.no_reply_to || "";
  }
  $("ml-noreply-field").hidden = !$("ml-noreply").checked;
  $("ml-url-warn").hidden = s.public_url_set;
  $("ml-fields").replaceChildren(...Object.entries(s.mail_fields).map(([k, label]) =>
    el("button", { type: "button", text: label, title: `{${k}}`, onclick: () => insertAtCaret(lastMailBox, `{${k}}`) })));
  $("ml-smtp").className = "cm-status " + (s.smtp.ready ? "ok" : "warn");
  $("ml-smtp").textContent = s.smtp.ready
    ? `Gửi từ ${s.smtp.from_name ? `${s.smtp.from_name} <${s.smtp.from}>` : s.smtp.from}. Cấu hình SMTP dùng chung với dashboard giải chạy (Quản trị viên sửa ở /admin > Email (SMTP)).`
    : "Chưa cấu hình máy chủ gửi email. Quản trị viên vào /admin > Email (SMTP) để cấu hình.";
  const b = s.batch;
  $("ml-c-sent").textContent = n(b.mailed);
  api(bPath("/recipients?status=unsent&size=10")).then((r) => {
    $("ml-c-unsent").textContent = n(r.total);
    $("ml-c-noemail").textContent = n(r.stats.recipients - r.stats.with_email);
  }).catch(() => {});
  $("ml-dirty").hidden = !ml.dirty;
}
let lastMailBox = $("ml-body");
for (const id of ["ml-subject", "ml-body"]) $(id).addEventListener("focus", () => { lastMailBox = $(id); });
function mailTemplate() {
  return { subject: $("ml-subject").value, body: $("ml-body").value, attach: $("ml-attach").checked,
    no_reply: $("ml-noreply").checked, no_reply_to: $("ml-noreply-to").value.trim() };
}
function mailChanged() {
  ml.dirty = true;
  $("ml-dirty").hidden = false;
  $("ml-noreply-field").hidden = !$("ml-noreply").checked;
  clearTimeout(ml.timer);
  ml.timer = setTimeout(refreshMailPreview, 400);
}
for (const id of ["ml-subject", "ml-body", "ml-noreply-to"]) $(id).addEventListener("input", mailChanged);
for (const id of ["ml-attach", "ml-noreply"]) $(id).addEventListener("change", mailChanged);
async function refreshMailPreview() {
  if (!st.id) return;
  try {
    const r = await api(bPath("/mail/preview"), { json: mailTemplate() });
    $("ml-prev-subject").textContent = r.subject;
    $("ml-prev-text").textContent = r.text;
  } catch (error) {
    $("ml-prev-subject").textContent = "";
    $("ml-prev-text").textContent = error.message;
  }
}
$("ml-save").onclick = (e) => busy(e.currentTarget, async () => {
  const s = await api(bPath("/mail"), { method: "PUT", json: mailTemplate() });
  ml.dirty = false;
  applyState(s);
  toast("Đã lưu mẫu email.");
});
$("ml-reset").onclick = () => {
  if (!confirmText("Thay nội dung đang soạn bằng mẫu mặc định?")) return;
  $("ml-subject").value = "[{ten_dot}] Chứng nhận của {ho_ten}";
  $("ml-body").value = "Chào {ho_ten},\n\nCảm ơn bạn đã tham gia {ten_dot}. Chứng nhận của bạn được gửi kèm trong email này.\n\n" +
    "Bạn cũng có thể xem và tải lại bất cứ lúc nào tại: {link}\n(mã tra cứu: {ma})\n\nTrân trọng,\nBan Tổ chức";
  mailChanged();
};
$("ml-test").onclick = (e) => {
  const to = $("ml-test-to").value.trim();
  if (!to) { toast("Nhập email nhận thử.", true); return; }
  busy(e.currentTarget, async () => {
    await api(bPath("/mail/test"), { json: { ...mailTemplate(), to } });
    toast(`Đã gửi email thử tới ${to}.`);
  });
};
$("ml-send").onclick = (e) => {
  const all = scope("ml-scope") === "all";
  if (ml.dirty) { toast("Hãy lưu mẫu email trước khi gửi.", true); return; }
  if (!confirmText(all ? "GỬI LẠI email chứng nhận cho TẤT CẢ người nhận có email?" : "Gửi email chứng nhận cho những người chưa nhận?")) return;
  busy(e.currentTarget, async () => applyState(await api(bPath("/mail/send"), { json: { scope: all ? "all" : "unsent" } })));
};

/* ======================================================================
   5. Trang tra cứu, cài đặt
   ====================================================================== */
function showShare(s) {
  const b = s.batch;
  $("sh-public").checked = b.is_public;
  $("sh-lookup").replaceChildren(...Object.entries(s.lookups).map(([k, label]) => el("option", { value: k, text: label })));
  $("sh-lookup").value = b.lookup;
  $("sh-url").value = s.lookup_url;
  $("sh-open").href = s.lookup_url || "#";
  $("sh-note").textContent = (b.is_public ? "Trang đang mở. " : "Trang đang đóng: người nhận mở link sẽ thấy thông báo chưa mở. ") +
    (s.public_url_set ? "" : "Chưa đặt PUBLIC_URL trong .env nên link dùng tên miền hiện tại.") +
    (b.made < b.recipients ? ` Còn ${n(b.recipients - b.made)} người chưa có chứng nhận (tra cứu sẽ báo đang chuẩn bị).` : "");
}
$("sh-public").onchange = () => busy(null, async () => {
  applyState(await api(bPath(), { method: "PATCH", json: { is_public: $("sh-public").checked } }));
  toast($("sh-public").checked ? "Đã mở trang tra cứu." : "Đã đóng trang tra cứu.");
});
$("sh-lookup").onchange = () => busy(null, async () => applyState(await api(bPath(), { method: "PATCH", json: { lookup: $("sh-lookup").value } })));
$("sh-copy").onclick = async () => {
  try { await navigator.clipboard.writeText($("sh-url").value); toast("Đã chép link."); }
  catch { $("sh-url").select(); toast("Hãy chép link đang được chọn.", true); }
};
$("st-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    applyState(await api(bPath(), { method: "PATCH", json: { name: $("st-name").value, description: $("st-desc").value } }));
    toast("Đã lưu.");
  });
};
$("st-delete").onclick = (e) => {
  const b = st.state.batch;
  if (!confirmText(`Xoá đợt “${b.name}”, cùng ${n(b.recipients)} người nhận và ${n(b.made)} chứng nhận đã tạo? Không hoàn tác được.`)) return;
  if (!confirmText("XÁC NHẬN LẦN 2: chắc chắn xoá đợt chứng nhận này?")) return;
  busy(e.currentTarget, async () => {
    await api(bPath(), { method: "DELETE" });
    toast("Đã xoá đợt chứng nhận.");
    location.hash = "";
  });
};

/* ---------- Khởi động ---------- */
(async () => {
  session = stored();
  if (!session) { showLogin(); return; }
  try {
    await enter(await api("/me"));
  } catch {
    signOut(false);
  }
})();
