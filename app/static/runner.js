"use strict";

const $ = (id) => document.getElementById(id);
const MAX_SIDE = 2560;   // ảnh dùng cho chứng nhận nên giữ lớn hơn ảnh selfie tìm kiếm
// /runner không có ?e= thì dùng sự kiện của trang chủ (LANDING_EVENT): link ngắn https://run.iuoss.com/runner
let slug = new URLSearchParams(location.search).get("e") || "";
/* Sự kiện của trang chủ (/runner không có ?e=): đăng nhập ngay trên trang chủ, chưa đăng nhập thì chuyển về đó. */
const fromLanding = !slug;

/* Vừa đăng nhập ở trang chủ (lốc xoáy): trang Runner "nhả" ra từ tâm xoáy. */
(() => {
  let arrive = "";
  try { arrive = sessionStorage.getItem("arrive") || ""; sessionStorage.removeItem("arrive"); } catch { /* bỏ qua */ }
  if (arrive !== "vortex" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  $("arrive").hidden = false;
  document.body.classList.add("arriving");
  setTimeout(() => { $("arrive").hidden = true; document.body.classList.remove("arriving"); }, 1500);
})();

/* Các thẻ hiện dần khi cuộn tới. */
const reveal = "IntersectionObserver" in window && !window.matchMedia("(prefers-reduced-motion: reduce)").matches
  ? new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("seen"); reveal.unobserve(e.target); }
  }, { rootMargin: "0px 0px -6% 0px", threshold: 0.06 })
  : null;
if (reveal) {
  document.documentElement.classList.add("rv-io");
  document.querySelectorAll("#profile > .card").forEach((card) => reveal.observe(card));
}
const toLanding = () => location.replace("/#runner");
let base = `/api/events/${encodeURIComponent(slug)}/runner`;
let event_ = null;
let accessCode = "";
let session = "";
const blobs = {};
let busy = false;
let byPhone = false;   // đăng nhập bằng SĐT + ngày sinh thay vì CCCD

function status(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
  if (text && !isError) setTimeout(() => { if ($("status").textContent === text) status(""); }, 4000);
}

function stored(key) {
  try { return sessionStorage.getItem(key + ":" + slug) || ""; } catch { return ""; }
}
function store(key, value) {
  try {
    if (value) sessionStorage.setItem(key + ":" + slug, value);
    else sessionStorage.removeItem(key + ":" + slug);
  } catch { /* chế độ riêng tư */ }
}
const when = (iso) => (iso || "").replace("T", " ");

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (accessCode) headers["X-Access-Code"] = encodeURIComponent(accessCode);
  if (session) headers["X-Runner-Session"] = session;
  let response;
  // máy chủ báo đông (503/429): tự chờ theo Retry-After rồi thử lại, giãn ngẫu nhiên để không dồn cùng lúc
  for (let attempt = 1; ; attempt++) {
    try {
      response = await fetch(path, { ...options, headers });
    } catch {
      if (attempt < 3) { await new Promise((r) => setTimeout(r, 1500 * attempt)); continue; }
      throw new Error("Mất kết nối mạng, vui lòng thử lại.");
    }
    const busy = response.status === 503 || (response.status === 429 && !path.endsWith("/login"));
    if (busy && attempt < 10) {
      const wait = Math.min(Number(response.headers.get("Retry-After")) || 3, 20) + Math.random() * 2;
      status(`Đang đông người truy cập, bạn đang xếp hàng. Tự thử lại sau ${Math.ceil(wait)} giây…`);
      await new Promise((r) => setTimeout(r, wait * 1000));
      continue;
    }
    break;
  }
  if (response.ok) return response;
  let detail = "Có lỗi xảy ra, vui lòng thử lại.";
  try {
    const body = await response.json();
    if (typeof body.detail === "string") detail = body.detail;
  } catch { /* không phải JSON */ }
  if (response.status === 401) logout();
  if (response.status === 403 && !path.endsWith("/login")) show("code");
  throw new Error(detail);
}

async function run(task) {
  if (busy) return;
  busy = true;
  try { await task(); } catch (error) { status(error.message, true); } finally { busy = false; }
}

function show(part) {
  $("code-box").hidden = part !== "code";
  $("login").hidden = part !== "login";
  $("profile").hidden = part !== "profile";
}

async function shrink(file, maxSide = MAX_SIDE) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();   // trình duyệt tự xoay ảnh theo EXIF
    img.src = url;
    await img.decode();
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    if (!blob) throw new Error("toBlob");
    return blob;
  } catch {
    throw new Error("Không mở được ảnh này. Hãy dùng ảnh JPG hoặc PNG.");
  } finally {
    URL.revokeObjectURL(url);
  }
}

/* Ảnh cần header đăng nhập nên tải bằng fetch rồi gắn vào <img> qua blob: */
async function loadImage(id, path) {
  if (blobs[id]) URL.revokeObjectURL(blobs[id]);
  blobs[id] = URL.createObjectURL(await (await api(path)).blob());
  $(id).src = blobs[id];
}

