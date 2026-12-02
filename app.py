"""Label Station web app.

Server-rendered Flask, no external assets (the Pi is offline). All layout happens in
the TSPL2 engine on the Pi; the browser only shows the PNG the engine renders, so the
preview is exactly what prints.

Environment:
  LABELSTATION_CONFIG  path to config.yaml (default: next to this file)
  MOCK=1               never touch the printer; write .prn/.png to writable_dir instead
  PORT / HOST          listen address (default 8080 on 0.0.0.0; the service uses 80)
"""
from __future__ import annotations

import base64
import csv
import io
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlencode, urlparse
from werkzeug.exceptions import HTTPException

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_file, url_for

import batch
import custom_templates
import printer
import sheets
from config import Config, ConfigError, load_config, resolve_path
from custom_templates import TemplateFileError
from logo_tool import LogoError
from preview import render_preview
from standard_templates import SOURCES as STANDARD_SOURCES, TEMPLATES
from templates_def import Template
from textraster import FontError
from tspl import Job, LayoutError, TemplateError, build_job, effective_cfg

HERE = Path(__file__).resolve().parent
CONFIG_PATH = os.environ.get("LABELSTATION_CONFIG", str(HERE / "config.yaml"))
MOCK = os.environ.get("MOCK", "").lower() not in ("", "0", "false", "no")
MAX_FIELD_LEN = 120
MAX_COPIES = 50
MAX_RESULTS = 50

# Everything a user can fix or should be told about; anything else is a real bug (500).
USER_ERRORS = (ConfigError, TemplateError, LayoutError, FontError, LogoError, TemplateFileError)
MAX_REVIEWS = 5
MAX_CUSTOM = 12

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = max(sheets.MAX_BYTES, custom_templates.MAX_FILE_BYTES) + 64 * 1024  # a spreadsheet / template upload
app.config["MAX_FORM_PARTS"] = 5000                                  # one checkbox per sheet row
_print_lock = threading.Lock()          # one job at a time on the printer
_results: "OrderedDict[str, dict]" = OrderedDict()   # token -> outcome, for the done page
_reviews: "OrderedDict[str, batch.Review]" = OrderedDict()   # uploaded sheets, in memory only
_custom: "OrderedDict[str, Template]" = OrderedDict()   # uploaded custom label templates, in memory only
_custom_src: dict[str, dict] = {}       # the template file each custom label came from (for "Adjust layout")
_runs: dict[str, batch.BatchRun] = {}
_runs_lock = threading.Lock()


def load_cfg() -> tuple[Config | None, str | None]:
    """Config is re-read on every request, so editing config.yaml needs no restart.
    Returns (config, error); a config that cannot print yields (None, message)."""
    try:
        cfg = load_config(CONFIG_PATH)
        cfg.ensure_printable()
        return cfg, None
    except (ConfigError, OSError) as exc:
        return None, str(exc)


@app.context_processor
def inject_banners() -> dict:
    cfg, err = load_cfg()
    return {
        "config_error": err,
        "footer_credit": cfg.footer_credit if cfg else "",
        "config_warnings": cfg.warnings() if cfg else [],
        "mock_mode": MOCK,
        "templates": TEMPLATES,
        "custom_templates": _custom,
    }


@app.before_request
def same_origin_only() -> None:
    """Refuse cross-site POSTs (another web page making a phone print labels)."""
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc != request.host:
            abort(403)


_HEADINGS = {403: "Not allowed", 404: "Not found", 405: "Not allowed", 413: "File too large",
             422: "Could not use that"}


def _error_response(code: int, message: str):
    """Friendly page (or JSON for scripts) instead of the bare server error text."""
    wants_json = request.path.startswith("/api/") or request.headers.get("Accept", "").startswith("application/json")
    if wants_json:
        return jsonify(ok=False, error=message), code
    try:
        return render_template("error.html", heading=_HEADINGS.get(code, "Something went wrong"), message=message), code
    except Exception:       # e.g. a malformed Host header breaks url_for; an error page must never fail itself
        return Response(message, status=code, mimetype="text/plain")


