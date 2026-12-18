"""ThesisAI — Interactive CLI entry point.

Run:  python main.py
"""

import sys

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

import os

import config
from agent.export import save_draft_markdown
from agent.progress import build_progress_dashboard
from agent.thesis_ai import ThesisAI

_DRAFTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drafts")

console = Console()

BANNER = r"""
 _____ _               _        _    ___
|_   _| |__   ___  ___(_)___   / \  |_ _|
  | | | '_ \ / _ \/ __| / __| / _ \  | |
  | | | | | |  __/\__ \ \__ \/ ___ \ | |
  |_| |_| |_|\___||___/_|___/_/   \_\___|

  Autonomous Research Assistant
"""

HELP_TEXT = """\
Commands:
  /help        Show this help message
  /reset       Clear conversation (memory persists)
  /memory      Show current memory context
  /topic       Set thesis topic          (e.g. /topic Graph Neural Networks for Drug Discovery)
  /area        Set research area         (e.g. /area deep learning)
  /method      Set chosen methodology    (e.g. /method GCN + attention mechanism)
  /outline     Generate a full thesis outline (auto-saved to drafts/)
  /write       Draft a chapter           (e.g. /write Literature Review)
  /abstract    Generate a thesis abstract
  /references  Generate bibliography     (e.g. /references apa|ieee|harvard)
  /timeline    Generate a research timeline
  /paraphrase  Paraphrase text           (e.g. /paraphrase <text>)
  /viva        Generate viva/defense practice questions
  /progress    View your research progress dashboard
  /deadline    Set submission deadline   (e.g. /deadline 2027-06-30)
  /supervisor  Set supervisor name
  /university  Set university name
  /quit        Exit ThesisAI
"""


def print_banner() -> None:
    console.print(Panel(Text(BANNER, style="bold cyan"), border_style="cyan"))


def print_help() -> None:
    console.print(Panel(HELP_TEXT, title="[bold]Help[/bold]", border_style="green"))


