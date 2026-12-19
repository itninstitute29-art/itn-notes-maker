#!/usr/bin/env python3
"""Automatic ITN notes pipeline.

For each chapter group (the same chapter in several streams counts once):
  1. find the official textbook chapter PDF (NCERT, ncert.nic.in) and give it to the AI model,
  2. the model writes the notes (HTML with SVG diagrams) in simple English,
  3. render with the ITN PDF design (make.py + render.js), upload, add to the app for every stream,
  4. translate once into Hindi and add it as the Hindi copy (English | हिंदी button in the app).
Hindi and Sanskrit chapters are written in their own language only.
School chapters are made only when the official NCERT chapter PDF is found (no guesswork).
Chapters that already have notes are not redone (except the REDO list). Failures go to errors.csv.

Environment:
  PIPELINE_TOKEN   (required) same value as the Supabase secret PIPELINE_TOKEN
  PROVIDER         gemini (default) | claude
  GEMINI_API_KEY, GEMINI_MODEL (default gemini-flash-latest)
  ANTHROPIC_API_KEY, CLAUDE_MODEL (default claude-haiku-5-5)
  SPREAD           how many subjects to cover (first empty chapter of each subject, taking turns between categories)
  REDO_FILE        optional file with chapter ids to make again (only notes made by this pipeline)
  SHARD, SHARDS    run several copies side by side (copy SHARD of SHARDS takes every SHARDS-th group)
  MAX_MINUTES      stop starting new chapters after this many minutes (default 300)
  DRY_RUN          1 = make PDFs but do not upload/register
"""
import base64, csv, json, os, re, ssl, subprocess, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
CACHE = OUT / "src"
FN = "https://pjebpvskiwdivbafxguq.supabase.co/functions/v1/notes-pipeline"
TOKEN = os.environ.get("PIPELINE_TOKEN", "")
PROVIDER = os.environ.get("PROVIDER", "gemini").strip().lower()
SPREAD = int(os.environ.get("SPREAD", "0") or 0)
MAX_MIN = float(os.environ.get("MAX_MINUTES", "300") or 300)
SHARD, SHARDS = int(os.environ.get("SHARD", "0") or 0), max(1, int(os.environ.get("SHARDS", "1") or 1))
DRY = os.environ.get("DRY_RUN", "") == "1"
START = time.time()
PROMPT = (HERE / "prompt.md").read_text()
TRANSLATE = (HERE / "translate.md").read_text()
BOOKS = json.loads((HERE / "ncert_books.json").read_text())
ICSE = json.loads((HERE / "icse_syllabus.json").read_text())  # official CISCE syllabus (page images on cdn.aglasem.com)
NCERT = "https://ncert.nic.in/textbook/pdf/"

SSL = ssl.create_default_context()
try:
    SSL.load_verify_locations(str(HERE / "ncert_ca.pem"))  # ncert.nic.in does not send its middle certificate
except Exception:
    pass


class QuotaExhausted(Exception):
    pass


def http(url, data=None, headers=None, timeout=300):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fn_json(payload):
    return http(FN, json.dumps(payload).encode(), {"Content-Type": "application/json", "x-pipeline-token": TOKEN})


# ---------- official textbook chapter (NCERT) ----------
def fetch_pdf(url):
    name = CACHE / url.rsplit("/", 1)[1]
    if name.exists():
        return name.read_bytes() or None
    CACHE.mkdir(parents=True, exist_ok=True)
    data = b""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ITN notes)"})
            with urllib.request.urlopen(req, timeout=90, context=SSL) as r:
                data = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404: break
            time.sleep(5)
        except Exception:
            time.sleep(5)
    if not data.startswith(b"%PDF"):
        data = b""
    name.write_bytes(data)
    return data or None


STOP = {"the", "and", "our", "for", "its", "with", "from", "into", "poem", "story", "part"}


def norm(s):
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"([\u0900-\u0903\u093a-\u094f\u0955-\u0957])\1+", r"\1", s)  # NCERT PDFs repeat Hindi vowel signs
    return re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", s).strip()


def score(title, first, whole):
    t = norm(title)
    if re.search(r"[\u0900-\u097f]", t):  # Hindi/Sanskrit: compare without spaces (PDF text breaks words)
        a, f, w = t.replace(" ", ""), norm(first).replace(" ", ""), norm(whole).replace(" ", "")
        if a and a in f: return 1.0
        if a and a in w: return 0.85
        words = [x for x in t.split() if len(x) > 1]
        return sum(1 for x in words if x in f) / max(len(words), 1)
    if t and f" {t} " in f" {norm(first)} ": return 1.0
    if len(t) > 12 and f" {t} " in f" {norm(whole)} ": return 0.85
    words = [w for w in t.split() if len(w) > 2 and w not in STOP]
    if not words: return 0.0
    f = " " + norm(first) + " "
    return sum(1 for w in words if f" {w} " in f) / len(words)


