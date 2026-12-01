// Batch pages: row selection + preview (review page) and live progress (run page).
(function () {
  "use strict";

  // ---------------------------------------------------------------- review page
  var form = document.getElementById("batch-form");
  if (form) {
    var boxes = function () { return Array.prototype.slice.call(form.querySelectorAll('input[name="rows"]:not(:disabled)')); };
    var count = document.getElementById("sel-count");
    var est = document.getElementById("est");
    var copies = document.getElementById("copies");
    var printBtn = document.getElementById("print-all");
    var busyAtLoad = printBtn.disabled;
    var perLabel = parseFloat(form.dataset.perLabel) || 2;

    function update() {
      var n = boxes().filter(function (b) { return b.checked; }).length;
      var c = Math.max(1, parseInt(copies.value, 10) || 1);
      count.textContent = n;
      var secs = n * c * perLabel;
      est.textContent = secs < 90 ? Math.max(1, Math.round(secs)) + " sec" : Math.round(secs / 60) + " min";
      printBtn.disabled = busyAtLoad || n === 0;
      printBtn.textContent = n === 1 ? "Print 1 label" : "Print " + n + " labels";
    }

    form.addEventListener("change", update);
    form.addEventListener("input", update);
    form.addEventListener("click", function (e) {
      var sel = e.target.getAttribute && e.target.getAttribute("data-select");
      if (sel) {
        boxes().forEach(function (b) {
          var st = b.closest("tr").dataset.status;
          b.checked = sel === "all" || (sel === "clean" && (st === "ok" || st === "notes"));
        });
        update();
      }
      var row = e.target.getAttribute && e.target.getAttribute("data-row");
      if (row) {
        var img = document.getElementById("preview-img");
        img.src = form.dataset.previewUrl.replace(/\/0\.png$/, "/" + row + ".png");
        document.getElementById("preview-dialog").showModal();
      }
    });
    document.getElementById("only-problems").addEventListener("change", function (e) {
      Array.prototype.forEach.call(form.querySelectorAll("tbody tr"), function (tr) {
        tr.hidden = e.target.checked && (tr.dataset.status === "ok");
      });
    });
    form.addEventListener("submit", function () { printBtn.disabled = true; printBtn.textContent = "Starting…"; });
    update();
  }

  // ---------------------------------------------------------------- run page
  var run = document.getElementById("run");
  if (run) {
    var banner = document.getElementById("state-banner");
    var bar = document.getElementById("bar");
    var printed = document.getElementById("printed");
    var current = document.getElementById("current");
    var cancel = document.getElementById("cancel");
    var resume = document.getElementById("resume-form");
    var problems = document.getElementById("problems");
    var list = document.getElementById("problem-list");
    var timer = null;

    function setBanner(cls, html) { banner.className = "banner " + cls; banner.innerHTML = html; }
    function esc(s) { var d = document.createElement("div"); d.textContent = s; return d.innerHTML; }

    function render(s) {
      bar.max = s.total; bar.value = s.printed; printed.textContent = s.printed;
      current.textContent = s.current ? "· now: " + s.current : "";
      var active = s.state === "queued" || s.state === "running";
      cancel.hidden = !active; resume.hidden = !s.resumable;
      if (active) { setBanner("info", "Printing… keep this page open, or come back to it."); }
      else if (s.state === "done" && !s.failed.length && !s.error) { setBanner("ok", "<strong>Done.</strong> All " + s.printed + " labels were sent and finished printing."); }
      else if (s.state === "done") { setBanner("warn", "<strong>Finished with problems.</strong> " + s.printed + " printed. See below."); }
      else if (s.state === "cancelled") { setBanner("warn", "<strong>Stopped.</strong> " + s.printed + " printed, " + s.remaining.length + " not printed."); }
      else { setBanner("error", "<strong>Stopped at row " + (s.remaining[0] || "?") + ".</strong> " + esc(s.error || "Unknown error") + " " + s.printed + " printed so far."); }
      list.textContent = "";
      s.failed.forEach(function (f) {
        var li = document.createElement("li"); li.className = "err";
        li.textContent = "Row " + f.n + " (" + f.label + ") was skipped: " + f.message; list.appendChild(li);
      });
      if (s.error && s.state === "done") {
        var li2 = document.createElement("li"); li2.className = "warn"; li2.textContent = s.error; list.appendChild(li2);
      }
      problems.hidden = list.children.length === 0;
      return active;
    }

    function poll() {
      fetch(run.dataset.statusUrl).then(function (r) { return r.json(); }).then(function (s) {
        if (render(s)) { timer = setTimeout(poll, 1000); }
      }).catch(function () {
        setBanner("warn", "Lost contact with the label station. Retrying…"); timer = setTimeout(poll, 2000);
      });
    }

    cancel.addEventListener("click", function () {
      cancel.disabled = true; cancel.textContent = "Stopping…";
      fetch(run.dataset.cancelUrl, { method: "POST" });
    });
    poll();
  }
})();
