"""Smoke tests for ThesisAI — Flask test client, no API key configured.

Run:  python -m unittest discover -s tests -v
"""

import io
import json
import os
import sys
import tempfile
import unittest
import uuid
from unittest import mock

# Must be set before app/config import so no server key is configured.
os.environ["GITHUB_TOKEN"] = ""
# Keep httpx proxy parsing deterministic in sandboxes with bare IPv6 NO_PROXY.
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
from agent.export import format_citation  # noqa: E402
from agent.progress import parse_deadline  # noqa: E402
from agent.thesis_ai import ThesisAI  # noqa: E402
from agent.tools import execute_tool  # noqa: E402


class ThesisAISmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="thesisai-test-")
        self._orig_base = app_module._BASE_DATA_DIR
        app_module._BASE_DATA_DIR = self.tmp
        app_module._agents.clear()
        app_module._agent_conv_ids.clear()
        app_module._last_responses.clear()
        self.client = app_module.app.test_client()
        self.uid = "test-" + uuid.uuid4().hex[:12]
        self.headers = {"X-User-ID": self.uid}

    def tearDown(self):
        app_module._BASE_DATA_DIR = self._orig_base
        app_module._agents.clear()
        app_module._agent_conv_ids.clear()

    def make_conv(self):
        resp = self.client.post("/api/conversations", json={"title": "New Chat"},
                                headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()["id"]

    def chat(self, conv_id, message):
        return self.client.post(
            "/api/chat",
            json={"message": message, "conversation_id": conv_id},
            headers=self.headers,
        )

    # ── health / index ───────────────────────────────────────────
    def test_health(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertFalse(data["server_key_configured"])

    def test_index(self):
        self.assertEqual(self.client.get("/").status_code, 200)

    # ── no-key behaviour ─────────────────────────────────────────
    def test_no_key_non_ai_commands_work(self):
        conv = self.make_conv()
        for cmd in ("/help", "/topic Graph Neural Networks", "/deadline 2027-06-30",
                    "/supervisor Dr Example", "/university Example University",
                    "/memory", "/progress", "/bogus"):
            resp = self.chat(conv, cmd)
            self.assertEqual(resp.status_code, 200, cmd)
            self.assertIn("response", resp.get_json(), cmd)
        progress = self.chat(conv, "/progress").get_json()["response"]
        self.assertIn("Days remaining", progress)
        self.assertIn("Graph Neural Networks", progress)
        unknown = self.chat(conv, "/bogus").get_json()["response"]
        self.assertIn("Unknown command", unknown)

    def test_no_key_ai_chat_is_honest_not_500(self):
        conv = self.make_conv()
        self.chat(conv, "/topic Something")
        for msg in ("Hello, help me", "/outline", "/abstract", "/viva"):
            resp = self.chat(conv, msg)
            self.assertEqual(resp.status_code, 200, msg)
            self.assertIn("No AI provider key", resp.get_json()["response"], msg)
        # No-key fallback must not be auto-saved as a draft.
        drafts = self.client.get("/api/drafts", headers=self.headers).get_json()["drafts"]
        self.assertEqual(drafts, [])

    def test_memory_endpoints_without_key(self):
        resp = self.client.put("/api/memory/field",
                               json={"field": "thesis_topic", "value": "T"},
                               headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        full = self.client.get("/api/memory/full", headers=self.headers).get_json()
        self.assertEqual(full["thesis_topic"], "T")

    def test_ollama_needs_no_key(self):
        agent = ThesisAI(memory_file=os.path.join(self.tmp, "m.json"),
                         api_key=None, base_url="http://localhost:11434/v1",
                         model="llama3.1")
        self.assertTrue(agent.has_api_key)
        keyless = ThesisAI(memory_file=os.path.join(self.tmp, "m2.json"),
                           api_key=None, base_url="https://api.openai.com/v1")
        self.assertFalse(keyless.has_api_key)
        self.assertIn("No AI provider key", keyless.chat("hi"))

    # ── settings / provider switch ───────────────────────────────
    def test_provider_switch_clears_old_key(self):
        put = lambda body: self.client.put("/api/settings", json=body, headers=self.headers)
        put({"provider": "github", "api_key": "ghp_examplekey1234"})
        got = self.client.get("/api/settings", headers=self.headers).get_json()
        self.assertTrue(got["api_key_set"])
        # Switch provider without a new key: old key must not be reused.
        put({"provider": "groq"})
        got = self.client.get("/api/settings", headers=self.headers).get_json()
        self.assertEqual(got["provider"], "groq")
        self.assertFalse(got["api_key_set"])
        # Same provider, blank key field omitted: key is preserved.
        put({"provider": "groq", "api_key": "gsk_examplekey1234"})
        put({"provider": "groq", "model": "llama-3.3-70b-versatile"})
        got = self.client.get("/api/settings", headers=self.headers).get_json()
        self.assertTrue(got["api_key_set"])
        # Ollama stores no key.
        put({"provider": "ollama", "api_key": "whatever"})
        got = self.client.get("/api/settings", headers=self.headers).get_json()
        self.assertFalse(got["api_key_set"])

    # ── path traversal ───────────────────────────────────────────
    def test_draft_traversal_blocked_and_download_uses_user_dir(self):
        drafts_dir = app_module._user_drafts_dir(self.uid)
        with open(os.path.join(drafts_dir, "mine.md"), "w") as f:
            f.write("# Mine")
        ok = self.client.get("/api/drafts/mine.md", headers=self.headers)
        self.assertEqual(ok.status_code, 200)
        self.assertIn(b"# Mine", ok.data)
        # Another user cannot see it.
        other = self.client.get("/api/drafts/mine.md",
                                headers={"X-User-ID": "someone-else"})
        self.assertEqual(other.status_code, 404)
        for path in ("/api/drafts/..%2Fsettings.json",
                     "/api/drafts/%2e%2e%2fsettings.json/preview"):
            resp = self.client.get(path, headers=self.headers)
            self.assertIn(resp.status_code, (400, 404), path)
        resp = self.client.delete("/api/drafts/..%2Fsettings.json",
                                  headers=self.headers)
        self.assertIn(resp.status_code, (400, 404))
        # Rename cannot escape the drafts dir.
        resp = self.client.post("/api/drafts/mine.md/rename",
                                json={"name": "../escaped.md"},
                                headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(os.path.isfile(os.path.join(drafts_dir, "escaped.md")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "user_data",
                                                     self.uid, "escaped.md")))

    def test_conversation_id_traversal_blocked(self):
        for cid in ("..%2F..%2Fetc", "a/b", ".."):
            resp = self.client.get(f"/api/conversations/{cid}", headers=self.headers)
            self.assertEqual(resp.status_code, 404, cid)
        resp = self.chat("../../etc", "hello")
        self.assertEqual(resp.status_code, 400)

    # ── bibliography / citations ─────────────────────────────────
    def test_bibliography_marks_missing_never_invents_year(self):
        self.client.post("/api/memory/add",
                         json={"list": "discussed_papers", "value": "A Paper Title"},
                         headers=self.headers)
        resp = self.client.get("/api/bibliography/apa", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode()
        self.assertIn("[Year missing]", body)
        self.assertIn("[Author missing]", body)
        from datetime import date
        self.assertNotIn(f"({date.today().year})", body)

    def test_format_citation_real_fields(self):
        paper = {"title": "Deep Learning", "authors": "LeCun, Y.",
                 "year": "2015", "venue": "Nature", "url": "https://example.org/x"}
        apa = format_citation(paper, "apa")
        self.assertIn("LeCun, Y. (2015). Deep Learning. Nature.", apa)
        ieee = format_citation(paper, "ieee", 3)
        self.assertTrue(ieee.startswith("[3] LeCun, Y.,"))
        harvard = format_citation({"title": "Only Title"}, "harvard")
        self.assertIn("[Author missing] ([Year missing]) Only Title.", harvard)

    # ── exports are per-user ─────────────────────────────────────
    def test_exports_write_to_user_drafts(self):
        for fmt, ext in (("markdown", ".md"), ("latex", ".tex"), ("word", ".docx")):
            resp = self.client.post(f"/api/export/{fmt}",
                                    json={"content": "# Hello\n\nBody."},
                                    headers=self.headers)
            self.assertEqual(resp.status_code, 200, fmt)
            self.assertTrue(len(resp.data) > 0)
        drafts = self.client.get("/api/drafts", headers=self.headers).get_json()["drafts"]
        names = [d["name"] for d in drafts]
        self.assertTrue(any(n.endswith(".tex") for n in names), names)
        self.assertTrue(any(n.endswith(".docx") for n in names), names)

    # ── conversation re-seed + outline auto-save ─────────────────
    def test_conversation_context_reseeded_on_switch(self):
        conv = self.make_conv()
        app_module._append_chat(self.uid, conv, "first question", "first answer")
        agent = app_module.get_agent(self.uid)
        seen = {}

        def fake_chat(message):
            seen["history"] = list(agent.conversation)
            return "ok"

        agent.chat = fake_chat
        resp = self.chat(conv, "follow-up")
        self.assertEqual(resp.status_code, 200)
        contents = [m.get("content") for m in seen["history"]]
        self.assertIn("first question", contents)
        self.assertIn("first answer", contents)
        roles = [m.get("role") for m in seen["history"]]
        self.assertIn("assistant", roles)  # stored "ai" converted

    def test_outline_auto_saved(self):
        conv = self.make_conv()
        self.chat(conv, "/topic Auto Save Topic")
        agent = app_module.get_agent(self.uid)
        agent.client = object()  # pretend a key is configured
        agent.chat = lambda prompt: "# Outline\n\n1. Introduction"
        resp = self.chat(conv, "/outline")
        self.assertEqual(resp.status_code, 200)
        drafts = self.client.get("/api/drafts", headers=self.headers).get_json()["drafts"]
        self.assertIn("outline.md", [d["name"] for d in drafts])

    # ── multi-PDF BYO keys ───────────────────────────────────────
    def test_multi_pdf_forwards_byo_key(self):
        captured = {}
        fake_agent = mock.Mock()
        fake_agent.has_api_key = True
        fake_agent.chat = lambda prompt: "analysis"
        fake_agent.memory.data = {}

        def fake_get_agent(uid, api_key=None, base_url=None, model=None):
            captured.update(api_key=api_key, base_url=base_url, model=model)
            return fake_agent

        with mock.patch.object(app_module, "get_agent", fake_get_agent), \
                mock.patch.object(app_module, "extract_pdf_text",
                                  return_value="paper text"):
            resp = self.client.post(
                "/api/upload-pdfs",
                data={
                    "files": (io.BytesIO(b"%PDF-fake"), "paper.pdf"),
                    "conversation_id": "",
                    "api_key": "user-own-key",
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": "llama-3.3-70b-versatile",
                },
                headers=self.headers,
                content_type="multipart/form-data",
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured["api_key"], "user-own-key")
        self.assertEqual(captured["model"], "llama-3.3-70b-versatile")

    # ── tools ────────────────────────────────────────────────────
    def test_stub_tools_instruct_model_to_produce_output(self):
        for name, args in (
            ("generate_thesis_outline", {"topic": "X"}),
            ("write_chapter_draft", {"chapter_title": "Intro", "thesis_topic": "X"}),
            ("paraphrase_text", {"text": "hello"}),
            ("generate_abstract", {"topic": "X"}),
        ):
            result = json.loads(execute_tool(name, args))
            self.assertEqual(result["status"], "produce_now", name)
            self.assertIn("next message", result["instruction"], name)
            self.assertEqual(result["inputs"], args, name)

    def test_generate_citations_tool_formats_locally(self):
        result = json.loads(execute_tool("generate_citations", {
            "papers": [{"title": "T", "authors": "A", "year": "2020"}],
            "style": "apa",
        }))
        self.assertIn("A (2020). T.", result["citations"][0])

    def test_fetch_page_ssrf_blocked(self):
        for url in ("http://127.0.0.1/admin", "http://localhost:11434/",
                    "http://169.254.169.254/latest/meta-data/",
                    "file:///etc/passwd", "http://10.0.0.5/"):
            result = json.loads(execute_tool("fetch_page", {"url": url}))
            self.assertIn("error", result, url)
            self.assertIn("blocked", result["error"].lower(), url)

    # ── history trim / seeding / deadline parsing ────────────────
    def test_trim_never_orphans_tool_messages(self):
        agent = ThesisAI(memory_file=os.path.join(self.tmp, "m.json"))
        agent.conversation = [{"role": "system", "content": "s"}]
        for i in range(40):
            agent.conversation.append({"role": "user", "content": f"u{i}"})
            agent.conversation.append({
                "role": "assistant",
                "tool_calls": [{"id": f"tc{i}", "type": "function",
                                "function": {"name": "x", "arguments": "{}"}}],
            })
            agent.conversation.append(
                {"role": "tool", "tool_call_id": f"tc{i}", "content": "r"})
        agent._trim_history()
        valid = set()
        for msg in agent.conversation:
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                valid.update(tc["id"] for tc in msg["tool_calls"])
            if msg.get("role") == "tool":
                self.assertIn(msg["tool_call_id"], valid)

    def test_parse_deadline_stdlib(self):
        self.assertEqual(str(parse_deadline("2027-06-30")), "2027-06-30")
        self.assertEqual(str(parse_deadline("30 June 2027")), "2027-06-30")
        self.assertEqual(str(parse_deadline("June 30, 2027")), "2027-06-30")
        self.assertEqual(str(parse_deadline("June 2027")), "2027-06-01")
        self.assertIsNone(parse_deadline("sometime soon"))
        self.assertIsNone(parse_deadline(""))

    # ── CLI parity ───────────────────────────────────────────────
    def test_cli_commands(self):
        import main as cli
        agent = ThesisAI(memory_file=os.path.join(self.tmp, "cli.json"))
        self.assertFalse(cli.handle_command("/bogus", agent))
        self.assertTrue(cli.handle_command("/deadline 2027-06-30", agent))
        self.assertEqual(agent.memory.data["deadline"], "2027-06-30")
        self.assertTrue(cli.handle_command("/supervisor Dr X", agent))
        self.assertTrue(cli.handle_command("/university Uni Y", agent))
        self.assertTrue(cli.handle_command("/progress", agent))
        self.assertTrue(cli.handle_command("/abstract", agent))   # no topic yet
        self.assertTrue(cli.handle_command("/references apa", agent))  # no papers
        self.assertTrue(cli.handle_command("/paraphrase", agent))  # usage
        self.assertTrue(cli.handle_command("/viva", agent))        # no topic
        self.assertTrue(cli.handle_command("/timeline", agent))    # no topic
        for cmd in ("/abstract", "/references", "/timeline", "/paraphrase",
                    "/viva", "/progress", "/deadline", "/supervisor",
                    "/university"):
            self.assertIn(cmd, cli.HELP_TEXT)


if __name__ == "__main__":
    unittest.main()