def find_source(ch):
    """Returns (url, pdf bytes) of the official chapter PDF, or (None, None)."""
    books = BOOKS.get(f"{ch['lvl']}|{ch['subj']}")
    if not books: return None, None
    cands, k = [], int(ch["rank_in_subject"])
    for code, n in books:  # where the chapter should be by its position first, then the rest of the book
        if 1 <= k <= n: cands.append((0, code, k))
        cands += [(abs(i - k) + 1, code, i) for i in range(1, n + 1) if i != k]
        k -= n
    best = (0.0, None, None)
    for tries, (dist, code, i) in enumerate(sorted(cands)):
        if tries >= 16: break
        url = f"{NCERT}{code}{i:02d}.pdf"
        data = fetch_pdf(url)
        if not data: continue
        p = CACHE / url.rsplit("/", 1)[1]
        whole = subprocess.run(["pdftotext", str(p), "-"], capture_output=True, text=True).stdout
        first = subprocess.run(["pdftotext", "-l", "2", str(p), "-"], capture_output=True, text=True).stdout[:5000]
        sc = score(ch["chapter"], first, whole)
        if (dist == 0 and sc < 0.76 and re.search(r"[\u0900-\u097f]", ch["chapter"])
                and len(re.findall(r"[\u0900-\u097f]", whole)) < 50):
            sc = 0.76  # old Hindi books use a non-Unicode font: trust the position (the model double-checks the chapter)
        if sc > best[0]: best = (sc, url, data)
        if sc >= 0.8: break
    return (best[1], best[2]) if best[0] >= 0.75 else (None, None)


def icse_syllabus(ch):
    """Official CISCE syllabus for this ICSE subject, as one PDF made from its page images, or None."""
    docs = ICSE.get(ch["lvl"])
    if not docs: return None, None
    name = ch["subj"].split(" – ")[0].replace("English Language", "English").replace("English Literature", "English")
    doc = docs.get(name)
    if not doc: return None, None
    from PIL import Image
    import io
    out = CACHE / f"cisce-{doc}.pdf"
    if not out.exists():
        imgs = []
        for i in range(1, 61):
            try:
                req = urllib.request.Request(f"https://cdn.aglasem.com/aglasem-doc/{doc}/{i}.jpg", headers={"User-Agent": "Mozilla/5.0"})
                data = urllib.request.urlopen(req, timeout=60).read()
            except urllib.error.HTTPError:
                break
            imgs.append(Image.open(io.BytesIO(data)).convert("RGB"))
        if not imgs: return None, None
        CACHE.mkdir(parents=True, exist_ok=True)
        imgs[0].save(out, save_all=True, append_images=imgs[1:])
    return f"CISCE syllabus {doc}", out.read_bytes()


