"""Written practice worksheets (exam-paper style) for one chapter: 3 levels, each with sections like the board paper
and an answer key at the end. Made next to the notes; the online MCQ practice tests stay as they are."""
import html as htmllib
import re

PAPER_PROMPT = """Make 3 written practice worksheets (like a school/university exam paper) for this chapter for ITN Institute's app.

Course: {course}
Subject / book: {subject}
Chapter: {chapter}
Language: {language}

Exam pattern to follow: {pattern}

Write three papers: easy, medium, hard.
- Only important, exam-type questions: the kind that really come in {exam} exams for this chapter. No trivia.
- easy: direct questions on the main facts, terms and ideas (about 30 marks, time 45 minutes).
- medium: understanding and simple application (about 40 marks, time 60 minutes).
- hard: thinking, application, HOTS, case/source based and numericals where the chapter has them (about 50 marks, time 90 minutes).
- Every section has a clear title (for example "Section A — Objective Questions") and marks_each for its questions.
  For a multiple-choice question put the 4 choices in "options"; otherwise "options" is [].
- "answer" is the model answer a teacher would accept: short answers in 1-3 lines, long answers in proper points
  or steps (numericals: formula, working, final answer with unit). Write the answer in the same language as the question.
- Use plain text only (no HTML, no markdown). For a fraction write {{a/b}}. Use a new line between points.
- Facts must be correct and come from this chapter. Write every question in your own words; never copy sentences or
  textbook exercise questions word for word, and never use more than 6 words in a row from the chapter text.
{text}"""

ITEM = {"type": "object", "properties": {"q": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}},
                                          "answer": {"type": "string"}},
        "required": ["q", "options", "answer"], "additionalProperties": False}
SECTION = {"type": "object", "properties": {"title": {"type": "string"}, "marks_each": {"type": "integer"},
                                            "items": {"type": "array", "items": ITEM}},
           "required": ["title", "marks_each", "items"], "additionalProperties": False}
LEVEL = {"type": "object", "properties": {"time_min": {"type": "integer"}, "sections": {"type": "array", "items": SECTION}},
         "required": ["time_min", "sections"], "additionalProperties": False}
PAPER_SCHEMA = {"type": "object", "properties": {"easy": LEVEL, "medium": LEVEL, "hard": LEVEL},
                "required": ["easy", "medium", "hard"], "additionalProperties": False}


def pattern(ch):
    c = ch["course"]
    if "(ICSE)" in c or "ICSE" in ch["lvl"]:
        return "ICSE", ("ICSE board: Section A (compulsory) — objective and very short answer questions, 1 mark each; "
                        "Section B — short answer (2-3 marks) and long answer / structured questions (4-5 marks).")
    if ch["lvl"].startswith("Class "):
        n = int(re.sub(r"\D", "", ch["lvl"]) or 0)
        if n <= 5:
            return "school", ("Primary class worksheet: Section A — fill in the blanks, true/false, match or MCQ (1 mark); "
                              "Section B — very short answers (2 marks); Section C — short answers (3 marks). Simple language for young children.")
        return "CBSE / State Board", ("CBSE / State Board: Section A — objective (MCQ, fill in the blank, true/false, "
                                      "assertion-reason) 1 mark each; Section B — short answer (2-3 marks); "
                                      "Section C — long answer (5 marks), plus a case / source based question in the hard paper.")
    return "university", ("University exam: Section A — very short answer (2 marks); Section B — short answer / short notes "
                          "(5 marks); Section C — long answer / essay type (10 marks).")