@app.errorhandler(HTTPException)
def http_error(exc: HTTPException):
    code = exc.code or 500
    if code == 413:
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return _error_response(413, f"That file is too large (the limit is about {mb} MB).")
    return _error_response(code, exc.description or "Something went wrong.")


@app.errorhandler(Exception)
def unexpected_error(exc: Exception):
    app.logger.exception("Unhandled error on %s %s", request.method, request.path)
    return _error_response(500, "The label station hit an unexpected problem. If a label was being "
                                "printed it may or may not have printed; check the printer before trying again.")


def json_body() -> dict:
    """The request's JSON object, or {} if it is missing, malformed, absurdly nested or not an object."""
    try:
        data = request.get_json(silent=True)
    except RecursionError:
        return {}
    return data if isinstance(data, dict) else {}


@app.after_request
def security_headers(resp: Response) -> Response:
    """The page prints on a real printer: refuse framing (clickjacked Print buttons) and any script
    that is not our own file. Everything the pages use is same-origin, data: images or inline styles."""
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")   # "no-referrer" makes browsers send Origin: null on form posts
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                            "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
                            "form-action 'self'; base-uri 'self'; frame-ancestors 'none'")
    return resp


def find_template(name: str) -> Template | None:
    return TEMPLATES.get(name) or _custom.get(name)


def get_template(name: str) -> Template:
    tpl = find_template(name)
    if tpl is None:
        abort(404, description="That label template is not loaded (custom templates are forgotten "
                               "when the station restarts). Upload the template file again.")
    return tpl


def register_custom(tpl: Template, source: dict) -> None:
    _custom[tpl.name] = tpl
    _custom_src[tpl.name] = source
    _custom.move_to_end(tpl.name)
    while len(_custom) > MAX_CUSTOM:
        _custom_src.pop(_custom.popitem(last=False)[0], None)


def clean_values(tpl: Template, raw: dict) -> dict[str, str]:
    """Trim, collapse whitespace, cap length. Unknown keys are ignored (browser extras)."""
    values: dict[str, str] = {}
    for f in tpl.fields:
        v = re.sub(r"\s+", " ", str(raw.get(f.name, "") or "")).strip()
        if len(v) > MAX_FIELD_LEN:
            raise TemplateError(f"{f.label} is too long (max {MAX_FIELD_LEN} characters)")
        values[f.name] = v
    return values


def parse_copies(raw) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise TemplateError("Number of labels must be a whole number") from None
    if not 1 <= n <= MAX_COPIES:
        raise TemplateError(f"Number of labels must be between 1 and {MAX_COPIES}")
    return n


def png_data_url(job: Job, cfg: Config) -> str:
    buf = io.BytesIO()
    render_preview(job, cfg).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def missing_required(tpl: Template, values: dict[str, str]) -> list[str]:
    return [f.label for f in tpl.fields if f.required and not values[f.name]]


# ------------------------------------------------------------------ pages
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/label/<name>")
def form(name: str):
    tpl = get_template(name)
    prefill = {f.name: request.args.get(f.name, "")[:MAX_FIELD_LEN] for f in tpl.fields}
    copies = request.args.get("copies", "1")
    return render_template("form.html", tpl=tpl, prefill=prefill, copies=copies,
                           max_len=MAX_FIELD_LEN, max_copies=MAX_COPIES)


@app.post("/api/preview/<name>")
def api_preview(name: str):
    """Render the label (no printing). Always 200 with {ok, ...}; errors are user text."""
    tpl = get_template(name)
    data = json_body()
    try:
        cfg, err = load_cfg()
        if err or cfg is None:
            raise ConfigError(err or "config invalid")
        values = clean_values(tpl, data.get("values") if isinstance(data.get("values"), dict) else {})
        missing = missing_required(tpl, values)
        if missing:
            return jsonify(ok=False, incomplete=True, error="Fill in: " + ", ".join(missing),
                           warnings=[], notes=[])
        job = build_job(tpl, values, cfg)
        return jsonify(ok=True, image=png_data_url(job, cfg), warnings=job.warnings,
                       notes=job.notes)
    except USER_ERRORS as exc:
        return jsonify(ok=False, error=str(exc), warnings=[], notes=[])


