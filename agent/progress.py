"""Deadline parsing (stdlib only) and the research progress dashboard.

Shared by the web app (``/progress``) and the CLI so both show the same
dashboard.  No third-party date parser is required.
"""

from __future__ import annotations

import os
from datetime import date, datetime

_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
)


def parse_deadline(text: str | None) -> date | None:
    """Parse a free-text deadline into a date, or return None.

    Accepts ISO dates, ``31 December 2027``, ``December 31, 2027`` and
    month-year forms like ``June 2027`` (taken as the 1st of that month).
    Anything else returns None rather than guessing.
    """
    if not text:
        return None
    cleaned = " ".join(str(text).strip().split())
    if not cleaned:
        return None
    try:
        return datetime.fromisoformat(cleaned).date()
    except ValueError:
        pass
    for fmt in _FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    for fmt in ("%B %Y", "%b %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date().replace(day=1)
        except ValueError:
            continue
    return None


def build_progress_dashboard(mem: dict, drafts_dir: str) -> str:
    """Build a Markdown progress dashboard from memory data + draft files."""
    lines = ["## Research Progress Dashboard\n"]

    lines.append("### Thesis Overview")
    for label, key in (
        ("Topic", "thesis_topic"),
        ("Area", "research_area"),
        ("Methodology", "methodology"),
        ("Supervisor", "supervisor"),
        ("University", "university"),
        ("Deadline", "deadline"),
    ):
        lines.append(f"- **{label}:** {mem.get(key) or '_Not set_'}")

    if mem.get("deadline"):
        dl = parse_deadline(mem["deadline"])
        if dl is None:
            lines.append(
                "- **Days remaining:** _could not parse that deadline — "
                "try e.g. `2027-06-30` or `30 June 2027`_"
            )
        else:
            days_left = (dl - date.today()).days
            if days_left > 0:
                lines.append(f"- **Days remaining:** {days_left}")
            elif days_left == 0:
                lines.append("- **Deadline is TODAY!**")
            else:
                lines.append(f"- **Overdue by:** {abs(days_left)} days")

    papers = mem.get("discussed_papers", []) or []
    lines.append(f"\n### Papers Reviewed ({len(papers)})")
    if papers:
        for p in papers[-10:]:
            lines.append(f"- {p.get('title', 'Untitled')}")
    else:
        lines.append("_No papers reviewed yet._")

    draft_files: list[str] = []
    try:
        os.makedirs(drafts_dir, exist_ok=True)
        draft_files = [
            f for f in os.listdir(drafts_dir)
            if os.path.isfile(os.path.join(drafts_dir, f))
        ]
    except OSError:
        pass
    lines.append(f"\n### Drafts Written ({len(draft_files)})")
    if draft_files:
        for df in sorted(draft_files):
            try:
                size_kb = os.path.getsize(os.path.join(drafts_dir, df)) / 1024
            except OSError:
                size_kb = 0.0
            lines.append(f"- {df} ({size_kb:.1f} KB)")
    else:
        lines.append("_No drafts yet. Use `/write <chapter>` to start._")

    decisions = mem.get("key_decisions", []) or []
    lines.append(f"\n### Key Decisions ({len(decisions)})")
    if decisions:
        for d in decisions[-5:]:
            lines.append(f"- {d.get('decision', '')}")
    else:
        lines.append("_No decisions recorded._")

    progress = mem.get("progress_log", []) or []
    lines.append(f"\n### Progress Log ({len(progress)})")
    if progress:
        for p in progress[-5:]:
            date_str = p.get("date", "")
            if date_str:
                try:
                    date_str = datetime.fromisoformat(date_str).strftime("%b %d")
                except ValueError:
                    pass
            lines.append(f"- [{date_str}] {p.get('milestone', '')}")
    else:
        lines.append("_No milestones logged yet._")

    notes = mem.get("custom_notes", []) or []
    lines.append(f"\n### Notes ({len(notes)})")
    if notes:
        for n in notes[-5:]:
            lines.append(f"- {n.get('note', '')}")
    else:
        lines.append("_No notes._")

    lines.append("\n### Checklist")
    checks = [
        ("Topic defined", bool(mem.get("thesis_topic"))),
        ("Research area set", bool(mem.get("research_area"))),
        ("Methodology chosen", bool(mem.get("methodology"))),
        ("Deadline set", bool(mem.get("deadline"))),
        ("Papers reviewed (3+)", len(papers) >= 3),
        ("Outline created", any("outline" in f.lower() for f in draft_files)),
        ("Introduction drafted", any("intro" in f.lower() for f in draft_files)),
        ("Literature review drafted",
         any("literature" in f.lower() or "lit_review" in f.lower() for f in draft_files)),
        ("Methodology drafted", any("method" in f.lower() for f in draft_files)),
        ("Abstract written", any("abstract" in f.lower() for f in draft_files)),
        ("References generated",
         any("reference" in f.lower() or "biblio" in f.lower() for f in draft_files)),
    ]
    for label, done in checks:
        lines.append(f"- {'[x]' if done else '[ ]'} {label}")

    return "\n".join(lines)