def paper_request(ch, text, model, system, hindi, lang_note=""):
    exam, pat = pattern(ch)
    src = ("\nCHAPTER TEXT (for reference only):\n" + text) if text else \
        f"\nThere is no textbook text: base the questions on the standard syllabus of {ch['course']} for this chapter."
    p = PAPER_PROMPT.format(course=ch["course"], subject=ch["subject"], chapter=ch["chapter"], exam=exam, pattern=pat,
                            language=("Hindi (Devanagari)" if hindi else "English") + lang_note, text=src)
    return {"model": model, "max_tokens": 32000, "thinking": {"type": "disabled"},
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": PAPER_SCHEMA}},
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": p}]}


def check_paper(lv):
    """Returns the level with empty items removed, or None when it is too small to publish."""
    secs = []
    for s in lv.get("sections") or []:
        items = [i for i in s.get("items") or [] if len(str(i.get("q", "")).strip()) > 5 and str(i.get("answer", "")).strip()]
        for i in items:
            if len(i.get("options") or []) != 4: i["options"] = []
        if items: secs.append({"title": str(s.get("title") or "Section"), "marks_each": max(1, min(20, int(s.get("marks_each") or 1))), "items": items})
    n = sum(len(s["items"]) for s in secs)
    return {"time_min": max(15, min(180, int(lv.get("time_min") or 60))), "sections": secs} if n >= 6 and len(secs) >= 2 else None


def t(s):
    s = htmllib.escape(str(s).strip())
    return re.sub(r"\n+", "<br>", s)


CSS = """<style>
.wp-head{border:2px solid #0d2366;border-radius:8px;padding:10px 14px;margin-bottom:10px}
.wp-head h1{font-size:17pt;margin:0 0 6px;text-align:center}
.wp-head table{margin:4px 0 0}.wp-head td{border:0;padding:2px 6px;background:none!important}
.wp-inst{font-size:10pt;background:#f6f7fb;border-radius:6px;padding:6px 14px;margin:8px 0 12px}
.wp-sec{background:#0d2366;color:#fff;padding:6px 12px;border-radius:6px;border-left:8px solid #d4a017;font-size:12.5pt;margin:16px 0 8px;break-after:avoid}
.wp-q{display:flex;gap:8px;margin:7px 0;break-inside:avoid}.wp-n{font-weight:700;min-width:26px}.wp-t{flex:1}
.wp-m{white-space:nowrap;color:#0d2366;font-weight:600;font-size:10pt}
.wp-o{display:grid;grid-template-columns:1fr 1fr;gap:2px 18px;margin-top:3px}
.wp-key{break-before:page}.wp-a{margin:6px 0;padding:5px 10px;background:#f3f6fd;border-radius:6px;break-inside:avoid;font-size:10.3pt}
</style>"""

WORDS = {
    "en": dict(sub="Subject", chap="Chapter", lvl="Level", time="Time", mm="Maximum Marks", min="minutes",
               inst="General Instructions", key="Answer Key", marks="marks", mark="mark",
               rules=["All questions are compulsory.", "Marks for each question are shown on the right.",
                      "Read every question carefully before you write the answer.",
                      "Write answers in your own words; draw diagrams wherever they help.",
                      "Check the Answer Key at the end only after you finish."],
               levels={"easy": "Easy", "medium": "Medium", "hard": "Hard"}),
    "hi": dict(sub="विषय", chap="पाठ", lvl="स्तर", time="समय", mm="पूर्णांक", min="मिनट",
               inst="सामान्य निर्देश", key="उत्तर कुंजी", marks="अंक", mark="अंक",
               rules=["सभी प्रश्न अनिवार्य हैं।", "हर प्रश्न के अंक दाईं ओर दिए गए हैं।",
                      "उत्तर लिखने से पहले प्रश्न ध्यान से पढ़ें।", "उत्तर अपने शब्दों में लिखें।",
                      "अंत में दी गई उत्तर कुंजी पेपर पूरा करने के बाद ही देखें।"],
               levels={"easy": "आसान", "medium": "मध्यम", "hard": "कठिन"}),
}


def paper_html(ch, level, lv, lang):
    w = WORDS["hi" if lang == "hi" else "en"]
    total = sum(s["marks_each"] * len(s["items"]) for s in lv["sections"])
    out = [CSS, f'<div class="wp-head"><h1>{t(ch["chapter"])} — {w["levels"][level]}</h1><table>'
                f'<tr><td><b>{w["sub"]}:</b> {t(ch["subject"])}</td><td><b>{w["lvl"]}:</b> {w["levels"][level]}</td></tr>'
                f'<tr><td><b>{w["time"]}:</b> {lv["time_min"]} {w["min"]}</td><td><b>{w["mm"]}:</b> {total}</td></tr>'
                f'<tr><td colspan="2"><b>{w["chap"]}:</b> {t(ch["chapter"])} · {t(ch["course"])}</td></tr></table></div>',
           f'<div class="wp-inst"><b>{w["inst"]}</b><ol>' + "".join(f"<li>{r}</li>" for r in w["rules"]) + "</ol></div>"]
    n, key = 0, []
    for s in lv["sections"]:
        m = s["marks_each"]
        out.append(f'<div class="wp-sec">{t(s["title"])} <span style="float:right">({m} {w["mark"] if m == 1 else w["marks"]})</span></div>')
        for i in s["items"]:
            n += 1
            opts = ""
            if i["options"]:
                opts = '<div class="wp-o">' + "".join(f"<span>({c}) {t(o)}</span>" for c, o in zip("abcd", i["options"])) + "</div>"
            out.append(f'<div class="wp-q"><span class="wp-n">{n}.</span><span class="wp-t">{t(i["q"])}{opts}</span>'
                       f'<span class="wp-m">[{m}]</span></div>')
            key.append(f'<div class="wp-a"><b>{n}.</b> {t(i["answer"])}</div>')
    out.append(f'<div class="wp-key"><div class="wp-sec">{w["key"]}</div>{"".join(key)}</div>')
    return "\n".join(out), n
