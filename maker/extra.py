"""After the Class 1-12 written worksheets are all made (owner, 20 Dec 2026):
  1) Study Help for every Class 1-12 notes PDF that has none yet: 20 student questions with answers (English + Hindi)
     and the chapter's word list, read from our own notes PDF (text taken out free with pdftotext).
  2) Simple Hindi meaning (bhavarth) of the Veda mantras that have none yet (25 mantras a request).
Both use the Batch API (half price) and count towards MAX_USD. Gemini keeps its own free queue; whichever writes first wins.
Progress: state/x-s<SHARD>.csv (one line per PDF or mantra group), so a stopped run carries on and nothing is paid twice.
"""
import csv, json, os, re, subprocess, time, urllib.error, urllib.request
from pathlib import Path

from lib import OUT, fn_json

QA_PER_USD = 0.003      # estimate per PDF (20 Q&A + words, English + Hindi)
VEDA_PER_USD = 0.003    # estimate per request of 25 mantras
VEDA_GROUP = 25
WORK = OUT / "extra"

STR = {"type": "string"}
QA_SCHEMA = {
    "type": "object",
    "properties": {
        "qa": {"type": "array", "items": {"type": "object", "properties": {
            "q_en": STR, "q_hi": STR, "a_en": STR, "a_hi": STR, "asks": STR, "keywords": STR},
            "required": ["q_en", "q_hi", "a_en", "a_hi", "asks", "keywords"], "additionalProperties": False}},
        "words": {"type": "array", "items": {"type": "object", "properties": {
            "term": STR, "term_hi": STR, "hinglish": STR, "meaning_en": STR, "meaning_hi": STR},
            "required": ["term", "term_hi", "hinglish", "meaning_en", "meaning_hi"], "additionalProperties": False}},
    },
    "required": ["qa", "words"],
    "additionalProperties": False,
}
VEDA_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "integer"}, "h": STR}, "required": ["id", "h"], "additionalProperties": False}}},
    "required": ["items"],
    "additionalProperties": False,
}

QA_PROMPT = """You are a kind, expert teacher for ITN Knowledge Library, a study app for Indian students.
Below is the text of our own study notes for this chapter: "{chapter}", subject "{subject}", course "{course}".

Write exactly 20 questions, with answers, that a real student asks while studying this chapter
(10 from the first half of the notes, 10 from the second half).
- Think like a student who is stuck: doubts, confusions, 'what does this word mean', 'why does this happen',
  'what is the difference between X and Y', 'how do I remember this', simple common-sense questions, and the
  most important exam questions. No two questions the same.
- a_en: correct, based on this chapter, simple words, friendly, like a teacher talking to the student.
  2 to 5 short sentences. Give a small everyday example when it helps. No markdown, no bullet symbols.
- q_en and a_en are always in English, even when the chapter is in Hindi.
- q_hi and a_hi: the same in simple Hindi (Devanagari). Keep technical words as students say them
  (for example 'GST', 'photosynthesis / प्रकाश संश्लेषण').
- asks: 4 to 6 other ways students type the same question, separated by ' | ' — mix English, Hindi
  (Devanagari) and Hinglish (Hindi in Roman letters, e.g. 'yield ka matlab kya hota hai').
- keywords: 5 to 10 search words, separated by spaces — English, Hindi and Hinglish spellings.

Also make the dictionary of this chapter: up to 30 important or difficult words / terms from the notes.
- For each: term (as written in the notes), term_hi (the Hindi word, Devanagari), hinglish (how students write
  it in Roman letters), meaning_en and meaning_hi (one or two simple sentences each, like a teacher explains).
Facts must be correct. Never invent facts. Write everything in your own words.
If the chapter itself is in Hindi, still fill every field.

NOTES TEXT:
{text}"""

