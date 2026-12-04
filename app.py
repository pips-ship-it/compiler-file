"""FileKit server: serves the page and does full-quality conversions (LibreOffice, Ghostscript, pdf2docx)."""
import os, pathlib, shutil, subprocess, tempfile, threading, time
from flask import Flask, request, jsonify, send_file, send_from_directory

HERE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 1024 ** 3                    # 1 GB per upload

def auto_jobs():
    """Parallel conversions this machine can handle: ~1.5 GB RAM per job, never more than CPU cores."""
    mem = 2.0
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):  # container limit first
        try:
            v = open(p).read().strip()
            if v.isdigit() and int(v) < 1 << 50: mem = int(v) / 1024 ** 3; break
        except Exception: pass
    else:
        try: mem = int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1]) / 1024 ** 2
        except Exception: pass
    return max(1, min(os.cpu_count() or 1, int(mem // 1.5)))

MAX_JOBS = int(os.environ.get("MAX_JOBS") or auto_jobs())       # converting at the same time
MAX_QUEUE = int(os.environ.get("MAX_QUEUE", "20"))              # more than this waiting -> "try again soon"
QUEUE_WAIT = int(os.environ.get("QUEUE_WAIT", "300"))           # seconds a job may wait for its turn
PER_IP = int(os.environ.get("PER_IP", "2"))                     # jobs (running + waiting) per visitor
TIMEOUT = int(os.environ.get("JOB_TIMEOUT", "900"))             # seconds per conversion
JOBS = threading.BoundedSemaphore(MAX_JOBS)
LOCK = threading.Lock(); STATE = {"waiting": 0, "running": 0}; IPS = {}
GS = {"1,.5": "/screen", "1.4,.65": "/ebook", "2,.8": "/printer"}
TOOLS = {  # tool: (allowed input extensions, output extension)
    "word2pdf": ({"docx", "doc", "odt", "rtf"}, "pdf"), "excel2pdf": ({"xlsx", "xls", "csv", "ods"}, "pdf"),
    "ppt2pdf": ({"pptx", "ppt", "odp"}, "pdf"), "pdf2word": ({"pdf"}, "docx"), "compress": ({"pdf"}, "pdf"),
}

def janitor():  # removes temp folders left behind by a crash or restart
    while True:
        time.sleep(600)
        for d in os.listdir(tempfile.gettempdir()):
            p = os.path.join(tempfile.gettempdir(), d)
            if d.startswith("fk-") and time.time() - os.path.getmtime(p) > 3600: shutil.rmtree(p, ignore_errors=True)
threading.Thread(target=janitor, daemon=True).start()

def find(names, extra=()):
    for n in names:
        if shutil.which(n): return shutil.which(n)
    return next((p for p in extra if os.path.exists(p)), None)
SOFFICE = find(["soffice", "libreoffice"], [r"C:\Program Files\LibreOffice\program\soffice.exe",
          r"C:\Program Files (x86)\LibreOffice\program\soffice.exe", "/Applications/LibreOffice.app/Contents/MacOS/soffice"])
GSBIN = find(["gs", "gswin64c", "gswin32c"])

def run(cmd): return subprocess.run(cmd, capture_output=True, timeout=TIMEOUT).returncode == 0

def soffice(src, work, out_ext, infilter=None):
    if not SOFFICE: return None
    cmd = [SOFFICE, "--headless", "--norestore", "-env:UserInstallation=" + pathlib.Path(work, "lo").as_uri()]
    if infilter: cmd.append("--infilter=" + infilter)
    run(cmd + ["--convert-to", out_ext, "--outdir", work + "/out", src])
    out = os.path.join(work, "out", "input." + out_ext.split(":")[0])
    return out if os.path.exists(out) else None

@app.get("/")
def index(): return send_from_directory(HERE, "index.html")

@app.get("/api/health")
def health(): return jsonify(ok=True, tools=list(TOOLS), max_jobs=MAX_JOBS, libreoffice=bool(SOFFICE), ghostscript=bool(GSBIN), **STATE)

@app.errorhandler(413)
def too_big(e): return jsonify(error="File is over the 1 GB free limit."), 413

@app.post("/api/<tool>")
def convert(tool):
    if tool not in TOOLS: return jsonify(error="Unknown tool."), 404
    f = request.files.get("file")
    if not f or not f.filename: return jsonify(error="No file received."), 400
    exts, out_ext = TOOLS[tool]
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in exts: return jsonify(error="Unsupported file type: ." + ext), 400
    ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr)
    with LOCK:
        if IPS.get(ip, 0) >= PER_IP: return jsonify(error="You already have files being converted. Please wait for them to finish."), 429
        if STATE["waiting"] >= MAX_QUEUE: return jsonify(error="We're very busy right now. Please try again in a few minutes."), 503
        IPS[ip] = IPS.get(ip, 0) + 1; STATE["waiting"] += 1
    got = False; work = None
    try:
        got = JOBS.acquire(timeout=QUEUE_WAIT)           # wait in line instead of being turned away
        with LOCK: STATE["waiting"] -= 1; STATE["running"] += got
        if not got: return jsonify(error="Still busy after waiting. Please try again in a few minutes."), 503
        work = tempfile.mkdtemp(prefix="fk-"); os.makedirs(work + "/out")
        src = os.path.join(work, "input." + ext); f.save(src); out = None
        if tool == "compress":
            o = work + "/out/input.pdf"
            if GSBIN and run([GSBIN, "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5", "-dNOPAUSE", "-dQUIET", "-dBATCH",
                    "-dPDFSETTINGS=" + GS.get(request.form.get("level"), "/ebook"), "-sOutputFile=" + o, src]) and os.path.exists(o):
                out = o
                if os.path.getsize(o) >= os.path.getsize(src):
                    return jsonify(error="This PDF is already well optimized \u2014 compressing it would make it larger."), 422
        elif tool == "pdf2word":
            out = work + "/out/input.docx"
            try:  # best quality: real paragraphs and tables
                from pdf2docx import Converter
                cv = Converter(src); cv.convert(out); cv.close()
            except ImportError:  # fallback: LibreOffice (text ends up in frames)
                out = soffice(src, work, "docx:MS Word 2007 XML", "writer_pdf_import")
            except Exception: out = None
        else: out = soffice(src, work, "pdf")
        if not out or not os.path.exists(out): return jsonify(error="Conversion failed. The file may be damaged or password-protected."), 422
        base = os.path.splitext(os.path.basename(f.filename))[0] or "file"
        name = base + ("-compressed" if tool == "compress" else "") + "." + out_ext
        fh = open(out, "rb")                              # stays readable after the temp folder is deleted below
        mt = "application/pdf" if out_ext == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return send_file(fh, mimetype=mt, as_attachment=True, download_name=name)
    except subprocess.TimeoutExpired: return jsonify(error="Conversion timed out."), 504
    finally:
        if work: shutil.rmtree(work, ignore_errors=True)
        if got: JOBS.release()
        with LOCK:
            STATE["running"] -= got
            IPS[ip] -= 1
            if IPS[ip] <= 0: IPS.pop(ip, None)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), threaded=True)
