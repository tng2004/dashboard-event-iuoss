"use strict";

const $ = (id) => document.getElementById(id);
const MAX_SIDE = 1280;   // thu nhỏ ảnh ngay trên điện thoại trước khi gửi
const PAGE = 60;
const KINDS = { run: "Giải chạy", graduation: "Lễ tốt nghiệp", other: "Sự kiện" };

let event_ = null;
let session = null;
let selected = new Set();
let results = [];
let shown = 0;
let current = 0;
let busy = false;

function status(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
}

function storedCode() {
  try { return sessionStorage.getItem("code:" + event_.slug) || ""; } catch { return ""; }
}
let accessCode = "";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/* Gọi API; khi máy chủ bận (503/429) thì tự chờ rồi thử lại, giãn ngẫu nhiên để không dồn cùng lúc. */
async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (accessCode) headers["X-Access-Code"] = encodeURIComponent(accessCode);
  for (let attempt = 1; ; attempt++) {
    let response;
    try {
      response = await fetch(path, { ...options, headers });
    } catch {
      if (attempt >= 3) throw new Error("Mất kết nối mạng, vui lòng thử lại.");
      await sleep(1500 * attempt);
      continue;
    }
    if (response.ok) return response.json();
    if ((response.status === 503 || response.status === 429) && attempt < 8) {
      let wait = Math.min(Number(response.headers.get("Retry-After")) || 5, 30);
      wait += Math.random() * 3;
      status(`Đang đông người dùng, bạn đang xếp hàng. Tự thử lại sau ${Math.ceil(wait)} giây…`);
      await sleep(wait * 1000);
      continue;
    }
    let detail = "Có lỗi xảy ra, vui lòng thử lại.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* không phải JSON */ }
    if (response.status === 403) { $("code-box").hidden = false; $("finder").hidden = true; }
    throw new Error(detail);
  }
}

async function shrink(file) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();   // trình duyệt tự xoay ảnh theo EXIF
    img.src = url;
    await img.decode();
    const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.88));
    if (!blob) throw new Error("toBlob");
    return blob;
  } catch {
    throw new Error("Không mở được ảnh này. Hãy dùng ảnh JPG hoặc PNG.");
  } finally {
    URL.revokeObjectURL(url);
  }
}

/* Khoá các nút trong lúc đang xử lý để một người không gửi nhiều yêu cầu chồng nhau. */
async function run(task) {
  if (busy) return;
  busy = true;
  syncButtons();
  try { await task(); }
  catch (error) { status(error.message, true); }
  finally { busy = false; syncButtons(); }
}

function syncButtons() {
  const off = busy || !$("consent").checked;
  for (const id of ["camera", "picker"]) {
    $(id).disabled = off;
    $(id).parentElement.classList.toggle("disabled", off);
  }
  $("find").disabled = busy || selected.size === 0;
}

async function upload(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  await run(async () => {
    $("chooser").hidden = true;
    clearResults();
    status("Đang chuẩn bị ảnh…");
    const form = new FormData();
    form.append("file", await shrink(file), "photo.jpg");
    form.append("consent", "true");
    status("Đang nhận diện khuôn mặt…");
    const data = await api(`/api/events/${event_.slug}/detect`, { method: "POST", body: form });
    session = data.session;
    showFaces(data);
    if (data.faces.length === 1) await findFaces();
  });
}

function showFaces({ faces, bibs }) {
  selected = new Set(faces.length ? [0] : []);
  $("faces").replaceChildren(...faces.map((face) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "face";
    button.setAttribute("aria-pressed", String(selected.has(face.index)));
    const img = document.createElement("img");
    img.src = face.crop;
    img.alt = "";
    const label = document.createElement("span");
    label.textContent = `Người ${face.index + 1}`;
    button.append(img, label);
    button.onclick = () => {
      if (!selected.delete(face.index)) selected.add(face.index);
      button.setAttribute("aria-pressed", String(selected.has(face.index)));
      $("mode").hidden = selected.size < 2;
      syncButtons();
    };
    return button;
  }));
  $("mode").hidden = true;
  $("find").hidden = faces.length === 0;
  $("chooser-hint").textContent = faces.length > 1
    ? `Tìm thấy ${faces.length} khuôn mặt. Chạm để chọn một hoặc nhiều người.`
    : faces.length === 1 ? "Đã nhận ra khuôn mặt của bạn."
    : "Không thấy khuôn mặt nào. Hãy chụp chính diện, đủ sáng, không che mặt.";
  $("found-bibs").replaceChildren(...(bibs || []).map((number) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "wide";
    button.textContent = `Tìm theo số BIB ${number}`;
    button.onclick = () => run(() => findBib(number));
    return button;
  }));
  $("chooser").hidden = false;
  status("");
}

