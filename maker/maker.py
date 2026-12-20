"""ITN notes maker: chapter notes (English + Hindi copy), Easy/Medium/Hard worksheets and a hidden question bank.

Work split (to keep the Claude bill small):
  Python (free)  : finds the official NCERT chapter PDF, takes its text out (free Tesseract OCR for old Hindi fonts),
                   checks the notes for copied text, checks maths answers, makes the PDFs with the ITN template and logo,
                   uploads them and adds notes, worksheets and the hidden bank to the app.
  Claude API     : only reads one chapter's text and writes. Batch API (half price), one chapter per request,
                   never a whole book.

Rounds per run:  1) notes + worksheets for every waiting chapter (one batch)   2) rewrites for failed checks
                 3) Hindi copy of the English notes (one batch)                4) PDFs + upload + register
                 5) written worksheets (exam-paper PDFs) for chapters made before they existed (WP_BACKFILL a job)
State lives in chapters.csv (one line per chapter), so a stopped run carries on where it stopped.
Problems go to errors.csv.

Env:
  ANTHROPIC_API_KEY, PIPELINE_TOKEN   secrets
  CHAPTER_IDS    comma-separated chapter ids to do (test runs)
  SPREAD         or: this many new chapters (the next empty chapter of every subject, taking turns)
  CLAUDE_MODEL   default claude-haiku-5-5
  MAX_WAIT_MIN   longest wait for one batch (default 300)
  NOTES_EMAIL    optional, printed on the PDF cover/footer
"""
import ast, csv, html as htmllib, json, operator, os, re, subprocess, sys, time
from pathlib import Path

import anthropic

import extra
import lib
import paper
from lib import CACHE, OUT, PROMPT, TRANSLATE, clean, check, find_source, fn_json, own_language, register, render, slugify, upload, upload_html

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHARD = int(os.environ.get("SHARD", "0") or 0)
SHARDS = max(1, int(os.environ.get("SHARDS", "1") or 1))
MAX_USD = float(os.environ.get("MAX_USD", "95") or 95)        # all runs together stop here
# owner, 20 Dec 2026: chapters that kept failing get hand-written notes (stored privately in Supabase, never in this repo).
# MANUAL=1 makes PDFs only from those, with no Claude request at all ($0); a chapter with no hand-written notes is skipped.
MANUAL = os.environ.get("MANUAL", "") == "1"
MCQ_WS = False  # owner, 19 Dec 2026: no online MCQ worksheets and no hidden MCQ bank for any course (too easy); written worksheets stay for Class 1-12
PER_CHAPTER_USD = 0.0095                                         # measured: ~$0.009-0.012 a chapter
STATE_DIR = ROOT / "state"
STATE = STATE_DIR / f"s{SHARD}.csv"
ERRORS = STATE_DIR / f"errors-s{SHARD}.csv"
OLD_FILES = [ROOT / "chapters.csv"]
WORK = OUT / "work"
MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5").strip() or "claude-haiku-5-5"
MAX_WAIT = float(os.environ.get("MAX_WAIT_MIN", "300") or 300)
MAX_TRIES = 4
# Haiku 5.5 list price per million tokens; the Batch API charges half.
PRICE_IN, PRICE_OUT, PRICE_CACHE_READ = 0.10, 0.50, 0.01
BATCH = 0.5
FIELDS = ["chapter_id", "lvl", "subject", "chapter", "status", "tries", "notes_batch", "hindi_batch",
          "in_tokens", "out_tokens", "cost_usd", "detail", "updated"]
client = anthropic.Anthropic()

COPY_RULE = """
COPYRIGHT (very important)
- The chapter text below is only for you to read. Write every sentence in your own words.
- Never copy a sentence, a line of a poem, a passage of a story or a textbook question word for word.
  Rewrite the textbook questions in your own words too, keeping their meaning.
- Never use more than 6 words in a row from the chapter text (names, terms and formulas are fine).
- For activities, experiments and examples: explain the idea in your own words. Do not reproduce the book's step lists,
  its tables of sample data, or the names of the children/characters it uses in examples."""

SYSTEM = "You write original study notes and practice questions for ITN Institute's learning app for Indian students. " \
         "You never copy textbook text; you explain it in your own simple words."

WS_PROMPT = """Make practice questions for this chapter for ITN Institute's app.

Course: {course}
Subject / book: {subject}
Chapter: {chapter}
Language: {language}

Write:
- easy: 10 multiple-choice questions (direct facts and meanings)
- medium: 10 multiple-choice questions (understanding, simple application)
- hard: 10 multiple-choice questions (thinking, application, numericals where the chapter has them)

Every question has exactly 4 options and one correct answer (answer = 0, 1, 2 or 3). Spread the correct answers over all
four positions. "why" explains the answer in one or two simple sentences.
q_hi, options_hi and why_hi are the same in simple Hindi (Devanagari; NCERT Hindi-medium terms, English term once in brackets
for science words). {hindi_note}
calc: if the correct answer is a number worked out by arithmetic, write the arithmetic as a plain Python expression whose
value is that number (for example "(45 - 15) * 2" or "3.5 * 4"); otherwise write "".
Facts must be correct and come from this chapter. Never copy sentences or questions word for word from the chapter text.
{text}"""

