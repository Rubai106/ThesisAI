<div align="center">

# ThesisAI

**An AI research assistant for thesis and academic writing — search, analyse, outline, draft, cite, and export, with your own API key.**

[![Live Demo](https://img.shields.io/badge/Live%20Demo-thesisai--one--lake.vercel.app-000000?style=for-the-badge&logo=vercel)](https://thesisai-one-lake.vercel.app)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1-000000?style=for-the-badge&logo=flask)](https://flask.palletsprojects.com/)
[![Vercel](https://img.shields.io/badge/Hosted%20on-Vercel-000000?style=for-the-badge&logo=vercel)](https://vercel.com/)

</div>

ThesisAI is a Flask web app (with a Rich CLI) built around an OpenAI-compatible function-calling agent. It can search the web for papers, analyse and compare research, generate outlines, chapter and abstract drafts, paraphrase, format citations, design experiments, prepare viva questions, parse uploaded PDFs, and export to Word, LaTeX, or Markdown. Each user brings their own provider key — GitHub Models, OpenAI, Groq, OpenRouter, Together AI, or a local Ollama model (no key needed) — so there is no shared quota. With no key configured the app still runs: memory, progress, drafts and exports work, and AI requests return an honest "no key configured" message instead of failing.

> **Honest limitations**
> - On the hosted Vercel demo, per-user data lives in ephemeral `/tmp` storage: conversations and memory can reset on cold starts. Run it locally for persistent data.
> - Agent iterations are capped lower on Vercel (5) than locally (15), and each request has a 60-second serverless limit.
> - Output quality, speed, and quota depend entirely on your own provider key/model.
> - Generated citations, references, and drafts **must be verified by you** before use — models can invent sources. ThesisAI is a drafting and research aid, not a substitute for your own academic work.
> - Web search uses DuckDuckGo's HTML results page; it is **not** a direct arXiv, Google Scholar, IEEE or ACM search, and results can be thin or blocked. Verify every source before citing it.
> - API keys entered in Settings are stored in your browser's local storage **and** in your per-user settings file on the server, in plain text. On a shared/hosted deployment, prefer a limited-scope key or run ThesisAI locally.
> - Bibliography export only formats fields actually recorded for a paper; missing author/year are marked `[Author missing]` / `[Year missing]`, never invented.

---

## Features

- **Web Search** — DuckDuckGo web search for papers, datasets, and documentation (not a direct arXiv/Scholar/IEEE/ACM API; verify results)
- **Paper Analysis** — Analyze and compare research papers side-by-side
- **Thesis Outline Generation** — Auto-generate structured thesis outlines
- **Chapter Drafting** — Write full chapter drafts with proper academic tone
- **Abstract Generation** — Generate a structured abstract draft (150–300 words) to verify and edit
- **Writing Improvement** — Refine academic writing for clarity and style
- **Paraphrasing** — Rephrase text while preserving meaning (a rewriting aid; still cite the source — no plagiarism-free guarantee)
- **Citation Generation** — Format citations (APA/IEEE/Harvard) from recorded fields; missing fields are marked, not invented
- **Experiment Design** — Suggest experiment methodologies for your research
- **Code Generation** — Generate research-related code snippets
- **Viva Preparation** — Generate potential viva/defense questions
- **Research Timeline** — Plan and schedule your research milestones
- **PDF Upload & Parsing** — Upload PDFs and extract text for analysis
- **Export** — Export to Word (.docx), LaTeX (.tex), Markdown, and bibliography files
- **Conversation Memory** — Persistent memory across sessions
- **Multi-Conversation Support** — Manage multiple research threads
- **Per-User API Keys** — Each user brings their own API key (no shared quota)
- **Multi-Provider Support** — GitHub Models, OpenAI, Groq, OpenRouter, Together AI, Ollama
- **Web UI** — Clean, dark-themed browser interface via Flask

## Quick Start

### 1. Clone & Install

```bash
git clone https://github.com/Rubai106/ThesisAI.git
cd ThesisAI
pip install -r requirements.txt
```

### 2. Configure API Key

Create a `.env` file from the example:

```bash
cp .env.example .env
```

Edit `.env` and add your API key:

```env
# Option A: GitHub Models (free, limited)
# Get a token at https://github.com/settings/tokens
GITHUB_TOKEN=ghp_your-token-here
GITHUB_MODEL=gpt-4o-mini
GITHUB_BASE_URL=https://models.inference.ai.azure.com

# Option B: OpenAI
# GITHUB_TOKEN=sk-your-openai-key
# GITHUB_MODEL=gpt-4o-mini
# GITHUB_BASE_URL=https://api.openai.com/v1

# Option C: Groq (free, generous limits)
# GITHUB_TOKEN=gsk_your-groq-key
# GITHUB_MODEL=llama-3.3-70b-versatile
# GITHUB_BASE_URL=https://api.groq.com/openai/v1
```

### 3. Run

```bash
python app.py
```

Open **http://localhost:5000** in your browser.

### CLI Mode (optional)

```bash
python main.py
```

## Per-User API Keys

Each user can set their **own API key** via the **Settings** button in the UI. This means:

- **No shared quota** — each user's API usage is independent
- **No overlap** — one user hitting their limit doesn't affect others
- **Storage, honestly:** the key is kept in your browser's local storage and in your per-user `settings.json` on the server, in plain text (on Vercel that is ephemeral `/tmp`). It is only sent to the provider endpoint you configured. Switching provider clears the previous provider's key instead of reusing it. Ollama needs no key.

### Supported Providers

| Provider | Free Tier | How to Get a Key |
|---|---|---|
| **GitHub Models** | Yes (limited) | [github.com/settings/tokens](https://github.com/settings/tokens) |
| **OpenAI** | No (paid) | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| **Groq** | Yes (generous) | [console.groq.com/keys](https://console.groq.com/keys) |
| **OpenRouter** | Pay-per-use | [openrouter.ai/keys](https://openrouter.ai/keys) |
| **Together AI** | Free credits | [api.together.xyz/settings/api-keys](https://api.together.xyz/settings/api-keys) |
| **Ollama** | Unlimited (local) | [ollama.com/download](https://ollama.com/download) |

## Slash Commands

| Command | Description |
|---|---|
| `/help` | Show all available commands |
| `/topic <topic>` | Set your thesis topic |
| `/area <area>` | Set research area |
| `/method <method>` | Set methodology |
| `/outline` | Generate a full thesis outline |
| `/write <chapter>` | Draft a thesis chapter |
| `/abstract` | Generate a thesis abstract |
| `/references` | Generate bibliography (APA/IEEE/Harvard) |
| `/timeline` | Create a research timeline |
| `/paraphrase <text>` | Paraphrase text in academic style |
| `/viva` | Generate viva/defense questions |
| `/progress` | View thesis completion dashboard |
| `/deadline <date>` | Set submission deadline (e.g. `2027-06-30`) |
| `/supervisor <name>` | Set supervisor |
| `/university <name>` | Set university |
| `/reset` | Clear conversation (memory persists) |
| `/memory` | View stored thesis context |

The same commands work in the CLI (`python main.py`), which also runs without a key for the non-AI commands. `/outline`, `/write`, `/abstract`, `/references`, `/timeline` and `/viva` output auto-saves to your drafts. `GET /api/health` returns a liveness check.

## Tech Stack

- **Backend:** Python, Flask, OpenAI SDK
- **Frontend:** Vanilla HTML/CSS/JS
- **AI:** OpenAI-compatible API (GitHub Models, OpenAI, Groq, etc.)
- **Hosting:** Vercel (serverless)

## Tests

```bash
python -m unittest discover -s tests -v
```

The smoke tests use Flask's test client with no API key configured.

## Vercel Deployment

This project is configured for Vercel's Python runtime with `api/index.py` as the entrypoint.
Python 3.12 or newer is recommended.
