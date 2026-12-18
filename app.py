"""ThesisAI — Web interface (Flask)

Run:  python app.py
Then open http://localhost:5000 in your browser.
"""

import json
import os
import uuid
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, send_file
import config
from agent.thesis_ai import ThesisAI, NO_KEY_MESSAGE
from agent.progress import build_progress_dashboard
from agent.export import (
    extract_pdf_text,
    save_draft_markdown,
    export_to_word,
    export_to_latex,
    export_conversation,
    generate_bibliography_file,
)

_PROJECT_ROOT = os.path.dirname(__file__)
_STATIC_DIR = os.path.join(_PROJECT_ROOT, "static")

app = Flask(__name__, static_folder=_STATIC_DIR)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB upload limit

# Per-user agent instances and last responses
_agents: dict[str, ThesisAI] = {}
_last_responses: dict[str, str] = {}
# Which stored conversation each agent's in-memory context was seeded from
_agent_conv_ids: dict[str, str] = {}

# ── User ID helper ───────────────────────────────────────────────

import re as _re

def _get_user_id() -> str:
    """Extract a sanitised user ID from the X-User-ID header."""
    uid = request.headers.get("X-User-ID", "default")
    # Sanitise: allow only alphanumeric and hyphens
    uid = _re.sub(r"[^a-zA-Z0-9\-]", "", uid)[:64]
    return uid or "default"


def _safe_join(base: str, name: str) -> str | None:
    """Join ``name`` onto ``base`` as a bare filename; None if it escapes."""
    bare = os.path.basename(str(name).replace("\\", "/")).strip()
    if not bare or bare in (".", ".."):
        return None
    path = os.path.realpath(os.path.join(base, bare))
    if os.path.dirname(path) != os.path.realpath(base):
        return None
    return path


def _safe_conv_id(conv_id: str) -> str | None:
    """Conversation IDs are server-generated hex; reject anything else."""
    cid = str(conv_id or "").strip()
    return cid if _re.fullmatch(r"[A-Za-z0-9\-]{1,64}", cid) else None

# ── Conversations Persistence ────────────────────────────────────

# On Vercel, use /tmp since the main filesystem is read-only
_IS_VERCEL = os.environ.get("VERCEL", "") == "1"
_BASE_DATA_DIR = "/tmp" if _IS_VERCEL else os.path.dirname(__file__)


def _user_conversations_dir(user_id: str) -> str:
    """Return (and create) a per-user conversations directory."""
    d = os.path.join(_BASE_DATA_DIR, "user_data", user_id, "conversations")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _user_drafts_dir(user_id: str) -> str:
    """Return (and create) a per-user drafts directory."""
    d = os.path.join(_BASE_DATA_DIR, "user_data", user_id, "drafts")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _user_memory_file(user_id: str) -> str:
    """Return the memory JSON path for a given user."""
    d = os.path.join(_BASE_DATA_DIR, "user_data", user_id)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, "memory.json")


def _conv_path(user_id: str, conv_id: str) -> str:
    """Return the file path for a conversation (ID sanitised, no traversal)."""
    safe = _safe_conv_id(conv_id) or "invalid"
    return os.path.join(_user_conversations_dir(user_id), f"{safe}.json")


def _load_conversation(user_id: str, conv_id: str) -> dict | None:
    """Load a single conversation by ID."""
    path = _conv_path(user_id, conv_id)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return None
    return None


def _save_conversation(user_id: str, conv: dict) -> None:
    """Save a conversation to disk."""
    try:
        with open(_conv_path(user_id, conv["id"]), "w", encoding="utf-8") as f:
            json.dump(conv, f, ensure_ascii=False, indent=2)
    except IOError:
        pass


def _create_conversation(user_id: str, title: str = "New Chat") -> dict:
    """Create a new conversation and return it."""
    conv = {
        "id": uuid.uuid4().hex[:12],
        "title": title,
        "created": datetime.now().isoformat(),
        "updated": datetime.now().isoformat(),
        "messages": [],
    }
    _save_conversation(user_id, conv)
    return conv


def _list_conversations(user_id: str) -> list[dict]:
    """List all conversations sorted by last update (newest first)."""
    convs = []
    conv_dir = _user_conversations_dir(user_id)
    for fname in os.listdir(conv_dir):
        if not fname.endswith(".json"):
            continue
        path = os.path.join(conv_dir, fname)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            convs.append({
                "id": data["id"],
                "title": data.get("title", "Untitled"),
                "created": data.get("created", ""),
                "updated": data.get("updated", ""),
                "message_count": len(data.get("messages", [])),
            })
        except (json.JSONDecodeError, IOError, KeyError):
            continue
    convs.sort(key=lambda c: c.get("updated", ""), reverse=True)
    return convs


def _append_chat(user_id: str, conv_id: str, user_msg: str, ai_msg: str) -> None:
    """Append a user/AI message pair to a conversation."""
    conv = _load_conversation(user_id, conv_id)
    if conv is None:
        conv = _create_conversation(user_id)
        conv["id"] = conv_id  # keep requested ID
    conv["messages"].append({"role": "user", "content": user_msg})
    conv["messages"].append({"role": "ai", "content": ai_msg})
    # Auto-title from first user message
    if conv["title"] == "New Chat" and user_msg and not user_msg.startswith("/"):
        conv["title"] = user_msg[:60] + ("..." if len(user_msg) > 60 else "")
    conv["updated"] = datetime.now().isoformat()
    _save_conversation(user_id, conv)


