#!/usr/bin/env python3
"""Build the claude.ai versions of the skills: one zip per skill in
dist/claude-ai/, ready for Settings > Capabilities > Skills > Upload.

  python3 tools/build_claude_ai.py            -> dist/claude-ai/india-*.zip
  python3 tools/build_claude_ai.py --check    validate only, write nothing

Each zip holds one folder named after the skill, with its SKILL.md, its
tool, a copy of india-core/ (claude.ai uploads skills one by one, so they
cannot share a folder) and, for the scanner, entry.py. The SKILL.md is
adapted: the frontmatter keeps only the keys claude.ai accepts, the
${CLAUDE_SKILL_DIR} paths become $SKILL_DIR with a line saying how to set it,
and a section explains claude.ai's network limits and the paste-in-prices
fallback. The descriptions must fit claude.ai's 1,024 characters.
"""

import argparse
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "claude-ai")
ALLOWED_KEYS = ("name", "description", "license", "allowed-tools", "metadata", "compatibility")
EXTRA = {"india-scanner": [("india-entry/entry.py", "entry.py")]}
TOOLS = {"india-alerts": "alerts.py", "india-analyst": "facts.py", "india-broker": "ticket.py", "india-budget": "size.py",
         "india-entry": "entry.py", "india-exit": "exit.py", "india-news": "news.py", "india-options": "opt.py",
         "india-risk": "check.py", "india-scanner": "scan.py", "india-timemachine": "timemachine.py"}

CLAUDE_AI = '''
## On claude.ai

This skill runs in claude.ai's code sandbox (Settings > Capabilities: code
execution on). `$SKILL_DIR` is the folder this SKILL.md was read from
(usually `/mnt/skills/user/{name}`); set it once: `SKILL_DIR=/mnt/skills/user/{name}`.

- **Network.** The sandbox only reaches the domains your settings allow.
  For live data, allow `assets.upstox.com`, `api.upstox.com`,
  `query1.finance.yahoo.com`, `query2.finance.yahoo.com` and
  `news.google.com` (or all domains) under code execution's network
  setting, if your plan offers it. Without them every fetch fails with a
  plain "could not reach" line.
- **Paste-in prices (no network).** The user can paste candles from Kite or
  TradingView, one bar a line: `09:15 1270.5 1276 1269 1275.2 120000`
  (time, open, high, low, close, volume; commas or tabs are fine, Indian
  digit grouping too). Save them to a file and pass `--offline bars.txt`
  to the entry tool (and the time machine, with 60 days of bars). Lines
  without a date take today's, or the date of `--now "YYYY-MM-DD HH:MM"`
  (India time), which also sets the clock. Without the network an NSE stock
  still works, with a warning (its tick is assumed ₹0.05: check it in Kite);
  MCX futures and options need Upstox's instrument lists, so they need the
  network. Prices can also go straight in: `exit.py plan --symbol X --entry
  P --or-high H --or-low L --entry-time HH:MM`.
- **Nothing persists.** `trader-india/` lives in the sandbox and is gone in
  the next chat. Keep the config and plan by pasting them back in, or use
  Claude Code for day-to-day trading.
- **No broker.** claude.ai has no Kite connection here: tickets stay paper.
- **No background watch.** A chat cannot wait for a bar: run `check` again
  when the user asks, instead of `watch`.
'''


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise SystemExit("no frontmatter")
    return m.group(1), text[m.end():]


def keep_keys(fm):
    """Drop frontmatter keys claude.ai rejects (argument-hint, ...)."""
    out, keep = [], False
    for line in fm.splitlines():
        top = re.match(r"^([A-Za-z][\w-]*):", line)
        if top:
            keep = top.group(1) in ALLOWED_KEYS
        if keep:
            out.append(line)
    return "\n".join(out)


def description(fm):
    m = re.search(r"description: >-\n((?:  .*\n?)+)", fm + "\n")
    return " ".join(x.strip() for x in m.group(1).splitlines()) if m else ""


def adapt(name, text):
    fm, body = frontmatter(text)
    fm = keep_keys(fm)
    body = body.replace("${CLAUDE_SKILL_DIR}", "$SKILL_DIR")
    body = body.replace("`$SKILL_DIR` below is this skill's folder (where this SKILL.md lives).",
                        "`$SKILL_DIR` below is this skill's folder (see \"On claude.ai\" at the end).")
    i = body.find("## Safety")
    add = CLAUDE_AI.replace("{name}", name)
    body = body[:i] + add.lstrip("\n") + "\n" + body[i:] if i >= 0 else body + add
    return "---\n%s\n---\n%s" % (fm, body)


def build(check=False):
    problems, made = [], []
    for name, tool in sorted(TOOLS.items()):
        src = os.path.join(ROOT, name, "SKILL.md")
        text = open(src, encoding="utf-8").read()
        fm, _ = frontmatter(text)
        if not re.search(r"^name: %s$" % re.escape(name), fm, re.M):
            problems.append("%s: name is not %s" % (src, name))
        d = description(fm)
        if not d or len(d) > 1024:
            problems.append("%s: description is %d characters (claude.ai allows 1,024)" % (name, len(d)))
        if "<" in d or ">" in d:
            problems.append("%s: angle brackets in the description" % name)
        if check:
            continue
        os.makedirs(OUT, exist_ok=True)
        zp = os.path.join(OUT, name + ".zip")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("%s/SKILL.md" % name, adapt(name, text))
            z.write(os.path.join(ROOT, name, tool), "%s/%s" % (name, tool))
            for rel, as_ in EXTRA.get(name, []):
                z.write(os.path.join(ROOT, rel), "%s/%s" % (name, as_))
            z.write(os.path.join(ROOT, "india-core", "indiacore.py"), "%s/india-core/indiacore.py" % name)
            if name == "india-budget":
                z.write(os.path.join(ROOT, name, "config.example.json"), "%s/config.example.json" % name)
        made.append(zp)
    for p in problems:
        print("PROBLEM: " + p)
    if problems:
        return 1
    if check:
        print("All %d skills fit claude.ai's rules." % len(TOOLS))
    else:
        for zp in made:
            print("Wrote %s (%d KB)" % (os.path.relpath(zp, ROOT), os.path.getsize(zp) // 1024))
        print("Upload each zip in claude.ai: Settings > Capabilities > Skills > Upload skill.")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    sys.exit(build(ap.parse_args().check))
