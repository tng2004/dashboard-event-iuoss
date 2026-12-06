"use strict";
/* Trang tra cứu chứng nhận công khai: /chung-nhan/<slug>. Người nhận nhập email hoặc mã tra cứu (theo cài đặt của đợt),
   xem ảnh chứng nhận và tải file. API: /api/certs/* (app/cert_admin.py). Chèn nội dung bằng DOM API (CSP). */
const $ = (id) => document.getElementById(id);
const slug = decodeURIComponent(location.pathname.replace(/^\/chung-nhan\//, "").replace(/\/+$/, ""));

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter(Boolean));
  return node;
}

const HINT = {
  email: "Nhập địa chỉ email bạn đã đăng ký với Ban Tổ chức.",
  code: "Nhập mã tra cứu 8 ký tự có trong email Ban Tổ chức gửi bạn.",
  any: "Nhập email đã đăng ký, hoặc mã tra cứu 8 ký tự có trong email Ban Tổ chức gửi bạn.",
};

async function init() {
  try {
    const res = await fetch(`/api/certs/b/${encodeURIComponent(slug)}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Không mở được trang tra cứu.");
    document.title = `Chứng nhận · ${data.name}`;
    $("title").textContent = data.name;
    $("desc").textContent = data.description || "";
    $("q-label").textContent = data.lookup_label;
    $("q").type = data.lookup === "email" ? "email" : "text";
    $("q").placeholder = data.lookup === "code" ? "VD: K7M2Q9XA" : data.lookup === "email" ? "ten@example.com" : "Email hoặc mã tra cứu";
    $("hint").textContent = HINT[data.lookup] || "";
    $("form").hidden = false;
    $("q").focus();
  } catch (error) {
    $("title").textContent = "Tra cứu chứng nhận";
    $("closed").textContent = error.message;
    $("closed").hidden = false;
  }
}

function item(r) {
  if (!r.ready) {
    return el("article", { class: "lk-card lk-item" }, el("h2", { text: r.name }),
      el("p", { class: "lk-hint", text: "Chứng nhận của bạn đang được chuẩn bị, vui lòng quay lại sau." }));
  }
  const img = el("img", { alt: `Chứng nhận của ${r.name}`, src: `/api/certs/view/${encodeURIComponent(r.token)}`, loading: "lazy" });
  return el("article", { class: "lk-card lk-item" }, el("h2", { text: r.name }), img,
    el("div", { class: "lk-actions" },
      el("a", { class: "lk-btn", href: `/api/certs/file/${encodeURIComponent(r.token)}`, text: `Tải chứng nhận (${(r.ext || "").toUpperCase()})` }),
      el("a", { class: "lk-btn ghost", href: `/api/certs/view/${encodeURIComponent(r.token)}`, target: "_blank", rel: "noopener", text: "Xem ảnh lớn" })));
}

$("form").onsubmit = async (e) => {
  e.preventDefault();
  const button = e.submitter;
  button.disabled = true;
  $("error").textContent = "";
  $("results").replaceChildren();
  try {
    const res = await fetch(`/api/certs/b/${encodeURIComponent(slug)}/lookup`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ q: $("q").value.trim() }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Không tra cứu được, vui lòng thử lại.");
    $("results").replaceChildren(...data.items.map(item));
  } catch (error) {
    $("error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

init();