# ── Per-User API Key Storage ─────────────────────────────────────

_PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "github": {"base_url": "https://models.inference.ai.azure.com", "model": "gpt-4o-mini"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4o-mini"},
    "together": {"base_url": "https://api.together.xyz/v1", "model": "meta-llama/Llama-3-70b-chat-hf"},
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "llama3.1"},
    "custom": {"base_url": "", "model": ""},
}


def _user_settings_file(user_id: str) -> str:
    """Return the settings JSON path for a given user."""
    d = os.path.join(_BASE_DATA_DIR, "user_data", user_id)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, "settings.json")


def _load_user_settings(user_id: str) -> dict:
    """Load per-user settings (API key, provider, model)."""
    path = _user_settings_file(user_id)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {}


def _save_user_settings(user_id: str, settings: dict) -> None:
    """Save per-user settings to disk."""
    path = _user_settings_file(user_id)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except IOError:
        pass


def get_agent(
    user_id: str,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> ThesisAI:
    """Return (or create) a per-user agent instance using the active API settings."""
    settings = _load_user_settings(user_id)
    stored_api_key = settings.get("api_key", "") or None
    stored_base_url = settings.get("base_url", "") or None
    stored_model = settings.get("model", "") or None

    effective_api_key = api_key if api_key is not None else stored_api_key
    effective_base_url = base_url if base_url is not None else stored_base_url
    effective_model = model if model is not None else stored_model

    # A stored/passed key wins; otherwise the server's own token (if the
    # operator configured one) is the default.  With neither, the agent is
    # keyless: non-AI features work and chat returns an honest message.
    # A local endpoint (Ollama) needs no key at all.
    if user_id not in _agents:
        mem_file = _user_memory_file(user_id)
        _agents[user_id] = ThesisAI(
            memory_file=mem_file,
            api_key=effective_api_key,
            base_url=effective_base_url,
            model=effective_model,
        )
    else:
        agent = _agents[user_id]
        new_key = effective_api_key or config.GITHUB_TOKEN or None
        new_url = effective_base_url or config.GITHUB_BASE_URL
        new_model = effective_model or config.GITHUB_MODEL
        if (agent._api_key != new_key or agent._base_url != new_url
                or agent.model != new_model):
            agent.update_client(new_key, new_url, new_model)
    return _agents[user_id]


def _ensure_agent_context(uid: str, ai: ThesisAI, conv_id: str) -> None:
    """Re-seed the agent from the stored conversation when switching chats."""
    if not conv_id or _agent_conv_ids.get(uid) == conv_id:
        return
    conv = _load_conversation(uid, conv_id)
    ai.seed_conversation(conv.get("messages", []) if conv else [])
    _agent_conv_ids[uid] = conv_id


# ── Routes ───────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(_STATIC_DIR, "index.html")


@app.route("/api/health", methods=["GET"])
def health():
    """Liveness check.  Reports only whether a server key exists, never it."""
    return jsonify({
        "status": "ok",
        "service": "thesisai",
        "server_key_configured": bool(config.GITHUB_TOKEN),
    })


# ── API Key Settings ─────────────────────────────────────────────

@app.route("/api/settings", methods=["GET"])
def get_settings():
    """Return (masked) API key settings for the current user."""
    uid = _get_user_id()
    settings = _load_user_settings(uid)
    api_key = settings.get("api_key", "")
    return jsonify({
        "provider": settings.get("provider", "github"),
        "api_key_set": bool(api_key),
        "api_key_masked": (api_key[:4] + "..." + api_key[-4:]) if len(api_key) > 8 else ("****" if api_key else ""),
        "base_url": settings.get("base_url", ""),
        "model": settings.get("model", ""),
    })


@app.route("/api/settings", methods=["PUT"])
def save_settings():
    """Save per-user API key and provider settings."""
    uid = _get_user_id()
    data = request.get_json(force=True)
    provider = data.get("provider", "github").strip().lower()
    api_key = data.get("api_key", "").strip()
    base_url = data.get("base_url", "").strip()
    model = data.get("model", "").strip()

    # Preserve the existing key only for the same provider.  Switching
    # provider without typing a new key must NOT reuse the old provider's
    # key against the new endpoint.  Ollama never stores a key.
    existing = _load_user_settings(uid)
    if provider == "ollama":
        api_key = ""
    elif not api_key and "api_key" not in data:
        if existing.get("provider", "github") == provider:
            api_key = existing.get("api_key", "")
        else:
            api_key = ""

    # Apply provider defaults if base_url / model not explicitly set
    defaults = _PROVIDER_DEFAULTS.get(provider, {})
    if not base_url:
        base_url = defaults.get("base_url", "")
    if not model:
        model = defaults.get("model", "")

    settings = {
        "provider": provider,
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
    }
    _save_user_settings(uid, settings)

    # Force agent to pick up new settings on next call
    if uid in _agents:
        del _agents[uid]

    if provider == "ollama":
        message = "Settings saved. Ollama needs no API key."
    elif api_key:
        message = "Settings saved. Your personal API key is now active."
    else:
        message = ("Settings saved, but no API key is set for this provider — "
                   "add one to enable AI responses.")
    return jsonify({"status": "ok", "message": message, "api_key_set": bool(api_key)})


@app.route("/api/settings", methods=["DELETE"])
def clear_settings():
    """Remove per-user API key settings."""
    uid = _get_user_id()
    _save_user_settings(uid, {})
    if uid in _agents:
        del _agents[uid]
    _agent_conv_ids.pop(uid, None)
    message = ("Settings cleared. Using the server default API key."
               if config.GITHUB_TOKEN else
               "Settings cleared. No server key is configured, so AI "
               "responses need your own key (Settings) or local Ollama.")
    return jsonify({"status": "ok", "message": message})


@app.route("/api/settings/providers", methods=["GET"])
def list_providers():
    """Return available provider presets."""
    providers = []
    for name, defaults in _PROVIDER_DEFAULTS.items():
        providers.append({
            "id": name,
            "label": name.replace("_", " ").title(),
            "base_url": defaults["base_url"],
            "model": defaults["model"],
        })
    return jsonify({"providers": providers})


@app.route("/api/chat", methods=["POST"])
def chat():
    uid = _get_user_id()
    data = request.get_json(force=True)
    user_message = data.get("message", "").strip()
    conv_id = data.get("conversation_id", "").strip()
    if not user_message:
        return jsonify({"error": "Empty message"}), 400
    if not conv_id or _safe_conv_id(conv_id) is None:
        return jsonify({"error": "No valid conversation_id"}), 400

    api_key = data.get("api_key", "").strip() or None
    base_url = data.get("base_url", "").strip() or None
    model = data.get("model", "").strip() or None

    ai = get_agent(uid, api_key=api_key, base_url=base_url, model=model)
    _ensure_agent_context(uid, ai, conv_id)

    # Handle slash commands server-side
    if user_message.startswith("/"):
        result = _handle_command(user_message, ai, uid)
        if result is not None:
            _last_responses[uid] = result
            _append_chat(uid, conv_id, user_message, result)
            return jsonify({"response": result})
        # result is None → route /outline, /write, and other commands through the AI agent
        parts = user_message.strip().split(maxsplit=1)
        keyword = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        topic = ai.memory.data.get("thesis_topic", "")
        methodology = ai.memory.data.get("methodology", "")
        deadline = ai.memory.data.get("deadline", "")

        if keyword == "/outline":
            ai_prompt = (
                f"Generate a detailed thesis outline for the topic: "
                f"\"{arg or topic}\". Include chapter numbers, titles, "
                f"section headings, and a brief description of what each "
                f"section should cover. Make it comprehensive and structured."
            )
        elif keyword == "/write":
            ai_prompt = (
                f"Write a detailed first draft for the thesis chapter: "
                f"\"{arg}\" for the thesis topic: \"{topic}\". "
                f"Write in academic style with proper structure, subsections, "
                f"placeholder citations like [AuthorYear], and logical flow. "
                f"Aim for roughly 1500-2000 words. This is a first draft for "
                f"the student to verify and rewrite, not a finished chapter."
            )
        elif keyword == "/abstract":
            ai_prompt = (
                f"Generate a thesis abstract for the topic: \"{arg or topic}\". "
                f"Methodology: \"{methodology or 'not specified'}\". "
                f"The abstract should be 150-300 words, structured with: "
                f"background/context, problem statement, methodology, "
                f"key findings/expected results, and significance. "
                f"Write in formal academic style."
            )
        elif keyword in ("/references", "/bibliography"):
            papers = ai.memory.data.get("discussed_papers", [])
            style = arg.strip().lower() if arg else "apa"
            if style not in ("apa", "ieee", "harvard"):
                style = "apa"
            papers_info = "; ".join(
                " | ".join(str(p.get(k, "")) for k in ("authors", "year", "title", "venue", "url") if p.get(k))
                for p in papers[-20:]
            )
            ai_prompt = (
                f"Format a bibliography/references section in {style.upper()} "
                f"citation style from exactly this recorded data: {papers_info}. "
                f"Use only the fields given. Where author, year or venue is "
                f"absent, write [Author missing], [Year missing] or omit the "
                f"venue — never invent or approximate bibliographic details."
            )
        elif keyword in ("/timeline", "/schedule"):
            ai_prompt = (
                f"Generate a detailed research timeline/schedule for the thesis "
                f"topic: \"{topic}\". Deadline: \"{arg or deadline}\". "
                f"Include phases: literature review, methodology design, "
                f"data collection, implementation, experimentation, "
                f"writing, revision, and submission. Include specific "
                f"milestones, deliverables, and time allocations for each phase. "
                f"Present as a structured schedule with dates."
            )
        elif keyword == "/paraphrase":
            ai_prompt = (
                f"Paraphrase the following text in academic style. "
                f"Preserve the meaning but restructure sentences, change "
                f"vocabulary. Do not claim the result is guaranteed "
                f"plagiarism-free. Provide the "
                f"paraphrased version followed by a brief note on what was "
                f"changed:\\n\\n{arg}"
            )
        elif keyword in ("/viva", "/defense"):
            ai_prompt = (
                f"Generate 10-15 likely thesis defense/viva questions for "
                f"the topic: \"{topic}\". Methodology: \"{methodology or 'not specified'}\". "
                f"For each question, provide:\\n"
                f"1. The question itself\\n"
                f"2. Why the examiner might ask it\\n"
                f"3. A suggested strong answer strategy\\n\\n"
                f"Cover: motivation, methodology, results, limitations, "
                f"future work, and theoretical foundations."
            )
        else:
            ai_prompt = user_message

        drafts_dir = _user_drafts_dir(uid)
        try:
            response = ai.chat(ai_prompt)
            _last_responses[uid] = response
            _append_chat(uid, conv_id, user_message, response)

            # Auto-save generated content (only real AI output, not the
            # no-key fallback message)
            if not ai.has_api_key:
                pass
            elif keyword == "/outline" and response:
                try:
                    save_draft_markdown(response, "outline.md", drafts_dir=drafts_dir)
                except Exception:
                    pass
            elif keyword == "/write" and response:
                try:
                    safe_name = _re.sub(r"[^A-Za-z0-9_\-]", "_", arg.replace(" ", "_").lower()) or "chapter"
                    save_draft_markdown(response, f"{safe_name}.md", drafts_dir=drafts_dir)
                except Exception:
                    pass
            elif keyword == "/abstract" and response:
                try:
                    save_draft_markdown(response, "abstract.md", drafts_dir=drafts_dir)
                except Exception:
                    pass
            elif keyword in ("/references", "/bibliography") and response:
                try:
                    save_draft_markdown(response, "references.md", drafts_dir=drafts_dir)
                except Exception:
                    pass
            elif keyword in ("/timeline", "/schedule") and response:
                try:
                    save_draft_markdown(response, "research_timeline.md", drafts_dir=drafts_dir)
                except Exception:
                    pass
            elif keyword in ("/viva", "/defense") and response:
                try:
                    save_draft_markdown(response, "viva_questions.md", drafts_dir=drafts_dir)
                except Exception:
                    pass

            return jsonify({"response": response})
        except Exception as exc:
            return jsonify({"error": f"Error: {exc}"}), 500

    try:
        response = ai.chat(user_message)
        _last_responses[uid] = response
        _append_chat(uid, conv_id, user_message, response)
        return jsonify({"response": response})
    except Exception as exc:
        err = str(exc).lower()
        if "insufficient_quota" in err or "429" in err or "rate" in err:
            return jsonify({"error": "API quota exceeded. Go to Settings and add your own API key for independent quota."}), 429
        if "authentication" in err or "401" in err or "invalid_api_key" in err:
            return jsonify({"error": "Invalid API key. Go to Settings to update your key."}), 401
        if "timeout" in err or "timed out" in err:
            return jsonify({"error": "Request timed out. Try a shorter question or switch to a faster provider in Settings."}), 504
        if "connection" in err:
            return jsonify({"error": "Could not connect to the AI provider. Check your Settings or try again."}), 502
        return jsonify({"error": f"Error: {exc}"}), 500


# ── PDF Upload ───────────────────────────────────────────────────

@app.route("/api/upload-pdf", methods=["POST"])
def upload_pdf():
    uid = _get_user_id()
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    file = request.files["file"]
    conv_id = request.form.get("conversation_id", "").strip()
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Please upload a PDF file"}), 400

    api_key = request.form.get("api_key", "").strip() or None
    base_url = request.form.get("base_url", "").strip() or None
    model = request.form.get("model", "").strip() or None

    ai = get_agent(uid, api_key=api_key, base_url=base_url, model=model)
    if conv_id and _safe_conv_id(conv_id):
        _ensure_agent_context(uid, ai, conv_id)

    upload_dir = os.path.join(_BASE_DATA_DIR, "user_data", uid, "uploads")
    try:
        os.makedirs(upload_dir, exist_ok=True)
    except OSError:
        pass
    safe_name = os.path.basename(file.filename.replace("\\", "/"))
    filepath = os.path.join(upload_dir, f"{uuid.uuid4().hex[:8]}_{safe_name}")
    file.save(filepath)

    try:
        # Extract text
        text = extract_pdf_text(filepath)
        if not text.strip():
            return jsonify({"error": "Could not extract text from this PDF."}), 400

        # Send to AI for analysis
        prompt = (
            f"I've uploaded a research paper titled \"{file.filename}\". "
            f"Here is the extracted text:\n\n---\n{text}\n---\n\n"
            f"Please analyze this paper and provide:\n"
            f"1. **Problem Statement** — what problem does it address?\n"
            f"2. **Methodology** — what approach/method is used?\n"
            f"3. **Dataset** — what data is used?\n"
            f"4. **Key Results** — main findings\n"
            f"5. **Limitations** — weaknesses or gaps\n"
            f"6. **Relevance** — how it might relate to my thesis\n"
            f"7. **Brief Summary** (3-4 sentences)"
        )
        if ai.has_api_key:
            response = ai.chat(prompt)
        else:
            response = (
                f"Extracted {len(text)} characters from **{safe_name}**, but "
                f"analysis needs an AI key.\n\n{NO_KEY_MESSAGE}\n\n"
                f"---\n\n**Extracted text (first part, unanalysed):**\n\n"
                f"{text[:4000]}"
            )
        _last_responses[uid] = response
        if conv_id and _safe_conv_id(conv_id):
            _append_chat(uid, conv_id, f"\ud83d\udcc4 Uploaded: {safe_name}", response)
        return jsonify({"response": response})
    except Exception as exc:
        return jsonify({"error": f"Failed to process PDF: {exc}"}), 500
    finally:
        # Clean up temp file
        try:
            os.remove(filepath)
        except OSError:
            pass


# ── Export Endpoints ─────────────────────────────────────────────

@app.route("/api/export/word", methods=["POST"])
def export_word():
    uid = _get_user_id()
    data = request.get_json(force=True)
    content = data.get("content", "") or _last_responses.get(uid, "")
    title = data.get("title", "Thesis Draft")

    if not content:
        return jsonify({"error": "No content to export"}), 400

    try:
        filepath = export_to_word(content, title=title, drafts_dir=_user_drafts_dir(uid))
        return send_file(filepath, as_attachment=True,
                         download_name=os.path.basename(filepath))
    except Exception as exc:
        return jsonify({"error": f"Export failed: {exc}"}), 500


@app.route("/api/export/latex", methods=["POST"])
def export_latex():
    uid = _get_user_id()
    data = request.get_json(force=True)
    content = data.get("content", "") or _last_responses.get(uid, "")
    title = data.get("title", "Thesis Draft")
    author = data.get("author", "Student Name")

    if not content:
        return jsonify({"error": "No content to export"}), 400

    try:
        filepath = export_to_latex(content, title=title, author=author, drafts_dir=_user_drafts_dir(uid))
        return send_file(filepath, as_attachment=True,
                         download_name=os.path.basename(filepath))
    except Exception as exc:
        return jsonify({"error": f"Export failed: {exc}"}), 500


@app.route("/api/export/markdown", methods=["POST"])
def export_markdown():
    uid = _get_user_id()
    data = request.get_json(force=True)
    content = data.get("content", "") or _last_responses.get(uid, "")
    filename = data.get("filename", "")

    if not content:
        return jsonify({"error": "No content to export"}), 400

    try:
        drafts_dir = _user_drafts_dir(uid)
        filepath = save_draft_markdown(content, filename, drafts_dir=drafts_dir)
        return send_file(filepath, as_attachment=True,
                         download_name=os.path.basename(filepath))
    except Exception as exc:
        return jsonify({"error": f"Export failed: {exc}"}), 500


@app.route("/api/drafts", methods=["GET"])
def list_drafts():
    """List all saved drafts with metadata."""
    uid = _get_user_id()
    drafts_dir = _user_drafts_dir(uid)
    files = []
    for f in sorted(os.listdir(drafts_dir)):
        path = os.path.join(drafts_dir, f)
        if os.path.isfile(path):
            stat = os.stat(path)
            files.append({
                "name": f,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
    return jsonify({"drafts": files})


@app.route("/api/drafts/<filename>", methods=["GET"])
def download_draft(filename):
    """Download a saved draft (bare filenames only, no traversal)."""
    uid = _get_user_id()
    drafts_dir = _user_drafts_dir(uid)
    path = _safe_join(drafts_dir, filename)
    if path is None or not os.path.isfile(path):
        return jsonify({"error": "File not found"}), 404
    return send_file(path, as_attachment=True, download_name=os.path.basename(path))


@app.route("/api/drafts/<filename>/preview", methods=["GET"])
def preview_draft(filename):
    """Return the text content of a draft for in-browser preview."""
    uid = _get_user_id()
    drafts_dir = _user_drafts_dir(uid)
    filepath = _safe_join(drafts_dir, filename)
    if filepath is None or not os.path.isfile(filepath):
        return jsonify({"error": "File not found"}), 404
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        return jsonify({"name": os.path.basename(filepath), "content": content})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/drafts/<filename>", methods=["DELETE"])
def delete_draft(filename):
    """Delete a saved draft."""
    uid = _get_user_id()
    drafts_dir = _user_drafts_dir(uid)
    filepath = _safe_join(drafts_dir, filename)
    if filepath is None or not os.path.isfile(filepath):
        return jsonify({"error": "File not found"}), 404
    try:
        os.remove(filepath)
        return jsonify({"status": "ok"})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/drafts/<filename>/rename", methods=["POST"])
def rename_draft(filename):
    """Rename a saved draft."""
    uid = _get_user_id()
    drafts_dir = _user_drafts_dir(uid)
    data = request.get_json(force=True)
    new_name = data.get("name", "").strip()
    if not new_name:
        return jsonify({"error": "New name required"}), 400
    old_path = _safe_join(drafts_dir, filename)
    new_path = _safe_join(drafts_dir, new_name)
    if new_path is None:
        return jsonify({"error": "Invalid new name"}), 400
    new_name = os.path.basename(new_path)
    if old_path is None or not os.path.isfile(old_path):
        return jsonify({"error": "File not found"}), 404
    if os.path.exists(new_path):
        return jsonify({"error": "A file with that name already exists"}), 409
    try:
        os.rename(old_path, new_path)
        return jsonify({"status": "ok", "name": new_name})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Memory & Reset ───────────────────────────────────────────────

@app.route("/api/memory", methods=["GET"])
def memory():
    uid = _get_user_id()
    ai = get_agent(uid)
    return jsonify({"memory": ai.memory.render_context()})


@app.route("/api/memory/full", methods=["GET"])
def memory_full():
    """Return full structured memory data for the UI panel."""
    uid = _get_user_id()
    ai = get_agent(uid)
    return jsonify(ai.memory.get_full_data())


@app.route("/api/memory/field", methods=["PUT"])
def memory_update_field():
    """Update a single memory field."""
    uid = _get_user_id()
    ai = get_agent(uid)
    data = request.get_json(force=True)
    field = data.get("field", "")
    value = data.get("value", "")
    if not field:
        return jsonify({"error": "Field name required"}), 400
    ai.memory.set_field(field, value)
    ai._rebuild_system_message()
    return jsonify({"status": "ok"})


@app.route("/api/memory/field", methods=["DELETE"])
def memory_clear_field():
    """Clear a memory field."""
    uid = _get_user_id()
    ai = get_agent(uid)
    data = request.get_json(force=True)
    field = data.get("field", "")
    if not field:
        return jsonify({"error": "Field name required"}), 400
    ai.memory.clear_field(field)
    ai._rebuild_system_message()
    return jsonify({"status": "ok"})


@app.route("/api/memory/item", methods=["DELETE"])
def memory_delete_item():
    """Delete a specific item from a list field by index."""
    uid = _get_user_id()
    ai = get_agent(uid)
    data = request.get_json(force=True)
    list_name = data.get("list", "")
    index = data.get("index", -1)
    if not list_name or index < 0:
        return jsonify({"error": "List name and valid index required"}), 400
    ok = ai.memory.remove_item(list_name, index)
    if ok:
        ai._rebuild_system_message()
        return jsonify({"status": "ok"})
    return jsonify({"error": "Item not found"}), 404


@app.route("/api/memory/add", methods=["POST"])
def memory_add_item():
    """Add an item to a list field (notes, decisions, progress)."""
    uid = _get_user_id()
    ai = get_agent(uid)
    data = request.get_json(force=True)
    list_name = data.get("list", "")
    value = data.get("value", "").strip()
    if not list_name or not value:
        return jsonify({"error": "List name and value required"}), 400
    if list_name == "custom_notes":
        ai.memory.add_note(value)
    elif list_name == "key_decisions":
        ai.memory.add_decision(value)
    elif list_name == "progress_log":
        ai.memory.add_progress(value)
    elif list_name == "discussed_papers":
        ai.memory.add_paper(value)
    else:
        return jsonify({"error": f"Unknown list: {list_name}"}), 400
    ai._rebuild_system_message()
    return jsonify({"status": "ok"})


@app.route("/api/reset", methods=["POST"])
def reset():
    uid = _get_user_id()
    ai = get_agent(uid)
    ai.reset()
    _agent_conv_ids.pop(uid, None)
    return jsonify({"status": "ok", "message": "Conversation cleared. Memory retained."})


# ── Conversations CRUD ───────────────────────────────────────────

@app.route("/api/conversations", methods=["GET"])
def list_convs():
    """Return all conversations (id, title, created, updated, message_count)."""
    uid = _get_user_id()
    return jsonify({"conversations": _list_conversations(uid)})


@app.route("/api/conversations", methods=["POST"])
def create_conv():
    """Create a new conversation and return it."""
    uid = _get_user_id()
    data = request.get_json(force=True) if request.data else {}
    title = data.get("title", "New Chat")
    conv = _create_conversation(uid, title)
    return jsonify(conv)


@app.route("/api/conversations/<conv_id>", methods=["GET"])
def get_conv(conv_id):
    """Return full conversation with messages."""
    uid = _get_user_id()
    if _safe_conv_id(conv_id) is None:
        return jsonify({"error": "Not found"}), 404
    conv = _load_conversation(uid, conv_id)
    if conv is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify(conv)


@app.route("/api/conversations/<conv_id>", methods=["DELETE"])
def delete_conv(conv_id):
    """Delete a conversation."""
    uid = _get_user_id()
    if _safe_conv_id(conv_id) is None:
        return jsonify({"error": "Not found"}), 404
    path = _conv_path(uid, conv_id)
    if not os.path.exists(path):
        return jsonify({"error": "Not found"}), 404
    try:
        os.remove(path)
        return jsonify({"status": "ok"})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/conversations/<conv_id>/rename", methods=["POST"])
def rename_conv(conv_id):
    """Rename a conversation."""
    uid = _get_user_id()
    if _safe_conv_id(conv_id) is None:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(force=True)
    new_title = data.get("title", "").strip()
    if not new_title:
        return jsonify({"error": "Title required"}), 400
    conv = _load_conversation(uid, conv_id)
    if conv is None:
        return jsonify({"error": "Not found"}), 404
    conv["title"] = new_title
    _save_conversation(uid, conv)
    return jsonify({"status": "ok"})


@app.route("/api/history", methods=["GET"])
def get_history():
    """Legacy endpoint — returns empty for backwards compat."""
    return jsonify({"history": []})


# ── Command Handler ──────────────────────────────────────────────

def _handle_command(cmd: str, ai: ThesisAI, user_id: str = "") -> str:
    parts = cmd.strip().split(maxsplit=1)
    keyword = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if keyword == "/help":
        return (
            "**Commands:**\n"
            "- `/topic <topic>` — Set thesis topic\n"
            "- `/area <area>` — Set research area\n"
            "- `/method <method>` — Set methodology\n"
            "- `/outline` — Generate a full thesis outline\n"
            "- `/write <chapter>` — Draft a chapter (e.g. `/write Literature Review`)\n"
            "- `/abstract` — Generate a thesis abstract\n"
            "- `/references [style]` — Generate bibliography (apa/ieee/harvard)\n"
            "- `/timeline` — Generate a research timeline\n"
            "- `/paraphrase` — Paraphrase your last message or pasted text\n"
            "- `/viva` — Generate viva/defense practice questions\n"
            "- `/progress` — View your research progress dashboard\n"
            "- `/deadline <date>` — Set submission deadline (e.g. 2027-06-30)\n"
            "- `/supervisor <name>` — Set supervisor\n"
            "- `/university <name>` — Set university\n"
            "- `/memory` — View stored context\n"
            "- `/reset` — Clear conversation (memory persists)\n"
            "- `/help` — Show this help\n\n"
            "**Other features:**\n"
            "- **Upload PDF** — Click 📎 to upload and analyze a research paper\n"
            "- **Multi-PDF** — Upload several PDFs at once for batch analysis\n"
            "- **Export** — Click ⬇ on any AI response to download as Word, LaTeX, or Markdown\n"
            "- **Export Conversation** — Download the full conversation as a document\n"
            "- **Drafts auto-save** — `/outline`, `/write`, `/abstract`, `/references`, `/timeline` and `/viva` output is saved to your drafts"
        )
    if keyword == "/memory":
        return f"**Memory:**\n\n{ai.memory.render_context()}"
    if keyword == "/reset":
        ai.reset()
        return "Conversation cleared. Memory retained."
    if keyword == "/topic":
        if not arg:
            return "Usage: `/topic <your thesis topic>`"
        ai.memory.set_thesis_topic(arg)
        return f"Thesis topic set to: **{arg}**"
    if keyword == "/area":
        if not arg:
            return "Usage: `/area <research area>`"
        ai.memory.set_research_area(arg)
        return f"Research area set to: **{arg}**"
    if keyword == "/method":
        if not arg:
            return "Usage: `/method <methodology>`"
        ai.memory.set_methodology(arg)
        return f"Methodology set to: **{arg}**"

    # /outline and /write are routed through the AI agent for rich responses
    if keyword == "/outline":
        topic = ai.memory.data.get("thesis_topic", "")
        if not topic and not arg:
            return "Set your topic first with `/topic <topic>`, or use `/outline <topic>`."
        return None  # signal to route through AI

    if keyword == "/write":
        topic = ai.memory.data.get("thesis_topic", "")
        if not topic:
            return "Set your topic first with `/topic <topic>`."
        if not arg:
            return (
                "Usage: `/write <chapter name>`\n\n"
                "Examples:\n"
                "- `/write Introduction`\n"
                "- `/write Literature Review`\n"
                "- `/write Methodology`\n"
                "- `/write Results and Discussion`\n"
                "- `/write Conclusion`"
            )
        return None  # signal to route through AI

    if keyword == "/abstract":
        topic = ai.memory.data.get("thesis_topic", "")
        if not topic and not arg:
            return "Set your topic first with `/topic <topic>`, or use `/abstract <topic>`."
        return None  # route through AI

    if keyword == "/references" or keyword == "/bibliography":
        papers = ai.memory.data.get("discussed_papers", [])
        if not papers and not arg:
            return (
                "No papers in memory yet. Discuss some papers first, or use:\n"
                "- `/references apa` — APA style\n"
                "- `/references ieee` — IEEE style\n"
                "- `/references harvard` — Harvard style"
            )
        return None  # route through AI

    if keyword == "/timeline" or keyword == "/schedule":
        topic = ai.memory.data.get("thesis_topic", "")
        deadline = ai.memory.data.get("deadline", "")
        if not topic:
            return "Set your topic first with `/topic <topic>`."
        if not deadline and not arg:
            return "Set your deadline first with `/deadline <date>` or use `/timeline <deadline>`."
        return None  # route through AI

    if keyword == "/paraphrase":
        if not arg:
            return "Usage: `/paraphrase <text to paraphrase>`\n\nPaste the text you want rewritten in academic style."
        return None  # route through AI

    if keyword == "/viva" or keyword == "/defense":
        topic = ai.memory.data.get("thesis_topic", "")
        if not topic:
            return "Set your topic first with `/topic <topic>`."
        return None  # route through AI

    if keyword == "/progress" or keyword == "/dashboard":
        return _build_progress_dashboard(ai, user_id)

    if keyword == "/deadline":
        if not arg:
            return "Usage: `/deadline <date>` — e.g. `/deadline June 2026`"
        ai.memory.set_field("deadline", arg)
        return f"Deadline set to: **{arg}**"

    if keyword == "/supervisor":
        if not arg:
            return "Usage: `/supervisor <name>`"
        ai.memory.set_field("supervisor", arg)
        return f"Supervisor set to: **{arg}**"

    if keyword == "/university":
        if not arg:
            return "Usage: `/university <name>`"
        ai.memory.set_field("university", arg)
        return f"University set to: **{arg}**"

    return f"Unknown command: `{keyword}`. Type `/help` for available commands."


def _build_progress_dashboard(ai: ThesisAI, user_id: str) -> str:
    """Progress dashboard (shared with the CLI; stdlib deadline parsing)."""
    return build_progress_dashboard(ai.memory.data, _user_drafts_dir(user_id))


# ── Conversation Export ──────────────────────────────────────────

@app.route("/api/conversations/<conv_id>/export/<fmt>", methods=["GET"])
def export_conversation_route(conv_id, fmt):
    """Export a full conversation as Word, Markdown, or LaTeX."""
    uid = _get_user_id()
    if _safe_conv_id(conv_id) is None:
        return jsonify({"error": "Conversation not found"}), 404
    conv = _load_conversation(uid, conv_id)
    if conv is None:
        return jsonify({"error": "Conversation not found"}), 404

    if fmt not in ("word", "markdown", "latex"):
        return jsonify({"error": "Format must be word, markdown, or latex"}), 400

    try:
        filepath = export_conversation(conv, fmt, drafts_dir=_user_drafts_dir(uid))
        ext = {"word": "docx", "markdown": "md", "latex": "tex"}[fmt]
        return send_file(filepath, as_attachment=True,
                         download_name=f"conversation_{conv_id}.{ext}")
    except Exception as exc:
        return jsonify({"error": f"Export failed: {exc}"}), 500


# ── Multi-PDF Upload ─────────────────────────────────────────────

@app.route("/api/upload-pdfs", methods=["POST"])
def upload_multiple_pdfs():
    """Upload and analyze multiple PDFs at once."""
    uid = _get_user_id()
    files = request.files.getlist("files")
    conv_id = request.form.get("conversation_id", "").strip()

    if not files:
        return jsonify({"error": "No files uploaded"}), 400

    api_key = request.form.get("api_key", "").strip() or None
    base_url = request.form.get("base_url", "").strip() or None
    model = request.form.get("model", "").strip() or None
    ai = get_agent(uid, api_key=api_key, base_url=base_url, model=model)
    if conv_id and _safe_conv_id(conv_id):
        _ensure_agent_context(uid, ai, conv_id)
    upload_dir = os.path.join(_BASE_DATA_DIR, "user_data", uid, "uploads")
    os.makedirs(upload_dir, exist_ok=True)

    results = []
    for file in files:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            results.append({"file": file.filename or "unknown", "error": "Not a PDF file"})
            continue

        safe_name = os.path.basename(file.filename.replace("\\", "/"))
        filepath = os.path.join(upload_dir, f"{uuid.uuid4().hex[:8]}_{safe_name}")
        file.save(filepath)

        try:
            text = extract_pdf_text(filepath)
            if not text.strip():
                results.append({"file": file.filename, "error": "Could not extract text"})
                continue

            prompt = (
                f"I've uploaded a research paper titled \"{file.filename}\". "
                f"Here is the extracted text:\n\n---\n{text[:8000]}\n---\n\n"
                f"Please provide a brief structured analysis:\n"
                f"1. **Title & Authors** (if identifiable)\n"
                f"2. **Problem** — what does it address?\n"
                f"3. **Method** — approach used?\n"
                f"4. **Key Results**\n"
                f"5. **Relevance** — how it relates to my thesis\n"
                f"6. **One-paragraph summary**"
            )
            if ai.has_api_key:
                response = ai.chat(prompt)
            else:
                response = (
                    f"Extracted {len(text)} characters (unanalysed — no AI "
                    f"key configured).\n\n{text[:2000]}"
                )
            results.append({"file": safe_name, "analysis": response})
        except Exception as exc:
            results.append({"file": file.filename, "error": str(exc)})
        finally:
            try:
                os.remove(filepath)
            except OSError:
                pass

    # Combine results into a single response
    combined = []
    for r in results:
        if "analysis" in r:
            combined.append(f"## {r['file']}\n\n{r['analysis']}")
        else:
            combined.append(f"## {r['file']}\n\n**Error:** {r['error']}")

    full_response = "\n\n---\n\n".join(combined)
    if not ai.has_api_key:
        full_response = NO_KEY_MESSAGE + "\n\n---\n\n" + full_response
    _last_responses[uid] = full_response
    if conv_id and _safe_conv_id(conv_id):
        file_names = ", ".join(
            os.path.basename(f.filename.replace("\\", "/")) for f in files if f.filename
        )
        _append_chat(uid, conv_id, f"Uploaded {len(files)} PDFs: {file_names}", full_response)

    return jsonify({"response": full_response, "count": len(results)})


# ── Bibliography Export ──────────────────────────────────────────

@app.route("/api/bibliography/<style>", methods=["GET"])
def get_bibliography(style):
    """Generate a bibliography file from memory papers."""
    uid = _get_user_id()
    ai = get_agent(uid)
    papers = ai.memory.data.get("discussed_papers", [])
    if not papers:
        return jsonify({"error": "No papers in memory"}), 400
    if style not in ("apa", "ieee", "harvard"):
        return jsonify({"error": "Style must be apa, ieee, or harvard"}), 400

    try:
        filepath = generate_bibliography_file(papers, style, drafts_dir=_user_drafts_dir(uid))
        return send_file(filepath, as_attachment=True,
                         download_name=f"bibliography_{style}.md")
    except Exception as exc:
        return jsonify({"error": f"Failed: {exc}"}), 500


# ── Main ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not config.GITHUB_TOKEN:
        print("Warning: GITHUB_TOKEN not set.")
        print("The app will still start, but AI requests will fail until you add a token in .env.")

    print("\n  ThesisAI is running!")
    print("  Open http://localhost:5000 in your browser.\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
