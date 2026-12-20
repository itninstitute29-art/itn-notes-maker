import base64, re, pathlib

D = pathlib.Path(__file__).parent
LOGO = base64.b64encode(open(D.parent / 'assets' / 'itn-logo-original.jpg', 'rb').read()).decode()
import os
EMAIL = os.environ.get('NOTES_EMAIL', '').strip()


def frac(m):
    n, d = m.group(1).strip(), m.group(2).strip()
    n, d = n.replace('-', '−'), d.replace('-', '−')
    return f'<span class="fr"><span class="n">{n}</span><span class="d">{d}</span></span>'


def M(s):
    # {a/b} -> stacked fraction; plain "-" before numbers -> real minus sign
    P = r'((?:[^{}/<]|<[^>]*>)+)'
    s = re.sub(r'\{' + P + '/' + P + r'\}', frac, s)
    return s


import sys
BODY = open(sys.argv[1]).read()
# --- no chapter numbers anywhere (every board/book numbers chapters differently) ---
BODY = re.sub(r'<h1>\s*Chapter\s+\d+\s*<br>\s*', '<h1>', BODY)
BODY = re.sub(r'(<h[1-6][^>]*>|<li>)\s*\d+(?:\.\d+)+\s*[:.\-–]?\s*', r'\1', BODY)  # "4.1 Title" in any heading -> "Title"
BODY = re.sub(r'Exercises\s+\d+\.(\d+)\s+to\s+\d+\.(\d+)', r'Exercises \1 to \2', BODY)
BODY = re.sub(r'Exercise\s+\d+\.(\d+)', r'Exercise \1', BODY)
BODY = re.sub(r'\b(Chapter|Ch\.?|Lesson|Unit)\s+\d+\s*[:.\-–]?\s*', '', BODY)
bad = re.findall(r'Chapter\s+\d+|\bCh\.?\s*\d+|<h[1-3][^>]*>\s*\d+\.\d+', BODY)
assert not bad, bad
TITLE = sys.argv[2]
OUT = sys.argv[3]
LANG = sys.argv[4] if len(sys.argv) > 4 else 'en'


CSS = """
@page { size: A4; margin: 26mm 16mm 20mm 16mm; }
body { font-family: 'DejaVu Sans', 'Noto Sans Devanagari', Arial, sans-serif; font-size: 11pt; color: #1b2440; line-height: 1.55; }
body::before { content: ''; position: fixed; top: 30%; left: 20%; width: 60%; height: 40%;
  background: url(data:image/jpeg;base64,LOGO) center/contain no-repeat; opacity: .05; z-index: -1; }
h1, h2, h3 { color: #0d2366; }
h2 { break-inside: avoid; font-size: 16pt; border-bottom: 3px solid #d4a017; padding-bottom: 4px; margin-top: 22px; page-break-after: avoid; }
h2.exh { break-inside: avoid; break-after: avoid; background: #0d2366; color: #fff; padding: 8px 12px; border: 0; border-radius: 6px; border-left: 8px solid #d4a017; }
h3 { font-size: 12.5pt; margin: 14px 0 6px; page-break-after: avoid; }
.fr { display: inline-flex; flex-direction: column; vertical-align: middle; text-align: center; margin: 0 2px; font-size: 92%; line-height: 1.15; }
.fr .n { border-bottom: 1.2px solid currentColor; padding: 0 3px; }
.fr .d { padding: 0 3px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; page-break-inside: avoid; }
th { background: #0d2366; color: #fff; font-weight: 600; }
th, td { border: 1px solid #c9cfe0; padding: 6px 8px; text-align: left; vertical-align: middle; }
tr:nth-child(even) td { background: #f6f7fb; }
.box { border-radius: 8px; padding: 10px 14px; margin: 10px 0; page-break-inside: avoid; }
.def { background: #eef2ff; border-left: 6px solid #0d2366; }
.tip { background: #fff8e6; border-left: 6px solid #d4a017; }
.check { background: #f1faf4; border-left: 6px solid #2e9e5b; }
.ans { display: block; color: #2e7d4f; font-size: 10pt; }
.ex { background: #fafbfe; border: 1px dashed #b9c2dc; border-radius: 8px; padding: 9px 13px; margin: 9px 0; page-break-inside: avoid; }
.q { margin: 10px 0; padding: 8px 12px; border-left: 4px solid #d4a017; background: #fffdf6; page-break-inside: avoid; }
.sol { margin-top: 6px; padding: 6px 10px; background: #f3f6fd; border-radius: 6px; }
.poem { font-style: italic; background: #fbf8ef; border-left: 4px solid #0d2366; padding: 8px 16px; margin: 10px 0; white-space: pre-line; page-break-inside: avoid; }
.words td:first-child { font-weight: 700; color: #0d2366; white-space: nowrap; }
.sol::before { content: 'Answer: '; font-weight: 700; color: #0d2366; }
.lead { font-size: 11.5pt; color: #3a4466; }
.toc li { margin: 3px 0; }
.ans-key { font-size: 10pt; background: #f3f6fd; padding: 8px 12px; border-radius: 6px; margin-top: 8px; }
.cover { height: 235mm; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; page-break-after: always; }
.clogo { width: 70mm; }
.kicker { margin-top: 10px; letter-spacing: 2px; color: #b8860b; font-weight: 700; font-size: 11pt; }
.cover h1 { font-size: 26pt; margin: 10px 0; }
.cover h1 span { font-size: 34pt; }
.tags span { display: inline-block; background: #0d2366; color: #fff; border-radius: 20px; padding: 4px 12px; margin: 4px; font-size: 10pt; }
.cnote { max-width: 140mm; color: #3a4466; margin-top: 16px; }
.cfoot { margin-top: 30px; color: #0d2366; font-weight: 600; border-top: 2px solid #d4a017; padding-top: 8px; }
svg { display: block; margin: 8px auto 0; }
.fig { margin: 12px auto; text-align: center; page-break-inside: avoid; }
.fig svg { width: 100%; max-width: 150mm; height: auto; max-height: 120mm; }
.fig figcaption { font-size: 9.5pt; color: #3a4466; font-style: italic; margin-top: 4px; }
body.hi { font-family: 'Noto Sans Devanagari', 'DejaVu Sans', sans-serif; line-height: 1.7; font-size: 11.2pt; }
body.hi .sol::before { content: 'हल: '; }
"""