def handle_command(cmd: str, agent: ThesisAI) -> bool:
    """Handle slash commands.  Returns True if the command was handled."""
    parts = cmd.strip().split(maxsplit=1)
    keyword = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if keyword == "/help":
        print_help()
        return True

    if keyword == "/quit":
        console.print("[bold yellow]Goodbye! Good luck with your thesis.[/bold yellow]")
        sys.exit(0)

    if keyword == "/reset":
        agent.reset()
        console.print("[green]Conversation cleared. Memory retained.[/green]")
        return True

    if keyword == "/memory":
        ctx = agent.memory.render_context()
        console.print(Panel(ctx, title="[bold]Memory[/bold]", border_style="magenta"))
        return True

    if keyword == "/topic":
        if not arg:
            console.print("[red]Usage: /topic <your thesis topic>[/red]")
        else:
            agent.memory.set_thesis_topic(arg)
            console.print(f"[green]Thesis topic set to:[/green] {arg}")
        return True

    if keyword == "/area":
        if not arg:
            console.print("[red]Usage: /area <research area>[/red]")
        else:
            agent.memory.set_research_area(arg)
            console.print(f"[green]Research area set to:[/green] {arg}")
        return True

    if keyword == "/method":
        if not arg:
            console.print("[red]Usage: /method <methodology>[/red]")
        else:
            agent.memory.set_methodology(arg)
            console.print(f"[green]Methodology set to:[/green] {arg}")
        return True

    if keyword == "/outline":
        topic = arg or agent.memory.data.get("thesis_topic", "")
        if not topic:
            console.print("[red]Set your topic first with /topic <topic>[/red]")
            return True
        prompt = (
            f"Generate a detailed thesis outline for the topic: "
            f"\"{topic}\". Include chapter numbers, titles, section headings, "
            f"and a brief description of what each section should cover."
        )
        _send_to_agent(agent, prompt, save_as="outline.md")
        return True

    if keyword == "/write":
        topic = agent.memory.data.get("thesis_topic", "")
        if not topic:
            console.print("[red]Set your topic first with /topic <topic>[/red]")
            return True
        if not arg:
            console.print(
                "[red]Usage: /write <chapter name>[/red]\n"
                "  Examples: /write Introduction, /write Literature Review, "
                "/write Methodology"
            )
            return True
        prompt = (
            f"Write a detailed first draft for the thesis chapter: "
            f"\"{arg}\" for the thesis topic: \"{topic}\". "
            f"Write in academic style with proper structure, subsections, "
            f"placeholder citations like [AuthorYear], and logical flow. "
            f"Aim for roughly 1500-2000 words."
        )
        safe = "".join(c if c.isalnum() or c in "_-" else "_"
                       for c in arg.replace(" ", "_").lower()) or "chapter"
        _send_to_agent(agent, prompt, save_as=f"{safe}.md")
        return True

    if keyword == "/abstract":
        topic = arg or agent.memory.data.get("thesis_topic", "")
        if not topic:
            console.print("[red]Set your topic first with /topic <topic>, or use /abstract <topic>[/red]")
            return True
        methodology = agent.memory.data.get("methodology", "") or "not specified"
        _send_to_agent(agent, (
            f'Generate a thesis abstract for the topic: "{topic}". '
            f'Methodology: "{methodology}". 150-300 words: background, '
            "problem, methodology, key findings/expected results, significance. "
            "Formal academic style. Do not invent results."
        ), save_as="abstract.md")
        return True

    if keyword in ("/references", "/bibliography"):
        papers = agent.memory.data.get("discussed_papers", [])
        style = arg.strip().lower() if arg else "apa"
        if style not in ("apa", "ieee", "harvard"):
            style = "apa"
        if not papers:
            console.print("[red]No papers in memory yet. Discuss some papers first.[/red]")
            return True
        papers_info = "; ".join(
            " | ".join(str(p.get(k, "")) for k in ("authors", "year", "title", "venue", "url") if p.get(k))
            for p in papers[-20:]
        )
        _send_to_agent(agent, (
            f"Format a bibliography in {style.upper()} style from exactly "
            f"this recorded data: {papers_info}. Use only the fields given; "
            "mark absent author/year as [Author missing]/[Year missing]. "
            "Never invent bibliographic details."
        ), save_as="references.md")
        return True

    if keyword in ("/timeline", "/schedule"):
        topic = agent.memory.data.get("thesis_topic", "")
        deadline = arg or agent.memory.data.get("deadline", "")
        if not topic:
            console.print("[red]Set your topic first with /topic <topic>[/red]")
            return True
        if not deadline:
            console.print("[red]Set your deadline first with /deadline <date> or use /timeline <deadline>[/red]")
            return True
        _send_to_agent(agent, (
            f'Generate a detailed research timeline for the thesis topic: '
            f'"{topic}". Deadline: "{deadline}". Phases: literature review, '
            "methodology design, data collection, implementation, "
            "experimentation, writing, revision, submission — with "
            "milestones, deliverables and dates."
        ), save_as="research_timeline.md")
        return True

    if keyword == "/paraphrase":
        if not arg:
            console.print("[red]Usage: /paraphrase <text to paraphrase>[/red]")
            return True
        _send_to_agent(agent, (
            "Paraphrase the following text in academic style, preserving "
            "meaning. Do not claim the result is guaranteed plagiarism-free. "
            f"Give the paraphrase, then a brief note on what changed:\n\n{arg}"
        ))
        return True

    if keyword in ("/viva", "/defense"):
        topic = agent.memory.data.get("thesis_topic", "")
        if not topic:
            console.print("[red]Set your topic first with /topic <topic>[/red]")
            return True
        methodology = agent.memory.data.get("methodology", "") or "not specified"
        _send_to_agent(agent, (
            f'Generate 10-15 likely viva/defense questions for the topic: '
            f'"{topic}". Methodology: "{methodology}". For each: the '
            "question, why an examiner might ask it, and a strong-answer "
            "strategy. Cover motivation, methodology, results, limitations, "
            "future work and theory."
        ), save_as="viva_questions.md")
        return True

    if keyword in ("/progress", "/dashboard"):
        console.print(Panel(
            Markdown(build_progress_dashboard(agent.memory.data, _DRAFTS_DIR)),
            title="[bold]Progress[/bold]", border_style="cyan",
        ))
        return True

    if keyword == "/deadline":
        if not arg:
            console.print("[red]Usage: /deadline <date> — e.g. /deadline 2027-06-30[/red]")
        else:
            agent.memory.set_field("deadline", arg)
            console.print(f"[green]Deadline set to:[/green] {arg}")
        return True

    if keyword == "/supervisor":
        if not arg:
            console.print("[red]Usage: /supervisor <name>[/red]")
        else:
            agent.memory.set_field("supervisor", arg)
            console.print(f"[green]Supervisor set to:[/green] {arg}")
        return True

    if keyword == "/university":
        if not arg:
            console.print("[red]Usage: /university <name>[/red]")
        else:
            agent.memory.set_field("university", arg)
            console.print(f"[green]University set to:[/green] {arg}")
        return True

    return False  # not a known command


