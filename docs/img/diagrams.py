#!/usr/bin/env python3
"""Draw the docs' diagrams as SVG, in the site's paper style.

    python3 docs/img/diagrams.py     # writes docs/img/*.svg

GitHub shows the SVGs as images; the website inlines them so they use its font.
Edit the diagrams here, never the SVG files.
"""
import pathlib
from xml.sax.saxutils import escape

OUT = pathlib.Path(__file__).resolve().parent

INK, MUTED, KRAFT, KRAFT_DEEP = "#1E2430", "#6B5B43", "#C9A97A", "#3A2A1C"
PAPER, PLATE, RULE, CARD = "#F7F2E7", "#F1E8D6", "#CDBFA6", "#EBDDBF"
NIGHT, DAWN, WINDOW, SIGNAL, GO = "#1E2430", "#F2EEE6", "#FFC95C", "#E2362B", "#3FB56A"
FONT = "'Archivo Variable', Archivo, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"


class Svg:
    def __init__(self, name, w, h, title):
        self.name, self.w, self.h, self.title = name, w, h, title
        self.parts = []

    def add(self, s):
        self.parts.append(s)

    # --- primitives -----------------------------------------------------------
    def text(self, x, y, s, size=15, weight=600, fill=INK, anchor="middle", stretch=100):
        self.add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
                 f'text-anchor="{anchor}" style="font-stretch:{stretch}%">{escape(s)}</text>')

    def box(self, x, y, w, h, title, sub=None, kind="bot", size=17):
        """A paper card with its cut-out shadow. kind: bot, you, source, panel."""
        if kind == "you":
            fill, stroke, tfill, sfill = NIGHT, NIGHT, DAWN, "#AEB6C6"
        elif kind == "source":
            fill, stroke, tfill, sfill = PAPER, MUTED, INK, MUTED
        else:
            fill, stroke, tfill, sfill = CARD, KRAFT_DEEP, INK, MUTED
        if kind != "source":
            self.add(f'<rect x="{x + 3}" y="{y + 4}" width="{w}" height="{h}" rx="8" fill="{KRAFT}"/>')
        dash = ' stroke-dasharray="5 4"' if kind == "source" else ""
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" '
                 f'stroke="{stroke}" stroke-width="1.5"{dash}/>')
        cx = x + w / 2
        if sub:
            self.text(cx, y + h / 2 - 3, title, 17, 750, tfill, stretch=110)
            self.text(cx, y + h / 2 + 16, sub, 13.5, 500, sfill)
        else:
            self.text(cx, y + h / 2 + 6, title, size, 700, tfill, stretch=106)

    def panel(self, x, y, w, h, title):
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{PLATE}" stroke="{RULE}" stroke-width="1.5"/>')
        self.text(x + 16, y + 29, title, 16, 750, KRAFT_DEEP, anchor="start", stretch=112)

    def arrow(self, d, dashed=False, color=KRAFT_DEEP, both=False):
        dash = ' stroke-dasharray="5 5"' if dashed else ""
        start = f' marker-start="url(#{self.name}-arr-rev)"' if both else ""
        self.add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"{dash}{start} '
                 f'marker-end="url(#{self.name}-arr)"/>')

    def signal(self, x, y, lit="red"):
        """A railway signal: the line stops for a human here."""
        self.add(f'<rect x="{x - 10}" y="{y - 18}" width="20" height="38" rx="6" fill="{NIGHT}"/>')
        red = SIGNAL if lit == "red" else "#4A2420"
        green = GO if lit == "green" else "#1F3A2A"
        self.add(f'<circle cx="{x}" cy="{y - 8}" r="5.5" fill="{red}"/>')
        self.add(f'<circle cx="{x}" cy="{y + 9}" r="5.5" fill="{green}"/>')

    def label(self, x, y, s, size=13, fill=INK, weight=650, anchor="start"):
        """Text on a paper patch, so a line behind it stays out of the way."""
        w = len(s) * size * 0.56 + 14
        rx = {"start": x - 7, "middle": x - w / 2, "end": x - w + 7}[anchor]
        self.add(f'<rect x="{rx}" y="{y - size - 2}" width="{w}" height="{size + 10}" rx="4" fill="{PLATE}"/>')
        self.text(x, y + 1, s, size, weight, fill, anchor=anchor)

    def write(self):
        defs = (f'<defs>'
                f'<marker id="{self.name}-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
                f'<path d="M0 1 L10 5 L0 9 z" fill="{KRAFT_DEEP}"/></marker>'
                f'<marker id="{self.name}-arr-rev" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
                f'<path d="M10 1 L0 5 L10 9 z" fill="{KRAFT_DEEP}"/></marker>'
                f'</defs>')
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
               f'height="{self.h}" role="img" aria-label="{escape(self.title)}" font-family="{FONT}">\n'
               f'<title>{escape(self.title)}</title>\n{defs}\n'
               f'<rect width="{self.w}" height="{self.h}" rx="12" fill="{PLATE}"/>\n'
               f'<rect x="7" y="7" width="{self.w - 14}" height="{self.h - 14}" rx="8" fill="none" stroke="{RULE}" stroke-width="1.2"/>\n'
               + "\n".join(self.parts) + "\n</svg>\n")
        (OUT / f"{self.name}.svg").write_text(svg)
        print(f"docs/img/{self.name}.svg")