const racekitOn = (runner) => !(runner.features && runner.features.racekit === false);

async function renderTerms(runner) {
  const show = runner.has_terms && racekitOn(runner);   // giải đã xong (tắt "Nhận racekit"): ẩn đơn miễn trừ
  $("terms-card").hidden = !show;
  $("nav-terms").hidden = !show;
  if (!show) return;
  const terms = await (await api(`${base}/terms`)).json();
  $("terms-text").textContent = terms.text;
  $("terms-text-again").textContent = terms.text;
  $("terms-todo").hidden = terms.accepted;
  $("terms-done").hidden = !terms.accepted;
  $("terms-at").textContent = terms.accepted_at ? `lúc ${when(terms.accepted_at)}.` : "";
  $("terms-check").checked = false;
  $("terms-accept").disabled = true;
  readAll = false;
  $("terms-text").scrollTop = 0;
  requestAnimationFrame(checkRead);
}

/* Phải cuộn đọc hết đơn (tới cuối khung) mới tick được ô đồng ý. */
let readAll = false;
function checkRead() {
  const box = $("terms-text");
  if (!readAll && box.offsetParent !== null && box.scrollTop + box.clientHeight >= box.scrollHeight - 8) readAll = true;
  $("terms-check").disabled = !readAll;
  $("terms-check-label").classList.toggle("is-locked", !readAll);
  $("terms-more").hidden = readAll;
}
$("terms-text").addEventListener("scroll", checkRead, { passive: true });
window.addEventListener("resize", checkRead);
// đơn ngắn không cần cuộn: mở khoá khi khung hiện ra trên màn hình
if ("IntersectionObserver" in window) new IntersectionObserver(checkRead).observe($("terms-text"));

/* Thẻ VĐV: mã QR dùng cho cả nhận racekit lẫn check-in, nên vẫn hiện sau khi đã nhận đồ. */
async function renderQr(runner) {
  if (!racekitOn(runner)) return;   // cả thẻ VĐV đang ẩn
  $("qr-box").hidden = !runner.pickup_enabled;
  $("qr-wait").hidden = runner.pickup_enabled;
  const received = Boolean(runner.shirt_received_at);
  $("state-received").hidden = !received;
  $("state-received").textContent = received
    ? `Đã nhận racekit lúc ${when(runner.shirt_received_at)}${runner.proxy_name ? ` (nhận thay: ${runner.proxy_name})` : ""}`
    : "";
  $("state-checkin").hidden = !runner.checked_in_at;
  $("state-checkin").textContent = runner.checked_in_at ? `Đã check-in lúc ${when(runner.checked_in_at)}` : "";
  if (!runner.pickup_enabled) return;
  $("qr-locked").hidden = runner.terms_accepted;
  $("qr-ready").hidden = !runner.terms_accepted;
  if (runner.terms_accepted) await loadImage("qr-img", `${base}/qr`);
}

/* Uỷ quyền nhận racekit: VĐV khai báo trước người nhận thay, quầy chỉ phát cho đúng người đó. */
function renderProxy(runner) {
  const proxy = runner.proxy;
  const received = Boolean(runner.shirt_received_at);
  $("proxy-card").hidden = received && !proxy;
  $("proxy-form").hidden = true;
  $("proxy-none").hidden = Boolean(proxy);
  $("proxy-show").hidden = !proxy;
  $("proxy-actions").hidden = received;
  $("proxy-hint").hidden = received;
  if (proxy) {
    $("proxy-who-name").textContent = proxy.name;
    $("proxy-who-phone").textContent = ` · ${proxy.phone}${proxy.id_last4 ? ` · CCCD ••••${proxy.id_last4}` : ""}`;
  }
}

function openProxyForm(proxy) {
  $("proxy-name").value = proxy ? proxy.name : "";
  $("proxy-phone").value = proxy ? proxy.phone : "";
  $("proxy-last4").value = proxy ? proxy.id_last4 || "" : "";
  $("proxy-agree").checked = false;
  $("proxy-none").hidden = true;
  $("proxy-show").hidden = true;
  $("proxy-form").hidden = false;
  $("proxy-name").focus();
}

/* Chưa xác nhận miễn trừ trách nhiệm thì đưa phần đó lên đầu, xác nhận rồi thì thẻ VĐV lên đầu. */
function arrange(runner) {
  const pending = runner.has_terms && !runner.terms_accepted;
  const [first, second] = pending ? ["terms-card", "pass-card"] : ["pass-card", "terms-card"];
  $("quick").after($(first));
  $(first).after($(second));
}