@app.post("/print/<name>")
def do_print(name: str):
    tpl = get_template(name)
    values: dict[str, str] = {}
    try:
        values = clean_values(tpl, request.form)
        copies = parse_copies(request.form.get("copies", "1"))
        cfg, err = load_cfg()
        if err or cfg is None:
            raise ConfigError(err or "config invalid")
        job = build_job(tpl, values, cfg, copies=copies)
        stem = f"{tpl.name}-{time.strftime('%Y%m%d-%H%M%S')}"
        with _print_lock:
            if MOCK:
                printer.mock(job, cfg, cfg.writable_dir, stem)
                via = "mock (files written, nothing printed)"
            else:
                via = printer.send(job, cfg)
        token = secrets.token_urlsafe(8)
        _results[token] = {
            "template": tpl.name, "title": tpl.title, "entered": values, "copies": copies,
            "image": png_data_url(job, cfg), "warnings": job.warnings, "notes": job.notes,
            "via": via,
        }
        while len(_results) > MAX_RESULTS:
            _results.popitem(last=False)
        return redirect(url_for("done", token=token), code=303)
    except (*USER_ERRORS, printer.PrinterError) as exc:
        return render_template(
            "form.html", tpl=tpl, prefill=values or {f.name: "" for f in tpl.fields},
            copies=request.form.get("copies", "1"), max_len=MAX_FIELD_LEN, max_copies=MAX_COPIES,
            print_error=str(exc), printer_failure=isinstance(exc, printer.PrinterError)), 422


@app.get("/done/<token>")
def done(token: str):
    result = _results.get(token)
    if result is None:
        return redirect(url_for("index"))
    # Built with urlencode, not url_for(**entered): a custom field may be called "name", which
    # url_for would take as the template name.
    again = url_for("form", name=result["template"]) + "?" + urlencode({"copies": result["copies"], **result["entered"]})
    return render_template("done.html", r=result, tpl=get_template(result["template"]), again_url=again)


# ------------------------------------------------------------------ custom labels
@app.get("/designer")
def designer():
    """The Label Designer. `?template=<name>` opens a standard or loaded label's own design to adjust."""
    start = None
    if "template" in request.args:
        name = request.args["template"]
        source = STANDARD_SOURCES.get(name) or _custom_src.get(name)
        if source is None:
            abort(404, description="That label is not loaded (custom labels are forgotten when the station "
                                   "restarts). Open the Designer from a label that is on the home page.")
        start = {"name": name, "title": find_template(name).title, "standard": name in STANDARD_SOURCES, "file": source}
    return render_template("designer.html", start=start, max_len=MAX_FIELD_LEN,
                           font_choices=[(k, v[0]) for k, v in custom_templates.FONTS.items()], max_fields=custom_templates.MAX_FIELDS,
                           max_elements=custom_templates.MAX_ELEMENTS,
                           w_range=(custom_templates.MIN_W_MM, custom_templates.MAX_W_MM),
                           h_range=(custom_templates.MIN_H_MM, custom_templates.MAX_H_MM))


@app.get("/fonts/<key>.ttf")
def font_file(key: str):
    """The bundled fonts, so the designer's canvas draws with the very font that prints."""
    choice = custom_templates.FONTS.get(key)
    if choice is None:
        abort(404)
    cfg, _ = load_cfg()
    path = choice[1] or (cfg.ttf_font_path if cfg else "assets/fonts/LiberationSans-Bold.ttf")
    return send_file(resolve_path(path), mimetype="font/ttf", max_age=86400)


