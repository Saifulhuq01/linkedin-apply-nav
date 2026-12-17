# Apply-Nav 🧭
### AI-Powered Job Application Dashboard

Apply-Nav is a locally-run, semi-automated job application tool for LinkedIn. It searches for jobs, scores them against your resume using AI, and automates the Easy Apply flow — while keeping you in full control through a **Human-in-the-Loop (HITL)** architecture.

Supports LinkedIn Easy Apply, Workday, Greenhouse, Lever, and other ATS portals with semi-automated form filling.

---

## ✨ Key Features

- **🎨 Premium Dashboard UI** — Dark mode glassmorphism interface with real-time streaming logs, match analytics, and application history tracking.
- **🧠 AI-Powered Job Matching** — Scores jobs against your resume (0-100) using Gemini or Ollama (local). Highlights matching skills, skill gaps, and generates personalized outreach notes.
- **⚡ LLM Answer Cache** — Screening question answers are normalized and cached locally (`data/answer_cache.json`) to prevent redundant LLM calls, minimizing latency and API costs.
- **🤖 Multi-ATS Automation** — Handles LinkedIn Easy Apply, Workday, Greenhouse, and unknown ATS portals. Auto-fills forms, uploads resume, pauses for HITL on complex fields.
- **🛡️ Account Safety & Circuit Breaker** — Multi-level protection with hourly/daily rate limits and a session health circuit breaker that trips after 3 failures for a 5-minute safety cooldown.
- **⚙️ Saved Search Profiles** — Save and trigger custom search configurations (keywords, locations, search depths) directly from the dashboard sidebar.
- **📊 Application History** — SQLite-backed tracking of every application with stats, dedup prevention, and searchable history.
- **📄 Resume Management** — Upload PDF via drag-and-drop, automatic text extraction for AI scoring.
- **🔧 Zero Hardcoded PII** — All personal data lives in `config.local.yaml` (gitignored). Anyone can fork and use this tool.


---

## 📂 Project Structure

```text
apply-nav/
├── templates/
│   ├── index.html                  # Main UI (~220 lines, modular)
│   ├── css/
│   │   ├── styles.css              # Core design system
│   │   └── components.css          # Component-specific styles
│   └── js/
│       ├── websocket.js            # WebSocket connection manager
│       ├── search.js               # Job search & display
│       ├── apply.js                # Apply modal & HITL flow
│       ├── resume.js               # Resume upload
│       ├── config.js               # User profile management
│       ├── history.js              # Application history table
│       ├── setup.js                # First-run checklist + Connect LinkedIn
│       ├── coach.js                # Career Coach guided flow
│       └── people.js               # People to contact + message drafts
├── ats_handlers/
│   ├── base.py                     # Abstract ATS handler
│   ├── easy_apply.py               # LinkedIn Easy Apply handler
│   ├── workday.py                  # Workday semi-automation
│   ├── greenhouse.py               # Greenhouse automation
│   └── hitl_fallback.py            # Generic HITL fallback
├── job_applier_dashboard.py        # FastAPI backend server
├── db.py                           # SQLite state persistence
├── resume_manager.py               # PDF upload & text extraction
├── llm_adapter.py                  # Multi-provider LLM abstraction
├── ats_router.py                   # ATS type detection & routing
├── answer_cache.py                 # Cache for screening-question answers
├── linkedin_login.py               # One-time LinkedIn sign-in window
├── resume_pdf.py                   # Turns resume text into a clean PDF
├── outreach.py                     # Finds people for a job, drafts messages
├── pyproject.toml                  # Dependencies (installed by uv)
├── config.yaml                     # Configuration template (committed)
├── config.local.yaml               # Your config with secrets (gitignored)
├── run_dashboard.bat               # Windows startup script
├── run_dashboard.sh                # Linux/macOS startup script
├── LICENSE                         # MIT License
└── README.md
```

---

## 🚀 Getting Started

