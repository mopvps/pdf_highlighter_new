"""
PDF Style Highlighter - Flask edition (instant, no-reload toggling).

Flow:
  1. Upload a PDF -> fonts used in it are listed in the left sidebar,
     each with Bold / Italic checkboxes (pre-checked using a name
     guess, but fully overridable).
  2. The PDF itself is NEVER re-highlighted for preview. Instead each
     page is rendered once as a plain PNG, and every text span's
     position/font is sent to the browser as JSON. The browser draws
     colored overlay <div>s on top of the images. Toggling a checkbox
     just flips a CSS rule client-side -> instant, no network call,
     no reload.
  3. "Download highlighted PDF" bakes the current checkbox + toggle
     state into a real PDF (with real highlight annotations) on the
     server, once, via a single POST so there's no race with /set_style.

Nothing is kept on disk longer than needed: a new upload wipes that
session's old files first, a downloaded PDF is deleted right after it's
sent, /end_session wipes a session's files on "upload a different PDF"
or tab close, idle sessions are swept out after 15 minutes, and
uploads/output/pages_cache are wiped clean at startup.
"""
import os
import time
import uuid
import shutil
import fitz
from flask import Flask, render_template, request, jsonify, send_file, session, redirect, Response

from pdf_processor import (
    extract_fonts, build_page_data, render_page_png, highlight_pdf,
    load_entities, TOGGLE_KEYS, DEFAULT_TOGGLES,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
PAGES_DIR = os.path.join(BASE_DIR, "pages_cache")

APP_VERSION = "2.0"
APP_DESCRIPTION = "Last Updated 05-Dec'26"

IDLE_TIMEOUT_SECONDS = 15 * 60


def _wipe_dir(path):
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)


# Nothing should ever be left over from a previous run.
for _d in (UPLOAD_DIR, OUTPUT_DIR, PAGES_DIR):
    _wipe_dir(_d)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24).hex()
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
FLASK_DEBUG = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")

ENTITY_MAP = load_entities()
DOCS = {}  # sid -> state dict


def _sid():
    if "sid" not in session:
        session["sid"] = uuid.uuid4().hex
    return session["sid"]