async function render(runner) {
  me = runner;
  renderProxy(runner);
  $("p-name").textContent = runner.full_name;
  $("greet").hidden = false;
  $("greet").textContent = `Xin chào, ${runner.full_name}`;
  // huy chương theo đúng gói đăng ký (giống hình huy chương giữa mã QR)
  const cat = (runner.category || "").toLowerCase();
  const medal = cat.includes("huy chương") && !cat.includes("không huy chương");
  $("p-medal").hidden = !cat.includes("huy chương");
  $("p-medal").className = `pass-medal ${medal ? "yes" : "no"}`;
  $("p-medal").textContent = medal ? "Có huy chương" : "Không có huy chương";
  $("p-bib").textContent = runner.bib;
  $("p-bib-name").textContent = runner.bib_name || "—";
  $("p-distance").textContent = runner.distance || "—";
  $("p-shirt").textContent = runner.shirt_size || "—";
  arrange(runner);
  // phần ban tổ chức đang tạm đóng (bật lại trong trang quản trị)
  const on = runner.features || {};
  for (const id of ["photo-card", "cert-card", "nav-photo"]) $(id).hidden = on.certificate === false;
  for (const id of ["find-card", "nav-find"]) $(id).hidden = on.photos === false;
  // giải đã xong (tắt "Nhận racekit"): chỉ còn chứng nhận, gửi ảnh (nếu bật) và tìm ảnh
  for (const id of ["pass-card", "nav-pass", "emg-card"]) $(id).hidden = on.racekit === false;
  $("photo-at").textContent = runner.photo_at ? `Đã gửi lúc ${when(runner.photo_at)}` : "Bạn chưa gửi ảnh.";
  $("photo-label").firstChild.textContent = runner.photo_at ? "Gửi ảnh khác " : "Chọn ảnh để gửi ";
  $("cert-none").hidden = Boolean(runner.certificate);
  $("cert-link").hidden = !runner.certificate;
  $("cert-view").hidden = $("cert-thumb").hidden = !runner.certificate;
  if (runner.certificate) {
    $("cert-link").href = runner.certificate;
    if ($("cert-thumb").dataset.url !== runner.certificate) {
      $("cert-thumb").dataset.url = runner.certificate;
      $("cert-thumb-img").src = `${runner.certificate}/view`;
    }
    $("cert-view").onclick = $("cert-thumb").onclick = () => openCertLightbox(runner.certificate);
  }
  renderProof(runner);
  renderEmergency(runner);
  show("profile");
  $("photo").hidden = !runner.photo_at;
  await Promise.all([
    renderSurvey(runner),
    renderTerms(runner),
    renderQr(runner),
    runner.photo_at ? loadImage("photo", `${base}/photo`).catch(() => { $("photo").hidden = true; }) : null,
  ]);
  // đánh số lại các mục đang hiện trên thanh chức năng
  [...$("quick").querySelectorAll("a:not([hidden]) span")].forEach((span, i) => { span.textContent = String(i + 1).padStart(2, "0"); });
}

function logout() {
  session = "";
  $("fs-results").hidden = $("fs-pick").hidden = true;
  $("grid").replaceChildren();
  store("runner", "");
  resetSurvey();
  if (fromLanding) { toLanding(); return; }
  show("login");
}

async function start() {
  // về landing nếu đây là sự kiện của trang chủ, không thì về trang tìm ảnh của sự kiện
  const [site, events] = await Promise.all([
    api("/api/site").then((r) => r.json()).catch(() => ({})),
    api("/api/events").then((r) => r.json()),
  ]);
  if (!slug && site.landing_event) {
    slug = site.landing_event;
    base = `/api/events/${encodeURIComponent(slug)}/runner`;
  }
  if (!slug) { location.href = "/"; return; }
  const home = site.landing_event === slug ? "/" : "/?e=" + encodeURIComponent(slug);
  $("back").href = home;
  $("back-logos").href = home;
  event_ = events.find((e) => e.slug === slug);
  if (!event_) { status("Không tìm thấy sự kiện.", true); return; }
  $("title").textContent = event_.name;
  $("pass-event").textContent = event_.name;
  document.title = event_.name;
  $("find-link").href = "/?e=" + encodeURIComponent(slug);
  $("find-hint").textContent = event_.photos
    ? `Đã có ${event_.photos} ảnh.`
    : "Ảnh sự kiện sẽ được cập nhật sau khi giải diễn ra. Bạn quay lại sau nhé.";
  $("find-link").hidden = !event_.photos || !event_.bib;
  $("find-hint").hidden = Boolean(event_.photos);
  $("fs-box").hidden = !event_.photos;
  accessCode = event_.needs_code ? stored("code") : "";
  if (event_.needs_code && !accessCode) { show("code"); return; }
  session = stored("runner");
  if (!session) {
    if (fromLanding) { toLanding(); return; }
    show("login");
    return;
  }
  try {
    await render(await (await api(`${base}/me`)).json());
  } catch { logout(); return; }
  // link từ trang chủ (vd. /runner#survey-card): các thẻ chỉ hiện sau khi tải xong nên tự cuộn tới
  const target = location.hash.length > 1 ? document.getElementById(location.hash.slice(1)) : null;
  if (target && target.classList.contains("card") && !target.hidden) target.scrollIntoView({ block: "start" });
}

$("code-save").onclick = () => {
  accessCode = $("code").value.trim();
  if (!accessCode) return;
  store("code", accessCode);
  status("");
  run(start);
};