Q_SCHEMA = {
    "type": "object",
    "properties": {
        "q": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}},
        "answer": {"type": "integer"}, "why": {"type": "string"},
        "q_hi": {"type": "string"}, "options_hi": {"type": "array", "items": {"type": "string"}},
        "why_hi": {"type": "string"}, "calc": {"type": "string"},
    },
    "required": ["q", "options", "answer", "why", "q_hi", "options_hi", "why_hi", "calc"],
    "additionalProperties": False,
}
BANK_Q = json.loads(json.dumps(Q_SCHEMA))
BANK_Q["properties"]["level"] = {"type": "string", "enum": ["easy", "medium", "hard"]}
BANK_Q["required"].append("level")
WS_SCHEMA = {
    "type": "object",
    "properties": {"easy": {"type": "array", "items": Q_SCHEMA}, "medium": {"type": "array", "items": Q_SCHEMA},
                   "hard": {"type": "array", "items": Q_SCHEMA}},
    "required": ["easy", "medium", "hard"],
    "additionalProperties": False,
}
LEVELS = [("easy", "Easy", 1), ("medium", "Medium", 2), ("hard", "Hard", 3)]
# Owner, 20 Dec 2026 ("jaldi"): a WP_PARTIAL run makes only the missing levels of half-done chapters, alongside a
# normal run (own concurrency group, own state file, no notes, no Study Help), so the two never take the same chapter.
WP_PARTIAL = os.environ.get("WP_PARTIAL") == "1"
WP_STATE = STATE_DIR / (f"wp-s{SHARD}-p.csv" if WP_PARTIAL else f"wp-s{SHARD}.csv")
WP_FIELDS = ["chapter_id", "lvl", "subject", "chapter", "status", "tries", "cost_usd", "detail", "updated"]
WP_PER_CHAPTER_USD = 0.004


# ---------- state ----------
def read_csv(p):
    if not p.exists(): return []
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def load_state():
    """(own rows, every row of every job). Each job writes only its own file, so jobs never clash."""
    STATE_DIR.mkdir(exist_ok=True)
    every = {}
    for p in OLD_FILES + sorted(STATE_DIR.glob("s*.csv")):
        for r in read_csv(p):
            every[r["chapter_id"]] = r
    own = {r["chapter_id"]: r for r in read_csv(STATE)}
    return own, every


