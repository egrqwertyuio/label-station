// Label Designer: edit a template in the browser, save it as a file on this computer.
// The canvas is only a drawing aid (it loads the very font files the printer uses); the
// "Exactly as it will print" image is rendered by the station's real label engine.
(function () {
  "use strict";
  var root = document.querySelector(".designer");
  if (!root) { return; }
  var $ = function (id) { return document.getElementById(id); };
  var CAP = 0.69, PT = 25.4 / 72, KEY = "labelstation.designer.draft2";
  // Opened from "Adjust layout": start from that label's own design, with a draft of its own
  var startEl = document.getElementById("d-start"), start = null;
  try { start = startEl ? JSON.parse(startEl.textContent) : null; } catch (e) { start = null; }
  if (start) { KEY += ":" + start.name; }
  var maxFields = +root.dataset.maxFields, maxEls = +root.dataset.maxElements;
  var FONTS = JSON.parse(root.dataset.fonts || "[]");       // [[key, label], ...]
  var MAX_IMG_BYTES = 380 * 1024, MAX_IMAGES = 6;

  function fresh() {
    return { title: "My label", width_mm: 76.2, height_mm: 44.45,
      fields: [{ name: "name", label: "Name", required: true, sample: "Sample" }],
      elements: [textEl("{name}", 5, 5, 24, 66.2)] };
  }
  function textEl(text, x, y, size, w) {
    return { type: "text", text: text, x_mm: x, y_mm: y, size_pt: size, width_mm: w, align: "left", max_lines: 1, font: "sans-bold", value_x_mm: null };
  }
  function qrEl(text, x, y, size) {
    return { type: "qr", text: text, x_mm: x, y_mm: y, width_mm: size, ecc: "M", url_encode: false };
  }
  var st = fresh(), sel = 0, seq = 0, timer = null, sizeNote = "";

  function num(v, d) { var n = parseFloat(v); return isFinite(n) ? n : d; }
  function r1(n) { return Math.round(n * 10) / 10; }
  function showError(msg) { var b = $("d-error"); b.textContent = msg || ""; b.hidden = !msg; }

  // ---- fonts: load the printer's own font files so the canvas matches
  var fontOk = {};
  FONTS.forEach(function (f) {
    var opt = document.createElement("option"); opt.value = f[0]; opt.textContent = f[1]; $("p-font").appendChild(opt);
    if (!window.FontFace) { return; }
    new FontFace("lsf-" + f[0], "url(/fonts/" + f[0] + ".ttf)").load().then(function (face) {
      document.fonts.add(face); fontOk[f[0]] = true; draw();
    }).catch(function () {});
  });
  function fontFor(e) {
    var fam = fontOk[e.font] ? "'lsf-" + e.font + "', " : "";
    return "400 " + (e.size_pt * PT * k) + "px " + fam + "Arial, Helvetica, sans-serif";
  }

  // ---- model <-> file
  function exportObj() {
    var o = exportRaw();
    o.elements.forEach(function (e) { if (e.type === "text" && e.value_x_mm == null) { delete e.value_x_mm; } });
    return o;
  }
  function exportRaw() {
    return { format: "labelstation-template", version: 1, title: st.title, width_mm: st.width_mm, height_mm: st.height_mm,
      fields: st.fields.map(function (f) {
        var o = { name: f.name, label: f.label, required: f.required, sample: f.sample || "" };
        if (f.hint) { o.hint = f.hint; } if (f.column) { o.column = f.column; } if (f.aliases && f.aliases.length) { o.aliases = f.aliases; }
        return o;
      }),
      elements: st.elements.map(function (e) {
        if (e.type === "image") {
          return { type: "image", data: e.data, x_mm: e.x_mm, y_mm: e.y_mm, width_mm: e.width_mm, dither: !!e.dither };
        }
        if (e.type === "qr") {
          return { type: "qr", text: e.text, x_mm: e.x_mm, y_mm: e.y_mm, size_mm: e.width_mm, ecc: e.ecc, url_encode: !!e.url_encode };
        }
        return { type: "text", text: e.text, x_mm: e.x_mm, y_mm: e.y_mm, size_pt: e.size_pt, width_mm: e.width_mm,
          align: e.align, max_lines: e.max_lines, font: e.font, value_x_mm: e.value_x_mm };
      }) };
  }

  function attachImage(e) {
    var im = new Image();
    im.onload = function () { e._ar = im.naturalHeight / im.naturalWidth; e._img = im; draw(); };
    im.src = e.data;
  }

  function loadObj(o) {
    if (!o || o.format !== "labelstation-template") { throw new Error("That is not a label template file."); }
    var n = fresh();
    st = { title: String(o.title || n.title), width_mm: num(o.width_mm, n.width_mm), height_mm: num(o.height_mm, n.height_mm),
      fields: (o.fields || []).map(function (f) {
        return { name: String(f.name), label: String(f.label), required: f.required !== false, sample: String(f.sample || ""),
          hint: f.hint ? String(f.hint) : "", column: f.column ? String(f.column) : "", aliases: Array.isArray(f.aliases) ? f.aliases.map(String) : [] };
      }),
      elements: (o.elements || []).map(function (e) {
        if (e.type === "image") {
          var im = { type: "image", data: String(e.data), x_mm: num(e.x_mm, 0), y_mm: num(e.y_mm, 0), width_mm: num(e.width_mm, 20), dither: !!e.dither, _ar: 1 };
          attachImage(im); return im;
        }
        if (e.type === "qr") {
          var q = qrEl(String(e.text), num(e.x_mm, 0), num(e.y_mm, 0), num(e.size_mm, 25));
          q.ecc = "LMQH".indexOf(e.ecc) >= 0 && e.ecc ? e.ecc : "M"; q.url_encode = !!e.url_encode; return q;
        }
        var t = textEl(String(e.text), num(e.x_mm, 0), num(e.y_mm, 0), num(e.size_pt, 12), num(e.width_mm, 20));
        t.align = e.align || "left"; t.max_lines = e.max_lines === 2 ? 2 : 1;
        t.value_x_mm = e.value_x_mm == null ? null : num(e.value_x_mm, null);
        t.font = FONTS.some(function (f) { return f[0] === e.font; }) ? e.font : "sans-bold";
        return t;
      }) };
    sel = st.elements.length ? 0 : -1;
    if (Math.abs(st.width_mm - 76.2) < 0.05 && Math.abs(st.height_mm - 50.8) < 0.05) {
      st.height_mm = 44.45;
      sizeNote = "Label height changed from 2 in to 1.75 in, the real label size. Check that nothing sits below the bottom edge.";
    }
  }

  // ---- drawing
  var cv = $("d-canvas"), ctx = cv.getContext("2d"), k = 4;
  function sampleText(t) {
    return t.replace(/\{([a-z0-9_]+)\}/g, function (m, n) {
      var f = st.fields.filter(function (x) { return x.name === n; })[0];
      return f ? (f.sample || f.label) : m;
    });
  }
  function box(e) {
    if (e.type === "image") { return { x: e.x_mm, y: e.y_mm, w: e.width_mm, h: e.width_mm * (e._ar || 1) }; }
    if (e.type === "qr") { return { x: e.x_mm, y: e.y_mm, w: e.width_mm, h: e.width_mm }; }
    return { x: e.x_mm, y: e.y_mm, w: e.width_mm, h: e.size_pt * PT * CAP * 1.35 };
  }

  // Stand-in for a QR code: the three corner squares and a note. The exact code is in the
  // "Exactly as it will print" image below, drawn by the station.
  function drawQrStub(b) {
    var x0 = b.x * k, y0 = b.y * k;
    ctx.fillStyle = "#e9edf1"; ctx.fillRect(x0, y0, b.w * k, b.h * k); ctx.fillStyle = "#000";
    var s = b.w * k * 0.26;
    [[0, 0], [b.w * k - s, 0], [0, b.h * k - s]].forEach(function (p) {
      ctx.fillStyle = "#000"; ctx.fillRect(x0 + p[0], y0 + p[1], s, s);
      ctx.fillStyle = "#e9edf1"; ctx.fillRect(x0 + p[0] + s * 0.17, y0 + p[1] + s * 0.17, s * 0.66, s * 0.66);
      ctx.fillStyle = "#000"; ctx.fillRect(x0 + p[0] + s * 0.33, y0 + p[1] + s * 0.33, s * 0.34, s * 0.34);
    });
    ctx.fillStyle = "#566170"; ctx.font = "600 " + Math.max(10, b.w * k * 0.16) + "px Arial, sans-serif";
    ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText("QR", x0 + b.w * k * 0.6, y0 + b.h * k * 0.62);
  }

  function draw() {
    var avail = Math.max(240, $("d-stage").clientWidth - 24);
    k = Math.min(8, avail / st.width_mm);
    var dpr = window.devicePixelRatio || 1, w = st.width_mm * k, h = st.height_mm * k;
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    cv.style.width = w + "px"; cv.style.height = h + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    st.elements.forEach(function (e, i) {
      var b = box(e), over = false;
      if (e.type === "image") {
        if (e._img) { ctx.drawImage(e._img, b.x * k, b.y * k, b.w * k, b.h * k); }
      } else if (e.type === "qr") {
        drawQrStub(b);
      } else {
        var cap = e.size_pt * PT * CAP, text = sampleText(e.text), bx = b.x, bw = b.w;
        ctx.font = fontFor(e); ctx.textBaseline = "alphabetic"; ctx.fillStyle = "#000";
        var cut = e.value_x_mm != null && e.text.indexOf("{") > 0 ? e.text.indexOf("{") : -1;
        if (cut > 0) {   // label part stays at X, the value starts in its own column
          ctx.textAlign = "left"; ctx.fillText(e.text.slice(0, cut).trim(), b.x * k, (e.y_mm + cap) * k);
          bx = e.value_x_mm; bw = b.x + b.w - bx; text = sampleText(e.text.slice(cut));
        }
        ctx.textAlign = e.align;
        over = ctx.measureText(text).width / k > bw + 0.05;
        var ax = e.align === "left" ? bx : e.align === "center" ? bx + bw / 2 : bx + bw;
        ctx.fillText(text, ax * k, (e.y_mm + cap) * k);
      }
      ctx.setLineDash([4, 3]); ctx.lineWidth = i === sel ? 2 : 1;
      ctx.strokeStyle = over ? "#c0392b" : i === sel ? "#be4e28" : "rgba(80,121,130,.55)";
      ctx.strokeRect(b.x * k, b.y * k, b.w * k, b.h * k); ctx.setLineDash([]);
    });
    ctx.strokeStyle = "#a0a0a0"; ctx.lineWidth = 1; ctx.strokeRect(.5, .5, w - 1, h - 1);
  }

  // ---- lists and property panel
  function renderFields() {
    var host = $("d-fields"); host.textContent = "";
    st.fields.forEach(function (f, i) {
      var row = document.createElement("div"); row.className = "fieldrow";
      var lab = document.createElement("input"); lab.type = "text"; lab.value = f.label; lab.maxLength = 40; lab.setAttribute("aria-label", "Field name");
      var smp = document.createElement("input"); smp.type = "text"; smp.value = f.sample || ""; smp.placeholder = "Sample text"; smp.maxLength = 120; smp.setAttribute("aria-label", "Sample text");
      var req = document.createElement("input"); req.type = "checkbox"; req.checked = f.required; req.title = "Required"; req.setAttribute("aria-label", "Required");
      var del = document.createElement("button"); del.type = "button"; del.textContent = "×"; del.setAttribute("aria-label", "Remove field");
      lab.addEventListener("input", function () { f.label = lab.value; changed(true); });
      smp.addEventListener("input", function () { f.sample = smp.value; changed(true); });
      req.addEventListener("change", function () { f.required = req.checked; changed(true); });
      del.addEventListener("click", function () { st.fields.splice(i, 1); renderFields(); renderChips(); changed(); });
      row.appendChild(lab); row.appendChild(smp); row.appendChild(req); row.appendChild(del); host.appendChild(row);
    });
    $("d-add-field").disabled = st.fields.length >= maxFields;
  }

  function renderChips() {
    var host = $("d-chips"); host.textContent = "";
    st.fields.forEach(function (f) {
      var b = document.createElement("button"); b.type = "button"; b.textContent = "+ " + f.label;
      b.addEventListener("click", function () {
        var e = st.elements[sel]; if (!e || e.type === "image") { return; }
        e.text += (e.text && !/\s$/.test(e.text) ? " " : "") + "{" + f.name + "}";
        $("p-text").value = e.text; changed(true);
      });
      host.appendChild(b);
    });
  }

  function elLabel(e) {
    return e.type === "image" ? "[Picture]" : e.type === "qr" ? "[QR] " + sampleText(e.text) : (sampleText(e.text) || "(empty)");
  }

  function renderElements() {
    var host = $("d-elements"); host.textContent = "";
    st.elements.forEach(function (e, i) {
      var row = document.createElement("div"); row.className = "elrow" + (i === sel ? " sel" : "");
      var s = document.createElement("span"); s.textContent = elLabel(e);
      row.appendChild(s); row.addEventListener("click", function () { select(i); }); host.appendChild(row);
    });
    $("d-add-el").disabled = $("d-add-qr").disabled = st.elements.length >= maxEls;
    $("d-add-img").disabled = st.elements.length >= maxEls || st.elements.filter(function (e) { return e.type === "image"; }).length >= MAX_IMAGES;
  }

  function fillProps() {
    var e = st.elements[sel]; $("d-props").hidden = !e; if (!e) { return; }
    var img = e.type === "image", qr = e.type === "qr";
    Array.prototype.forEach.call(document.querySelectorAll("[data-for]"), function (n) {
      n.hidden = n.getAttribute("data-for").split(" ").indexOf(e.type) < 0;
    });
    $("p-width-label").textContent = img ? "Picture width (mm)" : qr ? "QR size (mm, square)" : "Box width (mm)";
    $("p-text-label").textContent = qr ? "QR code content (text or link)" : "Text";
    $("p-width").value = e.width_mm; $("p-x").value = e.x_mm; $("p-y").value = e.y_mm;
    if (img) { $("p-dither").checked = !!e.dither; return; }
    $("p-text").value = e.text;
    if (qr) { $("p-ecc").value = e.ecc; $("p-urlenc").checked = !!e.url_encode; return; } $("p-size").value = e.size_pt; $("p-font").value = e.font;
    $("p-align").value = e.align; $("p-lines").value = String(e.max_lines);
    $("p-valx").value = e.value_x_mm == null ? "" : e.value_x_mm;
  }

  function select(i) { sel = i; renderElements(); renderChips(); fillProps(); draw(); }

  function bindProp(id, apply, ev) {
    $(id).addEventListener(ev || "input", function () {
      var e = st.elements[sel]; if (!e) { return; }
      apply(e, $(id)); changed(true);
    });
  }
  bindProp("p-text", function (e, n) { if (e.type !== "image") { e.text = n.value; } });
  bindProp("p-size", function (e, n) { if (e.type === "text") { e.size_pt = Math.min(120, Math.max(4, num(n.value, e.size_pt))); } });
  bindProp("p-width", function (e, n) { e.width_mm = Math.max(e.type === "image" ? 2 : e.type === "qr" ? 5 : 1, num(n.value, e.width_mm)); });
  bindProp("p-x", function (e, n) { e.x_mm = Math.max(0, num(n.value, e.x_mm)); });
  bindProp("p-y", function (e, n) { e.y_mm = Math.max(0, num(n.value, e.y_mm)); });
  bindProp("p-align", function (e, n) { if (e.type === "text") { e.align = n.value; } });
  bindProp("p-lines", function (e, n) { if (e.type === "text") { e.max_lines = n.value === "2" ? 2 : 1; } });
  bindProp("p-valx", function (e, n) {
    if (e.type === "text") { var v = parseFloat(n.value); e.value_x_mm = isFinite(v) ? Math.max(0, v) : null; }
  });
  bindProp("p-font", function (e, n) { if (e.type === "text") { e.font = n.value; } });
  bindProp("p-ecc", function (e, n) { if (e.type === "qr") { e.ecc = n.value; } });
  bindProp("p-urlenc", function (e, n) { if (e.type === "qr") { e.url_encode = n.checked; } }, "change");
  bindProp("p-dither", function (e, n) { if (e.type === "image") { e.dither = n.checked; } }, "change");
  function shiftBelow(dir) {
    var e = st.elements[sel]; if (!e) { return; }
    var amt = Math.max(0.5, num($("p-shift").value, 3)) * dir, below = [];
    st.elements.forEach(function (o, i) { if (i !== sel && o.y_mm > e.y_mm + 0.01) { below.push(o); } });
    if (!below.length) { showError("Nothing starts lower than this item."); return; }
    if (amt > 0) {   // never push anything off the bottom of the label
      var room = Math.min.apply(null, below.map(function (o) { var b = box(o); return st.height_mm - (b.y + b.h); }));
      if (room < amt) {
        showError("Not enough room: only about " + Math.max(0, Math.floor(room * 10) / 10) + " mm is left below the lowest item. Move it up first, or use a smaller amount.");
        return;
      }
    }
    below.forEach(function (o) { o.y_mm = Math.max(0, r1(o.y_mm + amt)); });
    showError(""); changed();
  }
  $("p-shift-down").addEventListener("click", function () { shiftBelow(1); });
  $("p-shift-up").addEventListener("click", function () { shiftBelow(-1); });
  $("p-delete").addEventListener("click", function () {
    if (!st.elements[sel]) { return; }
    st.elements.splice(sel, 1); sel = Math.min(sel, st.elements.length - 1); renderElements(); fillProps(); changed();
  });
  $("d-add-el").addEventListener("click", function () {
    var f = st.fields[0];
    st.elements.push(textEl(f ? "{" + f.name + "}" : "Text", 5, Math.min(st.height_mm - 8, 5 + st.elements.length * 8), 14, Math.max(5, st.width_mm - 10)));
    select(st.elements.length - 1); changed();
  });
  $("d-add-qr").addEventListener("click", function () {
    var f = st.fields[0], size = r1(Math.min(25, st.width_mm - 6, st.height_mm - 6));
    st.elements.push(qrEl(f ? "https://example.com/" + "{" + f.name + "}" : "https://example.com", 3, 3, size));
    select(st.elements.length - 1); changed();
  });
  $("d-add-field").addEventListener("click", function () {
    var n = 1, name; do { name = "field" + (++n); } while (st.fields.some(function (f) { return f.name === name; }));
    st.fields.push({ name: name, label: "Field " + n, required: true, sample: "" });
    renderFields(); renderChips(); changed();
  });

  // ---- pictures: shrink in the browser so the template file stays small
  function shrink(im, maxW) {
    var c = document.createElement("canvas"), s = Math.min(1, maxW / im.naturalWidth);
    c.width = Math.max(1, Math.round(im.naturalWidth * s)); c.height = Math.max(1, Math.round(im.naturalHeight * s));
    var g = c.getContext("2d"); g.drawImage(im, 0, 0, c.width, c.height);
    var png = c.toDataURL("image/png");
    if (png.length * 0.75 <= MAX_IMG_BYTES) { return png; }
    var flat = document.createElement("canvas"); flat.width = c.width; flat.height = c.height;
    var fg = flat.getContext("2d"); fg.fillStyle = "#fff"; fg.fillRect(0, 0, c.width, c.height); fg.drawImage(c, 0, 0);
    return flat.toDataURL("image/jpeg", 0.85);
  }
  $("d-add-img").addEventListener("click", function () { $("d-img-file").click(); });
  $("d-img-file").addEventListener("change", function () {
    var f = $("d-img-file").files[0]; $("d-img-file").value = ""; if (!f) { return; }
    var rd = new FileReader();
    rd.onerror = function () { showError("Could not read that picture."); };
    rd.onload = function () {
      var im = new Image();
      im.onerror = function () { showError("That file is not a PNG or JPEG picture."); };
      im.onload = function () {
        var data = null;
        for (var w = 900; w >= 90; w = Math.floor(w * 0.7)) {
          data = shrink(im, w); if (data.length * 0.75 <= MAX_IMG_BYTES) { break; }
        }
        if (!data || data.length * 0.75 > MAX_IMG_BYTES) { showError("That picture is too detailed to embed."); return; }
        showError("");
        var wmm = Math.min(30, st.width_mm - 4), e = { type: "image", data: data, x_mm: 2, y_mm: 2, width_mm: r1(wmm), dither: false, _ar: im.naturalHeight / im.naturalWidth };
        attachImage(e); st.elements.push(e); select(st.elements.length - 1); changed();
      };
      im.src = rd.result;
    };
    rd.readAsDataURL(f);
  });

  // ---- label settings
  function syncSettings() {
    $("d-title").value = st.title; $("d-w").value = st.width_mm; $("d-h").value = st.height_mm;
    syncStock();
  }
  function syncStock() {
    var key = st.width_mm + "x" + st.height_mm, opt = $("d-size");
    opt.value = Array.prototype.some.call(opt.options, function (o) { return o.value === key; }) ? key : "";
  }
  $("d-title").addEventListener("input", function () { st.title = $("d-title").value; changed(true); });
  $("d-w").addEventListener("input", function () { st.width_mm = num($("d-w").value, st.width_mm); syncStock(); changed(true); });
  $("d-h").addEventListener("input", function () { st.height_mm = num($("d-h").value, st.height_mm); syncStock(); changed(true); });
  $("d-size").addEventListener("change", function () {
    var v = $("d-size").value; if (!v) { return; }
    var p = v.split("x"); st.width_mm = +p[0]; st.height_mm = +p[1]; syncSettings(); changed();
  });

  // ---- dragging on the canvas
  var drag = null;
  function pos(ev) { var r = cv.getBoundingClientRect(); return { x: (ev.clientX - r.left) / k, y: (ev.clientY - r.top) / k }; }
  cv.addEventListener("pointerdown", function (ev) {
    var p = pos(ev), hit = -1;
    st.elements.forEach(function (e, i) { var b = box(e); if (p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h) { hit = i; } });
    if (hit < 0) { return; }
    select(hit); cv.focus(); cv.setPointerCapture(ev.pointerId);
    drag = { dx: p.x - st.elements[hit].x_mm, dy: p.y - st.elements[hit].y_mm };
  });
  cv.addEventListener("pointermove", function (ev) {
    if (!drag) { return; }
    var e = st.elements[sel], p = pos(ev);
    e.x_mm = Math.max(0, Math.min(st.width_mm - 1, r1(p.x - drag.dx)));
    e.y_mm = Math.max(0, Math.min(st.height_mm - 1, r1(p.y - drag.dy)));
    $("p-x").value = e.x_mm; $("p-y").value = e.y_mm; draw();
  });
  function endDrag() { if (drag) { drag = null; changed(true); } }
  cv.addEventListener("pointerup", endDrag); cv.addEventListener("pointercancel", endDrag);
  cv.addEventListener("keydown", function (ev) {
    var e = st.elements[sel]; if (!e) { return; }
    var step = ev.shiftKey ? 2 : 0.5, moved = true;
    if (ev.key === "ArrowLeft") { e.x_mm = Math.max(0, r1(e.x_mm - step)); }
    else if (ev.key === "ArrowRight") { e.x_mm = r1(e.x_mm + step); }
    else if (ev.key === "ArrowUp") { e.y_mm = Math.max(0, r1(e.y_mm - step)); }
    else if (ev.key === "ArrowDown") { e.y_mm = r1(e.y_mm + step); }
    else { moved = false; }
    if (moved) { ev.preventDefault(); fillProps(); changed(true); }
  });

  // ---- engine preview, autosave
  function addMsg(cls, text) { var li = document.createElement("li"); li.className = cls; li.textContent = text; $("d-messages").appendChild(li); }
  function refreshPreview() {
    var mine = ++seq, values = {};
    st.fields.forEach(function (f) { values[f.name] = f.sample || f.label; });
    fetch(root.dataset.preview, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ template: exportObj(), values: values }) })
      .then(function (r) { return r.json(); }).then(function (res) {
        if (mine !== seq) { return; }
        $("d-messages").textContent = "";
        if (res.ok) {
          $("d-preview").src = res.image; $("d-preview").hidden = false; $("d-preview-empty").hidden = true;
          $("d-preview").classList.remove("fresh"); void $("d-preview").offsetWidth; $("d-preview").classList.add("fresh");
          res.warnings.forEach(function (w) { addMsg("warn", w); }); res.notes.forEach(function (n) { addMsg("note", n); });
          if (sizeNote) { addMsg("note", sizeNote); }
        } else {
          $("d-preview").hidden = true; $("d-preview-empty").hidden = false; $("d-preview-empty").textContent = "No preview yet.";
          addMsg("err", res.error);
        }
      }).catch(function () { if (mine === seq) { $("d-messages").textContent = ""; addMsg("err", "Preview unavailable (lost connection to the label station)."); } });
  }
  function changed(light) {
    if (!light) { renderElements(); } else {
      var rows = $("d-elements").children;
      st.elements.forEach(function (e, i) { if (rows[i]) { rows[i].firstChild.textContent = elLabel(e); } });
    }
    draw(); clearTimeout(timer);
    timer = setTimeout(function () { refreshPreview(); try { localStorage.setItem(KEY, JSON.stringify(exportObj())); } catch (e) {} }, 400);
  }

  // ---- files
  function slug(s) { return (s || "label").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "label"; }
  function download() {
    var blob = new Blob([JSON.stringify(exportObj(), null, 2)], { type: "application/json" });
    var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = slug(st.title) + ".labeltpl.json";
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  }
  $("d-save").addEventListener("click", function () { showError(""); download(); });
  $("d-use").addEventListener("click", function () {
    showError("");
    var fd = new FormData(); fd.append("file", new Blob([JSON.stringify(exportObj())], { type: "application/json" }), slug(st.title) + ".labeltpl.json");
    fetch(root.dataset.upload, { method: "POST", body: fd, headers: { Accept: "application/json" } })
      .then(function (r) { return r.json(); }).then(function (res) {
        if (res.ok) { window.location.href = res.url; } else { showError(res.error); window.scrollTo(0, 0); }
      }).catch(function () { showError("Could not reach the label station."); });
  });
  $("d-open-btn").addEventListener("click", function () { $("d-open").click(); });
  $("d-open").addEventListener("change", function () {
    var f = $("d-open").files[0]; if (!f) { return; }
    var rd = new FileReader();
    rd.onload = function () {
      try { loadObj(JSON.parse(rd.result)); showError(""); refreshAll(); } catch (e) { showError(e.message || "Could not read that file."); }
    };
    rd.readAsText(f); $("d-open").value = "";
  });
  $("d-new").addEventListener("click", function () {
    if (window.confirm("Start a new design? Unsaved changes are lost.")) { st = fresh(); sel = 0; refreshAll(); }
  });

  function refreshAll() { syncSettings(); renderFields(); renderChips(); renderElements(); fillProps(); draw(); refreshPreview(); }
  function loadStart() {
    loadObj(JSON.parse(JSON.stringify(start.file)));
    if (!/\(adjusted\)$/.test(st.title)) { st.title = (st.title + " (adjusted)").slice(0, 60); }
  }
  try {
    var saved = localStorage.getItem(KEY);
    if (saved) { loadObj(JSON.parse(saved)); } else if (start) { loadStart(); }
  } catch (e) { st = fresh(); sel = 0; if (start) { try { loadStart(); } catch (e2) { st = fresh(); sel = 0; } } }
  if (start && $("d-reset")) {
    $("d-reset").addEventListener("click", function () {
      if (!window.confirm("Throw away your changes and start again from the " + (start.standard ? "standard" : "loaded") + " label?")) { return; }
      try { localStorage.removeItem(KEY); } catch (e) {}
      loadStart(); refreshAll(); showError("");
    });
  }
  window.addEventListener("resize", draw);
  refreshAll();
})();