$("login").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    const data = await (await api(`${base}/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(byPhone
        ? { phone: $("login-phone").value.trim(), birth_date: $("login-birth").value.trim() }
        : { id_number: $("login-id").value.trim() }),
    })).json();
    session = data.session;
    store("runner", session);
    $("login-id").value = "";
    status("");
    await render(data.runner);
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
};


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
function loginBy(phone) {
  if (phone === byPhone || $("login").classList.contains("spin")) return;
  byPhone = phone;
  for (const [id, on] of [["by-id", !phone], ["by-phone", phone]]) {
    $(id).classList.toggle("active", on);
    $(id).setAttribute("aria-pressed", String(on));
  }
  spinSwap($("login"), () => {
    $("login-id-box").hidden = phone;
    $("login-phone-box").hidden = !phone;
    $("login-id").required = !phone;
    $("login-phone").required = phone;
    $("login-birth").required = phone;
  }, () => (phone ? $("login-phone") : $("login-id")).focus());
}
$("by-id").onclick = () => loginBy(false);
$("by-phone").onclick = () => loginBy(true);

$("terms-check").onchange = () => { $("terms-accept").disabled = !(readAll && $("terms-check").checked); };
$("terms-accept").onclick = () => run(async () => {
  const runner = await (await api(`${base}/terms/accept`, { method: "POST" })).json();
  await render(runner);
  status("Đã xác nhận. Cảm ơn bạn!");
  $("pass-card").scrollIntoView({ behavior: "smooth", block: "start" });
});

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

/* Minh chứng hoàn thành: giải bật yêu cầu thì chứng nhận chỉ mở sau khi ban tổ chức duyệt ảnh VĐV gửi. */
const pel = (tag, text = "") => { const node = document.createElement(tag); node.textContent = text; return node; };
const PROOF_TEXT = {
  none: ["Bạn chưa gửi minh chứng.", "Gửi ảnh để ban tổ chức duyệt, sau đó bạn sẽ nhận được chứng nhận."],
  pending: ["Đang chờ ban tổ chức duyệt.", "Bạn có thể gửi lại nếu muốn thay ảnh."],
  approved: ["Minh chứng đã được duyệt.", "Chứng nhận của bạn đã được mở bên dưới và gửi qua email."],
  rejected: ["Minh chứng chưa được duyệt.", "Vui lòng gửi lại ảnh khác."],
};
function renderProof(runner) {
  const p = runner.proof || { required: false, status: "none" };
  const on = p.required && !(runner.features && runner.features.certificate === false);
  $("proof-card").hidden = !on;
  if (on) $("photo-card").hidden = true;   // giải cần minh chứng: thay cho mục gửi ảnh
  // tắt "Gửi ảnh nhận chứng nhận": ẩn mục gửi ảnh, thanh chức năng dẫn thẳng tới chứng nhận
  const upload = !(runner.features && runner.features.upload === false);
  if (!on && !upload) $("photo-card").hidden = true;
  $("nav-photo").lastChild.textContent = on ? "Gửi minh chứng nhận chứng nhận" : upload ? "Gửi ảnh nhận chứng nhận" : "Chứng nhận của bạn";
  $("nav-photo").href = on ? "#proof-card" : upload ? "#photo-card" : "#cert-card";
  if (!on) return;
  if (p.medal && p.status !== "approved") {   // đã nhận huy chương ở vạch đích: không cần minh chứng
    $("proof-state").replaceChildren(pel("b", "Bạn đã nhận huy chương ở vạch đích."),
      pel("span", "Không cần gửi minh chứng, chứng nhận của bạn được mở bên dưới."));
    $("proof-state").className = "proof-state approved";
    $("proof-label").hidden = $("proof-note").hidden = true;
    $("proof-thumbs").replaceChildren();
    $("proof-thumbs").dataset.key = "";
    if (!runner.certificate) $("cert-none").textContent = "Chứng nhận của bạn đang được tạo, vui lòng tải lại trang sau ít phút.";
    return;
  }
  const [title, detail] = PROOF_TEXT[p.status];
  const lines = [pel("b", title)];
  if (p.status === "rejected" && p.reason) lines.push(pel("span", `Lý do: ${p.reason}. `));
  if (p.submitted_at && p.status !== "approved") lines.push(pel("span", `Đã gửi ${p.count} ảnh lúc ${when(p.submitted_at)}. `));
  lines.push(pel("span", detail));
  $("proof-state").replaceChildren(...lines);
  $("proof-state").className = `proof-state ${p.status}`;
  $("proof-label").hidden = p.status === "approved";
  $("proof-note").hidden = p.status === "approved";
  $("proof-label-text").textContent = p.status === "none" ? "Chọn ảnh minh chứng" : "Gửi lại ảnh khác";
  if (p.status !== "none" && !runner.certificate) {
    $("cert-none").textContent = p.status === "rejected"
      ? "Chứng nhận sẽ được mở sau khi minh chứng của bạn được duyệt. Hãy gửi lại minh chứng ở trên."
      : "Chứng nhận sẽ được mở sau khi ban tổ chức duyệt minh chứng của bạn.";
  } else if (!runner.certificate) {
    $("cert-none").textContent = "Gửi minh chứng hoàn thành ở trên để nhận chứng nhận.";
  }
  const key = `${p.submitted_at}|${p.count}`;
  if ($("proof-thumbs").dataset.key !== key) {
    $("proof-thumbs").dataset.key = key;
    $("proof-thumbs").replaceChildren();
    for (let i = 0; i < p.count; i++) {
      const img = pel("img");
      img.alt = `Ảnh minh chứng ${i + 1}`;
      $("proof-thumbs").append(img);
      api(`${base}/proof/${i}`).then((r) => r.blob()).then((b) => { img.src = URL.createObjectURL(b); }).catch(() => img.remove());
    }
  }
}

$("proof-input").onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  if (!files.length) return;
  if (files.length > 3) { status("Chỉ gửi tối đa 3 ảnh. Hãy chọn lại.", true); return; }
  run(async () => {
    status("Đang gửi minh chứng…");
    const form = new FormData();
    for (const [i, file] of files.entries()) form.append("files", await shrink(file), `minh-chung-${i + 1}.jpg`);
    const runner = await (await api(`${base}/proof`, { method: "POST", body: form })).json();
    await render(runner);
    status("Đã gửi minh chứng. Ban tổ chức sẽ duyệt sớm, kết quả được báo qua email.");
  });
};

/* ---------- Khảo sát trước khi nhận chứng nhận (app/surveys.py) ----------
   Giải bật khảo sát thì VĐV gửi xong mới xem / tải được chứng nhận. Câu hỏi tải một lần (render lại không xoá phần đang
   điền); bản điền dở giữ trong sessionStorage theo BIB nên chuyển ứng dụng / tải lại trang không mất. Lựa chọn gửi bằng
   chữ, máy chủ kiểm tra lại toàn bộ. */
let survey = null;
let surveyKey = "";
const svBoxes = new Map();   // mã câu hỏi -> khung câu hỏi

function paragraphs(id, text) {
  $(id).replaceChildren(...(text || "").split(/\n{2,}/).filter(Boolean).map((p) => pel("p", p)));
}

function resetSurvey() {
  survey = null;
  svBoxes.clear();
  $("sv-questions").replaceChildren();
}

async function renderSurvey(runner) {
  const s = runner.survey || { required: false };
  const on = s.required && !(runner.features && runner.features.certificate === false);
  $("survey-card").hidden = $("nav-survey").hidden = !on;   // mục Khảo sát riêng trên thanh chức năng
  if (!on) return;
  const p = runner.proof || {};
  const proofWait = p.required && p.status !== "approved" && !p.medal;   // còn chờ minh chứng thì mục đó dẫn trước
  if (!s.done && !proofWait && !runner.certificate) {
    $("cert-none").textContent = "Chứng nhận sẽ được mở ngay sau khi bạn gửi khảo sát ở mục Khảo sát.";
  }
  $("sv-note").textContent = proofWait
    ? "Câu có dấu * là bắt buộc. Chứng nhận được mở khi bạn đã gửi khảo sát và minh chứng hoàn thành được duyệt."
    : "Câu có dấu * là bắt buộc. Gửi khảo sát xong, chứng nhận của bạn được mở ngay.";
  $("sv-todo").hidden = s.done;
  $("sv-done").hidden = !s.done;
  surveyKey = `survey-${runner.bib}`;
  // đã gửi: lấy lại một lần để có câu trả lời của mình (mine) xem lại
  if (!survey || (s.done && !survey.mine)) survey = await (await api(`${base}/survey`)).json();
  $("sv-title").textContent = survey.title;
  $("sv-mine").hidden = !(s.done && survey.mine);
  if (s.done) {
    $("sv-at").textContent = s.submitted_at ? `lúc ${when(s.submitted_at)}.` : "";
    paragraphs("sv-thanks", survey.thanks);
    if (survey.mine) renderMine(survey.mine);
    return;
  }
  paragraphs("sv-intro", survey.intro);
  if (!svBoxes.size) buildSurvey();
}

/* Câu trả lời VĐV đã gửi (chỉ xem). */
function renderMine(mine) {
  $("sv-mine-list").replaceChildren(...mine.questions.map((q) => {
    const item = document.createElement("div");
    item.className = "sv-mine-q";
    const title = document.createElement("p");
    title.className = "sv-mine-title";
    title.textContent = `Câu ${q.n}. ${q.text}`;
    item.append(title);
    const line = (text, cls = "sv-mine-a") => {
      const el = document.createElement("p");
      el.className = cls;
      el.textContent = text;
      item.append(el);
    };
    if (q.empty) line("Không trả lời", "sv-mine-a muted");
    else if (q.type === "grid") {
      for (const r of q.rows) line(`${r.text}: ${r.score ? `${r.score}/${q.points}` : "—"}`);
    } else if (q.type === "text") line(q.answer);
    else {
      line(q.choices.map((c) => c.text).join(", "));
      if (q.other) line(`${survey.other}: ${q.other}`);
    }
    return item;
  }));
}

function buildSurvey() {
  const list = $("sv-questions");
  survey.questions.forEach((q, i) => {
    const box = document.createElement("fieldset");
    box.className = `sv-q sv-${q.type}`;
    const legend = document.createElement("legend");
    legend.append(pel("span", `Câu ${i + 1}`), pel("b", q.text));
    if (q.required) {
      const star = pel("i", "*");
      star.title = "Bắt buộc";
      legend.append(star);
    }
    box.append(legend);
    if (q.type === "grid") buildGrid(box, q);
    else if (q.type === "text") {
      const input = document.createElement(q.long === false ? "input" : "textarea");
      input.name = q.id;
      input.maxLength = 2000;
      input.className = q.long === false ? "block sv-line" : "sv-textarea";
      if (q.long !== false) input.rows = 4;
      input.placeholder = "Nhập ý kiến của bạn…";
      input.setAttribute("aria-label", q.text);
      box.append(input);
    } else buildChoices(box, q);
    const err = pel("p");
    err.className = "sv-err";
    err.hidden = true;
    box.append(err);
    svBoxes.set(q.id, box);
    list.append(box);
  });
  restoreDraft();
}

/* Lưới chấm điểm: mỗi tiêu chí một hàng nút 1..N (radio thật, chỉ đổi giao diện). */
function buildGrid(box, q) {
  if (q.low || q.high) {
    const ends = pel("p");
    ends.className = "sv-ends";
    ends.append(pel("span", q.low ? `1 = ${q.low}` : ""), pel("span", q.high ? `${q.points} = ${q.high}` : ""));
    box.append(ends);
  }
  q.rows.forEach((row, r) => {
    const line = pel("div");
    line.className = "sv-row";
    line.setAttribute("role", "radiogroup");
    line.setAttribute("aria-label", row);
    const scale = pel("div");
    scale.className = "sv-scale";
    scale.style.setProperty("--n", q.points);
    for (let v = 1; v <= q.points; v++) {
      const label = pel("label");
      const input = document.createElement("input");
      input.type = "radio";
      input.name = `${q.id}__${r}`;
      input.value = String(v);
      const desc = v === 1 && q.low ? `1 – ${q.low}` : v === q.points && q.high ? `${v} – ${q.high}` : String(v);
      input.setAttribute("aria-label", desc);
      label.title = desc;
      label.append(input, pel("span", String(v)));
      scale.append(label);
    }
    line.append(pel("p", row), scale);
    box.append(line);
  });
}

/* Chọn một / chọn nhiều; mục "Khác" mở thêm ô ghi ý kiến. */
function buildChoices(box, q) {
  const multi = q.type === "multi";
  if (multi) {
    const hint = pel("p", "Có thể chọn nhiều đáp án.");
    hint.className = "sv-hint";
    box.append(hint);
  }
  const opts = pel("div");
  opts.className = "sv-opts";
  for (const option of [...q.options, ...(q.other ? [survey.other] : [])]) {
    const label = pel("label");
    label.className = "sv-opt";
    const input = document.createElement("input");
    input.type = multi ? "checkbox" : "radio";
    input.name = q.id;
    input.value = option;
    label.append(input, pel("span", option));
    opts.append(label);
  }
  box.append(opts);
  if (!q.other) return;
  const other = document.createElement("input");
  other.name = `${q.id}__other`;
  other.maxLength = 300;
  other.className = "block sv-other";
  other.placeholder = "Ghi rõ ý kiến của bạn…";
  other.setAttribute("aria-label", `${survey.other}: ghi rõ ý kiến`);
  other.hidden = true;
  box.append(other);
  box.addEventListener("change", (e) => {
    const on = [...box.querySelectorAll(`input[name="${q.id}"]`)].some((x) => x.checked && x.value === survey.other);
    other.hidden = !on;
    if (on && e.target && e.target.value === survey.other && e.target.checked) other.focus();
  });
}

/* Đọc câu trả lời và đánh dấu câu bắt buộc còn thiếu (máy chủ kiểm tra lại y như vậy). */
function collectSurvey() {
  const data = new FormData($("sv-form"));
  const answers = {};
  let first = null;
  for (const q of survey.questions) {
    let problem = "";
    if (q.type === "grid") {
      const rows = {};
      q.rows.forEach((row, r) => { const v = data.get(`${q.id}__${r}`); if (v) rows[row] = Number(v); });
      const missing = q.rows.length - Object.keys(rows).length;
      if (q.required && missing) problem = missing === q.rows.length ? "Hãy chấm điểm từng tiêu chí." : `Còn ${missing} tiêu chí chưa chấm điểm.`;
      if (Object.keys(rows).length) answers[q.id] = { rows };
    } else if (q.type === "text") {
      const text = String(data.get(q.id) || "").trim();
      if (q.required && !text) problem = "Hãy nhập câu trả lời.";
      if (text) answers[q.id] = { text };
    } else {
      const picked = data.getAll(q.id).map(String);
      const other = String(data.get(`${q.id}__other`) || "").trim();
      if (q.required && !picked.length) problem = q.type === "multi" ? "Hãy chọn ít nhất một đáp án." : "Hãy chọn một đáp án.";
      else if (picked.includes(survey.other) && !other) problem = `Hãy ghi rõ ý kiến ở mục “${survey.other}”.`;
      if (picked.length) answers[q.id] = q.type === "multi" ? { choices: picked, other } : { choice: picked[0], other };
    }
    const box = svBoxes.get(q.id);
    const err = box.querySelector(".sv-err");
    err.textContent = problem;
    err.hidden = !problem;
    box.classList.toggle("missing", Boolean(problem));
    if (problem && !first) first = box;
  }
  return { answers, first };
}

function saveDraft() {
  if (!surveyKey) return;
  store(surveyKey, JSON.stringify([...new FormData($("sv-form"))].filter(([, v]) => v !== "")));
}
function restoreDraft() {
  let entries = [];
  try { entries = JSON.parse(stored(surveyKey) || "[]"); } catch { return; }
  for (const [name, value] of Array.isArray(entries) ? entries : []) {
    for (const input of $("sv-form").querySelectorAll(`[name="${CSS.escape(String(name))}"]`)) {
      if (input.type === "radio" || input.type === "checkbox") { if (input.value === value) input.checked = true; }
      else input.value = value;
    }
  }
  for (const box of svBoxes.values()) box.dispatchEvent(new Event("change"));   // mở lại ô "Khác" đã chọn
}
$("sv-form").addEventListener("input", saveDraft);
$("sv-form").addEventListener("change", (e) => {
  saveDraft();
  const box = e.target.closest && e.target.closest(".sv-q.missing");
  if (box) { box.classList.remove("missing"); box.querySelector(".sv-err").hidden = true; }
});

$("sv-form").onsubmit = (e) => {
  e.preventDefault();
  const { answers, first } = collectSurvey();
  if (first) {
    status("Còn câu bắt buộc chưa trả lời, vui lòng xem lại phần được đánh dấu.", true);
    first.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  run(async () => {
    $("sv-submit").disabled = true;
    try {
      const response = await api(`${base}/survey`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answers }),
      });
      const runner = await response.json();
      store(surveyKey, "");
      await render(runner);
      status(runner.certificate ? "Cảm ơn bạn đã gửi khảo sát! Chứng nhận của bạn đã được mở." : "Cảm ơn bạn đã gửi khảo sát!");
      $(runner.certificate ? "cert-card" : "survey-card").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      if (/đã gửi khảo sát/.test(error.message)) await render(await (await api(`${base}/me`)).json());
      throw error;
    } finally {
      $("sv-submit").disabled = false;
    }
  });
};

$("photo-input").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  run(async () => {
    status("Đang gửi ảnh…");
    const form = new FormData();
    form.append("file", await shrink(file), "photo.jpg");
    const runner = await (await api(`${base}/photo`, { method: "POST", body: form })).json();
    await render(runner);
    status("Đã gửi ảnh. Cảm ơn bạn!");
  });
};

$("logout").onclick = () => { logout(); status(""); };

run(start);

let me = null;
/* Người liên hệ khẩn cấp: VĐV tự xem và sửa thông tin của mình. */
function renderEmergency(runner) {
  const c = runner.emergency;
  $("emg-current").replaceChildren(...(c
    ? [pel("b", c.name), pel("span", ` · ${c.phone}${c.relation ? ` · ${c.relation}` : ""}`)]
    : [pel("span", "Bạn chưa khai báo người liên hệ khẩn cấp.")]));
  $("emg-edit").textContent = c ? "Sửa" : "Khai báo người liên hệ khẩn cấp";
  $("emg-form").hidden = true;
  $("emg-view").hidden = false;
}
$("emg-edit").onclick = () => {
  const c = me && me.emergency;
  $("emg-in-name").value = c ? c.name : "";
  $("emg-in-phone").value = c ? c.phone : "";
  $("emg-in-rel").value = c ? c.relation : "";
  $("emg-view").hidden = true;
  $("emg-form").hidden = false;
  $("emg-in-name").focus();
};
$("emg-cancel").onclick = () => { $("emg-form").hidden = true; $("emg-view").hidden = false; };
$("emg-form").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    const response = await api(`${base}/emergency`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("emg-in-name").value.trim(), phone: $("emg-in-phone").value.trim(),
        relation: $("emg-in-rel").value.trim() }),
    });
    await render(await response.json());
    status("Đã lưu người liên hệ khẩn cấp.");
  });
};

$("proxy-add").onclick = () => openProxyForm(null);
$("proxy-edit").onclick = () => openProxyForm(me && me.proxy);
$("proxy-cancel").onclick = () => renderProxy(me);
$("proxy-form").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    const response = await api(`${base}/proxy`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("proxy-name").value.trim(), phone: $("proxy-phone").value.trim(),
        id_last4: $("proxy-last4").value.trim() }),
    });
    await render(await response.json());
    status("Đã lưu người nhận thay.");
  });
};
$("proxy-remove").onclick = () => run(async () => {
  await render(await (await api(`${base}/proxy`, { method: "DELETE" })).json());
  status("Đã huỷ uỷ quyền.");
});

/* Tải mã QR dạng PNG (cần header phiên nên tải bằng fetch rồi lưu file). */
$("qr-download").onclick = () => run(async () => {
  const blob = await (await api(`${base}/qr.png`)).blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `QR-BIB-${(me && me.bib) || "VDV"}.png`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
});


/* ---------- Tìm ảnh bằng ảnh chân dung (dùng chung API tìm ảnh của sự kiện: /detect rồi /search) ----------
   Khớp khi cả hai mô hình khuôn mặt (SFace và dlib) cùng đạt ngưỡng của máy chủ. Ảnh selfie không được lưu. */
const SELFIE_SIDE = 1280;
const PAGE = 24;
const fs = { session: "", results: [], shown: 0, current: 0 };
const eventApi = (p) => `/api/events/${encodeURIComponent(slug)}${p}`;

function syncSelfie() {
  const on = $("fs-consent").checked;
  $("fs-input").disabled = !on;
  $("fs-label").classList.toggle("disabled", !on);
}
$("fs-consent").onchange = syncSelfie;

$("fs-input").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  run(async () => {
    $("fs-pick").hidden = $("fs-results").hidden = true;
    status("Đang tìm khuôn mặt trong ảnh…");
    const form = new FormData();
    form.append("file", await shrink(file, SELFIE_SIDE), "selfie.jpg");
    form.append("consent", "true");
    const data = await (await api(eventApi("/detect"), { method: "POST", body: form })).json();
    fs.session = data.session;
    if (!data.faces.length) {
      status("Không thấy khuôn mặt nào trong ảnh. Hãy chụp nhìn thẳng, đủ sáng, rõ mặt rồi thử lại.", true);
      return;
    }
    if (data.faces.length === 1) { await searchFace(0); return; }
    status("");
    $("faces").replaceChildren(...data.faces.map((face) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "face";
      button.setAttribute("aria-pressed", "false");
      const img = document.createElement("img");
      img.src = face.crop;
      img.alt = `Khuôn mặt ${face.index + 1}`;
      button.append(img);
      button.onclick = () => run(async () => {
        $("faces").querySelectorAll(".face").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
        await searchFace(face.index);
      });
      return button;
    }));
    $("fs-pick").hidden = false;
  });
};

async function searchFace(index) {
  status("Đang tìm ảnh có bạn…");
  let data;
  try {
    data = await (await api(eventApi("/search"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: fs.session, faces: [index], mode: "any" }),
    })).json();
  } catch (error) {
    if (/hết hạn/.test(error.message)) $("fs-pick").hidden = true;
    throw error;
  }
  fs.results = data.results;
  fs.shown = 0;
  $("grid").replaceChildren();
  $("fs-results").hidden = false;
  $("fs-count").textContent = fs.results.length
    ? (data.total > fs.results.length ? `Hiển thị ${fs.results.length}/${data.total} ảnh có bạn.` : `Tìm thấy ${fs.results.length} ảnh có bạn.`)
    : "Chưa tìm thấy ảnh nào có bạn. Ảnh có thể vẫn đang được cập nhật, hoặc thử một ảnh chân dung rõ hơn.";
  status("");
  moreResults();
  $("fs-results").scrollIntoView({ behavior: "smooth", block: "start" });
}

function moreResults() {
  const start = fs.shown;
  fs.shown = Math.min(fs.results.length, fs.shown + PAGE);
  $("grid").append(...fs.results.slice(start, fs.shown).map((photo, i) => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-label", `Xem ảnh ${start + i + 1}`);
    const img = document.createElement("img");
    img.src = photo.thumb;
    img.alt = "";
    img.loading = "lazy";
    button.append(img);
    button.onclick = () => openViewer(start + i);
    return button;
  }));
  $("fs-more").hidden = fs.shown >= fs.results.length;
}
$("fs-more").onclick = moreResults;

function openViewer(index) {
  fs.current = (index + fs.results.length) % fs.results.length;
  $("viewer-img").src = fs.results[fs.current].preview;
  $("download").href = fs.results[fs.current].download;
  showViewerBibs(fs.results[fs.current]);
  if (!$("viewer").open) $("viewer").showModal();
}
$("prev").onclick = () => openViewer(fs.current - 1);
$("next").onclick = () => openViewer(fs.current + 1);
$("close").onclick = () => $("viewer").close();
$("viewer").addEventListener("keydown", (e) => {
  if (e.key === "ArrowLeft") openViewer(fs.current - 1);
  if (e.key === "ArrowRight") openViewer(fs.current + 1);
});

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