def save_state(state):
    with open(STATE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in state.values():
            w.writerow({k: r.get(k, "") for k in FIELDS})


def set_row(state, cid, **kw):
    r = state[cid]
    r.update({k: str(v) for k, v in kw.items()})
    r["updated"] = time.strftime("%Y-%m-%d %H:%M")
    save_state(state)


def error(row, step, msg):
    new = not ERRORS.exists()
    with open(ERRORS, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["time", "chapter_id", "lvl", "subject", "chapter", "step", "error"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M"), row["chapter_id"], row["lvl"], row["subject"], row["chapter"], step, str(msg)[:500]])


KIND = {}


def add_usage(state, cid, usage, kind="other"):
    r = state[cid]
    k = KIND.setdefault(kind, [0, 0, 0])
    k[0] += 1; k[1] += (usage.input_tokens or 0) + (usage.cache_read_input_tokens or 0); k[2] += usage.output_tokens or 0
    tin = (usage.input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
    tread = usage.cache_read_input_tokens or 0
    tout = usage.output_tokens or 0
    cost = BATCH * (tin * PRICE_IN + tread * PRICE_CACHE_READ + tout * PRICE_OUT) / 1e6
    set_row(state, cid, in_tokens=int(r.get("in_tokens") or 0) + tin + tread, out_tokens=int(r.get("out_tokens") or 0) + tout,
            cost_usd=f"{float(r.get('cost_usd') or 0) + cost:.5f}")


# ---------- chapter text (Python, free) ----------
def devanagari(s):
    return len(re.findall(r"[\u0900-\u097f]", s))


def chapter_text(ch):
    """(source url, text) of the official NCERT chapter, or (None, reason)."""
    if "(ICSE)" in ch["lvl"] or not ch["lvl"].startswith("Class "):
        return None, "no free official textbook for this course (not NCERT)"
    url, pdf = find_source(ch)
    if not pdf:
        return None, "official NCERT chapter PDF not found"
    path = CACHE / url.rsplit("/", 1)[1]
    text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True).stdout
    hindi = own_language(ch)
    garbled = hindi and devanagari(text) < 300
    if garbled or len(text.split()) < 150:  # old Hindi font or a scanned book: free OCR
        img = WORK / f"ocr-{ch['chapter_id'][:8]}"
        img.mkdir(parents=True, exist_ok=True)
        subprocess.run(["pdftoppm", "-r", "200", "-png", str(path), str(img / "p")], check=True)
        parts = []
        for p in sorted(img.glob("p*.png")):
            parts.append(subprocess.run(["tesseract", str(p), "-", "-l", "hin+eng" if hindi else "eng"],
                                        capture_output=True, text=True).stdout)
        text = "\n".join(parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if len(text.split()) < 150:
        return None, "could not read the chapter text"
    return url, text[:120000]


# ---------- checks (Python, free) ----------
def words(s):
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"([\u0900-\u0903\u093a-\u094f\u0955-\u0957])\1+", r"\1", s.lower())
    return re.findall(r"[a-z0-9\u0900-\u097f]+", s)


def copied(notes_html, source, n=10):
    """Runs of n or more words that appear in the same order in the source chapter."""
    src = words(source)
    grams = {tuple(src[i:i + n]) for i in range(len(src) - n + 1)}
    w = words(notes_html)
    hits, i = [], 0
    while i <= len(w) - n:
        g = tuple(w[i:i + n])
        if g in grams and sum(x.isdigit() for x in g) <= n // 2:
            hits.append(" ".join(g))
            i += n
        else:
            i += 1
    return hits


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(expr):
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 10: raise ValueError("power too big")
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.operand))
        raise ValueError("not plain arithmetic")
    return ev(ast.parse(expr.replace("×", "*").replace("÷", "/").replace("^", "**"), mode="eval"))


def maths_ok(q):
    """True / False for a numeric answer, None if there is nothing to check."""
    expr = (q.get("calc") or "").strip()
    if not expr: return None
    try:
        want = float(calc(expr))
    except Exception:
        return False
    m = re.search(r"−?-?\d[\d,]*(?:\.\d+)?", q["options"][q["answer"]])
    if not m: return False
    got = float(m.group(0).replace(",", "").replace("−", "-"))
    return abs(got - want) <= max(0.01, abs(want) * 1e-4)


def check_ws(ws):
    """(questions per level, bank, number of maths answers that did not match)."""
    bad = 0
    out = {}
    for key, _, _ in LEVELS:
        good = []
        for q in ws.get(key, []):
            if len(q.get("options", [])) != 4 or not 0 <= int(q.get("answer", -1)) <= 3: continue
            ok = maths_ok(q)
            if ok is False:
                bad += 1
                q["needs_review"] = True
            good.append(q)
        out[key] = good
    bank = []
    for q in ws.get("bank", []):
        if len(q.get("options", [])) != 4 or not 0 <= int(q.get("answer", -1)) <= 3: continue
        if maths_ok(q) is False:
            q["needs_review"] = True
            bad += 1
        bank.append(q)
    return out, bank, bad


# ---------- Claude Batch API ----------
# Courses studied in English: no Hindi copy, worksheets without Hindi (owner's choice, saves ~40% there)
NO_HINDI_CATS = ("MBBS", "BDS (Dental)", "Pharmacy (DPharm, BPharm)", "Physiotherapy (BPT)",
                 "Computer Science Engineering", "Civil Engineering", "Mechanical Engineering", "Electrical Engineering",
                 "Electronics & Communication", "Chemical Engineering", "Engineering First Year", "GATE & Engineering Services",
                 "CA (Chartered Accountancy)", "CS & CMA", "MBA", "Hotel Management & Tourism", "Foreign Languages",
                 "Computer Basics & MS Office", "Python Programming", "C, C++ & Java", "Web Development",
                 "Data Science & Excel Analytics", "Artificial Intelligence & Machine Learning", "Cyber Security & Safe Internet",
                 "Tally & Accounting Software", "Digital Marketing", "App Development")


def no_hindi(ch):
    return ch.get("category", "") in NO_HINDI_CATS


def school(ch):
    """Class 1 to 12 (CBSE/NCERT and ICSE). Owner (18 Dec 2026): worksheets only for these, no other course gets any."""
    m = re.match(r"Class (\d+)\b", ch.get("lvl") or "") or re.match(r"Class (\d+)\b", ch.get("category") or "")
    return bool(m) and 1 <= int(m.group(1)) <= 12


def notes_request(ch, text, fix=""):
    hindi = own_language(ch)
    lang = "Hindi (Devanagari script; write the headings in Hindi too)" if hindi else "English (simple English)"
    kicker = f"ITN Notes · {ch['lvl']} · {ch['subject']}"
    if not text:
        source = (f"There is no textbook text for this chapter. Write the notes from the standard syllabus of this course "
                  f"({ch['course']}): explain the topics a student of this course must know for the chapter \"{ch['chapter']}\", "
                  "accurately and in your own words, with worked examples and questions of the kind asked in its exams. "
                  "Only write facts you are sure of; leave out anything you are not sure about. Do not name or quote any "
                  "private publisher's book. The notes must help a student PASS and SCORE WELL in this course's exam: "
                  "clear definitions to learn by heart, the most-asked topics first, comparison tables, labelled diagrams, "
                  "memory tricks, common mistakes to avoid, and model answers in the exam's pattern (for university courses: "
                  "short 2-3 mark answers and long 5-10 mark answers with headings and points; for competitive and entrance "
                  "exams: MCQ-style facts, shortcuts and solved MCQs like those asked in past papers).")
    else:
      source = ("The official NCERT textbook chapter (from ncert.nic.in) is given as plain text at the end, only for reference. "
              "Figures are missing from it and some lines may be broken. Base the notes ONLY on this chapter: its topics, terms, "
              "examples, activities and all its end-of-chapter questions. Do not add topics from other chapters. "
              f"If the text is clearly NOT the chapter \"{ch['chapter']}\", output only the word WRONG_SOURCE.")
    p = PROMPT
    for k, v in {"course": ch["course"], "subject": ch["subject"], "chapter": ch["chapter"], "language": lang,
                 "kicker": kicker, "source": source}.items():
        p = p.replace("{" + k + "}", v)
    p += "\n" + COPY_RULE
    if fix:
        p += "\n\nYOUR LAST TRY WAS NOT ACCEPTED: " + fix + "\nWrite the notes again and fix this."
    if text:
        p += "\n\nCHAPTER TEXT (reference only, do not copy):\n" + text
    return {"model": MODEL, "max_tokens": 40000, "thinking": {"type": "disabled"}, "output_config": {"effort": "low"},
            "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": p}]}


