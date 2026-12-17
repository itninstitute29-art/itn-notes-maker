# ITN notes maker

Makes chapter notes (English + Hindi copy), Easy/Medium/Hard worksheets and a hidden question bank for the
ITN Knowledge Library app, from the official NCERT chapter text, with Claude Haiku through the Batch API.

- Python does the free work: finding the NCERT chapter, taking its text out (Tesseract OCR for old Hindi fonts),
  checking for copied text and maths answers, making PDFs and putting everything in the app.
- Claude only reads one chapter's text and writes. The textbook text is never copied into the notes.
- Progress: `chapters.csv`. Problems: `errors.csv`.

Run: Actions → **Make notes** → Run workflow.