You only need **[uv](https://docs.astral.sh/uv/)** — it installs the right Python (3.13) and every package for you.

| OS | Install uv |
|---|---|
| Fedora | `sudo dnf install uv` |
| Ubuntu / macOS | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Windows | `winget install --id=astral-sh.uv -e` |

### 1. Get the code and start it

```bash
git clone https://github.com/Saifulhuq01/linkedin-apply-nav.git
cd linkedin-apply-nav
./run_dashboard.sh        # Windows: run_dashboard.bat
```

The first run downloads Python, the packages and a private Chromium (~200 MB, one time only).
After that it starts in a few seconds. The dashboard opens at `http://localhost:8000`.

### 2. Follow the "Getting started" checklist on the dashboard

1. **Connect LinkedIn** — opens a browser window; sign in yourself (2FA/captcha are fine).
   Apply-Nav never sees your password; the session is kept in `~/.apply-nav/browser-profile`.
2. **Settings** — fill in your name, email, phone, notice period, etc. (saved to `config.local.yaml`, never committed).
3. **Upload your resume** (PDF) in the sidebar.
4. *Optional:* add a Gemini API key in Settings for AI matching. Without one, a keyword matcher is used.

Command-line sign-in also works: `uv run python linkedin_login.py`

---

## 🎯 Career Coach (guided flow)

The first tab walks you through everything in order:

1. **Role** — tell it the job you want and where.
2. **Resume** — upload your current PDF.
3. **Suggestions** — AI reviews the resume *for that role*: fit score, strengths, gaps, missing keywords and concrete fixes (untick any you don't want).
4. **Better version** — AI rewrites the resume using only facts you gave it; anything it can't know becomes an `[add …]` placeholder you must fill in. Edit freely, then save — it becomes a clean PDF and your active resume.
5. **Job picks** — searches LinkedIn for the role and ranks every job against your new resume, with the reasons.
6. **Apply** — one click opens the application; you confirm before anything is submitted.

Without an AI key, steps 3–4 fall back to basic checks and manual editing.

## 🤝 People to contact (for any job — Easy Apply or company site)

Most jobs are applied for on the company's own site (Workday, Greenhouse…). For those, reaching the right person
matters more than the form. Click **People** on any job and Apply-Nav:

- reads the job's *hiring team* / *people you can reach out to* box,
- searches the company's LinkedIn People page for **recruiters / HR**, **engineering leaders** (managers, directors, CTO/VP)
  and **senior engineers** — your city first — and keeps only people whose headline actually fits,
- drafts for each person a **connection note (≤ 200 characters)** and a **personal message**, using only facts from your resume.

Nothing is sent automatically: copy the text, open the profile, and send it yourself.

## 🌤️ Using it from Sky

[Sky](https://github.com/Saifulhuq01/sky) (your personal AI assistant) drives Apply-Nav: share a LinkedIn job link
with Sky and it reads the job, checks the fit against your resume, writes messages, and opens the application here
(`POST /api/jobs/import` then Apply). You still answer the questions and confirm the submit in this dashboard.

## 🔑 Checking your AI key

Settings → AI provider → **Test key** makes one tiny request and tells you plainly whether the key works,
is invalid, or has hit today's free limit.

---

## 🛠️ How It Works

```mermaid
graph TD
    A[Upload Resume PDF] --> B[Configure Profile in Settings]
    B --> C[Enter Search Keywords]
    C --> D[Fetch Jobs from LinkedIn]
    D --> E[AI Scores Resume vs Job Description]
    E --> F[Select Job & Click Apply]
    F --> G{ATS Type?}
    G -->|Easy Apply| H[15-step Form Automation]
    G -->|Workday| I[Semi-automated + HITL]
    G -->|Greenhouse| J[Auto-fill Standard Form]
    G -->|Unknown| K[AI-Guided Manual Mode]
    H --> L[Review & Submit]
    I --> L
    J --> L
    K --> L
    L --> M[Recorded in SQLite History]
```

### AI Scoring

With a Gemini API key (free tier available), the system:
1. Reads your extracted resume text
2. Analyzes job descriptions for skill requirements
3. Calculates a match score (0-100) with detailed rationale
4. Highlights matched skills and gaps
5. Generates personalized outreach messages

Without an API key, a keyword heuristic provides basic matching.

---

## ⚙️ Configuration

All configuration lives in `config.local.yaml` (gitignored):

| Section | Key | Description |
|---|---|---|
| `user` | `first_name`, `last_name`, `email`, `phone`, `city` | Auto-fill data for applications |
| `llm.provider` | `gemini` or `ollama` | AI provider selection |
| `llm.gemini.api_key` | Your Gemini API key | Or set `GEMINI_API_KEY` env var |
| `safety.max_applies_per_hour` | Default: 5 (max 15) | Rate limiting |
| `safety.max_applies_per_day` | Default: 25 (max 60) | Daily cap |

---

## 🔒 Security & Privacy

- **100% Local** — All data stays on your machine. No external servers except the chosen LLM API.
- **No PII in Source** — All personal data is in `config.local.yaml` (gitignored).
- **Rate Limiting** — Configurable hourly/daily caps prevent LinkedIn account flags.
- **HITL Safety** — Never submits without explicit user confirmation.
- **Ollama Support** — Use a local LLM for zero data leaving your machine.

---

## ⚠️ Disclaimer

Automating LinkedIn is against LinkedIn's User Agreement and can get an account restricted.
Apply-Nav keeps you in the loop (you confirm every submission) and rate-limits itself, but you use it at your own risk.
Not affiliated with LinkedIn or Microsoft.

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/my-feature`)
3. Make your changes
4. Submit a pull request

The codebase is modular — each ATS handler, JS module, and CSS file is independent.

---

## 📄 License

This project is licensed under the **MIT License**. See [LICENSE](./LICENSE) for details.