def _remove_file(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _cleanup_sid(sid):
    """Single shared teardown: removes every on-disk trace of a session
    and drops its in-memory state. Safe to call even if nothing exists."""
    _remove_file(os.path.join(UPLOAD_DIR, f"{sid}.pdf"))
    _remove_file(os.path.join(OUTPUT_DIR, f"{sid}.pdf"))
    shutil.rmtree(os.path.join(PAGES_DIR, sid), ignore_errors=True)
    DOCS.pop(sid, None)


def _sweep_idle_sessions():
    now = time.time()
    stale = [sid for sid, state in DOCS.items()
             if now - state.get("last_access", now) > IDLE_TIMEOUT_SECONDS]
    for sid in stale:
        _cleanup_sid(sid)


def _touch(doc_state):
    doc_state["last_access"] = time.time()


@app.before_request
def _idle_sweep():
    _sweep_idle_sessions()


@app.route("/")
def index():
    return render_template("index.html", version=APP_VERSION, description=APP_DESCRIPTION)


@app.errorhandler(413)
def too_large(e):
    return jsonify({"error": "File is too large (max 200 MB)."}), 413


@app.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("pdf")
    if not f or not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Please choose a PDF file."}), 400

    sid = _sid()
    _cleanup_sid(sid)  # wipe any previous upload/output/pages for this sid first

    original_name = os.path.splitext(f.filename)[0]
    input_path = os.path.join(UPLOAD_DIR, f"{sid}.pdf")
    f.save(input_path)

    doc = None
    try:
        try:
            doc = fitz.open(input_path)
        except Exception:
            return jsonify({"error": "Could not open this file as a PDF."}), 400

        if doc.needs_pass:
            return jsonify({"error": "Encrypted/password-protected PDFs are not supported."}), 400
        if doc.page_count == 0:
            return jsonify({"error": "This PDF has no pages."}), 400

        fonts = extract_fonts(doc)
        font_styles = {name: {"bold": v["bold"], "italic": v["italic"]} for name, v in fonts.items()}
        page_data = build_page_data(doc, ENTITY_MAP)

        page_dir = os.path.join(PAGES_DIR, sid)
        os.makedirs(page_dir, exist_ok=True)
        for i in range(len(doc)):
            render_page_png(doc, i, os.path.join(page_dir, f"{i}.png"))

        doc_id = uuid.uuid4().hex

        DOCS[sid] = {
            "input_path": input_path,
            "original_name": original_name,
            "fonts": fonts,
            "font_styles": font_styles,
            "toggles": dict(DEFAULT_TOGGLES),
            "page_data": page_data,
            "page_dir": page_dir,
            "num_pages": len(page_data),
            "doc_id": doc_id,
            "last_access": time.time(),
        }
    except Exception:
        _cleanup_sid(sid)
        return jsonify({"error": "Failed to process this PDF."}), 400
    finally:
        if doc is not None:
            doc.close()

    return jsonify({"ok": True})


@app.route("/editor")
def editor():
    sid = _sid()
    if sid not in DOCS:
        return redirect("/")
    return render_template("editor.html")


@app.route("/document_data")
def document_data():
    sid = _sid()
    doc_state = DOCS.get(sid)
    if not doc_state:
        return jsonify({"error": "No document uploaded yet. Please upload a PDF again."}), 400
    _touch(doc_state)

    fonts_out = []
    for name, info in sorted(doc_state["fonts"].items(), key=lambda x: -x[1]["count"]):
        style = doc_state["font_styles"].get(name, {"bold": False, "italic": False})
        fonts_out.append({
            "name": name,
            "count": info["count"],
            "bold": style["bold"],
            "italic": style["italic"],
        })

    return jsonify({
        "filename": doc_state["original_name"],
        "fonts": fonts_out,
        "pages": doc_state["page_data"],
        "num_pages": doc_state["num_pages"],
        "doc_id": doc_state["doc_id"],
        "toggles": doc_state["toggles"],
    })


@app.route("/page_image/<int:idx>")
def page_image(idx):
    sid = _sid()
    doc_state = DOCS.get(sid)
    if not doc_state:
        return "No document", 404
    _touch(doc_state)
    path = os.path.join(doc_state["page_dir"], f"{idx}.png")
    if not os.path.exists(path):
        return "Not found", 404
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/set_style", methods=["POST"])
def set_style():
    """Persists the checkbox state server-side (harmless, kept for
    backward compat). Download no longer relies on this."""
    sid = _sid()
    doc_state = DOCS.get(sid)
    if not doc_state:
        return jsonify({"error": "No document uploaded yet."}), 400
    _touch(doc_state)

    data = request.get_json(force=True, silent=True) or {}
    font_name = data.get("font")
    style_key = data.get("style")
    value = bool(data.get("value"))

    if font_name not in doc_state["font_styles"] or style_key not in ("bold", "italic"):
        return jsonify({"error": "Invalid font or style."}), 400

    doc_state["font_styles"][font_name][style_key] = value
    return jsonify({"ok": True})


@app.route("/clear_all_styles", methods=["POST"])
def clear_all_styles():
    sid = _sid()
    doc_state = DOCS.get(sid)
    if not doc_state:
        return jsonify({"error": "No document uploaded yet."}), 400

    for name in doc_state["font_styles"]:
        doc_state["font_styles"][name] = {"bold": False, "italic": False}
    return jsonify({"ok": True})


@app.route("/end_session", methods=["POST"])
def end_session():
    """Called via navigator.sendBeacon when the user leaves the editor
    (new upload link, or the tab/page unloading) so nothing lingers."""
    sid = _sid()
    _cleanup_sid(sid)
    return jsonify({"ok": True})


def _validate_font_styles(doc_state, raw):
    if not isinstance(raw, dict):
        return None
    out = {}
    for name, val in raw.items():
        if name not in doc_state["font_styles"] or not isinstance(val, dict):
            return None
        bold = val.get("bold", False)
        italic = val.get("italic", False)
        if not isinstance(bold, bool) or not isinstance(italic, bool):
            return None
        out[name] = {"bold": bold, "italic": italic}
    # fonts not present in the payload keep their current value
    merged = dict(doc_state["font_styles"])
    merged.update(out)
    return merged


def _validate_toggles(raw):
    if not isinstance(raw, dict):
        return dict(DEFAULT_TOGGLES)
    out = dict(DEFAULT_TOGGLES)
    for key, val in raw.items():
        if key not in TOGGLE_KEYS or not isinstance(val, bool):
            continue
        out[key] = val
    return out


@app.route("/download", methods=["POST"])
def download():
    sid = _sid()
    doc_state = DOCS.get(sid)
    if not doc_state:
        return jsonify({"error": "No document uploaded yet. Please upload a PDF again."}), 404
    _touch(doc_state)

    data = request.get_json(force=True, silent=True) or {}
    font_styles = _validate_font_styles(doc_state, data.get("font_styles", {}))
    if font_styles is None:
        return jsonify({"error": "Invalid font_styles payload."}), 400
    toggles = _validate_toggles(data.get("toggles", {}))

    doc_state["font_styles"] = font_styles
    doc_state["toggles"] = toggles

    output_path = os.path.join(OUTPUT_DIR, f"{sid}.pdf")
    try:
        highlight_pdf(doc_state["input_path"], output_path, font_styles, ENTITY_MAP, toggles)
    except Exception:
        return jsonify({"error": "Failed to generate the highlighted PDF."}), 500

    name = f"{doc_state['original_name']}_highlighted.pdf"
    try:
        with open(output_path, "rb") as fh:
            pdf_bytes = fh.read()
    finally:
        _remove_file(output_path)

    resp = Response(pdf_bytes, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


if __name__ == "__main__":
    app.run(debug=FLASK_DEBUG, host="127.0.0.1", port=5000)