def numline():
    # -2 to 1 in quarters; mark -7/4
    x0, unit, y = 40, 150, 40
    parts = []
    parts.append(f'<line x1="20" y1="{y}" x2="520" y2="{y}" stroke="#0d2366" stroke-width="2"/>')
    for k in range(-8, 5):
        x = x0 + (k + 8) * unit / 4
        big = k % 4 == 0
        parts.append(f'<line x1="{x}" y1="{y-(9 if big else 5)}" x2="{x}" y2="{y+(9 if big else 5)}" stroke="#0d2366" stroke-width="{2 if big else 1}"/>')
        if big:
            parts.append(f'<text x="{x}" y="{y+26}" font-size="13" text-anchor="middle" fill="#0d2366">{"−" if k<0 else ""}{abs(k)//4}</text>')
    xm = x0 + (-7 + 8) * unit / 4
    parts.append(f'<circle cx="{xm}" cy="{y}" r="6" fill="#d4a017"/>')
    parts.append(f'<text x="{xm}" y="{y-16}" font-size="13" text-anchor="middle" fill="#b8860b" font-weight="bold">−7/4</text>')
    return f'<svg width="540" height="75">{"".join(parts)}</svg>'

# (no @@...@@ / [[...]] code blocks here: the text comes from an AI model and is never run as code)
html = f"<!DOCTYPE html><html lang='{LANG}'><head><meta charset='utf-8'><style>{CSS}</style></head><body class='{LANG}'>{M(BODY)}</body></html>"
html = html if EMAIL else re.sub(r'\s*·\s*EMAIL', '', html)
html = html.replace('LOGO', LOGO).replace('EMAIL', EMAIL).replace('SVGLINE', numline())
OUTP = pathlib.Path(OUT); OUTP.parent.mkdir(parents=True, exist_ok=True)
open(str(OUTP) + '.html', 'w').write(html)

HEADER = f"""<div style="width:100%;font-size:10px;padding:0 16mm;display:flex;align-items:center;justify-content:space-between;color:#0d2366;font-family:Arial,'Noto Sans Devanagari'">
<div style="display:flex;align-items:center;gap:8px"><img src="data:image/jpeg;base64,{LOGO}" style="height:44px"><b style="font-size:13px">ITN Institute</b></div>
<div>{TITLE}</div></div>"""
PG = "पृष्ठ" if LANG == "hi" else "Page"
FOOTER = f"""<div style="width:100%;font-size:9px;padding:0 16mm;display:flex;justify-content:space-between;color:#555;font-family:Arial,'Noto Sans Devanagari';border-top:1px solid #d4a017;padding-top:4px">
<span>© 2026 ITN Institute{' · ' + EMAIL if EMAIL else ''}</span><span>{PG} <span class="pageNumber"></span> / <span class="totalPages"></span></span></div>"""
open(str(OUTP) + '.header.html', 'w').write(HEADER)
open(str(OUTP) + '.footer.html', 'w').write(FOOTER)
print('ok')
