// Printer status chip (every page) and live preview (form page). The preview image is
// rendered by the Pi with the same engine that prints, so what you see is what you get.
(function () {
  "use strict";

  var chip = document.getElementById("printer-chip");
  if (chip) {
    fetch("/api/status").then(function (r) { return r.json(); }).then(function (s) {
      var text = "Printer: ", cls = "chip";
      if (!s.ok) { text += "blocked"; cls += " bad"; }
      else if (s.printer === "ready") { text += "ready"; cls += " ok"; }
      else if (s.printer === "mock") { text += "test mode"; }
      else { text += "not found"; cls += " bad"; }
      chip.textContent = text; chip.className = cls; chip.hidden = false;
    }).catch(function () {});
  }

  var form = document.getElementById("label-form");
  if (!form) { return; }
  var img = document.getElementById("preview-img");
  var empty = document.getElementById("preview-empty");
  var msgs = document.getElementById("messages");
  var btn = document.getElementById("print-btn");
  var timer = null, seq = 0;

  function values() {
    var v = {};
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name && el.name !== "copies") { v[el.name] = el.value; }
    });
    return v;
  }

  function addMsg(cls, text) {
    var li = document.createElement("li");
    li.className = cls; li.textContent = text; msgs.appendChild(li);
  }

  function render(res) {
    msgs.textContent = "";
    if (res.ok) {
      img.src = res.image; img.hidden = false; empty.hidden = true;
      img.classList.remove("fresh"); void img.offsetWidth; img.classList.add("fresh");
      res.warnings.forEach(function (w) { addMsg("warn", w); });
      res.notes.forEach(function (n) { addMsg("note", n); });
      btn.disabled = false;
    } else {
      btn.disabled = true;
      if (res.incomplete) { img.hidden = true; empty.hidden = false; empty.textContent = res.error; }
      else { addMsg("err", res.error); }
    }
  }

  function refresh() {
    var mine = ++seq;
    fetch(form.dataset.preview, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values: values() })
    }).then(function (r) { return r.json(); }).then(function (res) {
      if (mine === seq) { render(res); }
    }).catch(function () {
      if (mine === seq) { msgs.textContent = ""; addMsg("err", "Preview unavailable (lost connection to the label station)."); }
    });
  }

  form.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(refresh, 250); });

  // Enter moves to the next field instead of submitting, so a stray Enter never prints.
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || e.target.tagName !== "INPUT") { return; }
    e.preventDefault();
    var inputs = Array.prototype.filter.call(form.elements, function (el) { return el.tagName === "INPUT"; });
    var next = inputs[inputs.indexOf(e.target) + 1];
    if (next) { next.focus(); } else { e.target.blur(); }
  });

  form.addEventListener("submit", function () { btn.disabled = true; btn.textContent = "Sending…"; });
  // pageshow also fires on first load, and when the browser restores the page via Back.
  window.addEventListener("pageshow", function () { btn.textContent = "Print label"; refresh(); });
})();