# ---------- AI providers ----------
def gemini(prompt, pdf=None):
    key = os.environ["GEMINI_API_KEY"]
    model = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
    parts = ([{"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(pdf).decode()}}] if pdf else []) + [{"text": prompt}]
    body = json.dumps({"contents": [{"role": "user", "parts": parts}],
                       "generationConfig": {"temperature": 0.3, "maxOutputTokens": 65536}}).encode()
    for attempt in range(6):
        try:
            r = http(url, body, {"Content-Type": "application/json"}, timeout=900)
            parts = r.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:600]
            if e.code == 429:
                if "PerDay" in msg or "per day" in msg.lower():
                    raise QuotaExhausted("Gemini free daily limit reached")
                wait = 65 * (attempt + 1)
                print(f"  rate limited, waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            if e.code in (401, 403) or (e.code == 400 and "API key" in msg):
                try: short = json.loads(msg).get("error", {}).get("message", msg)
                except Exception: short = msg[:200]
                raise QuotaExhausted(f"Gemini key problem (HTTP {e.code}): {short}. Check the GEMINI_API_KEY secret.")
            if e.code >= 500:
                time.sleep(30)
                continue
            raise RuntimeError(f"Gemini HTTP {e.code}: {msg[:300]}")
        except (TimeoutError, urllib.error.URLError) as e:
            print(f"  network problem ({e}), trying again", flush=True)
            time.sleep(30)
    raise RuntimeError("Gemini: too many retries")


def claude(prompt, pdf=None):
    import anthropic
    client = anthropic.Anthropic()
    model = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
    content = ([{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                  "data": base64.b64encode(pdf).decode()}}] if pdf else []) + [{"type": "text", "text": prompt}]
    try:
        with client.messages.stream(model=model, max_tokens=64000, messages=[{"role": "user", "content": content}]) as s:
            msg = s.get_final_message()
    except anthropic.BadRequestError as e:
        if "credit balance" in str(e).lower():
            raise QuotaExhausted("Claude credit finished")
        raise
    except anthropic.RateLimitError:
        time.sleep(90)
        return claude(prompt, pdf)
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude declined this chapter")
    return "".join(b.text for b in msg.content if b.type == "text")


def ask(prompt, pdf=None):
    out = claude(prompt, pdf) if PROVIDER == "claude" else gemini(prompt, pdf)
    if PROVIDER == "gemini":
        time.sleep(8)  # stay under the free per-minute limit
    return out


# ---------- checks ----------
def own_language(ch):
    s = ch["subj"].lower()
    return s.startswith("hindi") or s.startswith("sanskrit") or bool(re.search(r"[ऀ-ॿ]", ch["chapter"]))


def needs_diagrams(ch):
    s = ch["subj"].lower()
    return not any(w in s for w in ("english", "hindi", "sanskrit"))


def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "chapter"


def fix_svg(m):
    s = m.group(0)
    s = re.sub(r"<(script|foreignObject|style)\b.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", s, flags=re.I)
    s = re.sub(r"\s(?:xlink:)?href\s*=\s*(\"(?!#)[^\"]*\"|'(?!#)[^']*')", "", s, flags=re.I)
    s = s.replace("&nbsp;", "&#160;")
    if "xmlns=" not in s[:300]:
        s = s.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    try:
        ET.fromstring(s)
    except ET.ParseError:
        # Common small mistakes: a bare "&" or "<" inside a label. Repair them once before giving up.
        s = re.sub(r"&(?!#\d+;|#x[0-9a-fA-F]+;|[a-zA-Z]+;)", "&amp;", s)
        s = re.sub(r"(<text\b[^>]*>)([^<]*)<(?![a-zA-Z/!?])", lambda t: t.group(1) + t.group(2) + "&lt;", s)
        try:
            ET.fromstring(s)
        except ET.ParseError:
            return ""  # still broken: the drawing is dropped rather than shown wrong
    return s.replace("<svg", '<svg data-ok="1"', 1)


def fix_figure(m):
    f = m.group(0)
    svgs = re.findall(r"<svg\b", f, flags=re.I)
    good = re.sub(r"<svg\b.*?</svg>", fix_svg, f, flags=re.S | re.I)
    if len(svgs) != good.count('data-ok="1"'):
        return ""  # some drawing in this figure is broken: leave the whole figure out
    return good


def clean(html):
    html = html.strip()
    html = re.sub(r"^```[a-zA-Z]*\s*", "", html)
    html = re.sub(r"\s*```\s*$", "", html)
    i = html.find('<section class="cover"')
    html = html[i:] if i > 0 else html
    html = re.sub(r"<img(?![^>]*\bLOGO\b)[^>]*>", "", html)  # only the ITN logo, no outside pictures
    html = re.sub(r'<figure class="fig">.*?</figure>', fix_figure, html, flags=re.S | re.I)
    parts = re.split(r'(<figure class="fig">.*?</figure>)', html, flags=re.S | re.I)
    for i in range(0, len(parts), 2):  # drawings outside a figure box
        parts[i] = re.sub(r"<svg\b.*?</svg>", fix_svg, parts[i], flags=re.S | re.I)
        parts[i] = re.sub(r"<svg(?![^>]*data-ok)[^>]*>.*?(?=<h2|<figure|<div class=|<p>|$)", "", parts[i], flags=re.S | re.I)
    html = "".join(parts).replace(' data-ok="1"', "")
    return re.sub(r'<figure class="fig">\s*(<figcaption>.*?</figcaption>)?\s*</figure>', "", html, flags=re.S)


def min_diagrams(ch):
    if not needs_diagrams(ch): return 1
    m = re.match(r"Class (\d+)", ch["lvl"])
    return 2 if m and int(m.group(1)) <= 5 else 3


def check(html, ch, hindi_copy=False, want_q=0, last_try=False):
    problems = []
    if "WRONG_SOURCE" in html[:300]: return ["the textbook PDF found was a different chapter"]
    if '<section class="cover"' not in html: problems.append("no cover")
    q = html.count('class="q"')
    if q < max(4, int(want_q * 0.8)): problems.append("too few solved questions")
    if len(re.sub(r"<[^>]+>", " ", html).split()) < (700 if hindi_copy else 900): problems.append("too short")
    if "<html" in html.lower() or "<style" in html.lower(): problems.append("full page instead of fragment")
    figs = html.count("<svg")
    need = 1 if last_try or hindi_copy else min_diagrams(ch)  # the last try still needs at least one drawing
    if figs < need: problems.append(f"too few diagrams ({figs}, need {need})")
    if hindi_copy and len(re.findall(r"[ऀ-ॿ]", html)) < 2000: problems.append("not in Hindi")
    return problems


def pages(pdf):
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    m = re.search(r"Pages:\s+(\d+)", out)
    return int(m.group(1)) if m else 0


def log(path, row):
    new = not path.exists()
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["time", "chapter_id", "course", "subject", "chapter", "result", "detail"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M"), *row])


def render(html, name, title, lang, min_pages=3):
    (OUT / f"{name}.body.html").write_text(html)
    work = OUT / name
    r = subprocess.run([sys.executable, str(HERE / "make.py"), str(OUT / f"{name}.body.html"), title, str(work), lang],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("make.py: " + (r.stderr or r.stdout)[-400:])
    r = subprocess.run(["node", str(HERE / "render.js"), str(work)], capture_output=True, text=True, cwd=HERE)
    pdf = Path(str(work) + ".pdf")
    if r.returncode != 0 or not pdf.exists():
        raise RuntimeError("render: " + (r.stderr or r.stdout)[-400:])
    n = pages(pdf)
    if n < min_pages:
        raise RuntimeError(f"PDF too short ({n} pages)")
    return pdf, n


SIZES = [0, 0, 0]  # files, bytes before, bytes after compression


def compress(pdf):
    """Smaller PDF with Ghostscript (same pages); keeps the original if that is not smaller."""
    out = pdf.with_name(pdf.stem + ".small.pdf")
    r = subprocess.run(["gs", "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5",
                        "-dPDFSETTINGS=/ebook", "-dDetectDuplicateImages=true", "-dCompressFonts=true", "-dSubsetFonts=true",
                        f"-sOutputFile={out}", str(pdf)], capture_output=True, text=True)
    if r.returncode == 0 and out.exists() and 0 < out.stat().st_size < pdf.stat().st_size and pages(out) == pages(pdf):
        return out
    return pdf


def upload(pdf, path):
    """Compresses the PDF and stores it (in Backblaze B2). Returns the file_path to register."""
    small = compress(pdf)
    SIZES[0] += 1; SIZES[1] += pdf.stat().st_size; SIZES[2] += small.stat().st_size
    up = http(f"{FN}?action=upload&path={urllib.request.quote(path)}", small.read_bytes(),
              {"Content-Type": "application/pdf", "x-pipeline-token": TOKEN})
    if not up.get("ok"):
        raise RuntimeError(f"upload failed: {up}")
    return up.get("path") or path


def upload_html(name, pdf_path):
    """Phone page of the same notes (owner, 19 Dec 2026: PDF letters are too small on phones).
    The app shows it in "Big text" mode. Best effort: the notes are still fine without it."""
    try:
        html = (OUT / f"{name}.html").read_text()
        # the ITN logo is already inside the app: keep the page small
        html = re.sub(r"data:image/jpeg;base64,[A-Za-z0-9+/=]{200,}", "data:image/jpeg;base64,ITNLOGO", html)
        path = pdf_path[:-4] + ".html" if pdf_path.endswith(".pdf") else pdf_path
        path = path[3:] if path.startswith("b2:") else path
        up = http(f"{FN}?action=upload&path={urllib.request.quote(path)}", html.encode(),
                  {"Content-Type": "text/html; charset=utf-8", "x-pipeline-token": TOKEN})
        return bool(up.get("ok"))
    except Exception as e:  # noqa: BLE001
        print("phone page not saved:", e)
        return False


def register(**kw):
    reg = fn_json({"action": "register", **kw})
    if not reg.get("ok"):
        raise RuntimeError(f"register failed: {reg}")
    return reg["id"]


# ---------- one chapter group ----------
def do_group(members, redo):
    ch = members[0]
    hindi_only = own_language(ch)
    made = [m for m in members if m.get("material_path") and "/itn-" in m["material_path"]]
    todo = [m for m in members if not m.get("material_id")]
    if redo:
        if not made: return "skipped (no notes made by this pipeline to redo)"
        if made[0].get("has_hindi"): return "skipped (already redone)"
    elif made:  # same chapter already done in another stream: just add it here too
        for m in todo:
            register(topic_id=m["topic_id"], course_id=m["course_id"], title=f"{m['chapter']} — Complete Notes",
                     file_path=made[0]["material_path"], is_free=int(m["rank_in_subject"]) <= 2)
        return f"added existing notes to {len(todo)} more stream(s)"
    elif not todo:
        return "skipped (already has notes)"

    school = ch["lvl"].startswith("Class ")
    icse = "(ICSE)" in ch["lvl"]
    if icse:
        url, pdf = icse_syllabus(ch)
        if not pdf:
            raise RuntimeError("official CISCE syllabus for this subject not found, not making notes from guesswork")
    else:
        url, pdf = find_source(ch) if school else (None, None)
    if school and not pdf:
        raise RuntimeError("official NCERT chapter PDF not found, not making notes from guesswork")
    if pdf and len(pdf) > 18 * 1024 * 1024:
        raise RuntimeError("textbook PDF too big for the free model")
    if icse:
        print(f"  source: {url}", flush=True)
        book = ch["subject"].split(" – ", 1)[1] if " – " in ch["subject"] else "the CISCE syllabus"
        source = (f"This is an ICSE (CISCE board) course. The official CISCE syllabus for this subject (all classes it covers) is attached "
                  f"as a PDF. The chapter \"{ch['chapter']}\" is as in {book}, the book most ICSE schools use. Cover exactly what the "
                  f"official syllabus lists for {ch['lvl'].replace(' (ICSE)', '')} under this topic, in the order and depth an ICSE "
                  "student needs for the board exam, with ICSE-style questions (and for a prescribed story, poem or drama act: its "
                  "summary, characters, themes, important lines explained and ICSE-style extract questions). Do not copy text from "
                  "any copyrighted book; write everything in your own words. Write only well-established facts.")
    elif pdf:
        print(f"  source: {url}", flush=True)
        source = (f"The official NCERT textbook chapter \"{ch['chapter']}\" (from ncert.nic.in, the book taught in CBSE and MP Board schools) "
                  "is attached as a PDF. Base the notes ONLY on this chapter: its topics, terms, examples, activities, figures and all its "
                  "end-of-chapter questions. Do not add topics from other chapters or other books. "
                  f"If the attached PDF is clearly NOT the chapter \"{ch['chapter']}\", output only the word WRONG_SOURCE.")
    else:
        source = ("There is no free official textbook PDF for this course. Follow the official syllabus exactly (NMC competency-based "
                  "curriculum for MBBS, DCI BDS course regulations for BDS) and the standard textbooks taught in Indian medical/dental "
                  "colleges. Write only well-established, exam-relevant facts.")

    lang = "Hindi (Devanagari script; write the headings in Hindi too)" if hindi_only else "English (simple English)"
    kicker = f"ITN Notes · {ch['lvl'] if school else ch['course']} · {ch['subject']}"
    prompt = PROMPT
    for k, v in {"course": ch["course"], "subject": ch["subject"], "chapter": ch["chapter"], "language": lang,
                 "kicker": kicker, "source": source}.items():
        prompt = prompt.replace("{" + k + "}", v)
    html, why = "", []
    for attempt in range(3):
        html = clean(ask(prompt, pdf))
        why = check(html, ch, last_try=attempt == 2)
        if not why: break
        print(f"  attempt {attempt+1} not good enough: {', '.join(why)}", flush=True)
        if "different chapter" in why[0]: break
    if why:
        raise RuntimeError("notes not good enough: " + ", ".join(why))

    if redo:
        path = made[0]["material_path"]
        name = path.rsplit("/", 1)[1][:-4]
    else:
        name = f"itn-{slugify(ch['lvl'])[:30]}-{slugify(ch['chapter'])}-{ch['chapter_id'][:8]}"
        path = f"materials/{ch['course_id']}/{name}.pdf"
    title = f"{ch['lvl'] if school else ch['course']} · {ch['chapter']}"
    if len(title) > 90: title = title[:87] + "…"
    pdf_en, n = render(html, name, title, "hi" if hindi_only else "en")
    figs = html.count("<svg")
    if DRY:
        return f"dry run, {n} pages, {figs} diagrams"
    upload(pdf_en, path)
    en_ids = []
    for m in (made[:1] if redo else []) + todo:
        en_ids.append(m["material_id"] if m.get("material_id") else
                      register(topic_id=m["topic_id"], course_id=m["course_id"], title=f"{m['chapter']} — Complete Notes",
                               file_path=path, is_free=int(m["rank_in_subject"]) <= 2))
    result = f"live, {n} pages, {figs} diagrams, {len(en_ids)} stream(s)"
    if hindi_only:
        return result

    # Hindi copy (one translation, shown with the English | हिंदी button)
    try:
        tp = TRANSLATE.replace("{course}", ch["lvl"] if school else ch["course"]).replace("{subject}", ch["subject"]).replace("{html}", html)
        hi, bad = "", []
        for attempt in range(2):
            hi = clean(ask(tp))
            bad = check(hi, ch, hindi_copy=True, want_q=html.count('class="q"'))
            if not bad: break
            print(f"  Hindi attempt {attempt+1} not good enough: {', '.join(bad)}", flush=True)
        if bad:
            raise RuntimeError(", ".join(bad))
        h1 = re.search(r"<h1>(.*?)</h1>", hi, flags=re.S)
        hi_title = re.sub(r"<[^>]+>", "", h1.group(1)).strip() if h1 else ch["chapter"]
        pdf_hi, nh = render(hi, name + "-hi", title, "hi")
        hpath = path[:-4] + "-hi.pdf"
        upload(pdf_hi, hpath)
        for eid in en_ids:
            register(hindi_of=eid, title=f"{hi_title[:150]} — पूरे नोट्स", file_path=hpath)
        return result + f" + Hindi ({nh} pages)"
    except QuotaExhausted:
        raise
    except Exception as e:
        return result + f" (Hindi copy failed: {str(e)[:150]})"


def main():
    if len(TOKEN) < 16 and not os.environ.get("TEST_SOURCES"):
        sys.exit("PIPELINE_TOKEN is missing")
    OUT.mkdir(exist_ok=True)
    rows = []
    f = os.environ.get("REDO_FILE", "")
    if f and Path(f).exists():
        ids = [l.split("#")[0].strip() for l in Path(f).read_text().splitlines() if l.split("#")[0].strip()]
        rows += [dict(r, redo=True) for r in fn_json({"action": "chapters", "chapter_ids": ids})["chapters"]]
    if SPREAD > 0:
        rows += [dict(r, redo=False) for r in fn_json({"action": "chapters", "spread": SPREAD})["chapters"]]
    groups = {}
    for r in rows:
        groups.setdefault((r["redo"], r["grp"]), []).append(r)
    groups = list(groups.values())
    mine = groups[SHARD::SHARDS]
    print(f"{len(groups)} chapter groups in all, this copy does {len(mine)} (copy {SHARD + 1} of {SHARDS}) with {PROVIDER}", flush=True)
    if PROVIDER == "gemini":
        k = os.environ.get("GEMINI_API_KEY", "")
        print(f"Gemini key check: set={bool(k)} length={len(k)} key_format={'AIza' if k.strip().startswith('AIza') else ('AQ.' if k.strip().startswith('AQ.') else 'other')} has_spaces={k != k.strip()}", flush=True)
        os.environ["GEMINI_API_KEY"] = k.strip()
    done = failed = 0
    for i, members in enumerate(mine, 1):
        if (time.time() - START) / 60 > MAX_MIN:
            print("time limit reached, stopping for today"); break
        ch = members[0]
        print(f"[{i}/{len(mine)}] {ch['lvl']} | {ch['subject']} | {ch['chapter']}" + (" (redo)" if ch["redo"] else ""), flush=True)
        row = [ch["chapter_id"], ch["course"], ch["subject"], ch["chapter"]]
        try:
            res = do_group(members, ch["redo"])
            done += 1
            print("  ✓", res, flush=True)
            log(OUT / "log.csv", row + ["ok", res])
        except QuotaExhausted as e:
            print("  stop:", e, flush=True)
            log(OUT / "errors.csv", row + ["stopped", str(e)])
            break
        except Exception as e:
            failed += 1
            print("  ✗", str(e)[:300], flush=True)
            log(OUT / "errors.csv", row + ["failed", str(e)[:500]])
    print(f"done: {done}, failed: {failed}")


if __name__ == "__main__":
    main()