def _send_to_agent(agent: ThesisAI, prompt: str, save_as: str = "") -> None:
    """Send a prompt to the agent, display the response, optionally auto-save."""
    with console.status("[bold cyan]ThesisAI is writing...[/bold cyan]"):
        try:
            response = agent.chat(prompt)
        except Exception as exc:
            console.print(f"[bold red]Error:[/bold red] {exc}")
            return
    if save_as and response and agent.has_api_key:
        try:
            path = save_draft_markdown(response, save_as, drafts_dir=_DRAFTS_DIR)
            console.print(f"[dim]Saved to {path}[/dim]")
        except OSError:
            pass
    console.print()
    console.print(
        Panel(
            Markdown(response),
            title="[bold green]ThesisAI[/bold green]",
            border_style="green",
            padding=(1, 2),
        )
    )
    console.print()

def main() -> None:
    # ── Preflight checks ────────────────────────────────────────
    # No key is not fatal: memory/progress/deadline commands still work,
    # and AI requests return an honest "no key configured" message.
    if not config.GITHUB_TOKEN:
        console.print(
            "[bold yellow]No API key configured[/bold yellow] (GITHUB_TOKEN "
            "not set). Non-AI commands (/topic, /deadline, /memory, "
            "/progress) still work. For AI responses, add a key to .env — "
            "e.g. a free GitHub Models token from "
            "https://github.com/settings/tokens — or point GITHUB_BASE_URL "
            "at a local Ollama (http://localhost:11434/v1), which needs no key."
        )

    print_banner()
    console.print(
        "[dim]Type [bold]/help[/bold] for commands or just start chatting.[/dim]\n"
    )

    agent = ThesisAI()

    while True:
        try:
            user_input = console.input("[bold blue]You >[/bold blue] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[bold yellow]Goodbye![/bold yellow]")
            break

        if not user_input:
            continue

        # Slash commands
        if user_input.startswith("/"):
            if not handle_command(user_input, agent):
                keyword = user_input.split(maxsplit=1)[0]
                console.print(
                    f"[red]Unknown command:[/red] {keyword}. "
                    "Type /help for available commands."
                )
            continue

        # Normal message → agent loop
        with console.status("[bold cyan]ThesisAI is thinking...[/bold cyan]"):
            try:
                response = agent.chat(user_input)
            except Exception as exc:
                err_msg = str(exc)
                if "insufficient_quota" in err_msg or "429" in err_msg:
                    console.print(
                        "[bold red]Error:[/bold red] OpenAI quota exceeded.\n"
                        "  → Add credits at: https://platform.openai.com/settings/organization/billing\n"
                        "  → Note: API billing is separate from ChatGPT Plus."
                    )
                elif "invalid_api_key" in err_msg or "401" in err_msg:
                    console.print(
                        "[bold red]Error:[/bold red] Invalid API key.\n"
                        "  → Check your key in the .env file."
                    )
                else:
                    console.print(f"[bold red]Error:[/bold red] {exc}")
                continue

        console.print()
        console.print(
            Panel(
                Markdown(response),
                title="[bold green]ThesisAI[/bold green]",
                border_style="green",
                padding=(1, 2),
            )
        )
        console.print()


if __name__ == "__main__":
    main()
