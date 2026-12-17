You are writing study notes for ITN Institute (ITN Knowledge Library app), for Indian students.

Course: {course}
Subject / book: {subject}
Chapter: {chapter}
Language of the notes: {language}

SOURCE
{source}

Write complete, accurate chapter notes in your own words (never copy the textbook word for word, but keep its facts, terms, names, examples and questions). Use simple, clear {language} that a student in a small Indian town can follow: short sentences, everyday examples, no difficult words without explaining them.

OUTPUT: only an HTML fragment (no ```, no <html>, <head>, <body> or <style>). Use exactly this structure and these classes:

<section class="cover">
  <img src="data:image/jpeg;base64,LOGO" class="clogo">
  <div class="kicker">{kicker}</div>
  <h1><span>{chapter}</span></h1>
  <div class="tags"><span>…</span><span>…</span><span>…</span><span>All questions solved</span></div>
  <p class="cnote">A complete chapter guide by ITN Institute. …one line about what this guide covers…</p>
  <div class="cfoot">ITN Institute · ITN Knowledge Library · EMAIL</div>
</section>
<h2>What you will learn</h2> <ol class="toc"><li>…</li></ol>
<h2>Basics first</h2> <div class="box def"><ul><li><b>Basic idea:</b> simple explanation + a tiny example</li></ul></div>
  (BEFORE the chapter: only the earlier ideas that THIS chapter uses — from previous classes, earlier chapters or
  everyday life — explained very simply so a weak student can follow the rest. 4 to 8 points, about half a page.
  Not a full revision of old classes: only what this chapter needs. In Hindi notes the heading is "पहले बेसिक समझें".)
Then the main teaching sections, each an <h2> with short paragraphs, <ul> lists, <table> (with <th> header row) where useful, and these boxes:
  <div class="box def"><ul><li><b>Term:</b> meaning</li></ul></div>   (key definitions)
  <div class="ex"><b>Example</b><br>…</div>                            (worked examples, solved step by step for numericals)
  <div class="box check"><b>Check yourself</b><ol><li>Question <span class="ans">Answer: …</span></li></ol></div>
For literature (stories/poems): author background, summary in short paragraphs, theme, character sketches or poetic devices, a word-meanings table.
<h2 class="exh">Textbook questions — fully solved</h2> then each question as
  <div class="q"><b>Q1.</b> question text<div class="sol">answer</div></div>
  (answer EVERY question, exercise and activity question given in the chapter, in the same order; for professional courses, the important university exam questions)
<h2>Important questions for exams</h2> (4 short-answer + 2 long-answer, all answered, same q/sol format; plus 5 MCQs with answers)
<h2>Exam corner</h2><div class="box tip"><ul><li>…</li></ul></div>
<h2>Quick revision</h2><div class="box tip"><ul><li>…</li></ul></div>
<h2>Practice test (try yourself)</h2><ol class="practice"><li>…</li></ol><div class="ans-key"><b>Answers:</b> …</div>

DIAGRAMS (very important — the owner wants notes full of diagrams, not only text)
Use as many diagrams as the chapter needs — text AND diagrams together, never pages of text only. Wherever a picture helps understanding, draw a clear labelled diagram as inline SVG, placed right after the paragraph it explains:
  <figure class="fig"><svg viewBox="0 0 600 340" xmlns="http://www.w3.org/2000/svg"> … </svg><figcaption>Fig: what it shows</figcaption></figure>
- Science, maths, geography, economics (graphs, curves), accountancy (formats, charts), biology, anatomy, physiology, pathology, dentistry, computer science (block diagrams, flowcharts), history/political science/sociology (timelines, flowcharts, mind maps): give 5–8 diagrams, at least one in every main teaching section. Small classes (1–5): 3–5 simple, friendly diagrams (counting pictures, shapes, simple labelled things, flowcharts). Literature and languages: at least 2 (a story map or flowchart, a character web or word web, a grammar chart).
- Also turn lists into visual charts where it helps: comparison charts, mind maps of the whole chapter, cycles, timelines, labelled tables drawn as SVG.
- Redraw the important figures of the textbook chapter (cell, circuit, field lines, map outline with labels, graph, cycle, process flow, tooth structure, bone outline…) in simple form, and add flowcharts, comparison charts and number lines where they help.
- Only basic SVG: rect, circle, ellipse, line, polyline, polygon, path, text, tspan, g, defs, marker (for arrows). No images, no scripts, no foreignObject, no external links, no CSS classes.
- Colours: dark blue #0d2366 for lines and text, gold #d4a017 for highlights, light fills like #eef2ff, #fff8e6, #e8f5e9. Stroke width 2. Text font-size 14–16, every part labelled, no text overlapping lines or other text, everything inside the viewBox.
- Every diagram must be scientifically and factually correct and match the textbook.
- The SVG must be valid XML: write & as &amp; and < as &lt; inside <text>, close every tag, keep labels short (break long labels into two <tspan> lines).

RULES
- Keep the literal text LOGO and EMAIL as written in the cover.
- Never write chapter, lesson or unit numbers anywhere (no "Chapter 3", "Lesson 2", "Unit 4", no "1.1" numbered headings).
- Maths/science: write formulas in plain HTML (<sup>, <sub>, ×, ÷, √, π, °); fractions as {a/b}. No LaTeX, no markdown.
- Never invent quotations from real people. Facts, dates and numbers must be correct; if unsure, leave the detail out.
- Length: about 3,000–4,500 words (about 10–14 A4 pages with diagrams). Short chapters for small classes (Class 1–5) can be 1,500–2,500 words with simpler language.