def text_nodes(html):
    """(start, end, text) of each piece of visible text between tags (not inside style/script)."""
    out = []
    for m in re.finditer(r">([^<>]+)<", html):
        t = m.group(1)
        if not re.search(r"[A-Za-z\u0900-\u097f]", t): continue
        tag = re.findall(r"<\s*(/?)\s*([a-zA-Z]+)", html[max(0, m.start() - 300):m.start() + 1])
        if tag and not tag[-1][0] and tag[-1][1].lower() in ("style", "script"): continue
        out.append((m.start(1), m.end(1), t))
    return out


def mark_nodes(html, hits):
    """Which text pieces hold the copied phrases (a phrase may run over up to 6 pieces)."""
    nodes = text_nodes(html)
    nw = [" ".join(words(t)) for _, _, t in nodes]
    marked = set()
    for h in hits:
        for i in range(len(nodes)):
            acc = ""
            for j in range(i, min(i + 6, len(nodes))):
                acc = (acc + " " + nw[j]).strip()
                if f" {h} " in f" {acc} ":
                    a = i
                    while a < j and f" {h} " in " " + " ".join(nw[a + 1:j + 1]) + " ": a += 1
                    marked.update(range(a, j + 1)); break
            else:
                continue
            break
    return nodes, sorted(marked)


PARA_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}},
               "required": ["items"], "additionalProperties": False}


def rewrite_request(texts):
    """Only the copied pieces go back to Claude: small and cheap. Python puts the new words back."""
    p = ("Each item below is a piece of a student's study notes that copies a textbook word for word, which is not allowed. "
         "Rewrite every item in your own simple words: same language, same meaning, about the same length. "
         "Never keep 6 or more words in a row from the item (names, terms, numbers and formulas are fine). "
         "If an item is a question or an option of a question, ask the same thing in different words. "
         "Return exactly one rewritten item for each input item, in the same order.\n\nITEMS (JSON):\n"
         + json.dumps(texts, ensure_ascii=False))
    return {"model": MODEL, "max_tokens": 16000, "thinking": {"type": "disabled"},
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": PARA_SCHEMA}},
            "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": p}]}


def apply_rewrite(html, nodes, marked, items):
    if len(items) != len(marked): raise RuntimeError(f"rewrite gave {len(items)} pieces for {len(marked)}")
    for k, new in sorted(zip(marked, items), reverse=True):
        a, b, old = nodes[k]
        lead, trail = old[:len(old) - len(old.lstrip())], old[len(old.rstrip()):]
        html = html[:a] + lead + htmllib.escape(new.strip(), quote=False) + trail + html[b:]
    return html


def ws_request(ch, text):
    hindi = own_language(ch)
    note = "This is a Hindi-medium subject: write q, options and why in Hindi as well." if hindi else ""
    if no_hindi(ch):
        note = 'This course is studied in English: leave q_hi and why_hi as "" and options_hi as [].'
    src = ("\nCHAPTER TEXT (for reference only):\n" + text) if text else \
        f"\nThere is no textbook text: base the questions on the standard syllabus of {ch['course']} for this chapter."
    p = WS_PROMPT.format(course=ch["course"], subject=ch["subject"], chapter=ch["chapter"],
                         language="Hindi" if hindi else "English", hindi_note=note, text=src)
    return {"model": MODEL, "max_tokens": 32000, "thinking": {"type": "disabled"}, "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": WS_SCHEMA}},
            "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": p}]}


def hindi_request(ch, html):
    p = TRANSLATE.replace("{course}", ch["lvl"]).replace("{subject}", ch["subject"]).replace("{html}", html)
    return {"model": MODEL, "max_tokens": 64000, "thinking": {"type": "disabled"}, "output_config": {"effort": "low"},
            "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": p}]}


def wp_request(ch, text):
    return paper.paper_request(ch, text, MODEL, SYSTEM, own_language(ch))


def need_of(m):
    """Levels (1 Easy, 2 Medium, 3 Hard) this chapter row still lacks; old servers send no list = all three."""
    miss = m.get("missing")
    return set(miss) if isinstance(miss, list) else {1, 2, 3}


def publish_papers(ch, members, data, name):
    """Written worksheets (Easy/Medium/Hard PDFs with answer key) for every stream of the chapter.
    Only levels a chapter still lacks are made, so a half-done chapter gets no double copies. Returns e.g. '3/3'."""
    lang = "hi" if own_language(ch) else "en"
    need = set().union(*(need_of(m) for m in members))
    made = 0
    for key, label, no in LEVELS:
        if no not in need: continue
        lv = paper.check_paper(data.get(key) or {})
        if not lv: continue
        body, n = paper.paper_html(ch, key, lv, lang)
        title = f"{ch['chapter']} · Worksheet {label}"
        if len(title) > 90: title = title[:87] + "…"
        pdf, _ = render(body, f"{name}-ws-{key}", title, lang, min_pages=1)
        path = upload(pdf, f"materials/{ch['course_id']}/{name}-ws-{key}.pdf")
        for m in members:
            if no not in need_of(m): continue
            r = fn_json({"action": "wsfile", "topic_id": m["topic_id"], "course_id": m["course_id"],
                         "title": f"Worksheet {no} — {label}", "file_path": path, "sort_order": no, "is_free": no == 1})
            if not r.get("ok"): raise RuntimeError(f"wsfile: {r}")
        made += 1
    return f"{made}/{len(need)}"