@app.post("/api/designer/preview")
def api_designer_preview():
    """Render a draft template with the real engine (nothing is stored or printed)."""
    data = json_body()
    try:
        tpl = custom_templates.parse_template(data.get("template"))
        cfg, err = load_cfg()
        if err or cfg is None:
            raise ConfigError(err or "config invalid")
        raw = data.get("values") if isinstance(data.get("values"), dict) else {}
        values = clean_values(tpl, {f.name: raw.get(f.name) or f.label for f in tpl.fields})
        job = build_job(tpl, values, cfg)
        return jsonify(ok=True, image=png_data_url(job, cfg), warnings=job.warnings, notes=job.notes)
    except USER_ERRORS as exc:
        return jsonify(ok=False, error=str(exc), warnings=[], notes=[])


@app.post("/custom/upload")
def custom_upload():
    """Load a template file saved on the engineer's own machine. Nothing is written to disk."""
    f = request.files.get("file")
    try:
        if f is None or not f.filename:
            raise TemplateFileError("Choose a label template file first")
        try:
            data = f.read(custom_templates.MAX_FILE_BYTES + 1)
        finally:
            f.close()
        source = custom_templates.decode_template(data)
        tpl = custom_templates.parse_template(source)
        cfg, err = load_cfg()
        if cfg is None:
            raise ConfigError(err or "config invalid")
        build_job(tpl, {x.name: x.label for x in tpl.fields}, cfg)   # must lay out with sample text
    except USER_ERRORS as exc:
        if request.headers.get("Accept", "").startswith("application/json"):
            return jsonify(ok=False, error=str(exc)), 422
        return render_template("index.html", upload_error=str(exc)), 422
    register_custom(tpl, source)
    target = url_for("form", name=tpl.name)
    if request.headers.get("Accept", "").startswith("application/json"):
        return jsonify(ok=True, url=target)
    return redirect(target, code=303)


@app.post("/custom/<name>/forget")
def custom_forget(name: str):
    _custom.pop(name, None)
    _custom_src.pop(name, None)
    return redirect(url_for("index"), code=303)