async function findFaces() {
  status("Đang tìm ảnh…");
  const mode = selected.size > 1 ? document.querySelector("input[name=mode]:checked").value : "any";
  const data = await api(`/api/events/${event_.slug}/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session, faces: [...selected], mode }),
  });
  showResults(data);
}

async function findBib(number) {
  status("Đang tìm ảnh…");
  clearResults();
  showResults(await api(`/api/events/${event_.slug}/bib/${encodeURIComponent(number)}`));
}

function clearResults() {
  results = [];
  shown = 0;
  $("grid").replaceChildren();
  $("results").hidden = true;
}

function showResults(data) {
  clearResults();
  results = data.results;
  $("results").hidden = false;
  $("count").textContent = results.length
    ? (data.total > results.length ? `Hiển thị ${results.length}/${data.total} ảnh` : `Tìm thấy ${results.length} ảnh`)
    : "Chưa tìm thấy ảnh phù hợp";
  status(results.length ? "" : "Ảnh sự kiện có thể vẫn đang được cập nhật, bạn thử lại sau nhé.");
  addPage();
}

function addPage() {
  const start = shown;
  shown = Math.min(results.length, shown + PAGE);
  $("grid").append(...results.slice(start, shown).map((photo, i) => {
    const button = document.createElement("button");
    button.type = "button";
    const img = document.createElement("img");
    img.src = photo.thumb;
    img.loading = "lazy";
    img.alt = `Ảnh ${start + i + 1}`;
    button.append(img);
    button.onclick = () => openViewer(start + i);
    return button;
  }));
  $("more").hidden = shown >= results.length;
}

function openViewer(index) {
  current = (index + results.length) % results.length;
  $("viewer-img").src = results[current].preview;
  $("download").href = results[current].download;
  showViewerBibs(results[current]);
  if (!$("viewer").open) $("viewer").showModal();
}

function setTab(bib) {
  $("tab-bib").classList.toggle("active", bib);
  $("tab-face").classList.toggle("active", !bib);
  $("bib-panel").hidden = !bib;
  $("face-panel").hidden = bib;
  $("chooser").hidden = true;
  clearResults();
  status("");
}

async function start() {
  const events = await api("/api/events");
  const slug = new URLSearchParams(location.search).get("e");
  event_ = events.find((e) => e.slug === slug) || null;
  if (!event_) {
    $("lead").textContent = "Chọn sự kiện bạn đã tham gia để bắt đầu tìm ảnh.";
    $("events").hidden = false;
    $("event-list").replaceChildren(...events.map((e) => {
      const link = document.createElement("a");
      link.href = "/?e=" + encodeURIComponent(e.slug);
      link.textContent = e.name;
      const small = document.createElement("small");
      small.textContent = `${KINDS[e.kind] || KINDS.other} · ${e.photos} ảnh`;
      link.append(small);
      const item = document.createElement("li");
      item.append(link);
      return item;
    }));
    if (!events.length) status("Hiện chưa có sự kiện nào.");
    return;
  }
  // ban tổ chức tạm đóng tìm ảnh: hiện như khi chưa có ảnh ("Ảnh sự kiện sắp có")
  if (event_.features && event_.features.photos === false) event_.photos = 0;
  $("title").textContent = event_.name;
  document.title = event_.name;
  $("eyebrow").textContent = `${KINDS[event_.kind] || KINDS.other} · ${event_.photos} ảnh`;
  $("lead").textContent = event_.bib
    ? "Gửi một tấm selfie hoặc nhập số BIB, hệ thống sẽ tìm những khoảnh khắc có bạn."
    : "Gửi một tấm selfie, hệ thống sẽ tìm những khoảnh khắc có bạn.";
  $("tabs").hidden = !event_.bib;
  // khu chức năng cho VĐV: có khi đã nhập danh sách VĐV
  $("hub").hidden = !event_.runners;
  $("finder-title").hidden = !event_.runners;
  for (const link of document.querySelectorAll(".hub-link")) {
    link.href = "/runner?e=" + encodeURIComponent(event_.slug);
  }
  if (!event_.photos) {
    $("lead").textContent = event_.runners
      ? "Ảnh sự kiện sẽ có sau ngày diễn ra. Trước đó, vận động viên có thể xem thông tin, xác nhận điều khoản và lấy mã QR nhận áo."
      : "Ảnh sự kiện sẽ được cập nhật sau khi sự kiện diễn ra.";
  }
  $("hub-terms").hidden = !event_.terms;
  $("hub-qr").hidden = !event_.pickup;
  $("hub-cert").hidden = Boolean(event_.features && event_.features.certificate === false);
  accessCode = event_.needs_code ? storedCode() : "";
  const locked = event_.needs_code && !accessCode;
  $("code-box").hidden = !locked;
  showFinder(!locked);
}

/* Chưa có ảnh thì thay ô tìm ảnh bằng thông báo, khỏi để người dùng gửi selfie vô ích. */
function showFinder(visible) {
  $("finder").hidden = !visible || !event_.photos;
  $("no-photos").hidden = !visible || Boolean(event_.photos);
}

$("code-save").onclick = () => {
  accessCode = $("code").value.trim();
  if (!accessCode) return;
  try { sessionStorage.setItem("code:" + event_.slug, accessCode); } catch { /* chế độ riêng tư */ }
  $("code-box").hidden = true;
  showFinder(true);
  status("");
};
$("consent").onchange = syncButtons;
$("camera").onchange = (e) => upload(e.target);
$("picker").onchange = (e) => upload(e.target);
$("find").onclick = () => run(findFaces);
$("bib-form").onsubmit = (e) => { e.preventDefault(); run(() => findBib($("bib").value.trim())); };
$("tab-face").onclick = () => setTab(false);
$("tab-bib").onclick = () => setTab(true);
$("more").onclick = addPage;
$("prev").onclick = () => openViewer(current - 1);
$("next").onclick = () => openViewer(current + 1);
$("close").onclick = () => $("viewer").close();

syncButtons();
run(start);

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
