/* Event Dashboard: phần dùng chung cho mọi dashboard (tổng, HCMIU Run Data, Yearbook, Tuyển sinh, Chứng nhận).
   - Ngôn ngữ chung: khoá localStorage "ed:lang" (vi | en). Đổi ở bất kỳ dashboard nào thì mọi dashboard đổi theo
     (các tab đang mở nhận sự kiện "storage" và tải lại).
   - Dịch giao diện sang tiếng Anh: chuỗi gốc tiếng Việt là khoá. Từ điển nạp bằng ED.add({vi: en}) trong
     file ed-en-*.js; chuỗi có phần thay đổi viết {0}, {1}... (vd. "Đã chọn {0} ảnh"). Bộ dịch theo dõi DOM
     (MutationObserver) nên chữ do JS vẽ sau cũng được dịch. Lời nhắn từ máy chủ và dữ liệu (tên, ghi chú) giữ nguyên.
   - Nút VI / EN: phần tử có [data-ed-lang] được điền sẵn nút. */
(function () {
  "use strict";
  // append / replaceChildren(null | undefined | false) in ra chữ "null"...: mọi dashboard đều bỏ qua các giá trị này
  for (const name of ["append", "prepend", "replaceChildren"]) {
    const native = Element.prototype[name];
    Element.prototype[name] = function (...kids) {
      return native.apply(this, kids.filter((k) => k !== null && k !== undefined && k !== false));
    };
  }
  const KEY = "ed:lang";
  const read = () => {
    try {
      const v = localStorage.getItem(KEY) || localStorage.getItem("hub:lang");   // hub:lang: khoá cũ của dashboard tổng
      return v === "en" ? "en" : "vi";
    } catch { return "vi"; }
  };
  const lang = read();
  const exact = new Map();
  const patterns = [];     // [regex, en, thứ tự phần thay đổi, độ dài phần chữ cố định]
  const cache = new Map();   // chuỗi -> bản dịch (null = không dịch được)
  let sorted = true;
  const VI = /[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]/i;
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

  function add(dict) {
    cache.clear();
    for (const [vi, en] of Object.entries(dict)) {
      const key = vi.trim();
      if (!key || en == null) continue;
      if (/\{\d+\}/.test(key)) {
        const parts = key.split(/\{(\d+)\}/);
        let src = "^";
        const order = [];
        for (let i = 0; i < parts.length; i++) {
          if (i % 2) { src += "([\\s\\S]*?)"; order.push(+parts[i]); } else src += esc(parts[i]);
        }
        // độ dài phần chữ cố định: mẫu cụ thể hơn được thử trước, và dùng để chặn khớp nhầm (xem tr)
        const literal = parts.filter((x, i) => i % 2 === 0).join("").trim().length;
        patterns.push([new RegExp(src + "$"), en, order, literal]);
        sorted = false;
      } else exact.set(key, en);
    }
  }

  function tr(text) {
    if (lang !== "en" || !text || !VI.test(text)) return null;
    const key = text.trim().replace(/\s+/g, " ");
    if (exact.has(key)) return exact.get(key);
    if (cache.has(key)) return cache.get(key);
    if (!sorted) { patterns.sort((a, b) => b[3] - a[3]); sorted = true; }
    let out = null;
    for (const [re, en, order, literal] of patterns) {
      const m = re.exec(key);
      if (!m) continue;
      // phần thay đổi phải là số / tên ngắn, hoặc chính nó dịch được. Chặn kiểu "{0} VĐV" nuốt cả câu
      // "Xem danh sách và chi tiết VĐV" rồi chỉ dịch mỗi chữ cuối.
      const vals = {};
      let ok = true;
      order.forEach((n, i) => {
        const v = m[i + 1];
        const inner = v ? tr(v) : null;
        if (inner == null && VI.test(v) && v.trim().length > Math.max(literal * 2, 14)) ok = false;
        vals[n] = inner != null ? inner : v;
      });
      if (!ok) continue;
      out = en.replace(/\{(\d+)\}/g, (all, n) => (vals[n] == null ? all : vals[n]));
      break;
    }
    if (cache.size > 5000) cache.clear();
    cache.set(key, out);
    return out;
  }

  /* t(vi, vars): dùng trong JS khi cần chuỗi đã dịch (vd. confirm, title). */
  function t(vi, vars) {
    let out = (lang === "en" && tr(vi)) || vi;
    if (vars) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
    return out;
  }

  const ATTRS = ["placeholder", "title", "aria-label", "alt", "data-tip"];
  const done = new WeakMap();   // text node -> chuỗi đã gán (bỏ qua khi chính mình vừa đổi)

  function fixText(node) {
    const v = node.nodeValue;
    if (done.get(node) === v) return;
    const en = tr(v);
    if (en == null) return;
    const lead = v.match(/^\s*/)[0], tail = v.match(/\s*$/)[0];
    const out = lead + en + tail;
    done.set(node, out);
    node.nodeValue = out;
  }
  function fixAttrs(el) {
    for (const a of ATTRS) {
      const v = el.getAttribute && el.getAttribute(a);
      if (!v) continue;
      const en = tr(v);
      if (en != null) el.setAttribute(a, en);
    }
    if (el.tagName === "INPUT" && (el.type === "button" || el.type === "submit") && el.value) {
      const en = tr(el.value);
      if (en != null) el.value = en;
    }
  }
  const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE"]);
  function walk(root) {
    if (root.nodeType === 3) { if (!root.parentElement || !SKIP.has(root.parentElement.tagName)) fixText(root); return; }
    if (root.nodeType === 1 && root.tagName === "TEXTAREA") { fixAttrs(root); return; }
    if (root.nodeType !== 1 || SKIP.has(root.tagName) || root.closest("[data-ed-raw]")) return;
    fixAttrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => {
        if (n.nodeType === 1) {
          if (n.tagName === "TEXTAREA") { fixAttrs(n); return NodeFilter.FILTER_REJECT; }
          return SKIP.has(n.tagName) || n.hasAttribute("data-ed-raw") || n.isContentEditable
            ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let n;
    while ((n = it.nextNode())) { if (n.nodeType === 3) fixText(n); else fixAttrs(n); }
  }

  function start() {
    document.documentElement.lang = lang;
    document.documentElement.dataset.uiLang = lang;   // không dùng data-ed-lang: đó là chỗ đặt nút VI/EN
    for (const box of document.querySelectorAll("[data-ed-lang]")) box.replaceChildren(langSwitch());
    // nút menu trên điện thoại: mở / đóng menu trái của khung .ed-shell; chọn mục hoặc bấm ra ngoài thì đóng
    document.addEventListener("click", (e) => {
      const shell = document.querySelector(".ed-shell");
      if (!shell) return;
      if (e.target.closest("[data-ed-menu]")) { shell.classList.toggle("open"); return; }
      if (shell.classList.contains("open") && (e.target.closest(".ed-nav a, .ed-nav button") || !e.target.closest(".ed-side")))
        shell.classList.remove("open");
    });
    if (lang !== "en" || document.body.dataset.edI18n === "off") return;
    const title = tr(document.title);
    if (title) document.title = title;
    walk(document.body);
    new MutationObserver((list) => {
      for (const m of list) {
        if (m.type === "characterData") fixText(m.target);
        else if (m.type === "attributes") fixAttrs(m.target);
        else for (const n of m.addedNodes) walk(n);
      }
      const tt = tr(document.title);
      if (tt) document.title = tt;
    }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }

  function setLang(v) {
    if (v === lang) return;
    try { localStorage.setItem(KEY, v); localStorage.removeItem("hub:lang"); } catch { /* chế độ riêng tư */ }
    location.reload();
  }
  function langSwitch() {
    const box = document.createElement("div");
    box.className = "ed-lang";
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", lang === "en" ? "Language" : "Ngôn ngữ");
    box.setAttribute("data-ed-raw", "");
    for (const v of ["vi", "en"]) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = v.toUpperCase();
      b.className = v === lang ? "on" : "";
      b.setAttribute("aria-pressed", v === lang ? "true" : "false");
      b.onclick = () => setLang(v);
      box.append(b);
    }
    return box;
  }
  // tab khác đổi ngôn ngữ -> tab này đổi theo
  window.addEventListener("storage", (e) => { if (e.key === KEY && (e.newValue === "en" ? "en" : "vi") !== lang) location.reload(); });

  // hộp thoại có sẵn của trình duyệt (confirm / alert / prompt) cũng dịch theo
  if (lang === "en") {
    for (const name of ["alert", "confirm", "prompt"]) {
      const native = window[name];
      window[name] = function (msg, ...rest) { return native.call(window, typeof msg === "string" ? (tr(msg) || msg) : msg, ...rest); };
    }
  }

  window.ED = { lang, add, t, tr, langSwitch, setLang, locale: lang === "en" ? "en-US" : "vi-VN" };
  // file nạp bằng defer chạy lúc readyState = "interactive", trước các file từ điển: luôn đợi DOMContentLoaded
  if (document.readyState === "complete") start();
  else document.addEventListener("DOMContentLoaded", start);
})();
