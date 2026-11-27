"""Check a flow and show what the agent will get at each step.

    uv run call-companion-check                    # every flow under flows/
    uv run call-companion-check flows/visit        # one flow (folder or flow.yaml)
    uv run call-companion-check flows/visit --context time   # the agent's full context on one page

Exits 1 if any flow fails to load or has a problem that would break a call.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .flow import describe_screen, page_tools
from .session import CallSession
from .spec import FlowSpec

ROOT = Path(__file__).resolve().parent.parent


def problems(flow: FlowSpec, folder: Path) -> tuple[list[str], list[str]]:
    """(errors, warnings) that validation alone doesn't catch."""
    errors: list[str] = []
    warnings: list[str] = []
    pages = {p.id: p for p in flow.pages}

    reachable, todo = set(), [flow.start]
    while todo:
        page = pages[todo.pop()]
        if page.id in reachable:
            continue
        reachable.add(page.id)
        todo += [a.next for a in page.actions if a.next]
    for page in flow.pages:
        if page.id not in reachable:
            warnings.append(f"page '{page.id}' can't be reached from '{flow.start}'")

    if not any(pages[p].terminal for p in reachable):
        errors.append("no terminal page is reachable, so the call can never finish")
    for page in flow.pages:
        if page.terminal:
            continue
        if not any(a.next for a in page.actions):
            errors.append(f"page '{page.id}' is a dead end: no action has `next`, and it isn't `terminal`")
        if not any(a.voice for a in page.actions):
            warnings.append(f"page '{page.id}' has no action the agent can take by voice")

    if folder.name != flow.id:
        warnings.append(f"folder '{folder.name}' doesn't match flow id '{flow.id}'")

    for page in flow.pages:
        if flow.view_for(page):
            continue
        names = {
            str(item.get("name", "")).lower()
            for items in page.data.values()
            if isinstance(items, list)
            for item in items
            if isinstance(item, dict)
        }
        for action in page.actions:
            for name, spec in action.inputs.items():
                if spec.type != "choice":
                    continue
                bare = [o for o in spec.options or [] if o.lower() not in names]
                if bare:
                    warnings.append(
                        f"{page.id}.{action.id}: options {bare} have no `data` entry with that `name`, "
                        "so their cards show only the name"
                    )
    return errors, warnings


def outline(flow: FlowSpec) -> list[str]:
    """Each page with the tools the agent has there and where they lead."""
    lines = []
    session = CallSession(flow)
    session.link_opened = True
    for page in flow.pages:
        session.page = page.id
        session.history = ["_"] if page.id != flow.start else []  # so go_back shows where it applies
        tools = [t.name for t in page_tools(session)] if not page.terminal else []
        moves = ", ".join(f"{a.id} → {a.next}" for a in page.actions if a.next)
        mark = "  (start)" if page.id == flow.start else "  (end)" if page.terminal else ""
        lines.append(f"  {page.id}: {page.title}{mark}")
        if tools:
            lines.append(f"      tools: {', '.join(tools)}")
        if moves:
            lines.append(f"      leads to: {moves}")
        lines.append(f"      shown with: {flow.view_for(page) or 'built-in UI'}")
    return lines


def screen_context(flow: FlowSpec, page_id: str) -> str:
    session = CallSession(flow)
    session.link_opened = session.screen_visible = True
    session.page = page_id
    return describe_screen(session)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="call-companion-check", description=__doc__.split("\n")[0])
    parser.add_argument("paths", nargs="*", help="flow folders or flow.yaml files (default: all of flows/)")
    parser.add_argument("--context", metavar="PAGE", help="print the agent's context message for this page")
    args = parser.parse_args(argv)

    paths = [Path(p) for p in args.paths] or sorted((ROOT / "flows").glob("*/flow.yaml"))
    failed = False
    for path in paths:
        file = path / "flow.yaml" if path.is_dir() else path
        try:
            flow = FlowSpec.load(file)
        except Exception as exc:
            print(f"✗ {file}\n  {exc}\n")
            failed = True
            continue
        errors, warnings = problems(flow, file.parent)
        failed |= bool(errors)
        print(f"{'✗' if errors else '✓'} {flow.id}: {flow.title} ({file})")
        for line in outline(flow):
            print(line)
        for e in errors:
            print(f"  error: {e}")
        for w in warnings:
            print(f"  warning: {w}")
        if args.context:
            try:
                flow.page(args.context)
            except KeyError:
                print(f"  error: no page '{args.context}'")
                failed = True
            else:
                print(f"\n--- agent context on '{args.context}' ---\n{screen_context(flow, args.context)}")
        print()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