VEDA_PROMPT = ("You are a careful Sanskrit scholar. For each Vedic mantra below, write its simple meaning (सरल भावार्थ) in clear, "
               "respectful, easy Hindi (Devanagari) for ordinary readers and students: 2 to 4 short sentences. Stay faithful to the "
               "words of the mantra; name the deity addressed (अग्नि, इन्द्र, सोम, वरुण…) where clear. Do not add stories, opinions, "
               "rituals or claims that are not in the mantra, and do not repeat the Sanskrit. Return one item per mantra with its id.\n\n")
NAME = {"rig": "Rigveda", "yajur": "Shukla Yajurveda", "sama": "Samaveda", "atharva": "Atharvaveda"}
FIELDS = ["key", "kind", "status", "tries", "cost_usd", "detail", "updated"]


def _state(state_dir, shard):
    return state_dir / f"x-s{shard}.csv"


def read_rows(p):
    if not p.exists(): return {}
    with open(p, newline="") as f:
        return {r["key"]: r for r in csv.DictReader(f)}


def spent(state_dir):
    return sum(float(r.get("cost_usd") or 0) for p in state_dir.glob("x-s*.csv") for r in read_rows(p).values())


def _cost(u, price):
    p_in, p_out, p_read, batch = price
    return batch * (((u.input_tokens or 0) + (u.cache_creation_input_tokens or 0)) * p_in +
                    (u.cache_read_input_tokens or 0) * p_read + (u.output_tokens or 0) * p_out) / 1e6


def pdf_text(url, key):
    WORK.mkdir(parents=True, exist_ok=True)
    path = WORK / f"{key[:8]}.pdf"
    req = urllib.request.Request(url, headers={"User-Agent": "ITN notes"})
    with urllib.request.urlopen(req, timeout=120) as r:
        path.write_bytes(r.read())
    text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True).stdout
    path.unlink(missing_ok=True)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:60000]