def backfill(left_usd):
    """Written worksheets for chapters whose notes were made before written worksheets existed (owner's class order)."""
    want = int(os.environ.get("WP_BACKFILL", "0") or 0)
    if want <= 0 or left_usd <= 0: return
    want = min(want, int(left_usd / WP_PER_CHAPTER_USD / SHARDS))
    if want <= 0: return
    rows = {r["chapter_id"]: r for r in read_csv(WP_STATE)}
    old = [r for p in STATE_DIR.glob("wp-s*.csv") for r in read_csv(p)]
    skip = {r["chapter_id"] for r in old if r["status"] == "done" or int(r.get("tries") or 0) >= 2}
    tries = {}
    for r in old: tries[r["chapter_id"]] = tries.get(r["chapter_id"], 0) + int(r.get("tries") or 0)
    got = fn_json({"action": "wp_todo", "limit": min(5000, (want + len(skip)) * SHARDS)})["chapters"]
    groups = {}
    for r in got:
        if school(r): groups.setdefault((r["lvl"], r["subj"], r["chapter"]), []).append(r)

    def open_(ms):
        cid = min(m["chapter_id"] for m in ms)
        # A chapter with only some levels made (one level failed its check) gets up to 3 tries in all.
        if any(len(need_of(m)) < 3 for m in ms): return tries.get(cid, 0) < 3
        return cid not in skip
    keys = [k for k, ms in groups.items() if open_(ms)]
    if WP_PARTIAL: keys = [k for k in keys if any(len(need_of(m)) < 3 for m in groups[k])]
    left = len(keys)
    keys = keys[SHARD::SHARDS][:want]
    if not keys: return left
    print(f"\nWRITTEN WORKSHEETS (older chapters): {len(keys)} chapter(s)", flush=True)

    def save():
        with open(WP_STATE, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=WP_FIELDS); w.writeheader()
            for r in rows.values(): w.writerow({k: r.get(k, "") for k in WP_FIELDS})

    first, reqs = {}, {}
    for k in keys:
        ms = groups[k]
        ch = min(ms, key=lambda m: m["chapter_id"])
        cid = ch["chapter_id"]; first[cid] = (ch, ms)
        try:
            url, txt = chapter_text(ch)
        except Exception as e:
            url, txt = None, str(e)
        r = rows.setdefault(cid, {"chapter_id": cid, "lvl": ch["lvl"], "subject": ch["subject"], "chapter": ch["chapter"], "tries": "0"})
        r.update(status="sent", tries=str(int(r.get("tries") or 0) + 1), updated=time.strftime("%Y-%m-%d %H:%M"))
        reqs[f"p-{cid}"] = wp_request(ch, txt if url else "")
    save()
    bid, res = run_batch(reqs)
    for cid, (ch, ms) in first.items():
        r = rows[cid]
        m = res.get(f"p-{cid}")
        try:
            if isinstance(m, str) or m is None: raise RuntimeError(m or "no answer")
            u = m.usage
            cost = BATCH * (((u.input_tokens or 0) + (u.cache_creation_input_tokens or 0)) * PRICE_IN +
                            (u.cache_read_input_tokens or 0) * PRICE_CACHE_READ + (u.output_tokens or 0) * PRICE_OUT) / 1e6
            r["cost_usd"] = f"{float(r.get('cost_usd') or 0) + cost:.5f}"
            name = f"itn-{slugify(ch['lvl'])[:30]}-{slugify(ch['chapter'])}-{cid[:8]}"
            done = publish_papers(ch, ms, json.loads(text_of(m)), name)
            r.update(status="failed" if done.startswith("0/") else "done", detail=f"written worksheets {done}")
            print(f"  ✓ written worksheets: {ch['chapter']} ({done})", flush=True)
        except Exception as e:
            r.update(status="failed", detail=str(e)[:200])
            print(f"  ✗ written worksheets: {ch['chapter']}: {e}", flush=True)
        r["updated"] = time.strftime("%Y-%m-%d %H:%M")
        save()
    made = [r for r in rows.values() if r.get("cost_usd") and r["status"] == "done"]
    if made:
        per = sum(float(r["cost_usd"]) for r in made) / len(made)
        print(f"WRITTEN WORKSHEETS PER CHAPTER: ${per:.4f}", flush=True)
    return left


def spent_all():
    _, every = load_state()
    s = sum(float(r.get("cost_usd") or 0) for r in every.values())
    s += sum(float(r.get("cost_usd") or 0) for p in STATE_DIR.glob("wp-s*.csv") for r in read_csv(p))
    return s + extra.spent(STATE_DIR)


def run_batch(reqs):
    """reqs: {custom_id: params}. Returns (batch id, {custom_id: message or error text})."""
    b = client.messages.batches.create(requests=[{"custom_id": k, "params": v} for k, v in reqs.items()])
    print(f"  batch {b.id}: {len(reqs)} requests sent", flush=True)
    return b.id, wait_batch(b.id)


def wait_batch(bid):
    start = time.time()
    while True:
        b = client.messages.batches.retrieve(bid)
        if b.processing_status == "ended": break
        if (time.time() - start) / 60 > MAX_WAIT:
            raise TimeoutError(f"batch {bid} still running; the next run picks it up")
        time.sleep(60)
    out = {}
    for r in client.messages.batches.results(bid):
        out[r.custom_id] = r.result.message if r.result.type == "succeeded" else f"{r.result.type}: {getattr(r.result, 'error', '')}"
    print(f"  batch {bid} done in {int(time.time() - start)}s", flush=True)
    return out