def flow():
    s = Svg("flow", 720, 700, "The flow: feedback becomes a topic, a spec, tests, code and a release, "
            "with a stop for you before the work starts and before it ships")
    W, H, X = 170, 62, [40, 275, 510]
    rows = [
        [("Feedback", "issues from users", "source"), ("discovery", "finds the real problems", "bot"),
         ("po", "writes the brief", "bot")],
        [("spec", "writes a testable spec", "bot"), ("spec-review", "checks it, fresh eyes", "bot"),
         ("gatekeeper", "applies your policy", "bot")],
        [("tests", "writes failing tests", "bot"), ("dev", "makes them pass", "bot"),
         ("review", "checks it, fresh eyes", "bot")],
        [("gatekeeper", "applies your policy", "bot"), ("You", "ship it?", "you"),
         ("release", "merges, tags, answers", "bot")],
    ]
    Y = [40, 220, 400, 600]
    stops = {0: ("You: Go or No-go", "red"), 1: ("You, only if your policy says so", "red"), 2: None}
    for r, row in enumerate(rows):
        y = Y[r]
        for i, (t, sub, kind) in enumerate(row):
            s.box(X[i], y, W, H, t, sub, kind)
            if i < 2:
                s.arrow(f"M{X[i] + W + 4} {y + H / 2} H{X[i + 1] - 6}")
        if r < 3:
            # down from the row's last card, back to the next row's first card
            mid = y + H + 62
            s.arrow(f"M{X[2] + W / 2} {y + H + 6} V{mid} H{X[0] + W / 2} V{Y[r + 1] - 8}")
            stop = stops[r]
            if stop:
                s.signal(330, mid, stop[1])
                s.label(352, mid + 6, stop[0], 14.5, INK, 700)
    # the loops back: a reviewer sends the work back
    # (under the row: spec-review sends back to spec, review sends back to dev)
    for r, frm, to in ((1, 1, 0), (2, 2, 1)):
        y = Y[r] + H
        a, b = X[frm] + W / 2 - 20, X[to] + W / 2 + 20
        s.arrow(f"M{a} {y + 4} C{a} {y + 34}, {b} {y + 34}, {b} {y + 8}", dashed=True)
        s.label((a + b) / 2, y + 32, "changes requested", 13, MUTED, 600, anchor="middle")
    s.write()


def where():
    s = Svg("where", 720, 360, "Where it runs: Orca on your computer, the squad on your server, "
            "linked by Tailscale; the server works on your GitHub repo with a token for that repo only")
    s.panel(30, 30, 190, 230, "Your computer")
    s.box(50, 80, 150, 62, "Orca", "you answer here")
    s.box(50, 170, 150, 62, "Tailscale", "your private network")
    s.panel(265, 30, 230, 300, "Your server")
    s.box(285, 80, 190, 62, "Orca, headless", "runs the squad")
    s.box(285, 165, 190, 62, "10 bots", "one role each")
    s.box(285, 250, 190, 62, "Claude Code", "does the work")
    s.panel(540, 30, 150, 300, "GitHub")
    s.box(555, 80, 120, 62, "Issues", "and labels")
    s.box(555, 165, 120, 62, "Pull", "requests")
    s.box(555, 250, 120, 62, "factory-guard", "CI check")
    s.arrow("M204 111 H281", both=True)
    s.label(242, 95, "private", 12.5, MUTED, 600, anchor="middle")
    s.arrow("M479 196 H551", both=True)
    s.label(515, 180, "1 repo", 12.5, MUTED, 600, anchor="middle")
    s.text(125, 298, "Nothing on the server", 13.5, 500, MUTED)
    s.text(125, 317, "is open to the internet", 13.5, 500, MUTED)
    s.write()


