(function () {
  "use strict";
  const grid = document.getElementById("grid");
  if (!grid) return;

  const START = parseInt(grid.dataset.start, 10);
  const END = parseInt(grid.dataset.end, 10);
  const SLOT = parseInt(grid.dataset.slot, 10);
  const WEEK = grid.dataset.week;
  const DAYS = window.DAYS;
  const SHORT = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];
  const times = [];
  for (let m = START * 60; m < END * 60; m += SLOT) times.push(m);
  const ROWS = times.length;
  const rowOf = (min) => times.indexOf(min);

  const palette = document.getElementById("palette");
  const trash = document.getElementById("trash");
  const legend = document.getElementById("legend");
  const dialog = document.getElementById("slot-dialog");
  const busyPalette = document.getElementById("busy-palette");
  const busyDialog = document.getElementById("busy-dialog");
  let slots = [];
  let busy = [];
  let dates = [];      // [{iso, day, month}] pazartesiden pazara
  let dayInfo = {};    // {"YYYY-MM-DD": [{name, kind: "resmi"|"ozel", half}]}
  let todayIso = "";
  let prevCount = 0;
  let picked = null;   // dokunmatik mod: seçili öğrenci / dolu kutusu
  let blocks = [];     // birleşik bloklar (art arda aynı öğrenci/tür/not veya aynı açıklamalı dolu saatler)
  let occ = [];        // occ[gün][satır] = o hücredeki bloklar

  const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const hoursTxt = (n) => String(Math.round((n * SLOT / 60) * 100) / 100).replace(".", ",");

  // ---------------------------------------------------------- blokları oluştur
  function buildBlocks() {
    blocks = [];
    const cmp = (a, b, ...keys) => { for (const k of keys) { const x = a[k] ?? "", y = b[k] ?? ""; if (x < y) return -1; if (x > y) return 1; } return 0; };
    const ls = slots.filter((s) => rowOf(s.start_min) >= 0)
      .sort((a, b) => cmp(a, b, "day", "student_id", "lesson_type", "note", "start_min", "id"));
    for (const s of ls) {
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "lesson" && last.day === s.day && last.student_id === s.student_id
          && last.lesson_type === s.lesson_type && (last.note || "") === (s.note || "")
          && s.start_min === last.start + last.n * SLOT) {
        last.items.push(s); last.n++;
      } else {
        blocks.push({ kind: "lesson", items: [s], n: 1, day: s.day, start: s.start_min, student_id: s.student_id,
          lesson_type: s.lesson_type, note: s.note || "", name: s.student_name, color: s.color });
      }
    }
    const bs = busy.filter((b) => rowOf(b.start_min) >= 0)
      .sort((a, b) => cmp(a, b, "day", "source", "label", "start_min", "id"));
    for (const b of bs) {
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "busy" && last.day === b.day && last.source === (b.source || "")
          && last.label === (b.label || "") && b.start_min === last.start + last.n * SLOT) {
        last.items.push(b); last.n++;
      } else {
        blocks.push({ kind: "busy", items: [b], n: 1, day: b.day, start: b.start_min, label: b.label || "", source: b.source || "" });
      }
    }
    blocks.forEach((bl, i) => {
      bl.idx = i;
      bl.ids = bl.items.map((x) => x.id);
      bl.r0 = rowOf(bl.start);
      if (bl.kind === "lesson") {
        bl.topic = (bl.items.find((x) => x.topic) || {}).topic || "";
        bl.files = bl.items.reduce((t, x) => t + (x.file_count || 0), 0);
      }
    });
    // Aynı saatte birden fazla blok varsa yan yana şeritlere böl
    occ = Array.from({ length: 7 }, () => Array.from({ length: ROWS }, () => []));
    for (let d = 0; d < 7; d++) {
      const evts = blocks.filter((b) => b.day === d).sort((a, b) => a.r0 - b.r0 || b.n - a.n);
      let cluster = [], clusterEnd = -1;
      const laneEnds = [];
      const flush = () => { const k = Math.max(...cluster.map((e) => e.lane)) + 1; cluster.forEach((e) => { e.lanes = k; }); cluster = []; laneEnds.length = 0; };
      for (const e of evts) {
        if (cluster.length && e.r0 >= clusterEnd) flush();
        let lane = laneEnds.findIndex((end) => end <= e.r0);
        if (lane === -1) { lane = laneEnds.length; laneEnds.push(0); }
        laneEnds[lane] = e.r0 + e.n;
        e.lane = lane;
        cluster.push(e);
        clusterEnd = Math.max(clusterEnd, e.r0 + e.n);
        for (let r = e.r0; r < e.r0 + e.n && r < ROWS; r++) occ[d][r].push(e);
      }
      if (cluster.length) flush();
    }
  }

  // ---------------------------------------------------------- çizim
  function blockHtml(b) {
    const pos = `grid-column:${b.day + 2};grid-row:${b.r0 + 2} / span ${b.n};--lane:${b.lane};--lanes:${b.lanes}`;
    const range = `${hhmm(b.start)}–${hhmm(b.start + b.n * SLOT)}`;
    const handle = b.kind === "busy" && b.source ? "" : '<span class="rs" title="Süreyi değiştirmek için aşağı/yukarı sürükleyin"></span>';
    if (b.kind === "busy") {
      return `<div class="blk busy${b.source ? " ext" : ""}" style="${pos}" data-block="${b.idx}" title="${esc(b.label || "Dolu")} · ${range}">
        <span class="bname">${b.source ? "" : "Dolu"}${b.label ? `<span class="ltype">${esc(b.label)}</span>` : ""}</span>
        ${b.n > 1 ? `<span class="ltime">${range}</span>` : ""}${handle}</div>`;
    }
    const type = b.lesson_type === "online" ? "Online" : "Yüz yüze";
    // 1 saatlik blokta üçüncü satıra yer yok: konu/dosya sadece küçük işaret olarak, tamamı üzerine gelince (title)
    const short = b.n === 1;
    const mark = b.files ? " · 📄" : b.topic ? " · ✎" : "";
    const topic = !short && (b.topic || b.files) ? `<span class="ltopic">${b.files ? "📄 " : ""}${esc(b.topic || "Dosya ekli")}</span>` : "";
    return `<div class="blk lesson${b.lesson_type === "online" ? " online" : ""}" style="${pos};background-color:${esc(b.color)}" data-block="${b.idx}" title="${esc(b.name)} · ${range}${b.topic ? " · " + esc(b.topic) : ""}">
      <span class="bname">${esc(b.name)}</span>
      <span class="ltype">${type}${b.note ? " · " + esc(b.note) : ""}${short ? mark : ""}</span>
      ${b.n > 1 ? `<span class="ltime">${range}</span>` : ""}${topic}${handle}</div>`;
  }

  function render() {
    buildBlocks();
    const isMobile = window.matchMedia("(max-width: 600px)").matches;
    grid.style.gridTemplateRows = `auto repeat(${ROWS}, var(--row-h))`;
    let html = '<div class="hcell" style="grid-row:1;grid-column:1"></div>';
    for (let d = 0; d < 7; d++) {
      const filled = occ[d].filter((c) => c.length).length;
      const pct = Math.round((filled / ROWS) * 100);
      const free = filled === 0;
      const dt = dates[d];
      const info = dt ? (dayInfo[dt.iso] || []) : [];
      const official = info.find((x) => x.kind === "resmi" && !x.half);
      const cls = [free ? "free" : "", dt && dt.iso === todayIso ? "today" : "", official ? "holiday" : ""].join(" ");
      const dateTxt = dt ? `${dt.day} ${isMobile ? dt.month.slice(0, 3) : dt.month}` : "";
      const tags = info.map((x) => `<span class="hday-tag ${x.kind}">${esc(x.name)}${x.half ? " (yarım gün)" : ""}</span>`).join("");
      html += `<div class="hcell ${cls}" style="grid-row:1;grid-column:${d + 2}">${isMobile ? SHORT[d] : DAYS[d]}<span class="hdate">${dateTxt}</span>${tags}
        <span class="occ">${free ? (official ? "Tatil" : "Müsait") : `${filled}/${ROWS} dolu · %${pct}`}</span></div>`;
    }
    times.forEach((t, r) => {
      html += `<div class="tcell" style="grid-row:${r + 2};grid-column:1">${hhmm(t)}</div>`;
      for (let d = 0; d < 7; d++) {
        const info = dates[d] ? (dayInfo[dates[d].iso] || []) : [];
        const dayCls = info.some((x) => x.kind === "resmi" && !x.half) ? " holiday-cell"
          : info.some((x) => x.kind === "resmi") ? " half-cell"
          : info.length ? " special-cell" : "";
        const here = occ[d][r];
        const cls = (here.some((b) => b.kind === "busy") ? "busy-cell" : here.length ? "" : "empty-cell") + dayCls;
        html += `<div class="cell ${cls}" style="grid-row:${r + 2};grid-column:${d + 2}" data-day="${d}" data-min="${t}" data-row="${r}"></div>`;
      }
    });
    for (const b of blocks) html += blockHtml(b);
    grid.innerHTML = html;
    renderLegend();
  }

  function renderLegend() {
    const by = new Map();
    for (const s of slots) {
      const e = by.get(s.student_id) || { name: s.student_name, color: s.color, count: 0 };
      e.count++;
      by.set(s.student_id, e);
    }
    const lessonBlocks = blocks.filter((b) => b.kind === "lesson");
    const filled = new Set([...slots, ...busy].map((s) => `${s.day}-${s.start_min}`)).size;
    const cap = ROWS * 7;
    const online = slots.filter((s) => s.lesson_type === "online").length;
    const holidays = dates.filter((dt) => (dayInfo[dt.iso] || []).length)
      .map((dt) => `${dt.day} ${dt.month.slice(0, 3)}: ${(dayInfo[dt.iso] || []).map((x) => x.name).join(", ")}`);
    let html = `<span class="muted">${lessonBlocks.length} ders · ${hoursTxt(slots.length)} saat (${hoursTxt(slots.length - online)} yüz yüze, ${hoursTxt(online)} online) · Haftalık doluluk %${Math.round((filled / cap) * 100)}</span>`;
    if (busy.length) html += `<span><span class="dot busy-item"></span>Dolu (${hoursTxt(busy.length)} saat)</span>`;
    for (const e of by.values()) {
      html += `<span><span class="dot" style="background:${esc(e.color)}"></span>${esc(e.name)} (${hoursTxt(e.count)} sa)</span>`;
    }
    if (holidays.length) html += `<span class="legend-holidays">📅 ${esc(holidays.join(" · "))}</span>`;
    legend.innerHTML = html;
  }

  async function load() {
    try {
      const data = await App.api(`/api/program?hafta=${encodeURIComponent(WEEK)}`);
      slots = data.slots;
      busy = data.busy || [];
      dates = data.dates || [];
      dayInfo = data.days || {};
      todayIso = data.today;
      prevCount = data.prev_count || 0;
      render();
      renderEmptyBanner();
    } catch (e) {
      App.toast(e.message);
    }
  }

  // ---------------------------------------------------------- yardımcılar
  const isBusyAt = (day, min) => busy.some((b) => b.day === day && b.start_min === min);
  const blockOf = (el) => blocks[parseInt(el.dataset.block, 10)];

  // Bir blok bu satırdan başlayarak en fazla kaç satıra yayılabilir (dolu saat / ders engeli)
  function maxSpan(b, day, r0) {
    let n = 0;
    for (let r = r0; r < ROWS; r++) {
      const blocked = occ[day][r].some((o) => o !== b && (
        b.kind === "busy" ? true : (o.kind === "busy" || o.student_id === b.student_id)));
      if (blocked) break;
      n++;
    }
    return n;
  }

  async function blockApi(b, body, okMsg) {
    try {
      await App.api(b.kind === "busy" ? "/api/dolu/blok" : "/api/program/blok", "POST", { ids: b.ids, ...body });
      if (okMsg) App.toast(okMsg);
    } catch (e) { App.toast(e.message); }
    load();
  }

  // ---------------------------------------------------------- işlemler
  async function createBusy(day, min, count, label) {
    try {
      const r = await App.api("/api/dolu", "POST", { week: WEEK, day, start_min: min, count, label });
      await load();
      App.toast(r.skipped ? `${r.added} saat dolu işaretlendi (${r.skipped} saat atlandı: ders var veya zaten dolu)` : "Dolu olarak işaretlendi");
    } catch (e) { App.toast(e.message); }
  }

  let creating = false; // aynı anda ikinci ekleme isteği (çift tık/dokunma) gitmesin
  async function createSlot(studentId, day, min, extra = {}) {
    if (isBusyAt(day, min)) { App.toast("Bu saat dolu olarak işaretli. Önce dolu işaretini kaldırın."); return; }
    if (slots.some((s) => s.student_id === studentId && s.day === day && s.start_min === min)) {
      App.toast("Bu öğrencinin bu saatte zaten dersi var."); return;
    }
    if (creating) return;
    creating = true;
    try {
      const type = extra.lesson_type || document.querySelector('input[name="new_type"]:checked')?.value || "inperson";
      await App.api("/api/program", "POST", { week: WEEK, student_id: studentId, day, start_min: min, lesson_type: type, ...extra });
      await load();
      if (extra.silent) return;
      const info = dates[day] ? (dayInfo[dates[day].iso] || []) : [];
      const off = info.find((x) => x.kind === "resmi");
      if (off) { App.toast(`Dikkat: ${off.name}${off.half ? " (yarım gün)" : ""} gününe ders eklendi`); return; }
      App.toast(type === "online" ? "Online ders eklendi · alt kenarından çekerek uzatabilirsiniz" : "Yüz yüze ders eklendi · alt kenarından çekerek uzatabilirsiniz");
    } catch (e) { App.toast(e.message); } finally { creating = false; }
  }

  function moveBlock(b, day, r0) {
    const min = times[r0];
    if (b.day === day && b.start === min) return;
    // iyimser güncelleme
    b.items.forEach((x, k) => { x.day = day; x.start_min = min + k * SLOT; });
    render();
    blockApi(b, { day, start_min: min });
  }

  function deleteBlock(b) {
    const ids = new Set(b.ids);
    if (b.kind === "busy") busy = busy.filter((x) => !ids.has(x.id));
    else slots = slots.filter((x) => !ids.has(x.id));
    render();
    const span = b.n > 1 ? ` (${hoursTxt(b.n)} saat)` : "";
    App.api(b.kind === "busy" ? "/api/dolu/blok" : "/api/program/blok", "POST", { ids: b.ids, blocks: 0 })
      .then(() => {
        App.toast(b.kind === "busy" ? `Dolu işareti kaldırıldı${span}` : `${b.name} dersi silindi${span}`, {
          label: "Geri al",
          fn: () => (b.kind === "busy"
            ? createBusy(b.day, b.start, b.n, b.label)
            : createSlot(b.student_id, b.day, b.start, { lesson_type: b.lesson_type, note: b.note, blocks: b.n, silent: true })),
        });
      })
      .catch((e) => { App.toast(e.message); load(); });
  }

  // Sağ tık (telefonda uzun basma): bloğu hemen sil
  grid.addEventListener("contextmenu", (e) => {
    const el = e.target.closest(".blk");
    if (!el) return;
    e.preventDefault();
    if (drag && (drag.mode === "resize" || drag.active)) return; // uzatırken/taşırken uzun basma silmesin
    if (drag) onPointerCancel();
    const b = blockOf(el);
    if (b.kind === "busy" && b.source) { App.toast("Bu dolu saat dış takvimden geliyor; oradan değiştirin."); return; }
    deleteBlock(b);
  });

  // ---------------------------------------------------------- diyaloglar
  function fillDuration(sel, b) {
    const max = Math.max(maxSpan(b, b.day, b.r0), b.n);
    let html = "";
    for (let n = 1; n <= max; n++) html += `<option value="${n}">${hoursTxt(n)} saat${SLOT !== 60 ? ` (${n} blok)` : ""} · ${hhmm(b.start)}–${hhmm(b.start + n * SLOT)}</option>`;
    sel.innerHTML = html;
    sel.value = String(b.n);
  }

  function openDialog(b) {
    document.getElementById("dlg-title").textContent = `${b.name} · ${dayLabel(b.day)} ${hhmm(b.start)}–${hhmm(b.start + b.n * SLOT)}`;
    const typeSel = document.getElementById("dlg-type");
    const note = document.getElementById("dlg-note");
    const topic = document.getElementById("dlg-topic");
    const dur = document.getElementById("dlg-blocks");
    typeSel.value = b.lesson_type;
    note.value = b.note || "";
    topic.value = b.topic || ""; // kayıt bloğun herhangi bir satırına bağlı olabilir
    fillDuration(dur, b);
    document.getElementById("dlg-lesson-link").href = `/dersler/program/${b.ids[0]}`;
    document.getElementById("dlg-files").textContent = b.files ? `· ${b.files} dosya ekli` : "";
    dialog.returnValue = "";
    dialog.onclose = () => {
      if (dialog.returnValue === "save") {
        blockApi(b, { lesson_type: typeSel.value, note: note.value, topic: topic.value, blocks: parseInt(dur.value, 10) || b.n });
      } else if (dialog.returnValue === "delete") {
        deleteBlock(b);
      }
    };
    dialog.showModal();
  }

  function openBusyDialog(b) {
    const range = `${hhmm(b.start)}–${hhmm(b.start + b.n * SLOT)}`;
    document.getElementById("busy-title").textContent = `Dolu · ${dayLabel(b.day)} ${range}`;
    const label = document.getElementById("busy-dlg-label");
    const dur = document.getElementById("busy-dlg-blocks");
    const ext = !!b.source;
    document.getElementById("busy-ext").hidden = !ext;
    busyDialog.querySelectorAll("[data-edit]").forEach((el) => { el.hidden = ext; });
    label.value = b.label || "";
    fillDuration(dur, b);
    busyDialog.returnValue = "";
    busyDialog.onclose = () => {
      if (ext) return;
      if (busyDialog.returnValue === "save") {
        blockApi(b, { label: label.value, blocks: parseInt(dur.value, 10) || b.n });
      } else if (busyDialog.returnValue === "delete") {
        deleteBlock(b);
      }
    };
    busyDialog.showModal();
  }

  function busyOptions() {
    return {
      count: parseInt(document.getElementById("busy-count").value, 10) || 1,
      label: document.getElementById("busy-label").value.trim(),
    };
  }

  function setPicked(el) {
    document.querySelectorAll(".pal-item.picked").forEach((x) => x.classList.remove("picked"));
    picked = el && el !== picked ? el : null;
    if (picked) {
      picked.classList.add("picked");
      App.toast(`${picked.dataset.name}: şimdi boş bir saate dokunun`);
    }
  }

  // ---------------------------------------------------------- sürükle-bırak ve süre değiştirme (fare + dokunmatik)
  let drag = null;
  let lit = [];

  const rowHeight = () => grid.querySelector(".cell")?.getBoundingClientRect().height || 52;
  const cellEl = (d, r) => grid.querySelector(`.cell[data-day="${d}"][data-row="${r}"]`);

  function highlight(cells) {
    lit.forEach((c) => c.classList.remove("over"));
    lit = cells.filter(Boolean);
    lit.forEach((c) => c.classList.add("over"));
  }

  function onPointerDown(e) {
    if (e.button !== undefined && e.button !== 0) return;
    const handle = e.target.closest(".rs");
    if (handle) {
      const el = handle.closest(".blk");
      const b = blockOf(el);
      const top = cellEl(b.day, b.r0)?.getBoundingClientRect().top ?? el.getBoundingClientRect().top;
      drag = { mode: "resize", b, el, top, rowH: rowHeight(), n: b.n, max: maxSpan(b, b.day, b.r0), pointerId: e.pointerId };
      el.classList.add("resizing");
      handle.setPointerCapture?.(e.pointerId);
      e.preventDefault();
      return;
    }
    const src = e.target.closest(".pal-item, .blk");
    if (!src) return;
    const b = src.classList.contains("blk") ? blockOf(src) : null;
    let grabRow = 0;
    if (b) grabRow = Math.min(Math.max(Math.floor((e.clientY - src.getBoundingClientRect().top) / rowHeight()), 0), b.n - 1);
    drag = { mode: "move", src, b, grabRow, x: e.clientX, y: e.clientY, active: false, ghost: null, target: null, pointerId: e.pointerId };
    src.setPointerCapture?.(e.pointerId);
  }

  function dropTarget(x, y) {
    const els = document.elementsFromPoint(x, y);
    if (trash && els.some((el) => el === trash || trash.contains(el))) return { trash: true };
    const cell = els.find((el) => el.classList && el.classList.contains("cell"));
    if (!cell) return null;
    return { day: parseInt(cell.dataset.day, 10), row: parseInt(cell.dataset.row, 10) };
  }

  function onPointerMove(e) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    if (drag.mode === "resize") {
      e.preventDefault();
      const b = drag.b;
      const n = Math.min(Math.max(Math.ceil((e.clientY - drag.top) / drag.rowH), 1), Math.max(drag.max, 1));
      if (n !== drag.n) {
        drag.n = n;
        drag.el.style.gridRow = `${b.r0 + 2} / span ${n}`;
        let t = drag.el.querySelector(".ltime");
        if (!t) { t = document.createElement("span"); t.className = "ltime"; drag.el.insertBefore(t, drag.el.querySelector(".rs")); }
        t.textContent = `${hhmm(b.start)}–${hhmm(b.start + n * SLOT)} · ${hoursTxt(n)} saat`;
      }
      return;
    }
    if (!drag.active) {
      if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6) return;
      if (drag.b && drag.b.kind === "busy" && drag.b.source) { drag = null; App.toast("Bu dolu saat dış takvimden geliyor; oradan değiştirin."); return; }
      drag.active = true;
      const g = drag.src.cloneNode(true);
      g.classList.add("drag-ghost");
      g.classList.remove("picked");
      g.style.width = drag.src.offsetWidth + "px";
      g.style.height = drag.src.offsetHeight + "px";
      g.style.gridRow = g.style.gridColumn = "";
      g.style.margin = "0";
      document.body.appendChild(g);
      drag.ghost = g;
      drag.ghostDy = drag.b ? drag.y - drag.src.getBoundingClientRect().top : drag.src.offsetHeight / 2;
      drag.ghostDx = drag.x - drag.src.getBoundingClientRect().left;
      drag.src.classList.add("dragging");
    }
    e.preventDefault();
    drag.ghost.style.left = (e.clientX - drag.ghostDx) + "px";
    drag.ghost.style.top = (e.clientY - drag.ghostDy) + "px";
    const t = dropTarget(e.clientX, e.clientY);
    drag.target = null;
    if (t && t.trash) {
      trash.classList.add("over");
      highlight([]);
      if (drag.b) drag.target = t;
      return;
    }
    trash?.classList.remove("over");
    if (!t) { highlight([]); return; }
    const n = drag.b ? drag.b.n : (drag.src.dataset.busy ? busyOptions().count : 1);
    const r0 = drag.b ? Math.min(Math.max(t.row - drag.grabRow, 0), ROWS - Math.min(n, ROWS)) : t.row;
    drag.target = { day: t.day, row: r0 };
    const cells = [];
    for (let r = r0; r < Math.min(r0 + n, ROWS); r++) cells.push(cellEl(t.day, r));
    highlight(cells);
  }

  let suppressClickUntil = 0; // sürükleme bitince tarayıcının gönderdiği "click" yeni ders açmasın
  function onPointerUp(e) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    const d = drag;
    drag = null;
    if (d.mode === "resize" || d.active) suppressClickUntil = Date.now() + 400;
    if (d.mode === "resize") {
      d.el.classList.remove("resizing");
      if (d.n !== d.b.n) blockApi(d.b, { blocks: d.n }, `${d.b.kind === "busy" ? "Dolu saat" : d.b.name}: ${hhmm(d.b.start)}–${hhmm(d.b.start + d.n * SLOT)} (${hoursTxt(d.n)} saat)`);
      return;
    }
    d.ghost?.remove();
    d.src.classList.remove("dragging");
    trash?.classList.remove("over");
    highlight([]);

    if (!d.active) { // tıklama
      if (d.b) (d.b.kind === "busy" ? openBusyDialog : openDialog)(d.b);
      else setPicked(d.src);
      return;
    }
    if (picked) setPicked(null);
    const t = d.target;
    if (!t) return;
    if (t.trash) { if (d.b) deleteBlock(d.b); return; }
    if (d.b) {
      if (d.b.kind === "lesson") {
        for (let k = 0; k < d.b.n; k++) {
          if (isBusyAt(t.day, times[t.row + k])) { App.toast("Bu saat dolu olarak işaretli."); return; }
        }
      }
      moveBlock(d.b, t.day, t.row);
    } else if (d.src.dataset.busy) {
      const o = busyOptions();
      createBusy(t.day, times[t.row], o.count, o.label);
    } else {
      createSlot(parseInt(d.src.dataset.student, 10), t.day, times[t.row]);
    }
  }

  function onPointerCancel() {
    if (!drag) return;
    if (drag.mode === "resize") { drag.el.classList.remove("resizing"); drag = null; render(); return; }
    drag.ghost?.remove();
    drag.src.classList.remove("dragging");
    trash?.classList.remove("over");
    highlight([]);
    drag = null;
  }

  [grid, palette, busyPalette].forEach((el) => el && el.addEventListener("pointerdown", onPointerDown));
  document.addEventListener("pointermove", onPointerMove, { passive: false });
  document.addEventListener("pointerup", onPointerUp);
  document.addEventListener("pointercancel", onPointerCancel);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (drag) onPointerCancel();
    else if (picked) setPicked(null);
  });

  // Dokunmatik mod: seçili öğrenciyi boş hücreye yerleştir
  grid.addEventListener("click", (e) => {
    const cell = e.target.closest(".cell");
    if (!cell || !picked || Date.now() < suppressClickUntil) return;
    const day = parseInt(cell.dataset.day, 10);
    const min = parseInt(cell.dataset.min, 10);
    const p = picked;
    setPicked(null); // seçim tek kullanımlık: sonraki tıklamalar yanlışlıkla yeni ders açmasın
    if (p.dataset.busy) { const o = busyOptions(); createBusy(day, min, o.count, o.label); }
    else createSlot(parseInt(p.dataset.student, 10), day, min);
  });

  window.addEventListener("resize", () => { clearTimeout(window._rt); window._rt = setTimeout(render, 150); });

  // ---------------------------------------------------------- PNG dışa aktar
  document.getElementById("export-png").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const node = document.getElementById("schedule-export");
    btn.disabled = true;
    node.classList.add("exporting");
    try {
      const w = Math.max(node.scrollWidth, 900);
      const canvas = await html2canvas(node, {
        scale: 2,
        backgroundColor: "#ffffff",
        windowWidth: w + 600,
        onclone: (doc) => {
          const el = doc.getElementById("schedule-export");
          el.style.width = w + "px";
          el.style.minWidth = w + "px";
        },
      });
      const a = document.createElement("a");
      a.download = `haftalik-program-${WEEK}.png`;
      a.href = canvas.toDataURL("image/png");
      document.body.appendChild(a);
      a.click();
      a.remove();
      App.toast("PNG indirildi");
    } catch (err) {
      App.toast("PNG oluşturulamadı: " + err.message);
    } finally {
      node.classList.remove("exporting");
      btn.disabled = false;
    }
  });

  function dayLabel(d) {
    const dt = dates[d];
    return dt ? `${dt.day} ${dt.month} ${DAYS[d]}` : DAYS[d];
  }

  const emptyBanner = document.getElementById("empty-week");
  function renderEmptyBanner() {
    if (!emptyBanner) return;
    const empty = !slots.length && !busy.length;
    emptyBanner.hidden = !(empty && prevCount > 0);
    if (!emptyBanner.hidden) {
      emptyBanner.innerHTML = `Bu hafta henüz boş. <button type="button" class="btn sm primary" data-copy-now>Geçen haftayı kopyala (${prevCount} öğe)</button>`;
      emptyBanner.querySelector("[data-copy-now]").addEventListener("click", copyPrev);
    }
  }

  async function copyPrev() {
    if ((slots.length || busy.length) && !confirm("Geçen haftanın programı bu haftaya eklensin mi? Çakışan saatler atlanır.")) return;
    try {
      const r = await App.api("/api/program/kopyala", "POST", { week: WEEK });
      await load();
      App.toast(r.skipped ? `${r.added} öğe kopyalandı, ${r.skipped} çakışma atlandı` : `${r.added} öğe kopyalandı`);
    } catch (e) { App.toast(e.message); }
  }

  async function clearWeek() {
    if (!slots.length && !busy.length) { App.toast("Bu hafta zaten boş"); return; }
    if (!confirm("Bu haftadaki tüm dersler ve dolu saatler silinsin mi?")) return;
    try {
      const r = await App.api("/api/program/temizle", "POST", { week: WEEK });
      await load();
      App.toast(`${r.lessons} ders saati ve ${r.busy} dolu saat silindi`);
    } catch (e) { App.toast(e.message); }
  }

  document.getElementById("copy-prev")?.addEventListener("click", copyPrev);
  document.getElementById("clear-week")?.addEventListener("click", clearWeek);

  // Ders türü seçimini hatırla
  try {
    const saved = localStorage.getItem("odeme_new_type");
    const r = saved && document.querySelector(`input[name="new_type"][value="${saved}"]`);
    if (r) r.checked = true;
  } catch (_) { /* depolama kapalı olabilir */ }
  document.querySelectorAll('input[name="new_type"]').forEach((r) => r.addEventListener("change", () => {
    try { localStorage.setItem("odeme_new_type", r.value); } catch (_) { /* yok say */ }
  }));

  load();
})();