# ------------------------------------------------------------------ batch (spreadsheet) printing
def send_one(job: Job, cfg: Config) -> str:
    """Send one label job under the printer lock (shared with single-label prints)."""
    with _print_lock:
        if MOCK:
            printer.mock(job, cfg, cfg.writable_dir,
                         f"batch-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
            return "mock"
        return printer.send(job, cfg)


def wait_ready(cfg: Config) -> None:
    if not MOCK:
        printer.wait_until_ready(cfg)


def active_run() -> batch.BatchRun | None:
    with _runs_lock:
        return next((r for r in _runs.values() if r.active), None)


def get_review(token: str) -> batch.Review:
    review = _reviews.get(token)
    if review is None:
        abort(404, description="That upload has expired. Upload the file again.")
    return review


def store_review(review: batch.Review) -> None:
    _reviews[review.token] = review
    while len(_reviews) > MAX_REVIEWS:
        _reviews.popitem(last=False)


def mapping_summary(tpl: Template, mapping: sheets.Mapping) -> list[tuple[int, str, str]]:
    labels = {f.name: f.label for f in tpl.fields}
    return [(i + 1, labels.get(name, ""), name or "") for i, name in enumerate(mapping.columns)]


def csv_safe(value: str) -> str:
    """Stop Excel treating a report cell as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t") else value


@app.get("/batch/<name>")
def batch_upload(name: str):
    return render_template("batch_upload.html", tpl=get_template(name), max_kb=sheets.MAX_BYTES // 1024,
                           max_rows=sheets.MAX_ROWS, error=None)


@app.get("/batch/<name>/starter.<ext>")
def batch_starter(name: str, ext: str):
    tpl = get_template(name)
    if ext == "csv":
        body, mime = sheets.starter_csv(tpl), "text/csv"
    elif ext == "xlsx":
        body, mime = sheets.starter_xlsx(tpl), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        abort(404)
    return Response(body, mimetype=mime,
                    headers={"Content-Disposition": f'attachment; filename="{tpl.name}-labels-template.{ext}"'})


@app.post("/batch/<name>/upload")
def batch_do_upload(name: str):
    tpl = get_template(name)
    try:
        f = request.files.get("file")
        if f is None or not f.filename:
            raise sheets.SheetError("Choose a .xlsx or .csv file first")
        try:
            data = f.read(sheets.MAX_BYTES + 1)
        finally:
            f.close()
        header = request.form.get("header", "auto")
        raw = sheets.read_rows(f.filename, data)
        mapping = sheets.map_columns(tpl, raw, header)
        cfg, err = load_cfg()
        if cfg is None:
            raise ConfigError(err or "config invalid")
        review = batch.build_review(tpl, cfg, raw, mapping, os.path.basename(f.filename))
        if not review.rows:
            raise sheets.SheetError("No label rows found in that file")
        store_review(review)
        return redirect(url_for("batch_review", token=review.token), code=303)
    except (sheets.SheetError, *USER_ERRORS) as exc:
        return render_template("batch_upload.html", tpl=tpl, max_kb=sheets.MAX_BYTES // 1024,
                               max_rows=sheets.MAX_ROWS, error=str(exc)), 422


@app.get("/batch/review/<token>")
def batch_review(token: str):
    review = get_review(token)
    tpl = get_template(review.template)
    cfg, _ = load_cfg()
    per_label = (effective_cfg(tpl, cfg).height_in / cfg.speed + 1.0) if cfg else 2.0
    return render_template(
        "batch_review.html", rv=review, tpl=tpl, counts=review.counts(), PRINTABLE=batch.PRINTABLE,
        mapping=mapping_summary(tpl, review.mapping), max_copies=MAX_COPIES, per_label=per_label,
        busy=active_run() is not None, error=request.args.get("error"))


@app.post("/batch/review/<token>/remap")
def batch_remap(token: str):
    review = get_review(token)
    tpl = get_template(review.template)
    try:
        mapping = sheets.map_columns(tpl, review.raw_rows, request.form.get("header", "auto"))
        cfg, err = load_cfg()
        if cfg is None:
            raise ConfigError(err or "config invalid")
        new = batch.build_review(tpl, cfg, review.raw_rows, mapping, review.filename, token=token)
        _reviews[token] = new
    except (sheets.SheetError, *USER_ERRORS) as exc:
        return redirect(url_for("batch_review", token=token, error=str(exc)), code=303)
    return redirect(url_for("batch_review", token=token), code=303)


@app.get("/batch/review/<token>/row/<int:n>.png")
def batch_row_png(token: str, n: int):
    review = get_review(token)
    row = review.row(n)
    cfg, err = load_cfg()
    if row is None or cfg is None or row.status == batch.ERROR:
        abort(404)
    buf = io.BytesIO()
    render_preview(build_job(get_template(review.template), row.values, cfg), cfg).save(buf, format="PNG")
    return Response(buf.getvalue(), mimetype="image/png", headers={"Cache-Control": "no-store"})


@app.post("/batch/review/<token>/print")
def batch_print(token: str):
    review = get_review(token)
    tpl = get_template(review.template)
    try:
        copies = parse_copies(request.form.get("copies", "1"))
        wanted = {int(v) for v in request.form.getlist("rows") if v.isdigit()}
        chosen = [r for r in review.rows if r.n in wanted and r.status != batch.ERROR]
        if not chosen:
            raise TemplateError("Tick at least one label to print")
        if active_run() is not None:
            raise TemplateError("Another batch is still printing. Wait for it to finish or cancel it.")
        cfg, err = load_cfg()
        if cfg is None:
            raise ConfigError(err or "config invalid")
    except USER_ERRORS as exc:
        return redirect(url_for("batch_review", token=token, error=str(exc)), code=303)
    run = batch.BatchRun(review, tpl, chosen, copies, load_cfg, send_one, wait_ready)
    with _runs_lock:
        _runs[token] = run
    run.start()
    return redirect(url_for("batch_run", token=token), code=303)


@app.get("/batch/run/<token>")
def batch_run(token: str):
    review = get_review(token)
    run = _runs.get(token)
    if run is None:
        return redirect(url_for("batch_review", token=token))
    return render_template("batch_run.html", rv=review, tpl=get_template(review.template), snap=run.snapshot())


@app.get("/api/batch/<token>")
def api_batch(token: str):
    run = _runs.get(token)
    if run is None:
        abort(404)
    snap = run.snapshot()
    snap["resumable"] = snap["state"] in ("stopped", "cancelled") and bool(snap["remaining"])
    return jsonify(snap)


@app.post("/api/batch/<token>/cancel")
def api_batch_cancel(token: str):
    run = _runs.get(token)
    if run is None:
        abort(404)
    run.cancel()
    return jsonify(ok=True)


@app.post("/batch/run/<token>/resume")
def batch_resume(token: str):
    review = get_review(token)
    old = _runs.get(token)
    if old is None or old.active:
        return redirect(url_for("batch_run", token=token), code=303)
    pending = set(old.snapshot()["remaining"]) - review.printed
    rows = [r for r in review.rows if r.n in pending]
    if not rows or active_run() is not None:
        return redirect(url_for("batch_run", token=token), code=303)
    kept = [o for o in old.outcomes if o.status != "not-printed"]      # printed or failed rows are done
    run = batch.BatchRun(review, get_template(review.template), rows, old.copies, load_cfg, send_one, wait_ready,
                         prior=kept)
    with _runs_lock:
        _runs[token] = run
    run.start()
    return redirect(url_for("batch_run", token=token), code=303)


@app.get("/batch/run/<token>/report.csv")
def batch_report(token: str):
    review = get_review(token)
    run = _runs.get(token)
    tpl = get_template(review.template)
    done = {o.n: o for o in (run.outcomes if run else [])}
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Row", *[f.column or f.label for f in tpl.fields], "Result", "Details"])
    for r in review.rows:
        o = done.get(r.n)
        if o is not None:
            result, detail = {"printed": "Printed", "failed": "Failed", "not-printed": "Not printed"}[o.status], o.message
        elif r.status == batch.ERROR:
            result, detail = "Skipped (error)", "; ".join(r.errors)
        else:
            result, detail = "Not printed", "; ".join(r.warnings) if r.status == batch.DUP else ""
        w.writerow([r.n, *[csv_safe(r.values[f.name]) for f in tpl.fields], result, detail])
    return Response(b"\xef\xbb\xbf" + out.getvalue().encode("utf-8"), mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{tpl.name}-batch-report.csv"'})


@app.get("/api/status")
def status():
    cfg, err = load_cfg()
    if cfg is None:
        return jsonify(ok=False, config_error=err, printer="unknown")
    if MOCK:
        pr = "mock"
    elif os.path.exists(cfg.device_path):
        pr = "ready"
    else:
        pr = "not-found"
    return jsonify(ok=True, config_error=None, printer=pr, dpi_confirmed=cfg.dpi_confirmed,
                   width_in=cfg.width_in, height_in=cfg.height_in)


@app.get("/healthz")
def healthz():
    return "ok"


# Phones and laptops probe a well-known URL when they join a WiFi network. The access point
# resolves every name to this Pi, so answering those probes with a redirect makes the OS
# offer to open the label page ("Sign in to network") instead of just saying "no internet".
CAPTIVE_PROBES = (
    "generate_204", "gen_204",                       # Android / ChromeOS
    "hotspot-detect.html", "library/test/success.html",  # iOS / macOS
    "connecttest.txt", "ncsi.txt", "redirect",       # Windows
    "canonical.html", "success.txt",                 # Firefox / others
)


def _captive_redirect():
    return redirect(url_for("index"), code=302)


for _i, _path in enumerate(CAPTIVE_PROBES):
    app.add_url_rule(f"/{_path}", f"captive_probe_{_i}", _captive_redirect)


def main() -> None:
    host, port = os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080"))
    try:
        from waitress import serve
        serve(app, host=host, port=port, threads=4)
    except ImportError:
        app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
