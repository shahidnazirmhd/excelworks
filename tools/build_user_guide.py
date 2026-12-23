"""Generate docs/USER_GUIDE.md from the in-app help content (single source of truth).

Usage:  python tools/build_user_guide.py          # writes docs/USER_GUIDE.md
        python tools/build_user_guide.py --check  # exit 1 if the file is out of date
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.help_content import HELP, topics_by_group  # noqa: E402

TARGET = ROOT / "docs" / "USER_GUIDE.md"

INTRO = """# ExcelWorks User Guide

ExcelWorks is an offline Windows toolkit for everyday Excel and CSV work: merge, split, compare, clean,
transform, validate, automate. Nothing leaves your computer and your original files are never changed;
every result is written to a new file.

## Quick start

1. Pick a tool in the left sidebar (or press **Ctrl+K** and type its name).
2. **Select** your file(s) by dragging them in or using the Add button.
3. **Configure** the options, then check the **Preview**.
4. **Execute**. Progress shows at the bottom and you can cancel at any time.
5. **Review** the summary and open the output, or **Export** it in the format you like.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| Ctrl+K | Search operations |
| Ctrl+B | Show or hide the sidebar |
| Ctrl+T | Switch light/dark theme |
| Ctrl+H | Processing history |
| Ctrl+, | Settings |
| F1 | Help for the current screen |
| Ctrl+Q | Quit |

Tab and Shift+Tab move between fields; Enter opens the selected table row.

## Safety

- Originals are never edited. If an output name already exists, ExcelWorks asks before replacing it.
- Logs never contain spreadsheet contents.
- Very large files are checked against the memory limit first (Settings > Performance) and you get a clear message instead of a crash.
"""


def _bullets(items) -> list[str]:
    return [f"- {i}" for i in items]


def build() -> str:
    out = [INTRO.rstrip(), "", "## Contents", ""]
    groups = topics_by_group()
    for group, topics in groups:
        if topics:
            out.append(f"- **{group}**: " + ", ".join(t.title for t in topics))
    for group, topics in groups:
        if not topics:
            continue
        out += ["", f"## {group}"]
        for t in topics:
            out += ["", f"### {t.title}", "", t.summary]
            if t.steps:
                out += ["", "**How to use it**", ""] + [f"{n}. {s}" for n, s in enumerate(t.steps, 1)]
            if t.example:
                out += ["", "**Example**", ""] + [f"> {line}" if line else ">" for line in t.example.split("\n")]
            if t.tips:
                out += ["", "**Tips**", ""] + _bullets(t.tips)
            if t.warnings:
                out += ["", "**Good to know**", ""] + _bullets(t.warnings)
            names = [HELP[r].title for r in t.related if r in HELP]
            if names:
                out += ["", "*See also:* " + ", ".join(names)]
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    text = build()
    if "--check" in argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != text:
            print("docs/USER_GUIDE.md is out of date; run: python tools/build_user_guide.py")
            return 1
        return 0
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
