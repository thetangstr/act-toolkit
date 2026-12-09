#!/usr/bin/env python3
"""Count the bytes a builder is directed to read in a toolkit export."""

import argparse
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


def linked_files(root: Path, markdown: str) -> set[Path]:
    files = set()
    for link in re.findall(r"\]\(([^\s)]+)\)", markdown):
        url = urlsplit(link)
        if url.scheme or url.netloc or not url.path:
            continue
        target = (root / unquote(url.path)).resolve()
        if not target.is_relative_to(root) or not target.exists():
            raise ValueError(f"missing or out-of-export link: {link}")
        linked = target.rglob("*") if target.is_dir() else (target,)
        for path in linked:
            if path.is_file():
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError(f"out-of-export file under: {link}")
                files.add(resolved)
    return files


def reading_sizes(root: Path) -> tuple[int, int, str, str, dict[str, int]]:
    start = root / "START.md"
    markdown = start.read_text(encoding="utf-8")
    sections = re.split(r"^##[ \t]+", markdown, flags=re.M)
    steps = [section for section in sections[1:] if re.match(r"[2-5]\. ", section)]
    if len(steps) != 4:
        raise ValueError("START.md must have numbered steps 2–5")

    boundary = re.split(r"^### Builder boundary[ \t]*$", markdown, flags=re.M)
    if len(boundary) == 2:
        desk_label = "Shipped adapter"
        files = {start} | linked_files(root, boundary[0])
        other_files = linked_files(root, boundary[1])
        # Step 1 links each bundled adapter's guide; a builder reads only the one for their system.
        # The first guide linked counts here; each other guide counts with the second figure.
        guides = list(dict.fromkeys((root / unquote(urlsplit(link).path)).resolve()
                                    for link in re.findall(r"\]\(([^\s)]*adapters/[^\s)/]+\.md)\)", boundary[0])))
        files -= set(guides[1:])
        other_files |= set(guides[1:])
    elif len(boundary) == 1 and sections[1].startswith(("1. Survey", "What this is")):
        # Older exports organized the required reading under steps 2–5.
        desk_label = "START.md + links in steps 2–5"
        files = {start} | linked_files(root, "\n".join(steps))
        other_files = set()
        guides = []
    else:
        raise ValueError("START.md must have one Builder boundary")

    desk_bytes = sum(path.stat().st_size for path in files)
    alternatives = {guide.name: desk_bytes - guides[0].stat().st_size + guide.stat().st_size
                    for guide in guides[1:]}
    survey_path = root / "survey" / "SKILL.md"
    survey = survey_path.read_bytes()
    short_form = re.search(rb"^## Short form\r?\n.*?(?=^## |\Z)", survey, re.M | re.S)
    # The frozen export predates the short form and directs builders to the full skill.
    survey_bytes = short_form.group() if short_form else survey
    label = "short survey" if short_form else "full survey (no short form)"
    extra = sum(path.stat().st_size for path in other_files - files - {survey_path})
    if survey_path not in files:
        extra += len(survey_bytes)
    return desk_bytes, desk_bytes + extra, desk_label, label, alternatives


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export_dir", type=Path, metavar="EXPORT_DIR")
    args = parser.parse_args()
    try:
        desk, with_survey, desk_label, label, alternatives = reading_sizes(args.export_dir.resolve())
    except (OSError, ValueError) as error:
        print(f"FAIL {error}")
        return 1

    for name, size, limit in (
        (desk_label, desk, 30_000),
        (f"Including {label}", with_survey, 80_000),
    ):
        status = "PASS" if size < limit else "FAIL"
        print(f"{status} {name}: {size:,} bytes (limit < {limit:,})")
    for guide, size in alternatives.items():
        print(f"INFO With {guide} instead: {size:,} bytes, counted in the second figure")
    return int(desk >= 30_000 or with_survey >= 80_000)


if __name__ == "__main__":
    raise SystemExit(main())
