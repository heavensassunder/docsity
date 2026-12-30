# Docsity Bulk Uploader

Uploads thousands of PDFs to Docsity automatically. For every file it:

1. **Reads the first pages** of the PDF and finds the **unit code** (e.g. `NURS 6531`)
2. **Searches the web** for that unit code to identify the **university**
3. **Asks an AI** to write the **title** and **description** (from the first 2 pages + unit code), pick the **subject**, **document type** and **typology**
4. **Compresses** the PDF (keeps it under Docsity's 30 MB limit, faster uploads)
5. **Fills the Docsity upload form** in a real browser and submits
6. **Moves the file** to your *Finished* folder and records progress, so runs can be resumed anytime

## Quick start (easiest — the .exe is built on GitHub)

Install **Google Chrome** on the Windows PC before running the app; the browser automation uses it when available.

1. Create a new repository on [github.com](https://github.com) (don't initialize it with a README).
2. Upload all the files from this project to it (web UI: **Add file → Upload files**, or use git — see below).
3. Go to the repo's **Actions** tab. The *Build Windows EXE* workflow runs automatically and produces **`DocsityUploader.exe`** as an artifact — download it and double-click to run. (Artifacts expire after 90 days; download promptly, or push again to rebuild.)
4. On first run:
   - Click **1. Login to Docsity**, log in in the browser window, close the browser. (Done once — the session is saved.)
   - Pick your **To upload** folder (put your PDFs there) and **Finished** folder.
   - Paste your **AI API key** (OpenAI, Anthropic or Gemini — a cheap/fast model is recommended, e.g. `gpt-4o-mini`).
   - Tick **TEST MODE**, put 2–3 PDFs in the folder, press **Start** and watch the browser fill the form. If it looks right, untick TEST MODE and run the full batch.

### Uploading with git instead

```bash
git init
git add .
git commit -m "Docsity bulk uploader"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPO.git
git push -u origin main
```

## Build the .exe yourself (optional)

Requires Python 3.11+ from python.org (tick *Add python.exe to PATH*). Then double-click **`build.bat`** — the exe appears in `dist\DocsityUploader.exe`. The app uses your installed Google Chrome for automation, so no extra browser download is needed.

## Settings explained

| Setting | What it does |
|---|---|
| Provider / Model / API key | Which AI reads your PDFs. Cheap models recommended (thousands of calls). |
| Price (points) | Docsity premium points charged per download (20–500). Same for every file. |
| Academic year | Default year selected on step 1 (AI can override if the document states one). |
| Delay min/max | Random wait between uploads — keeps Docsity from flagging the account as a bot. |
| Compress PDFs | Re-compress each PDF before upload; keeps the smaller version. Target MB is the goal size (limit is 30 MB). |
| TEST MODE | Fills the whole form but never clicks Upload and never moves files. Use this first! |
| Headless (config.json) | Hide the browser window. Default off so you can watch. |

## How the AI decides things

- **Unit code** → regex on page 1 (e.g. `NURS 6531`) → web search (`"NURS 6531" university course`) → the AI picks the university from the results.
- **Title / description** → written from the first 2 pages + unit code (title ≤ 90 chars, description ≤ 1000 chars, per Docsity's limits).
- **Subject / type / typology** → the AI picks from Docsity-style lists; the app searches Docsity's autocomplete and selects the match. If Docsity has no match, the file is logged and left for manual review — nothing is guessed silently.
- **Scanned PDFs** with no extractable text are skipped and logged (they'd need OCR).

## Good to know

- **Resume:** `progress.json` records every uploaded file. Close the app anytime — the next run skips what's done.
- **Billing modal:** appears once, on your first sale. The app pauses and tells you to fill it in the browser, then press Start again.
- **Docsity review:** uploaded documents take ~48 hours to be approved and appear in the store. That's on Docsity's side and doesn't block the tool.
- **Speed:** each file takes roughly 30–60 seconds plus the delay. 9,000 files = days of runtime — run it in batches or overnight.
- **Security checks:** if Docsity shows a Cloudflare/security page, keep the browser visible and complete the login manually. The app cannot bypass a security check.
- **Debugging:** if a step fails, a screenshot is saved in `logs\` so you can see exactly where it broke. If Docsity changes its page layout, those screenshots show what needs adjusting.

## Project layout

```
run.py                  entry point
build.bat               one-click Windows build
.github/workflows/      GitHub Actions: builds the .exe automatically
docsity_app/
  gui.py                dashboard window
  processor.py          the pipeline (scan -> AI -> compress -> upload -> move)
  uploader.py           Playwright automation of the Docsity form
  ai_analyzer.py        AI metadata (OpenAI / Anthropic / Gemini)
  web_search.py         unit code -> university (DuckDuckGo)
  compressor.py         PDF compression (PyMuPDF)
  pdf_reader.py         first-pages text extraction
  state.py              progress.json tracking
  config.py             settings (config.json)
```