def run(ctx, left_usd):
    """ctx: dict(model, system, run_batch, text_of, state_dir, shard, shards, price=(in, out, cache_read, batch))."""
    if left_usd <= 0.2:
        print("STUDY HELP / VEDA: money limit reached", flush=True)
        return
    sd, shard, shards = ctx["state_dir"], ctx["shard"], ctx["shards"]
    sp = _state(sd, shard)
    rows = read_rows(sp)

    def save():
        with open(sp, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader()
            for r in rows.values(): w.writerow({k: r.get(k, "") for k in FIELDS})

    def stuck(key):
        r = rows.get(key)
        return r is not None and (r["status"] == "done" or int(r.get("tries") or 0) >= 3)

    reqs, jobs = {}, {}
    test = int(os.environ.get("EXTRA_LIMIT", "0") or 0)   # a small test run: this many PDFs and 1 Veda group a job
    # 1) Study Help (school notes PDFs)
    qa_budget = test or int(left_usd * 0.75 / QA_PER_USD)
    items = fn_json({"action": "qa_todo", "limit": 1000, "shard": shard, "shards": shards}).get("items", [])
    items = [it for it in items if not stuck(f"qa-{it['material_id']}")][:qa_budget]
    for it in items:
        key = f"qa-{it['material_id']}"
        try:
            text = pdf_text(it["url"], it["material_id"])
        except Exception as e:
            text = ""
            print(f"  ✗ PDF download {it['chapter']}: {e}", flush=True)
        r = rows.setdefault(key, {"key": key, "kind": "qa", "tries": "0", "cost_usd": "0"})
        if len(text.split()) < 120:
            r.update(status="failed", tries=str(int(r["tries"]) + 1), detail="could not read the notes PDF",
                     updated=time.strftime("%Y-%m-%d %H:%M"))
            continue
        p = QA_PROMPT.format(chapter=it.get("chapter") or it.get("title") or "", subject=it.get("subject") or "",
                             course=it.get("course") or "", text=text)
        reqs[key] = {"model": ctx["model"], "max_tokens": 24000, "thinking": {"type": "disabled"},
                     "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": QA_SCHEMA}},
                     "system": [{"type": "text", "text": ctx["system"], "cache_control": {"type": "ephemeral"}}],
                     "messages": [{"role": "user", "content": p}]}
        jobs[key] = ("qa", it)
    # 2) Veda Hindi meaning
    left_after = left_usd - len(reqs) * QA_PER_USD
    veda_groups = 1 if test else int(max(0, left_after) / VEDA_PER_USD)
    if veda_groups > 0:
        got = fn_json({"action": "veda_todo", "limit": 1000, "shard": shard, "shards": shards}).get("items", [])
        for i in range(0, len(got), VEDA_GROUP):
            if veda_groups <= 0: break
            grp = got[i:i + VEDA_GROUP]
            key = f"veda-{grp[0]['id']}-{grp[-1]['id']}"
            if stuck(key): continue
            lst = [{"id": int(m["id"]), "ref": f"{NAME.get(m['veda'], m['veda'])} " +
                    (str(m["num"]) if m["veda"] == "sama" else f"{m['part']}.{m['num']}" if m["veda"] == "yajur"
                     else f"{m['part']}.{m['sukta']}.{m['num']}"), "sa": m["sa"]} for m in grp]
            reqs[key] = {"model": ctx["model"], "max_tokens": 16000, "thinking": {"type": "disabled"},
                         "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": VEDA_SCHEMA}},
                         "messages": [{"role": "user", "content": VEDA_PROMPT + json.dumps(lst, ensure_ascii=False)}]}
            jobs[key] = ("veda", grp)
            rows.setdefault(key, {"key": key, "kind": "veda", "tries": "0", "cost_usd": "0"})
            veda_groups -= 1
    if not reqs:
        save()
        print("STUDY HELP / VEDA: nothing left for this job", flush=True)
        return
    for key in reqs:
        r = rows[key]
        r.update(status="sent", tries=str(int(r.get("tries") or 0) + 1), updated=time.strftime("%Y-%m-%d %H:%M"))
    save()
    n_qa = sum(1 for k in jobs if jobs[k][0] == "qa")
    print(f"\nSTUDY HELP: {n_qa} PDF(s)   VEDA: {len(jobs) - n_qa} group(s) of up to {VEDA_GROUP} mantras", flush=True)
    _, res = ctx["run_batch"](reqs)
    ok_qa = ok_veda = 0
    for key, (kind, data) in jobs.items():
        r = rows[key]
        m = res.get(key)
        try:
            if isinstance(m, str) or m is None: raise RuntimeError(m or "no answer")
            r["cost_usd"] = f"{float(r.get('cost_usd') or 0) + _cost(m.usage, ctx['price']):.5f}"
            out = json.loads(ctx["text_of"](m))
            if kind == "qa":
                g = fn_json({"action": "qa_save", "material_id": data["material_id"], "qa": out.get("qa", []),
                             "words": out.get("words", []), "model": ctx["model"]})
                if not g.get("ok"): raise RuntimeError(str(g)[:200])
                r.update(status="done", detail=f"{g.get('questions', '')} Q&A, {g.get('words', '')} words {g.get('skipped', '')}".strip())
                ok_qa += 1
            else:
                g = fn_json({"action": "veda_save", "items": out.get("items", [])})
                if not g.get("ok"): raise RuntimeError(str(g)[:200])
                r.update(status="done" if int(g.get("saved") or 0) >= 0.8 * len(data) else "failed", detail=f"{g.get('saved', 0)}/{len(data)} saved")
                ok_veda += int(g.get("saved") or 0)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:150]
            r.update(status="failed", detail=f"HTTP {e.code}: {body}")
            print(f"  ✗ {key}: HTTP {e.code} {body}", flush=True)
        except Exception as e:
            r.update(status="failed", detail=str(e)[:200])
            print(f"  ✗ {key}: {e}", flush=True)
        r["updated"] = time.strftime("%Y-%m-%d %H:%M")
        save()
    print(f"STUDY HELP saved: {ok_qa} PDF(s)   VEDA saved: {ok_veda} mantra(s)", flush=True)
