"""Core ThesisAI agent — manages the conversation loop, tool dispatch, and
streaming output via the OpenAI chat-completions API with function calling.
"""

import json
from typing import Any
from urllib.parse import urlparse

from openai import OpenAI

import config
from agent.memory import MemoryManager
from agent.prompts import build_system_prompt
from agent.tools import TOOL_SCHEMAS, execute_tool


NO_KEY_MESSAGE = (
    "No AI provider key is configured yet, so I can't generate a response. "
    "Open **Settings** and add your own API key (GitHub Models, OpenAI, Groq, "
    "OpenRouter or Together), or choose **Ollama** if you run a local model — "
    "Ollama needs no key. Non-AI features still work without a key: "
    "`/topic`, `/deadline`, `/memory`, `/progress`, drafts and exports."
)


def _is_local_endpoint(base_url: str | None) -> bool:
    """True for local OpenAI-compatible servers (e.g. Ollama) that need no key."""
    if not base_url:
        return False
    host = (urlparse(base_url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


class ThesisAI:
    """Autonomous research-assistant agent with tool-use and persistent memory.

    Constructing the agent never requires a key: with no key (and no local
    endpoint) ``client`` is None, ``has_api_key`` is False, and ``chat()``
    returns :data:`NO_KEY_MESSAGE` instead of crashing, so memory, progress
    and other non-AI features keep working.
    """

    def __init__(
        self,
        memory_file: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ):
        self.model = model or config.GITHUB_MODEL
        self._base_url = base_url or config.GITHUB_BASE_URL
        self._api_key = api_key or config.GITHUB_TOKEN or None
        self.client = None
        self._client_error = ""
        self._make_client()
        self.memory = MemoryManager(filepath=memory_file)
        self.conversation: list[dict[str, Any]] = []
        self._rebuild_system_message()

    @property
    def has_api_key(self) -> bool:
        """True when an AI call can be attempted (real key or local endpoint)."""
        return self.client is not None

    def _make_client(self) -> None:
        """(Re)build the OpenAI client, or leave it None when keyless."""
        key = self._api_key
        if not key and _is_local_endpoint(self._base_url):
            key = "ollama"  # local servers accept any placeholder key
        self._client_error = ""
        if not key:
            self.client = None
            return
        try:
            self.client = OpenAI(
                api_key=key,
                base_url=self._base_url,
                timeout=55.0,        # avoid Vercel 60s timeout
                max_retries=2,       # auto-retry on transient errors
            )
        except Exception as exc:  # e.g. malformed custom base URL
            self.client = None
            self._client_error = str(exc)

    def update_client(self, api_key: str | None, base_url: str | None = None, model: str | None = None) -> None:
        """Swap out the OpenAI client for a new key/base_url without losing conversation."""
        self._api_key = api_key or None
        if base_url:
            self._base_url = base_url
        if model:
            self.model = model
        self._make_client()

    # ── helpers ──────────────────────────────────────────────────

    def _rebuild_system_message(self) -> None:
        """Refresh the system message with the latest memory context."""
        ctx = self.memory.render_context()
        sys_msg = {"role": "system", "content": build_system_prompt(ctx)}
        if self.conversation and self.conversation[0]["role"] == "system":
            self.conversation[0] = sys_msg
        else:
            self.conversation.insert(0, sys_msg)

    def _trim_history(self) -> None:
        """Keep conversation history within limits.

        Never leaves an orphaned ``tool`` message (one whose assistant
        ``tool_calls`` message was trimmed away) — providers reject those.
        """
        max_msgs = config.MAX_CONVERSATION_HISTORY
        if len(self.conversation) <= max_msgs + 1:
            return
        system, rest = self.conversation[0], self.conversation[1:]
        rest = rest[-max_msgs:]
        # Drop tool results whose tool-call message fell off the front.
        valid_ids: set[str] = set()
        kept: list[dict[str, Any]] = []
        for msg in rest:
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                valid_ids.update(tc.get("id") for tc in msg["tool_calls"])
                kept.append(msg)
            elif msg.get("role") == "tool":
                if msg.get("tool_call_id") in valid_ids:
                    kept.append(msg)
                # else: orphaned by trimming — drop it
            else:
                kept.append(msg)
        self.conversation = [system] + kept

    def seed_conversation(self, messages: list[dict]) -> None:
        """Restore stored conversation messages as agent context.

        Stored roles are ``user``/``ai``; the API expects ``user``/``assistant``.
        """
        self.reset()
        for msg in messages or []:
            content = msg.get("content", "")
            if not content:
                continue
            role = "assistant" if msg.get("role") in ("ai", "assistant") else "user"
            self.conversation.append({"role": role, "content": content})
        self._trim_history()

    # ── main chat ────────────────────────────────────────────────

    def chat(self, user_message: str) -> str:
        """Send a user message and run the full agent loop.

        Returns the final assistant text response.
        """
        if self.client is None:
            if getattr(self, "_client_error", ""):
                return (
                    "The AI client could not be configured "
                    f"({self._client_error}). Check the provider, base URL "
                    "and model in Settings. Non-AI features still work."
                )
            return NO_KEY_MESSAGE
        self._rebuild_system_message()
        self.conversation.append({"role": "user", "content": user_message})
        self._trim_history()

        for _ in range(config.MAX_AGENT_ITERATIONS):
            response = self.client.chat.completions.create(
                model=self.model,
                messages=self.conversation,
                tools=TOOL_SCHEMAS,
                tool_choice="auto",
                temperature=0.3,
            )

            choice = response.choices[0]
            message = choice.message

            # Append the assistant message (may contain tool_calls)
            assistant_msg: dict[str, Any] = {"role": "assistant"}
            if message.content:
                assistant_msg["content"] = message.content
            if message.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in message.tool_calls
                ]
            self.conversation.append(assistant_msg)

            # If no tool calls, we're done
            if not message.tool_calls:
                return message.content or ""

            # Execute every tool call and append results
            for tc in message.tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    fn_args = {}

                try:
                    result = execute_tool(fn_name, fn_args, memory_manager=self.memory)
                except Exception as exc:
                    result = json.dumps({"error": f"Tool execution failed: {exc}"})

                self.conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    }
                )

        # Fallback after max iterations
        return (
            "I've reached the maximum number of reasoning steps. "
            "Here's what I have so far:\n\n" + (message.content or "")
        )

    def reset(self) -> None:
        """Clear conversation history (memory persists on disk)."""
        self.conversation.clear()
        self._rebuild_system_message()
