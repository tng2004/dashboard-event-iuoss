"use strict";
/* Dashboard Tuyển sinh IU (/ts-admin): mini game "Chơi game, nhận quà" + chatbot Zalo OA.
   Đăng nhập chung với dashboard tổng (khoá "admin:session"); API /api/ts/* do Album chuyển tiếp tới server game
   sau khi kiểm tra quyền ts.view / ts.export / ts.manage. Chèn nội dung bằng DOM API (CSP, không style inline). */

const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const KEY = "admin:session";
let session = "";
try { session = sessionStorage.getItem(KEY) || localStorage.getItem(KEY) || ""; } catch { /* chế độ riêng tư */ }
let INFO = { public_url: null, bot: false, bot_files: false, can_view: false, can_manage: false, can_export: false, can_redeem: false };
const nf = new Intl.NumberFormat("vi-VN");
const fmtT = (ms) => new Date(ms).toLocaleString("vi-VN", { hour12: false, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
// Dựng phần tử an toàn: nội dung luôn qua textContent (tên, trường do học sinh nhập); style qua CSSOM (hợp CSP).
const h = (tag, attrs, ...kids) => {
  const e = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
};
const clear = (el) => { el.textContent = ""; return el; };
const setMsg = (el, text, ok) => { el.textContent = text; el.className = "msg " + (ok ? "ok" : "err"); };

function toHub() {
  try { sessionStorage.removeItem(KEY); localStorage.removeItem(KEY); } catch { /* bỏ qua */ }
  location.href = "/";
}

async function request(url, opt = {}) {
  const r = await fetch(url, {
    method: opt.body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", "X-Admin-Session": session },
    body: opt.body ? JSON.stringify(opt.body) : undefined,
  });
  if (r.status === 401) { toHub(); throw new Error("Phiên đăng nhập đã hết hạn."); }
  if (opt.raw && r.ok) return r;
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : j.error || "Có lỗi, vui lòng thử lại.");
  return j;
}
const api = (path, opt) => request("/api/ts/game" + path, opt);

/* ---- khởi động ---- */
$("#logout").onclick = async () => {
  await fetch("/api/admin/logout", { method: "POST", headers: { "X-Admin-Session": session } }).catch(() => {});
  toHub();
};
$("#theme").onclick = () => {
  const d = document.documentElement, cur = d.dataset.theme || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");
  d.dataset.theme = cur === "dark" ? "light" : "dark";
  try { localStorage.setItem("ts:theme", d.dataset.theme); } catch { /* bỏ qua */ }
};
try { const t = localStorage.getItem("ts:theme"); if (t) document.documentElement.dataset.theme = t; } catch { /* bỏ qua */ }

async function boot() {
  if (!session) return toHub();
  try {
    const [me, info] = await Promise.all([request("/api/admin/me"), request("/api/ts/info")]);
    INFO = info;
    $("#who").textContent = me.full_name || me.username;
  } catch (e) {
    $("#bootMsg").textContent = e.message;
    return;
  }
  document.body.classList.toggle("ro", !INFO.can_manage);
  document.body.classList.toggle("no-export", !INFO.can_export);
  document.body.classList.toggle("no-view", !INFO.can_view);
  if (INFO.bot) $("#botTab").classList.remove("hide");
  if (INFO.can_redeem) $("#quayTab").classList.remove("hide");
  if (!INFO.can_view) $("#pSrv").classList.add("hide");
  if (INFO.public_url) {
    $("#siteLink").href = INFO.public_url;
    $("#siteLink").classList.remove("hide");
    $("#quayLink").href = INFO.public_url + "/quay";
  }
  $("#boot").classList.add("hide");
  $("#app").classList.remove("hide");
  const want = location.hash.slice(1);
  const visible = (t) => { const b = $(`#tabs button[data-t="${t}"]`); return b && getComputedStyle(b).display !== "none" ? b : null; };
  selectTab(visible(want) ? want : (visible("over") ? "over" : "quay"));
  setInterval(() => { if (!document.hidden && ["over", "server", "quay"].includes(tab)) load(); }, 15000);
}

/* ---- tab ---- */
let tab = "over";
function selectTab(t) {
  tab = t;
  $$("#tabs button").forEach((x) => x.setAttribute("aria-selected", x.dataset.t === t));
  $$("[data-p]").forEach((s) => s.classList.toggle("hide", s.dataset.p !== tab));
  history.replaceState(null, "", t === "over" ? location.pathname : "#" + t);
  load();
}
$$("#tabs button").forEach((b) => b.onclick = () => selectTab(b.dataset.t));
async function load() {
  try {
    if (tab === "over") await loadOver();
    if (tab === "players") await loadPlayers();
    if (tab === "gifts") await loadGifts();
    if (tab === "quay") await loadQuay();
    if (tab === "schools") await loadSchools();
    if (tab === "test") await loadTest();
    if (tab === "bot") await loadBot();
    if (tab === "server") await loadServer();
    $("#pUp").textContent = "cập nhật " + new Date().toLocaleTimeString("vi-VN", { hour12: false });
  } catch (e) { $("#pUp").textContent = e.message; }
}

/* ---- biểu đồ ---- */
function hbars(el, rows) {
  clear(el);
  if (!rows.length) { el.append(h("div", { class: "muted" }, "Chưa có dữ liệu.")); return; }
  const max = Math.max(1, ...rows.map((r) => r.n));
  rows.forEach((r) => el.append(h("div", { class: "hbar", title: `${r.name}: ${nf.format(r.n)}` },
    h("span", { class: "n" }, r.name), h("span", { class: "t" }, h("i", { style: `width:${(r.n / max * 100).toFixed(1)}%` })), h("b", null, nf.format(r.n)))));
}
const tile = (l, v, s, cls) => h("div", { class: "card tile " + (cls || "") }, h("div", { class: "l" }, l), h("div", { class: "v" }, nf.format(v)), s ? h("div", { class: "s" }, s) : null);

async function loadOver() {
  const d = await api("/overview"), p = d.players, g = d.gifts;
  clear($("#tiles")).append(
    tile("Người chơi", p.total, `${nf.format(p.today)} hôm nay`),
    tile("Mã quà đã phát", g.total, `${nf.format(g.total - g.redeemed)} chưa nhận`),
    tile("Đã nhận tại quầy", g.redeemed, g.total ? Math.round(g.redeemed / g.total * 100) + "% số mã đã phát" : ""),
    tile("Hoàn thành Bắt quà", p.catchWinners, `điểm cao TB ${p.avgCatch}`),
    tile("Trường chưa xác minh", p.unverifiedSchool, `${nf.format(d.schoolList.total)} trường trong danh sách`, p.unverifiedSchool ? "alert" : ""),
    tile("Người chơi thử", p.tests, "không tính vào xuất CSV"));
  const hb = clear($("#hours")), mx = Math.max(1, ...d.hours.map((x) => x.n));
  d.hours.forEach((x) => hb.append(h("div", { style: `height:${Math.max(2, x.n / mx * 100)}%`, title: `${new Date(x.t).getHours()}h: ${x.n} người` })));
  $("#h0").textContent = new Date(d.hours[0].t).getHours() + "h";
  $("#h1").textContent = "tối đa " + mx + " người/giờ";
  $("#h2").textContent = new Date(d.hours[23].t).getHours() + "h";
  hbars($("#prizeBars"), d.prizes.filter((z) => z.id !== "none").map((z) => ({ name: `${z.label} (còn ${z.qty === null ? "∞" : z.qty})`, n: z.issued })));
  const names = { spin: "Vòng quay", box: "Hộp quà", catch: "Bắt quà rơi" };
  hbars($("#srcBars"), Object.entries(g.bySource).map(([k, n]) => ({ name: names[k] || k, n })));
  hbars($("#provBars"), d.provinces);
  hbars($("#schBars"), d.schools);
  hbars($("#majBars"), d.majors.map((m) => ({ name: m.label, n: m.n })));
}

/* ---- người chơi ---- */
let poff = 0, ptimer = 0;
async function loadPlayers() {
  const q = $("#pq").value.trim(), f = $("#pf").value;
  const d = await api(`/players?q=${encodeURIComponent(q)}&only=${f}&offset=${poff}`);
  $("#pcount").textContent = `${nf.format(d.total)} người chơi` + (d.total > 50 ? ` (hiển thị ${poff + 1}-${Math.min(d.total, poff + 50)})` : "");
  const tb = clear($("#pbody"));
  if (!d.players.length) tb.append(h("tr", null, h("td", { colspan: 10, class: "muted" }, "Không có người chơi.")));
  d.players.forEach((x) => tb.append(h("tr", null, h("td", null, fmtT(x.at)), h("td", null, x.name, x.test ? h("span", { class: "tag test" }, " thử") : null), h("td", null, x.cls),
    h("td", null, x.school, " ", x.verified ? null : h("span", { class: "tag warn" }, "chưa xác minh")), h("td", null, x.province),
    h("td", { class: "mono" }, x.contact, x.email ? h("div", { class: "muted" }, x.email) : null),
    h("td", null, x.major), h("td", null, `${x.spins} quay, ${x.boxes} hộp`), h("td", null, x.gifts),
    h("td", null, x.catchWon ? h("span", { class: "tag ok" }, "đã nhận") : (x.best ? "cao nhất " + x.best : "-")))));
  $("#pprev").disabled = poff === 0;
  $("#pnext").disabled = poff + 50 >= d.total;
}
$("#pq").addEventListener("input", () => { clearTimeout(ptimer); ptimer = setTimeout(() => { poff = 0; load(); }, 300); });
$("#pf").onchange = () => { poff = 0; load(); };
$("#pprev").onclick = () => { poff = Math.max(0, poff - 50); load(); };
$("#pnext").onclick = () => { poff += 50; load(); };
$("#pexp").onclick = async () => {
  try {
    const r = await api("/export.csv", { raw: true }), b = await r.blob();
    const a = h("a", { href: URL.createObjectURL(b), download: "nguoi-choi.csv" });
    document.body.append(a); a.click(); a.remove();
  } catch (e) { setMsg($("#pMsg"), e.message, false); }
};

/* ---- quà ---- */
let stockRows = [];
async function loadGifts() {
  const o = await api("/overview"), tb = clear($("#stockBody"));
  stockRows = [];
  o.prizes.forEach((z) => {
    const w = h("input", { type: "number", min: 0, max: 1000, class: "w80", value: z.weight, disabled: !INFO.can_manage });
    const q = h("input", { type: "number", min: 0, class: "w90", value: z.qty === null ? "" : z.qty, placeholder: "∞", disabled: !INFO.can_manage });
    const c1 = h("td", { class: "mono" }), c2 = h("td", { class: "mono" });
    stockRows.push({ z, w, q, c1, c2 });
    tb.append(h("tr", null, h("td", null, z.label), h("td", null, w, z.weight !== z.defaultWeight ? h("div", { class: "muted" }, "mặc định " + z.defaultWeight) : null), c1, c2, h("td", null, z.issued), h("td", null, z.redeemed), h("td", null, q)));
  });
  const recompute = () => {
    const av = stockRows.filter((r) => (r.q.value === "" || Number(r.q.value) > 0) && Number(r.w.value) > 0);
    const t = av.reduce((a, r) => a + Number(r.w.value), 0), tc = av.filter((r) => r.z.id !== "none").reduce((a, r) => a + Number(r.w.value), 0);
    stockRows.forEach((r) => {
      const on = av.includes(r);
      r.c1.textContent = on && t ? (Number(r.w.value) / t * 100).toFixed(1) + "%" : "0%";
      r.c2.textContent = r.z.id === "none" ? "-" : (on && tc ? (Number(r.w.value) / tc * 100).toFixed(1) + "%" : "0%");
    });
  };
  stockRows.forEach((r) => { r.w.oninput = recompute; r.q.oninput = recompute; });
  recompute();
  $("#setSec").value = o.settings.catchSeconds;
  $("#setTgt").value = o.settings.catchTarget;
  $("#setSec").disabled = $("#setTgt").disabled = !INFO.can_manage;
  const d = await api("/gifts?filter=" + $("#gf").value), gb = clear($("#gbody")), src = { spin: "Vòng quay", box: "Hộp quà", catch: "Bắt quà rơi" };
  if (!d.gifts.length) gb.append(h("tr", null, h("td", { colspan: 6, class: "muted" }, "Chưa có mã quà.")));
  d.gifts.forEach((x) => gb.append(h("tr", null, h("td", { class: "mono" }, x.code), h("td", null, x.label), h("td", null, src[x.source] || x.source),
    h("td", null, x.who, x.test ? h("span", { class: "tag test" }, " thử") : null), h("td", null, fmtT(x.at)),
    h("td", null, x.redeemedAt ? h("span", { class: "tag ok" }, "đã nhận " + fmtT(x.redeemedAt)) : h("span", { class: "tag" }, "chưa nhận")))));
}
$("#stockSave").onclick = async () => {
  try {
    for (const r of stockRows) { const w = Number(r.w.value); if (!Number.isInteger(w) || w < 0 || w > 1000) throw new Error(`Trọng số "${r.z.label}" phải là số nguyên từ 0 đến 1000.`); }
    if (!stockRows.some((r) => r.z.id !== "none" && Number(r.w.value) > 0)) throw new Error("Cần ít nhất một quà thật có trọng số lớn hơn 0.");
    for (const r of stockRows) await api("/stock", { body: { prizeId: r.z.id, weight: Number(r.w.value), qty: r.q.value === "" ? null : Number(r.q.value) } });
    setMsg($("#stockMsg"), "Đã lưu. Áp dụng ngay cho lượt chơi tiếp theo.", true);
    load();
  } catch (e) { setMsg($("#stockMsg"), e.message, false); }
};
$("#stockReset").onclick = async () => {
  if (!confirm("Đặt lại toàn bộ trọng số về mặc định trong file cấu hình?")) return;
  try {
    for (const r of stockRows) await api("/stock", { body: { prizeId: r.z.id, weight: null } });
    setMsg($("#stockMsg"), "Đã đặt lại trọng số mặc định.", true);
    load();
  } catch (e) { setMsg($("#stockMsg"), e.message, false); }
};
$("#gf").onchange = () => load();
$("#setSave").onclick = async () => {
  try {
    await api("/settings", { body: { catchSeconds: Number($("#setSec").value), catchTarget: Number($("#setTgt").value) } });
    setMsg($("#setMsg"), "Đã lưu. Áp dụng cho lượt chơi tiếp theo.", true);
  } catch (e) { setMsg($("#setMsg"), e.message, false); }
};

/* ---- danh sách trường ---- */
let scOff = 0, scTimer = 0, scEdit = 0, provList = [];
async function ensureProv() {
  if (provList.length) return;
  provList = (await request("/api/ts/provinces")).provinces;
  for (const id of ["#scProv", "#scaProv"]) provList.forEach((p) => $(id).append(h("option", { value: p }, p)));
}
async function loadSchools() {
  await ensureProv();
  const d = await api(`/schools?q=${encodeURIComponent($("#scq").value.trim())}&province=${encodeURIComponent($("#scProv").value)}&only=${$("#scOnly").value}&offset=${scOff}`);
  const withNone = d.perProvince.filter((p) => p.n === 0).length;
  clear($("#scTiles")).append(tile("Tổng số trường", d.stats.total), tile("Đã xác minh", d.stats.verified, d.stats.total ? Math.round(d.stats.verified / d.stats.total * 100) + "% tổng số" : ""),
    tile("Chưa xác minh", d.stats.total - d.stats.verified), tile("Tỉnh/thành chưa có trường", withNone, "trên tổng 34 tỉnh/thành", withNone ? "alert" : ""));
  $("#scCount").textContent = `${nf.format(d.total)} trường` + (d.total > 50 ? ` (hiển thị ${scOff + 1}-${Math.min(d.total, scOff + 50)})` : "");
  const tb = clear($("#scBody")), fail = (e) => setMsg($("#scMsg"), e.message, false);
  if (!d.schools.length) tb.append(h("tr", null, h("td", { colspan: 6, class: "muted" }, "Không có trường nào khớp.")));
  d.schools.forEach((x) => {
    if (scEdit === x.id) {
      const nm = h("input", { value: x.name, class: "wide" });
      const pv = h("select", null, provList.map((p) => h("option", { value: p, selected: p === x.province }, p)));
      tb.append(h("tr", null, h("td", null, nm), h("td", null, pv), h("td", null, x.oldProvince || ""), h("td", null, x.source), h("td", null, x.verified ? "đã xác minh" : "chưa xác minh"),
        h("td", null, h("div", { class: "row" },
          h("button", { class: "b", on: { click: async () => { try { await api("/school", { body: { id: x.id, name: nm.value, province: pv.value, verified: x.verified } }); scEdit = 0; load(); } catch (e) { fail(e); } } } }, "Lưu"),
          h("button", { class: "b ghost", on: { click: () => { scEdit = 0; load(); } } }, "Hủy")))));
      return;
    }
    const actions = INFO.can_manage ? h("div", { class: "row" },
      h("button", { class: "b ghost", on: { click: async () => { try { await api("/school-verify", { body: { id: x.id, verified: !x.verified } }); load(); } catch (e) { fail(e); } } } }, x.verified ? "Bỏ xác minh" : "Xác minh"),
      h("button", { class: "b ghost", on: { click: () => { scEdit = x.id; load(); } } }, "Sửa"),
      h("button", { class: "b danger", on: { click: async () => {
        if (!confirm(`Xóa "${x.name}" khỏi danh sách? Các em đã chọn trường này sẽ chuyển thành "chưa xác minh".`)) return;
        try { await api("/school-delete", { body: { id: x.id } }); load(); } catch (e) { fail(e); }
      } } }, "Xóa")) : null;
    tb.append(h("tr", null, h("td", null, x.name), h("td", null, x.province), h("td", { class: "muted" }, x.oldProvince || ""), h("td", { class: "muted" }, x.source || "-"),
      h("td", null, x.verified ? h("span", { class: "tag ok" }, "đã xác minh") : h("span", { class: "tag warn" }, "chưa xác minh")), h("td", null, actions)));
  });
  $("#scPrev").disabled = scOff === 0;
  $("#scNext").disabled = scOff + 50 >= d.total;
  hbars($("#scProvBars"), d.perProvince.filter((p) => p.n > 0).sort((a, b) => b.n - a.n).map((p) => ({ name: `${p.province} (${p.verified} xác minh)`, n: p.n })));
  if (!INFO.can_manage) return;
  const sg = await api("/school-suggestions"), sb = clear($("#sgBody"));
  if (!sg.items.length) sb.append(h("tr", null, h("td", { colspan: 5, class: "muted" }, "Chưa có trường nào do học sinh tự nhập.")));
  sg.items.forEach((x) => {
    const fn = h("input", { value: x.name, class: "wide" });
    sb.append(h("tr", null, h("td", null, x.name), h("td", null, x.province), h("td", null, x.n), h("td", null, fn),
      h("td", null, h("button", { class: "b", on: { click: async () => {
        try { const r = await api("/school-adopt", { body: { name: x.name, province: x.province, finalName: fn.value } }); setMsg($("#sgMsg"), `Đã thêm "${fn.value}" và gắn cho ${r.linked} em.`, true); load(); } catch (e) { setMsg($("#sgMsg"), e.message, false); }
      } } }, "Thêm vào danh sách"))));
  });
}
$("#scq").addEventListener("input", () => { clearTimeout(scTimer); scTimer = setTimeout(() => { scOff = 0; load(); }, 300); });
$("#scProv").onchange = () => { scOff = 0; load(); };
$("#scOnly").onchange = () => { scOff = 0; load(); };
$("#scPrev").onclick = () => { scOff = Math.max(0, scOff - 50); load(); };
$("#scNext").onclick = () => { scOff += 50; load(); };
$("#scaGo").onclick = async () => {
  try {
    await api("/school", { body: { name: $("#scaName").value, province: $("#scaProv").value, verified: $("#scaVer").checked } });
    setMsg($("#scaMsg"), "Đã thêm trường.", true); $("#scaName").value = ""; load();
  } catch (e) { setMsg($("#scaMsg"), e.message, false); }
};
$("#scImp").onclick = async () => {
  const f = $("#scFile").files[0];
  if (!f) return setMsg($("#scImpMsg"), "Chọn file CSV trước.", false);
  if (f.size > 5e6) return setMsg($("#scImpMsg"), "File quá lớn (tối đa 5 MB).", false);
  try {
    const r = await api("/schools-import", { body: { csv: await f.text() } });
    const un = Object.keys(r.unknown).length ? ` Không nhận ra tỉnh: ${Object.entries(r.unknown).map(([k, n]) => `${k} (${n})`).join(", ")}.` : "";
    setMsg($("#scImpMsg"), `Thêm ${r.added}, nâng cấp lên đã xác minh ${r.upgraded}, trùng bỏ qua ${r.dup}, dòng lỗi ${r.skipped}.${un}`, true);
    load();
  } catch (e) { setMsg($("#scImpMsg"), e.message, false); }
};

/* ---- công cụ test ---- */
async function loadTest() {
  const d = await api("/players?only=test"), sel = clear($("#gtPlayer"));
  d.players.forEach((x) => sel.append(h("option", { value: x.token }, `${x.name} (${x.spins} quay, ${x.boxes} hộp, ${x.gifts} quà)`)));
  if (!d.players.length) sel.append(h("option", { value: "" }, "Chưa có người chơi thử"));
}
$("#tpNew").onclick = async () => {
  try {
    const r = await api("/test-player", { body: {} });
    if (!INFO.public_url) { setMsg($("#tpMsg"), "Đã tạo. Chưa đặt TS_PUBLIC_URL nên không dựng được link chơi.", true); load(); return; }
    const link = INFO.public_url + r.link;
    $("#tpLink").value = link; $("#tpOpen").href = link; $("#tpOut").classList.remove("hide");
    setMsg($("#tpMsg"), "Đã tạo. Link này đăng nhập sẵn tài khoản thử, đừng chia sẻ ra ngoài.", true);
    load();
  } catch (e) { setMsg($("#tpMsg"), e.message, false); }
};
$("#tpCopy").onclick = async () => {
  try { await navigator.clipboard.writeText($("#tpLink").value); setMsg($("#tpMsg"), "Đã sao chép link.", true); } catch { $("#tpLink").select(); }
};
$("#gtGo").onclick = async () => {
  try {
    await api("/grant", { body: { token: $("#gtPlayer").value, spins: Number($("#gtSpins").value), boxes: Number($("#gtBoxes").value), resetCatch: $("#gtCatch").checked } });
    setMsg($("#gtMsg"), "Đã cấp.", true); load();
  } catch (e) { setMsg($("#gtMsg"), e.message, false); }
};
$("#clean").onclick = async () => {
  if (!confirm("Xóa toàn bộ người chơi thử và mã quà của họ? Số quà sẽ được trả lại kho.")) return;
  try {
    const r = await api("/clean-test", { body: {} });
    setMsg($("#cleanMsg"), `Đã xóa ${r.players} người chơi thử, ${r.gifts} mã quà.`, true); load();
  } catch (e) { setMsg($("#cleanMsg"), e.message, false); }
};

/* ---- quầy đổi quà ---- */
let qCur = null;
const staff = (path, body) => request("/api/ts/staff" + path, body ? { body } : {});
async function loadQuay() {
  const d = await staff("/recent"), tb = clear($("#qRecent"));
  if (!d.recent.length) tb.append(h("tr", null, h("td", { colspan: 4, class: "muted" }, "Chưa trao quà nào.")));
  d.recent.forEach((x) => tb.append(h("tr", null, h("td", { class: "mono" }, x.code), h("td", null, x.label), h("td", null, x.who || "-"), h("td", null, fmtT(x.at)))));
}
function showGift(g) {
  qCur = g;
  const out = $("#qOut");
  out.classList.remove("hide", "done", "fresh");
  out.classList.add(g.redeemed ? "done" : "fresh");
  $("#qGift").textContent = g.label;
  const kv = clear($("#qKv")), row = (k, v) => kv.append(h("dt", null, k), h("dd", null, v));
  row("Mã", h("span", { class: "mono" }, g.code));
  row("Học sinh", [g.name, g.cls].filter(Boolean).join(" · ") || "-");
  row("Trường", g.school || "-");
  row("Trạng thái", h("span", { class: "pill " + (g.redeemed ? "warn" : "ok") }, g.redeemed ? "ĐÃ NHẬN QUÀ trước đó" : "Chưa nhận, có thể trao"));
  $("#qRedeem").disabled = g.redeemed;
  $("#qUndo").classList.toggle("hide", !g.redeemed);
}
$("#qForm").onsubmit = async (e) => {
  e.preventDefault();
  const code = $("#qCode").value.trim();
  $("#qOut").classList.add("hide"); qCur = null;
  if (!code) return setMsg($("#qMsg"), "Nhập mã quà.", false);
  try { showGift(await staff("/lookup", { code })); setMsg($("#qMsg"), "", true); } catch (err) { setMsg($("#qMsg"), err.message, false); }
};
$("#qRedeem").onclick = async () => {
  if (!qCur) return;
  try {
    await staff("/redeem", { code: qCur.code });
    showGift({ ...qCur, redeemed: true });
    setMsg($("#qMsg"), `Đã trao "${qCur.label}" cho ${qCur.name || "học sinh"}.`, true);
    $("#qCode").value = ""; $("#qCode").focus();
    loadQuay();
  } catch (err) { setMsg($("#qMsg"), err.message, false); }
};
$("#qUndo").onclick = async () => {
  if (!qCur || !confirm(`Hoàn tác mã ${qCur.code}? Mã sẽ trở lại trạng thái chưa nhận quà.`)) return;
  try {
    await staff("/undo", { code: qCur.code });
    showGift({ ...qCur, redeemed: false });
    setMsg($("#qMsg"), "Đã hoàn tác.", true);
    loadQuay();
  } catch (err) { setMsg($("#qMsg"), err.message, false); }
};
$("#qCode").addEventListener("input", () => { $("#qOut").classList.add("hide"); qCur = null; });

/* ---- chatbot ---- */
const fmtIso = (iso) => iso ? fmtT(Date.parse(iso)) : "";
async function loadBot() {
  const kv = clear($("#botKv")), row = (k, v) => kv.append(h("dt", null, k), h("dd", null, v));
  let s;
  try { s = await request("/api/ts/bot"); } catch (e) { s = { ok: false, error: e.message }; }
  if (!s.ok) { row("Trạng thái", h("span", { class: "pill bad" }, "Không chạy")); row("Chi tiết", s.error || ""); }
  else {
    row("Trạng thái", h("span", { class: "pill ok" }, "Đang chạy"));
    row("Trả lời bằng AI", h("span", { class: "pill " + (s.llm ? "ok" : "warn") }, s.llm ? "Có (Claude)" : "Không, chỉ trích tài liệu"));
    const kb = s.kb || {};
    for (const [k, v] of Object.entries(kb)) row("Tài liệu: " + k, typeof v === "object" ? JSON.stringify(v) : String(v));
  }
  renderZalo(s);
  if (!INFO.bot_files) return;
  $("#botFiles").classList.remove("hide");
  await Promise.all([loadBotStats(), loadBotLogs(), loadKb()]);
}
function copyRow(value) {
  if (!value) return "-";
  const b = h("button", { class: "b ghost", type: "button" }, "Sao chép");
  b.onclick = async () => { try { await navigator.clipboard.writeText(value); b.textContent = "Đã chép"; } catch { /* bỏ qua */ } };
  return h("div", { class: "row" }, h("span", { class: "mono" }, value), b);
}
function renderZalo(s) {
  const kv = clear($("#zKv")), row = (k, v) => kv.append(h("dt", null, k), h("dd", null, v));
  const pill = (ok, yes, no, warn) => h("span", { class: "pill " + (ok ? "ok" : warn ? "warn" : "bad") }, ok ? yes : no);
  const z = s.zalo, u = s.urls || {};
  row("Webhook URL", copyRow(u.webhook));
  row("Callback URL", copyRow(u.callback));
  if (!s.ok || !z) { row("Tình trạng", h("span", { class: "pill bad" }, "Chatbot không chạy, chưa đọc được")); return; }
  row("App ID / Secret", pill(z.app, "Đã điền", "Thiếu ZALO_APP_ID / ZALO_APP_SECRET"));
  row("OA Secret Key", pill(z.secret, "Đã điền (kiểm tra chữ ký)", "Thiếu ZALO_OA_SECRET_KEY"));
  row("Callback của bot", z.callback === u.callback ? pill(true, "Khớp") : pill(false, "", "ZALO_CALLBACK_URL của bot: " + (z.callback || "trống"), true));
  row("Token gửi tin", z.token
    ? pill(!z.expiresAt || z.expiresAt > Date.now(), "Có" + (z.savedAt ? ", lưu " + fmtT(z.savedAt) : "") + (z.oaId ? " · OA " + z.oaId : ""), "Đã hết hạn, bot sẽ tự làm mới", true)
    : pill(false, "", "Chưa có: bấm Kết nối Zalo OA"));
  row("Người được trả lời", z.allowed ? `Chế độ thử: chỉ ${z.allowed} tài khoản trong ALLOWED_USER_IDS` : "Mọi người nhắn OA");
  row("Cán bộ nhận chuyển tiếp", z.staff ? `${z.staff} tài khoản` : "Chưa đặt STAFF_USER_IDS");
}
$("#zConnect").onclick = async () => {
  const w = window.open("", "_blank");
  try {
    const r = await request("/api/ts/bot/zalo/connect", { body: {} });
    if (w) { w.opener = null; w.location.href = r.url; } else location.href = r.url;
    setMsg($("#zMsg"), "Đã mở trang cấp quyền của Zalo. Đồng ý xong thì bấm lại tab Chatbot để xem token.", true);
  } catch (e) { if (w) w.close(); setMsg($("#zMsg"), e.message, false); }
};

async function loadBotStats() {
  const d = await request("/api/ts/bot/stats?days=" + $("#bDays").value);
  const rate = d.total ? Math.round(d.handoff / d.total * 100) : 0;
  clear($("#bTiles")).append(tile("Câu hỏi", d.total, `${$("#bDays").value} ngày gần nhất`), tile("Người hỏi", d.users, "đếm theo mã ẩn danh"),
    tile("Chuyển cán bộ", d.handoff, rate + "% số câu hỏi", rate >= 50 ? "alert" : ""), tile("Học sinh nhập mã tư vấn", d.linked, "liên kết với mini game"),
    tile("Lỗi", d.errors, "", d.errors ? "alert" : ""));
  const bb = clear($("#bDaysBars")), mx = Math.max(1, ...d.days.map((x) => x.total));
  d.days.forEach((x) => bb.append(h("div", { style: `height:${Math.max(2, x.total / mx * 100)}%`, title: `${x.date}: ${x.total} câu hỏi, ${x.handoff} chuyển cán bộ, ${x.users} người` })));
  $("#bd0").textContent = d.days[0].date.slice(5);
  $("#bd1").textContent = "tối đa " + mx + " câu/ngày";
  $("#bd2").textContent = d.days[d.days.length - 1].date.slice(5);
  hbars($("#bReasons"), d.reasons.map((r) => ({ name: r.label, n: r.n })));
  hbars($("#bDocs"), d.docs);
}
$("#bDays").onchange = () => loadBotStats().catch((e) => { $("#pUp").textContent = e.message; });

let lTimer = 0;
async function loadBotLogs() {
  const day = $("#lDay").value;
  const d = await request(`/api/ts/bot/logs?day=${encodeURIComponent(day)}&only=${$("#lOnly").value}&q=${encodeURIComponent($("#lq").value.trim())}`);
  const sel = $("#lDay");
  if (sel.options.length !== d.dates.length || !day) {
    clear(sel).append(...(d.dates.length ? d.dates : [d.day]).map((x) => h("option", { value: x, selected: x === d.day }, x)));
  }
  $("#lCount").textContent = `${nf.format(d.items.length)} / ${nf.format(d.total)} lượt hỏi trong ngày ${d.day}` + (d.items.length >= 300 ? " (hiện 300 lượt mới nhất)" : "");
  const list = clear($("#lList"));
  if (!d.items.length) list.append(h("div", { class: "muted" }, "Không có lượt hỏi nào."));
  d.items.forEach((x) => list.append(h("div", { class: "qa" },
    h("div", { class: "meta" }, fmtIso(x.t), h("span", { class: "mono" }, x.u || ""),
      h("span", { class: "tag " + (x.error ? "bad" : x.handoff ? "warn" : "ok") }, x.reason_label),
      x.llm ? h("span", { class: "tag" }, "AI") : null, x.linked ? h("span", { class: "tag" }, "có mã tư vấn") : null),
    h("div", { class: "q" }, x.q),
    h("div", { class: "a" }, x.error ? "Lỗi: " + x.error : x.a),
    x.top.length ? h("div", { class: "muted mt8" }, "Tài liệu: " + x.top.join(", ")) : null)));
}
$("#lDay").onchange = $("#lOnly").onchange = () => loadBotLogs().catch((e) => { $("#pUp").textContent = e.message; });
$("#lq").addEventListener("input", () => { clearTimeout(lTimer); lTimer = setTimeout(() => loadBotLogs().catch(() => {}), 300); });

const KB_STATE = { "san-sang": ["ok", "Sẵn sàng"], "cho-du-lieu": ["warn", "Chờ dữ liệu"] };
let kbCur = null;
async function loadKb() {
  const d = await request("/api/ts/bot/kb"), tb = clear($("#kbBody"));
  if (!d.files.length) tb.append(h("tr", null, h("td", { colspan: 7, class: "muted" }, "Chưa có tài liệu.")));
  d.files.forEach((f) => {
    const [cls, label] = f.sample ? ["test", "Dữ liệu giả (thử)"] : KB_STATE[f.trang_thai] || ["", f.trang_thai || "?"];
    tb.append(h("tr", null, h("td", { class: "mono" }, f.path), h("td", null, h("span", { class: "tag " + cls }, label)),
      h("td", null, f.nam || "-"), h("td", null, f.nguon || "-"), h("td", null, f.sections),
      h("td", null, f.warnings.length ? h("span", { class: "tag warn" }, f.warnings.join(" ")) : "-"),
      h("td", null, h("button", { class: "b ghost", on: { click: () => openKb(f.path) } }, INFO.can_manage ? "Sửa" : "Xem"))));
  });
}
async function openKb(path) {
  try {
    const d = await request("/api/ts/bot/kb/file?path=" + encodeURIComponent(path));
    kbCur = { path, mtime: d.mtime, create: false };
    showKbEditor(path, d.content, "sửa lần cuối " + fmtT(d.mtime));
  } catch (e) { setMsg($("#kbMsg"), e.message, false); }
}
function showKbEditor(path, content, info) {
  $("#kbPath").textContent = path;
  $("#kbText").value = content;
  $("#kbText").readOnly = !INFO.can_manage;
  $("#kbInfo").textContent = info;
  setMsg($("#kbEdMsg"), "", true);
  $("#kbEd").classList.remove("hide");
  $("#kbEd").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#kbClose").onclick = () => { $("#kbEd").classList.add("hide"); kbCur = null; };
$("#kbNewGo").onclick = () => {
  let name = $("#kbNew").value.trim().toLowerCase();
  if (name && !name.endsWith(".md")) name += ".md";
  if (!/^[a-z0-9][a-z0-9-]{0,60}\.md$/.test(name)) return setMsg($("#kbMsg"), "Tên file chỉ gồm chữ thường không dấu, số và dấu gạch nối, ví dụ: hoc-bong-2027.md", false);
  kbCur = { path: name, mtime: null, create: true };
  showKbEditor(name, "---\nnam: " + new Date().getFullYear() + "\nnguon: (tên văn bản + số hiệu + ngày ban hành)\ntrang_thai: cho-du-lieu\n---\n# Tiêu đề tài liệu\n\n## (tiêu đề mục 1)\n(nội dung)\n", "tài liệu mới, chưa lưu");
};
$("#kbSave").onclick = async () => {
  if (!kbCur) return;
  try {
    const r = await request("/api/ts/bot/kb/file", { body: { path: kbCur.path, content: $("#kbText").value, mtime: kbCur.mtime, create: kbCur.create } });
    kbCur = { path: kbCur.path, mtime: r.mtime, create: false };
    $("#kbInfo").textContent = "đã lưu " + fmtT(r.mtime);
    const warn = r.info.warnings.length ? " Cần xem: " + r.info.warnings.join(" ") : "";
    setMsg($("#kbEdMsg"), (r.reloaded ? "Đã lưu, chatbot đã nạp lại tài liệu." : "Đã lưu. Khởi động lại chatbot để áp dụng.") + warn, !warn);
    loadKb();
  } catch (e) { setMsg($("#kbEdMsg"), e.message, false); }
};

/* ---- máy chủ ---- */
async function loadServer() {
  const s = await api("/server"), kv = clear($("#srvKv"));
  const up = (sec) => { const d = Math.floor(sec / 86400), hh = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60); return (d ? d + " ngày " : "") + hh + " giờ " + m + " phút"; };
  const row = (k, v) => kv.append(h("dt", null, k), h("dd", null, v));
  row("Trạng thái", h("span", { class: "pill ok" }, "Đang chạy")); row("Thời gian chạy", up(s.uptimeSec)); row("Node.js", s.node); row("Bộ nhớ", `${s.rssMb} MB (heap ${s.heapMb} MB)`);
  row("MySQL", h("span", { class: "pill " + (s.db.ok ? "ok" : "bad") }, s.db.ok ? `OK · ${s.db.ms} ms · ${s.db.version}` : "Lỗi kết nối"));
  if (s.publicCheck) row("Địa chỉ công khai", h("span", { class: "pill " + (s.publicCheck.ok ? "ok" : "bad") }, s.publicCheck.ok ? `${s.publicCheck.url} · ${s.publicCheck.ms} ms` : `${s.publicCheck.url} · không truy cập được ${s.publicCheck.error || s.publicCheck.status}`));
  row("Số yêu cầu", nf.format(s.requests)); row("Lỗi 5xx", h("span", { class: "pill " + (s.errors5xx ? "warn" : "ok") }, String(s.errors5xx))); row("Độ trễ API", `trung vị ${s.p50} ms · p95 ${s.p95} ms`);
  const er = clear($("#srvErr"));
  if (!s.recentErrors.length) er.append("Chưa có lỗi.");
  s.recentErrors.forEach((e) => er.append(h("div", { class: "err-item" }, h("b", { class: "mono" }, e.route), h("div", { class: "muted" }, fmtT(e.at) + " · " + e.msg))));
  const good = s.db.ok && (!s.publicCheck || s.publicCheck.ok);
  $("#pSrv").className = "pill " + (good ? "ok" : "bad");
  $("#pSrv").textContent = "Máy chủ: " + (good ? "ổn định" : "có vấn đề");
}

boot();