def text_of(msg):
    if msg.stop_reason == "refusal": raise RuntimeError("Claude declined this chapter")
    if msg.stop_reason == "max_tokens": raise RuntimeError("answer was cut off (too long)")
    return "".join(b.text for b in msg.content if b.type == "text")


# ---------- one run ----------
def make_notes():
    if len(lib.TOKEN) < 16: sys.exit("PIPELINE_TOKEN is missing")
    WORK.mkdir(parents=True, exist_ok=True)
    state, every = load_state()
    spent = spent_all()
    print(f"spent so far (all jobs): ${spent:.2f} of ${MAX_USD:.0f}", flush=True)

    ids = [x.strip() for x in os.environ.get("CHAPTER_IDS", "").split(",") if x.strip()]
    spread = int(os.environ.get("SPREAD", "0") or 0)
    if spread > 0:  # keep inside the money: this job's share of what is left
        spread = min(spread, int(max(0.0, MAX_USD - spent) / PER_CHAPTER_USD / SHARDS))
        if spread <= 0: print("money limit reached: nothing more to make", flush=True)
    rows = fn_json({"action": "chapters", "chapter_ids": ids})["chapters"] if ids else []
    if ids:  # owner, 20 Dec 2026: a chosen list is shared by all 5 jobs (same chapter in two courses stays in one job)
        keys = sorted({(r["lvl"], r["subj"], r["chapter"]) for r in rows})
        mine_ids = set(keys[SHARD::SHARDS])
        rows = [r for r in rows if (r["lvl"], r["subj"], r["chapter"]) in mine_ids]
        print(f"chosen chapters: {len(mine_ids)} of {len(keys)} in this job", flush=True)
    stop = ("done", "failed", "no_source", "needs_review")
    if spread > 0:
        known = sum(1 for r in every.values() if r["status"] in stop)
        got = fn_json({"action": "chapters", "spread": min(5000, (spread + known) * SHARDS)})["chapters"]
        order = []
        for r in got:
            k = (r["lvl"], r["subj"], r["chapter"])
            if k not in order: order.append(k)
        cids = {}
        for r in got: cids.setdefault((r["lvl"], r["subj"], r["chapter"]), []).append(r["chapter_id"])
        order = [k for k in order if every.get(min(cids[k]), {}).get("status") not in stop]
        mine = set(order[SHARD::SHARDS][:spread])  # every job takes its own share, so jobs never make the same chapter
        rows += [r for r in got if (r["lvl"], r["subj"], r["chapter"]) in mine]
    waiting = [r["chapter_id"] for r in state.values() if r["status"] not in stop]
    if waiting:
        rows += fn_json({"action": "chapters", "chapter_ids": waiting})["chapters"]
    groups = {}
    for r in rows:
        groups.setdefault((r["lvl"], r["subj"], r["chapter"]), {})[r["chapter_id"]] = r
    groups = {min(m): list(m.values()) for m in groups.values()}  # key: first chapter id of the group
    for cid, members in groups.items():
        ch = next(m for m in members if m["chapter_id"] == cid)
        if cid not in state:
            state[cid] = dict(every.get(cid) or {"chapter_id": cid, "lvl": ch["lvl"], "subject": ch["subject"],
                                                  "chapter": ch["chapter"], "status": "new", "tries": "0"})
            if ids: state[cid].update(status="new", tries="0")
        elif MANUAL and state[cid]["status"] == "failed":  # a chapter that failed before gets its hand-written notes now
            state[cid].update(status="new")
    save_state(state)
    todo = [cid for cid in groups if state[cid]["status"] not in stop]
    print(f"{len(todo)} chapter(s) to make with {MODEL} (job {SHARD + 1} of {SHARDS})", flush=True)
    if not todo: return

    first = {cid: next(m for m in groups[cid] if m["chapter_id"] == cid) for cid in todo}
    text, en, ws, wp, hi = {}, {}, {}, {}, {}

    if MANUAL:  # hand-written notes: checked like Claude's, then straight to the PDFs
        got = fn_json({"action": "manual", "chapter_ids": [m["chapter_id"] for c in todo for m in groups[c]]}).get("notes") or {}
        for cid in todo:
            ch = first[cid]
            note = next((got[m["chapter_id"]] for m in groups[cid] if m["chapter_id"] in got), None)
            if not note:
                print(f"  - no hand-written notes: {ch['chapter']}", flush=True)
                continue
            html = clean(note["en"])
            why = check(html, ch, last_try=True)
            if why:
                set_row(state, cid, status="failed", detail="hand-written: " + "; ".join(why))
                print(f"  ✗ hand-written {ch['chapter']}: {'; '.join(why)}", flush=True)
                continue
            en[cid] = html
            if note.get("hi") and not own_language(ch) and not no_hindi(ch):
                h = clean(note["hi"])
                bad = check(h, ch, hindi_copy=True, want_q=html.count('class="q"'))
                if bad: error(state[cid], "hindi copy (hand-written)", ", ".join(bad))
                else: hi[cid] = h
            set_row(state, cid, status="notes_ok", detail="hand-written")
            print(f"  ✓ hand-written notes: {ch['chapter']}", flush=True)

    # 1) chapter text
    for cid in ([] if MANUAL else todo):
        ch = first[cid]
        try:
            url, t = chapter_text(ch)
        except Exception as e:
            url, t = None, f"reading the chapter failed: {e}"
        if not url:  # no free official book: notes from the course syllabus, in Claude's own words
            text[cid] = ""
            print(f"  syllabus: {ch['course']} · {ch['chapter']} ({t})", flush=True)
            continue
        text[cid] = t
        print(f"  source ok: {ch['chapter']} ({len(t.split())} words) {url}", flush=True)

    # 2) notes + worksheets, with rewrites when a check fails
    fix, redo = {}, {}
    for round_no in range(MAX_TRIES):
        need = [cid for cid in text if cid not in en and state[cid]["status"] != "failed"]
        if not need: break
        reqs = {}
        redo_used = set(redo)
        for cid in need:
            if cid in redo:
                h0, nodes, marked = redo[cid]
                reqs[f"n-{cid}"] = rewrite_request([htmllib.unescape(nodes[k][2]).strip() for k in marked])
            else:
                reqs[f"n-{cid}"] = notes_request(first[cid], text[cid], fix.get(cid, ""))
            if MCQ_WS and cid not in ws:
                reqs[f"w-{cid}"] = ws_request(first[cid], text[cid])
            if cid not in wp and school(first[cid]):
                reqs[f"p-{cid}"] = wp_request(first[cid], text[cid])
            set_row(state, cid, status="notes_sent", tries=int(state[cid].get("tries") or 0) + 1)
        bid, res = run_batch(reqs)
        for cid in need:
            set_row(state, cid, notes_batch=bid)
            ch = first[cid]
            m = res.get(f"w-{cid}")
            if m is not None and cid not in ws:
                try:
                    if isinstance(m, str): raise RuntimeError(m)
                    add_usage(state, cid, m.usage, "worksheets")
                    ws[cid] = json.loads(text_of(m))
                except Exception as e:
                    error(state[cid], "worksheet", e)
            m = res.get(f"p-{cid}")
            if m is not None and cid not in wp:
                try:
                    if isinstance(m, str): raise RuntimeError(m)
                    add_usage(state, cid, m.usage, "written worksheets")
                    wp[cid] = json.loads(text_of(m))
                except Exception as e:
                    error(state[cid], "written worksheet", e)
            m = res.get(f"n-{cid}")
            try:
                if isinstance(m, str) or m is None: raise RuntimeError(m or "no answer")
                add_usage(state, cid, m.usage, "rewrite" if round_no and cid in redo_used else "notes")
                if cid in redo_used:
                    h0, nodes, marked = redo[cid]
                    html = apply_rewrite(h0, nodes, marked, json.loads(text_of(m))["items"])
                else:
                    html = clean(text_of(m))
                why = check(html, ch, last_try=round_no == MAX_TRIES - 1)
                hits = copied(html, text[cid])
                if hits:
                    why.append(f"{len(hits)} phrase(s) copied from the book, e.g. \"{hits[0]}\"")
                redo.pop(cid, None)
                if hits and len(why) == 1:
                    nodes, marked = mark_nodes(html, hits)
                    if marked:
                        redo[cid] = (html, nodes, marked)   # only copying is wrong: fix just those pieces
                if why:
                    fix[cid] = "; ".join(why)
                    print(f"  ✗ {ch['chapter']}: {fix[cid]}", flush=True)
                    error(state[cid], f"notes try {round_no + 1}", fix[cid])
                    if "different chapter" in why[0] and round_no < MAX_TRIES - 1:
                        text[cid] = ""; fix.pop(cid, None); ws.pop(cid, None); wp.pop(cid, None)  # wrong book page: use the syllabus instead
                    elif round_no == MAX_TRIES - 1:
                        set_row(state, cid, status="failed", detail=fix[cid])
                    continue
                en[cid] = html
                (WORK / f"{cid}.en.html").write_text(html)
                set_row(state, cid, status="notes_ok", detail="")
                print(f"  ✓ notes: {ch['chapter']}", flush=True)
            except Exception as e:
                fix[cid] = str(e)
                error(state[cid], f"notes try {round_no + 1}", e)
                if round_no == MAX_TRIES - 1: set_row(state, cid, status="failed", detail=str(e)[:200])

    # 3) Hindi copy (one translation of the English notes)
    need = [cid for cid in en if not own_language(first[cid]) and not no_hindi(first[cid])]
    if need and not MANUAL:
        bid, res = run_batch({f"h-{cid}": hindi_request(first[cid], en[cid]) for cid in need})
        for cid in need:
            set_row(state, cid, hindi_batch=bid)
            m = res.get(f"h-{cid}")
            try:
                if isinstance(m, str) or m is None: raise RuntimeError(m or "no answer")
                add_usage(state, cid, m.usage, "hindi")
                h = clean(text_of(m))
                bad = check(h, first[cid], hindi_copy=True, want_q=en[cid].count('class="q"'))
                if bad: raise RuntimeError(", ".join(bad))
                hi[cid] = h
            except Exception as e:
                error(state[cid], "hindi copy", e)

    # 4) PDFs + upload + register (notes, worksheets, hidden bank)
    for cid in en:
        ch, members = first[cid], groups[cid]
        try:
            name = f"itn-{slugify(ch['lvl'])[:30]}-{slugify(ch['chapter'])}-{cid[:8]}"
            path = f"materials/{ch['course_id']}/{name}.pdf"
            title = f"{ch['lvl']} · {ch['chapter']}"
            if len(title) > 90: title = title[:87] + "…"
            pdf_en, n = render(en[cid], name, title, "hi" if own_language(ch) else "en")
            key = path
            path = upload(pdf_en, key)
            upload_html(name, key)
            en_ids = [m["material_id"] or register(topic_id=m["topic_id"], course_id=m["course_id"],
                                                   title=f"{m['chapter']} — Complete Notes", file_path=path,
                                                   is_free=int(m["rank_in_subject"]) <= 2) for m in members]
            detail = f"{n} pages, {en[cid].count('<svg')} diagrams"
            if cid in hi:
                h1 = re.search(r"<h1>(.*?)</h1>", hi[cid], flags=re.S)
                hi_title = re.sub(r"<[^>]+>", "", h1.group(1)).strip() if h1 else ch["chapter"]
                pdf_hi, nh = render(hi[cid], name + "-hi", title, "hi")
                hpath = key[:-4] + "-hi.pdf"
                hpath = upload(pdf_hi, hpath)
                upload_html(name + "-hi", key[:-4] + "-hi.pdf")
                for eid in en_ids:
                    register(hindi_of=eid, title=f"{hi_title[:150]} — पूरे नोट्स", file_path=hpath)
                detail += f" + Hindi {nh} pages"
            status = "done"
            if cid in ws:
                levels, bank, bad = check_ws(ws[cid])
                # a question whose maths did not add up is left out; the rest of the worksheet goes live
                levels = {k: [q for q in v if not q.get("needs_review")] for k, v in levels.items()}
                publish = True
                for m in members:
                    for key, label, no in LEVELS:
                        if len(levels[key]) < 5 or not school(ch): continue
                        r = fn_json({"action": "worksheet", "course_id": m["course_id"], "chapter_id": m["chapter_id"],
                                     "title": f"{m['chapter']} — Worksheet ({label})", "level_no": no,
                                     "description": f"{label} level · {m['subject']}", "is_free": int(m["rank_in_subject"]) <= 2,
                                     "publish": publish, "questions": levels[key]})
                        if not r.get("ok"): raise RuntimeError(f"worksheet: {r}")
                    if bank:
                        fn_json({"action": "bank", "chapter_id": m["chapter_id"], "questions": bank})
                detail += f", worksheets {'/'.join(str(len(levels[k])) for k, _, _ in LEVELS)}, bank {len(bank)}"
                if bad: detail += f", {bad} question(s) left out (maths did not match)"
            else:
                detail += ", worksheets missing"
                status = "needs_review"
            if cid in wp:
                try:
                    detail += f", written worksheets {publish_papers(ch, members, wp[cid], name)}"
                except Exception as e:
                    error(state[cid], "written worksheet pdf", e)
                    detail += ", written worksheets failed"
            set_row(state, cid, status=status, detail=detail)
            print(f"  ✓ live: {ch['chapter']} — {detail}", flush=True)
        except Exception as e:
            set_row(state, cid, status="failed", detail=str(e)[:200])
            error(state[cid], "pdf/upload", e)
            print(f"  ✗ {ch['chapter']}: {e}", flush=True)

    # summary with the real token bill
    made = [r for r in state.values() if r.get("cost_usd")]
    if made:
        tin = sum(int(r["in_tokens"] or 0) for r in made)
        tout = sum(int(r["out_tokens"] or 0) for r in made)
        cost = sum(float(r["cost_usd"]) for r in made)
        per = cost / len(made)
        print(f"\nTOKENS: {len(made)} chapter(s), input {tin:,}, output {tout:,}, cost ${cost:.4f} (Batch price)")
        if lib.SIZES[0]:
            print(f"PDF SIZE: {lib.SIZES[0]} file(s), {lib.SIZES[1] / 1e6:.1f} MB made, {lib.SIZES[2] / 1e6:.1f} MB stored "
                  f"(avg {lib.SIZES[2] / lib.SIZES[0] / 1024:.0f} KB)")
        for k, (n, i, o) in KIND.items():
            print(f"  {k}: {n} request(s), input {i:,}, output {o:,} (avg out {o // max(n, 1):,})")
        print(f"PER CHAPTER: ${per:.4f}  →  10,771 chapters ≈ ${per * 10771:.0f}")


