(function () {
  'use strict';
  var D = window.TS;
  var $ = function (s) { return document.querySelector(s); };
  var el = function (tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  var vnd = function (n) { return n.toLocaleString('vi-VN'); };
  var mil = function (n) { return (n / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 2 }) + ' triệu'; };
  var fmt = function (n) { return n.toLocaleString('vi-VN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };

  /* ---------- Số liệu nổi bật ---------- */
  var cuts = D.majors.map(function (m) { return m.cut; });
  [
    [vnd(D.totals.quota), 'chỉ tiêu dự kiến 2026'],
    [D.totals.iuMajors + ' + ' + D.totals.jointPrograms, 'ngành IU cấp bằng + chương trình liên kết'],
    [Math.min.apply(null, cuts) + '–' + Math.max.apply(null, cuts), 'điểm chuẩn 2026 (thang 100)'],
    ['100%', 'giảng dạy bằng tiếng Anh']
  ].forEach(function (s) {
    var box = el('div', 'stat');
    box.appendChild(el('dt', null, s[1]));
    box.appendChild(el('dd', null, s[0]));
    $('#stats').appendChild(box);
  });

  /* ---------- Bảng ngành ---------- */
  var state = { q: '', g: '', combo: '', sort: null, dir: 1 };
  var chips = $('#groupChips');
  [['', 'Tất cả']].concat(Object.keys(D.groups).map(function (k) { return [k, D.groups[k].name]; }))
    .forEach(function (g) {
      var b = el('button', 'chip', g[1]);
      b.type = 'button';
      b.dataset.g = g[0];
      b.setAttribute('aria-pressed', g[0] === '' ? 'true' : 'false');
      chips.appendChild(b);
    });
  chips.addEventListener('click', function (e) {
    var b = e.target.closest('.chip');
    if (!b) return;
    state.g = b.dataset.g;
    chips.querySelectorAll('.chip').forEach(function (c) { c.setAttribute('aria-pressed', String(c === b)); });
    renderMajors();
  });

  Object.keys(D.combos).forEach(function (c) {
    var o = el('option', null, c + ' – ' + D.combos[c]);
    o.value = c;
    $('#combo').appendChild(o);
    var row = el('div');
    row.appendChild(el('dt', null, c));
    row.appendChild(el('dd', null, D.combos[c]));
    $('#comboLegend').appendChild(row);
  });
  $('#combo').addEventListener('change', function (e) { state.combo = e.target.value; renderMajors(); });
  $('#q').addEventListener('input', function (e) { state.q = norm(e.target.value); renderMajors(); });

  document.querySelectorAll('.sort').forEach(function (b) {
    b.addEventListener('click', function () {
      var k = b.dataset.sort;
      state.dir = state.sort === k ? -state.dir : -1;
      state.sort = k;
      document.querySelectorAll('.sort').forEach(function (x) { x.removeAttribute('data-dir'); x.closest('th').removeAttribute('aria-sort'); });
      b.dataset.dir = state.dir > 0 ? 'asc' : 'desc';
      b.closest('th').setAttribute('aria-sort', state.dir > 0 ? 'ascending' : 'descending');
      renderMajors();
    });
  });

  function norm(s) {
    return String(s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').trim();
  }

  function renderMajors() {
    var rows = D.majors.filter(function (m) {
      var combos = D.groups[m.g].combos;
      if (state.g && m.g !== state.g) return false;
      if (state.combo && combos.indexOf(state.combo) < 0) return false;
      if (state.q && norm(m.name + ' ' + m.code).indexOf(state.q) < 0) return false;
      return true;
    });
    if (state.sort) rows.sort(function (a, b) { return (a[state.sort] - b[state.sort]) * state.dir; });
    var tb = $('#majorTbl tbody');
    tb.textContent = '';
    rows.forEach(function (m) {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', m.code));
      var name = el('td', 'name', m.name);
      name.appendChild(el('span', 'grp', D.groups[m.g].name));
      tr.appendChild(name);
      tr.appendChild(el('td', 'num', m.quota));
      var c = el('td', 'num');
      var pill = el('span', 'score ' + (m.cut >= 68 ? 'hi' : m.cut >= 58 ? 'mid' : 'lo'), m.cut);
      c.appendChild(pill);
      tr.appendChild(c);
      var cb = el('td', 'combos');
      D.groups[m.g].combos.forEach(function (k) {
        var s = el('abbr', k === state.combo ? 'on' : null, k);
        s.title = D.combos[k];
        cb.appendChild(s);
      });
      tr.appendChild(cb);
      tr.appendChild(el('td', 'num', mil(m.fee)));
      var total = el('td', 'num', mil(m.fee * m.sem));
      total.appendChild(el('span', 'grp', m.sem + ' học kỳ'));
      tr.appendChild(total);
      tb.appendChild(tr);
    });
    $('#majorEmpty').classList.toggle('hide', rows.length > 0);
  }
  renderMajors();

  /* ---------- Liên kết ---------- */
  D.joint.forEach(function (j) {
    var card = el('article', 'jcard');
    var head = el('div', 'jhead');
    head.appendChild(el('span', 'model', j.model));
    head.appendChild(el('span', 'mono small', j.code));
    card.appendChild(head);
    card.appendChild(el('h3', null, j.name));
    card.appendChild(el('p', 'partner', j.partner));
    var dl = el('dl', 'jfacts');
    [['Điểm chuẩn 2026', j.cut], ['Chỉ tiêu', j.quota], ['Học phí', j.feeNote || (mil(j.feeYear) + '/năm')]].forEach(function (f) {
      var d = el('div');
      d.appendChild(el('dt', null, f[0]));
      d.appendChild(el('dd', null, f[1]));
      dl.appendChild(d);
    });
    card.appendChild(dl);
    $('#jointCards').appendChild(card);
  });

  /* ---------- Bảng điểm cộng, tiếng Anh ---------- */
  D.prizes.forEach(function (p) {
    var tr = el('tr');
    tr.appendChild(el('td', null, p[0]));
    tr.appendChild(el('td', 'num', fmt(p[1])));
    $('#prizeTbl tbody').appendChild(tr);
  });
  D.english.forEach(function (e) {
    var tr = el('tr');
    [e.ielts, e.toefl, e.toeicLR + ' / ' + e.toeicSW, e.cam, e.cefr].forEach(function (v) { tr.appendChild(el('td', null, v)); });
    tr.appendChild(el('td', 'num', fmt(e.conv)));
    tr.appendChild(el('td', 'num', '+' + fmt(e.bonus)));
    $('#engTbl tbody').appendChild(tr);
    var o = el('option', null, 'IELTS ' + e.ielts + ' / ' + e.cefr + ' (+' + fmt(e.bonus) + ')');
    o.value = e.bonus;
    $('#cEng').appendChild(o);
  });

  /* ---------- Học phí ---------- */
  var tiers = {};
  D.majors.forEach(function (m) {
    var k = m.fee + '|' + m.sem;
    (tiers[k] = tiers[k] || { fee: m.fee, sem: m.sem, names: [] }).names.push(m.name.replace(/ \(.*\)$/, ''));
  });
  Object.keys(tiers).map(function (k) { return tiers[k]; })
    .sort(function (a, b) { return a.fee * a.sem - b.fee * b.sem; })
    .forEach(function (t) {
      var c = el('article', 'fee');
      c.appendChild(el('p', 'fee-big', mil(t.fee)));
      c.appendChild(el('p', 'fee-sub', 'mỗi học kỳ × ' + t.sem + ' = ' + mil(t.fee * t.sem) + ' toàn khoá'));
      c.appendChild(el('p', 'fee-names', t.names.join(' · ')));
      $('#feeGrid').appendChild(c);
    });

  /* ---------- Mốc thời gian, liên hệ, nguồn ---------- */
  D.timeline2026.forEach(function (t) {
    var li = el('li');
    li.appendChild(el('p', 'when', t.when));
    li.appendChild(el('p', null, t.what));
    $('#timeline').appendChild(li);
  });
  var C = D.contact;
  $('#cAddr').textContent = C.address;
  [
    ['Tư vấn phương thức và hồ sơ', C.hotlineMethod, 'tel'],
    ['Tư vấn hướng nghiệp', [C.hotlineCareer], 'tel'],
    ['Tổng đài', [C.phone], 'tel'],
    ['Thắc mắc kết quả xét tuyển', [C.emailAdmission], 'mailto'],
    ['Email chung', [C.email], 'mailto']
  ].forEach(function (r) {
    var li = el('li');
    li.appendChild(el('span', 'k', r[0]));
    var v = el('span', 'v');
    r[1].forEach(function (x, i) {
      if (i) v.appendChild(document.createTextNode(' · '));
      var a = el('a', null, x);
      a.href = r[2] + ':' + x.replace(/[\s()]/g, '');
      v.appendChild(a);
    });
    li.appendChild(v);
    $('#clist').appendChild(li);
  });
  C.social.forEach(function (s) {
    var a = el('a', null, s[0]);
    a.href = s[1]; a.target = '_blank'; a.rel = 'noopener';
    $('#social').appendChild(a);
  });
  $('#updated').textContent = D.updated;
  D.sources.forEach(function (s) {
    var li = el('li');
    var a = el('a', null, s[0]);
    a.href = s[1]; a.target = '_blank'; a.rel = 'noopener';
    li.appendChild(a);
    $('#sources').appendChild(li);
  });

  /* ---------- Máy tính điểm ---------- */
  Object.keys(D.priority.area).forEach(function (k) {
    var o = el('option', null, k + (D.priority.area[k] ? ' (+' + fmt(D.priority.area[k]) + ')' : ''));
    o.value = D.priority.area[k];
    if (k === 'KV3') o.selected = true;
    $('#cArea').appendChild(o);
  });
  Object.keys(D.priority.group).forEach(function (k) {
    var o = el('option', null, k + (D.priority.group[k] ? ' (+' + fmt(D.priority.group[k]) + ')' : ''));
    o.value = D.priority.group[k];
    $('#cGroup').appendChild(o);
  });
  var none = el('option', null, '— Không chọn —');
  none.value = '';
  $('#cMajor').appendChild(none);
  [['Ngành do IU cấp bằng', D.majors], ['Chương trình liên kết', D.joint]].forEach(function (grp) {
    var og = el('optgroup');
    og.label = grp[0];
    grp[1].forEach(function (m) {
      var o = el('option', null, m.name + (m.partner ? ' – ' + m.partner.replace(/ \(.*\)/, '') + ' ' + m.model : '') + ' (' + m.cut + ')');
      o.value = m.code;
      og.appendChild(o);
    });
    $('#cMajor').appendChild(og);
  });
  var byCode = {};
  D.majors.concat(D.joint).forEach(function (m) { byCode[m.code] = m; });

  var NEEDS = { '11': ['thpt', 'dgnl', 'hb'], '12': ['thpt', 'hb'], '21': ['thpt', 'dgnl'], '22': ['thpt'], '23': ['dgnl'] };

  function num(id, max) {
    var v = parseFloat($(id).value.replace(',', '.'));
    if (isNaN(v)) return null;
    return Math.max(0, Math.min(max, v));
  }

  function calc() {
    var cs = $('#cCase').value, need = NEEDS[cs];
    document.querySelectorAll('[data-need]').forEach(function (l) { l.classList.toggle('hide', need.indexOf(l.dataset.need) < 0); });
    var k1 = (num('#k1', 100) || 0) / 100, k2 = (num('#k2', 100) || 0) / 100, k3 = (num('#k3', 100) || 0) / 100;
    var t = num('#cThpt', 30), d = num('#cDgnl', 1200), h = num('#cHb', 30);
    var T = t == null ? null : t / 30 * 100, G = d == null ? null : d / 1200 * 100, H = h == null ? null : h / 30 * 100;
    var hs = D.hs, missing = need.some(function (n) { return { thpt: T, dgnl: G, hb: H }[n] == null; });
    var out = $('#rBreak');
    out.textContent = '';
    if (Math.abs(k1 + k2 + k3 - 1) > 0.001) {
      return show('–', 'Tổng k1 + k2 + k3 phải bằng 100% (hiện ' + Math.round((k1 + k2 + k3) * 100) + '%).', '');
    }
    if (missing) return show('–', 'Nhập đủ các ô điểm để xem kết quả.', '');
    var parts = {
      '11': [T, G, H], '12': [T, hs.hs3 * T, H], '21': [T, G, hs.hs4 * T],
      '22': [T, hs.hs3 * T, hs.hs4 * T], '23': [hs.hs1 * G, G, hs.hs2 * G]
    }[cs].map(function (x) { return Math.min(100, x); });
    var hl = k1 * parts[0] + k2 * parts[1] + k3 * parts[2];
    var bonus = Math.min(10, (parseFloat($('#cEng').value) || 0) + (num('#cBonus', 10) || 0));
    var level = (parseFloat($('#cArea').value) || 0) + (parseFloat($('#cGroup').value) || 0);
    var pri = hl + bonus >= 75 ? Math.max(0, (100 - hl - bonus) / 25 * level) : level;
    var total = Math.min(100, hl + bonus + pri);
    [['Điểm học lực', hl], ['Điểm cộng', bonus], ['Điểm ưu tiên', pri]].forEach(function (r) {
      var row = el('div');
      row.appendChild(el('dt', null, r[0]));
      row.appendChild(el('dd', null, fmt(r[1])));
      out.appendChild(row);
    });
    var m = byCode[$('#cMajor').value], msg, cls;
    if (total < 50) {
      msg = 'Chưa đạt ngưỡng đầu vào 50 điểm.'; cls = 'bad';
    } else if (m) {
      var diff = total - m.cut;
      msg = diff >= 0
        ? 'Cao hơn điểm chuẩn 2026 của ' + m.name + ' ' + fmt(diff) + ' điểm.'
        : 'Thấp hơn điểm chuẩn 2026 của ' + m.name + ' ' + fmt(-diff) + ' điểm.';
      cls = diff >= 2 ? 'good' : diff >= 0 ? 'warn' : 'bad';
    } else {
      var ok = D.majors.filter(function (x) { return x.cut <= total; }).length;
      msg = 'Bằng hoặc cao hơn điểm chuẩn 2026 của ' + ok + '/' + D.majors.length + ' ngành do IU cấp bằng. Chọn một ngành để so sánh.';
      cls = ok ? 'good' : 'warn';
    }
    show(fmt(total), msg, cls);
  }

  function show(score, msg, cls) {
    $('#rScore').textContent = score;
    var v = $('#rVerdict');
    v.textContent = msg;
    v.className = 'r-verdict ' + (cls || '');
  }

  $('#calc').addEventListener('input', calc);
  $('#calc').addEventListener('change', calc);
  $('#calc').addEventListener('submit', function (e) { e.preventDefault(); });
  calc();
})();