def guard():
    s = Svg("guard", 720, 360, "Who writes what: the spec bot writes only specs, the tests bot only tests, "
            "the dev bot only code; no bot touches the protected paths")
    cols = ["specs/", "tests/", "the code", ".github/ .factory/"]
    roles = [("spec", [1, 0, 0, 0]), ("tests", [0, 1, 0, 0]), ("dev", [0, 0, 1, 0])]
    x0, cw, y0, rh = 190, 125, 60, 64
    for i, c in enumerate(cols):
        s.text(x0 + cw * i + cw / 2, y0 + 10, c, 15.5, 700, INK, stretch=106)
    s.add(f'<line x1="40" y1="{y0 + 26}" x2="{x0 + cw * 4}" y2="{y0 + 26}" stroke="{INK}" stroke-width="1.6"/>')
    for r, (role, ok) in enumerate(roles):
        y = y0 + 40 + rh * r
        s.box(40, y, 130, 48, role)
        for i, v in enumerate(ok):
            cx, cy = x0 + cw * i + cw / 2, y + 24
            if v:
                s.add(f'<circle cx="{cx}" cy="{cy}" r="15" fill="{GO}"/>')
                s.add(f'<path d="M{cx - 7} {cy} l5 5 l9 -10" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>')
            else:
                s.add(f'<circle cx="{cx}" cy="{cy}" r="15" fill="none" stroke="{SIGNAL}" stroke-width="2"/>')
                s.add(f'<path d="M{cx - 6} {cy - 6} l12 12 M{cx + 6} {cy - 6} l-12 12" stroke="{SIGNAL}" stroke-width="2.6" stroke-linecap="round"/>')
    s.text(360, 312, "factory-guard fails any commit that crosses its lane.", 14, 600, MUTED)
    s.text(360, 332, "Your own commits are never blocked.", 14, 500, MUTED)
    s.write()


def sync():
    s = Svg("sync", 720, 330, "From your files to the squad: the foreman combines the kit with your "
            ".factory files and updates the bots, the labels, the automations and the policy")
    s.panel(30, 30, 215, 130, "The kit")
    for i, t in enumerate(["the bots' instructions", "labels, automations", "the default policy"]):
        s.text(48, 82 + i * 24, t, 14, 500, INK, anchor="start")
    s.panel(30, 175, 215, 125, "Your repo")
    s.text(48, 227, ".factory/project.yaml", 14, 650, INK, anchor="start")
    s.text(48, 251, ".factory/policy.yaml", 14, 650, INK, anchor="start")
    s.text(48, 275, "on the default branch", 13, 500, MUTED, anchor="start")
    s.box(285, 132, 130, 66, "foreman", "on “sync”")
    s.arrow("M249 95 C272 95, 272 150, 281 158")
    s.arrow("M249 238 C272 238, 272 180, 281 172")
    s.panel(455, 30, 235, 270, "On the server")
    for i, t in enumerate(["each bot's instructions", "labels on GitHub", "scheduled automations", "your policy, filled in"]):
        s.box(470, 54 + 24 + i * 52, 205, 40, t, size=14.5)
    s.arrow("M419 165 H451")
    s.write()


def install():
    s = Svg("install", 720, 300, "The install, in eight steps: you answer questions, merge the profile, "
            "approve the server, sign in, create the foreman and accept the bots; the skill does the rest")
    steps = [("Questions", "you answer", True), ("Profile", "you merge the PR", True),
             ("Server", "you approve it", True), ("Pairing", "automatic", False),
             ("Accounts", "you sign in", True), ("The kit", "automatic", False),
             ("Foreman", "you create it", True), ("The squad", "you accept 9 bots", True)]
    xs = [90, 270, 450, 630]
    for row in range(2):
        y = 95 + row * 130
        s.add(f'<line x1="{xs[0]}" y1="{y}" x2="{xs[3]}" y2="{y}" stroke="{KRAFT_DEEP}" stroke-width="2.5"/>')
        if row == 0:
            s.arrow(f"M{xs[3]} {y} C{xs[3] + 60} {y}, {xs[3] + 60} {y + 130}, {xs[3]} {y + 130}")
        for i in range(4):
            n = row * 4 + i
            name, sub, you = steps[n]
            x = xs[i] if row == 0 else xs[3 - i]
            fill, tfill = (WINDOW, INK) if you else (CARD, INK)
            s.add(f'<circle cx="{x + 2}" cy="{y + 3}" r="21" fill="{KRAFT}"/>')
            s.add(f'<circle cx="{x}" cy="{y}" r="21" fill="{fill}" stroke="{KRAFT_DEEP}" stroke-width="1.5"/>')
            s.text(x, y + 6, str(n + 1), 17, 800, tfill, stretch=120)
            s.text(x, y + 47, name, 16.5, 750, INK, stretch=110)
            s.text(x, y + 66, sub, 13.5, 500, MUTED)
    s.add(f'<circle cx="235" cy="35" r="8" fill="{WINDOW}" stroke="{KRAFT_DEEP}" stroke-width="1.2"/>')
    s.text(250, 40, "you", 14, 600, INK, anchor="start")
    s.add(f'<circle cx="320" cy="35" r="8" fill="{CARD}" stroke="{KRAFT_DEEP}" stroke-width="1.2"/>')
    s.text(335, 40, "the install-squad skill", 14, 600, INK, anchor="start")
    s.write()


if __name__ == "__main__":
    for draw in (install, where, flow, guard, sync):
        draw()