def main():
    if WP_PARTIAL:
        if len(lib.TOKEN) < 16: sys.exit("PIPELINE_TOKEN is missing")
        WORK.mkdir(parents=True, exist_ok=True)
        print(f"missing worksheet levels only; spent so far (all jobs): ${spent_all():.2f} of ${MAX_USD:.0f}", flush=True)
        backfill(MAX_USD - spent_all())
        return
    make_notes()
    if MANUAL or os.environ.get("CHAPTER_IDS", "").strip(): return
    wp_left = backfill(MAX_USD - spent_all())
    # Owner, 20 Dec 2026: Study Help (Class 1-12) and the Veda Hindi meaning in the same run as the last worksheets
    # (first it waited until no worksheet was left; now all three finish together by morning).
    if os.environ.get("EXTRA", "1") == "1":
        try:
            extra.run({"model": MODEL, "system": SYSTEM, "run_batch": run_batch, "text_of": text_of, "state_dir": STATE_DIR,
                       "shard": SHARD, "shards": SHARDS, "price": (PRICE_IN, PRICE_OUT, PRICE_CACHE_READ, BATCH)},
                      MAX_USD - spent_all())
        except Exception as e:
            print(f"STUDY HELP / VEDA stopped: {e}", flush=True)


if __name__ == "__main__":
    main()
