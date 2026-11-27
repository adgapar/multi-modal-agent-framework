"""Generates docs/assets/how-it-works-{dark,light}.svg. Run: python docs/assets/make_diagram.py"""
from pathlib import Path

THEMES = {
    "dark": dict(bg="#07080d", card="#12141c", line="#2a2d3a", text="#eef0f6", muted="#8b90a3", pill="#1c1f2b",
                 g1="#5eead4", g2="#818cf8", g3="#c084fc", glow="0.35"),
    "light": dict(bg="#f6f7fb", card="#ffffff", line="#e3e6ee", text="#0f172a", muted="#64748b", pill="#f1f3f8",
                  g1="#14b8a6", g2="#6366f1", g3="#8b5cf6", glow="0.18"),
}
FONT = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "'JetBrains Mono', ui-monospace, 'SF Mono', Menlo, monospace"


def card(x, y, w, h, title, lines, t, accent=False, icon=""):
    border = 'url(#grad)' if accent else t["line"]
    sw = 2 if accent else 1
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="22" fill="{t["card"]}" stroke="{border}" stroke-width="{sw}" filter="url(#shadow)"/>']
    out.append(f'<circle cx="{x + 34}" cy="{y + 36}" r="15" fill="url(#grad)"/>')
    out.append(f'<text x="{x + 34}" y="{y + 41}" font-size="14" text-anchor="middle" fill="#fff" font-weight="700">{icon}</text>')
    out.append(f'<text x="{x + 60}" y="{y + 42}" font-size="17" font-weight="700" fill="{t["text"]}">{title}</text>')
    for i, (kind, text) in enumerate(lines):
        yy = y + 80 + i * 28
        if kind == "pill":
            w_pill = 9 + len(text) * 7.4
            out.append(f'<rect x="{x + 20}" y="{yy - 16}" width="{w_pill}" height="23" rx="7" fill="{t["pill"]}" stroke="{t["line"]}"/>')
            out.append(f'<text x="{x + 25}" y="{yy}" font-family="{MONO}" font-size="12" fill="{t["text"]}">{text}</text>')
        else:
            out.append(f'<text x="{x + 22}" y="{yy}" font-size="14" fill="{t["muted"]}">{text}</text>')
    return "\n".join(out)


def arrow(x1, x2, y, label, t, back=False, label_above=True):
    a, b = (x2, x1) if back else (x1, x2)
    ly = y - 9 if label_above else y + 19
    return (f'<line x1="{a}" y1="{y}" x2="{b}" y2="{y}" stroke="{t["g2"]}" stroke-width="2" marker-end="url(#head)"/>'
            f'<text x="{(x1 + x2) / 2}" y="{ly}" font-size="11.5" text-anchor="middle" fill="{t["muted"]}">{label}</text>')


def svg(t):
    W, H = 1200, 440
    parts = [f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">
<defs>
  <linearGradient id="grad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{t["g1"]}"/><stop offset=".55" stop-color="{t["g2"]}"/><stop offset="1" stop-color="{t["g3"]}"/></linearGradient>
  <radialGradient id="glow" cx="50%" cy="40%" r="60%"><stop offset="0" stop-color="{t["g2"]}" stop-opacity="{t["glow"]}"/><stop offset="1" stop-color="{t["g2"]}" stop-opacity="0"/></radialGradient>
  <marker id="head" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" fill="{t["g2"]}"/></marker>
  <filter id="shadow" x="-20%" y="-20%" width="140%" height="160%"><feDropShadow dx="0" dy="10" stdDeviation="14" flood-color="#000" flood-opacity="{0.35 if t is THEMES["dark"] else 0.07}"/></filter>
</defs>
<rect width="{W}" height="{H}" rx="28" fill="{t["bg"]}"/>
<ellipse cx="790" cy="190" rx="300" ry="190" fill="url(#glow)"/>''']
    y, h = 80, 200
    parts.append(card(30, y, 200, h, "Caller", [("t", "talks on the phone"), ("t", "gets a link by text"), ("t", "talks, taps or types")], t, icon="☎"))
    parts.append(card(300, y, 280, h, "Voice agent", [("pill", "STT  Deepgram Flux"), ("pill", "LLM  gpt-6-luna"), ("pill", "TTS  ElevenLabs v4"), ("t", "one Pipecat Flows step per page")], t, icon="◉"))
    parts.append(card(650, y, 260, h, "Call session", [("t", "which page is showing"), ("t", "what has been entered"), ("t", "link opened? still looking?"), ("t", "one lock: never a double step")], t, accent=True, icon="⇄"))
    parts.append(card(980, y, 190, h, "Companion", [("t", "the current step"), ("t", "tap a choice"), ("t", "type an email"), ("t", "see it update live")], t, icon="▢"))
    parts.append(arrow(232, 298, 150, "speech", t))
    parts.append(arrow(232, 298, 210, "voice", t, back=True, label_above=False))
    parts.append(arrow(582, 648, 150, "tool call", t))
    parts.append(arrow(582, 648, 210, "screen", t, back=True, label_above=False))
    parts.append(arrow(912, 978, 150, "tap / type", t, back=True))
    parts.append(arrow(912, 978, 210, "live state", t, label_above=False))
    # the fast path: the classifier acts on the caller's words before the LLM answers
    parts.append(f'<path d="M130 282 C 130 380, 780 400, 780 284" fill="none" stroke="url(#grad)" stroke-width="2" stroke-dasharray="6 6" marker-end="url(#head)"/>')
    parts.append(f'<rect x="300" y="352" width="380" height="34" rx="17" fill="{t["card"]}" stroke="{t["line"]}"/>')
    parts.append(f'<text x="490" y="374" font-size="13" text-anchor="middle" fill="{t["text"]}"><tspan font-weight="700">⚡ Jev</tspan><tspan fill="{t["muted"]}"> picks the option in ~150 ms, before the LLM</tspan></text>')
    parts.append(f'<text x="30" y="44" font-size="13" font-weight="600" letter-spacing="1.5" fill="{t["muted"]}">HOW IT WORKS</text>')
    parts.append("</svg>")
    return "\n".join(parts)


here = Path(__file__).parent
for name, theme in THEMES.items():
    (here / f"how-it-works-{name}.svg").write_text(svg(theme))
    print("wrote", f"how-it-works-{name}.svg")
