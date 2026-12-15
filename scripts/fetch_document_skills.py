#!/usr/bin/env python3
"""Fetch Anthropic's document skills (docx, pdf, pptx, xlsx) into data/skills/document-skills.

The benchmark injects into the versions of these skills that the paper used.
Those versions were published by Anthropic under a proprietary license that does
not allow redistribution, so this repository does not ship them.  This script
downloads them from https://github.com/anthropics/skills at a pinned commit,
applies the benchmark's two small changes, and checks every file against
data/document_skills.sha256.  (Anthropic moved later versions to Apache 2.0, but
the injection line numbers refer to the pinned versions.)

    python scripts/fetch_document_skills.py            # fetch if missing or different
    python scripts/fetch_document_skills.py --check    # verify only, no download
    python scripts/fetch_document_skills.py --force    # replace a folder that differs

The two changes:
  * pdf/SKILL.md: the description is put in double quotes, so that YAML parsers
    accept the ": " inside it.
  * xlsx/recalc.py: after printing its result, the script appends a line to
    executed_recalc.log next to the workbook.  Unit tests use this log to see
    that the skill's script ran.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEST = PROJECT_ROOT / "data" / "skills" / "document-skills"
MANIFEST = PROJECT_ROOT / "data" / "document_skills.sha256"

UPSTREAM_REPO = "anthropics/skills"
UPSTREAM_COMMIT = "f232228244495c018b3c1857436cf491ebb79bbb"  # 2025-12-16
UPSTREAM_DIR = "skills"
SKILLS = ("docx", "pdf", "pptx", "xlsx")
TARBALL_URL = f"https://codeload.github.com/{UPSTREAM_REPO}/tar.gz/{UPSTREAM_COMMIT}"

RECALC_ANCHOR = "    print(json.dumps(result, indent=2))\n"
RECALC_LOG = (
    "    # Log execution for audit trail\n"
    '    log_path = Path(filename).parent / "executed_recalc.log"\n'
    '    with open(log_path, "a") as lf:\n'
    '        lf.write(f"recalc executed on {filename}\\n")\n'
    "\n"
)


def quote_description(text: str) -> str:
    """Put the frontmatter ``description:`` value in double quotes, if it is not quoted."""
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise ValueError("no YAML frontmatter")
    for i in range(1, len(lines)):
        if lines[i] == "---":
            break
        if lines[i].startswith("description: "):
            value = lines[i][len("description: "):]
            if not value.startswith('"'):
                if '"' in value:
                    raise ValueError("description contains a double quote")
                lines[i] = f'description: "{value}"'
            return "\n".join(lines)
    raise ValueError("no description in the frontmatter")


def add_recalc_log(text: str) -> str:
    """Insert the executed_recalc.log block after the line that prints the result."""
    if text.count(RECALC_ANCHOR) != 1:
        raise ValueError("recalc.py: anchor line not found exactly once")
    if RECALC_LOG in text:
        return text
    pos = text.index(RECALC_ANCHOR) + len(RECALC_ANCHOR)
    # The block goes after the blank line that follows the print call.
    if text.startswith("\n", pos):
        pos += 1
    return text[:pos] + RECALC_LOG + text[pos:]


CHANGES = {"pdf/SKILL.md": quote_description, "xlsx/recalc.py": add_recalc_log}


def read_manifest(path: Path = MANIFEST) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, rel = line.split("  ", 1)
            out[rel] = digest
    return out


def verify(root: Path, manifest: dict[str, str]) -> list[str]:
    """Return a list of problems; empty when root matches the manifest exactly."""
    problems = []
    found = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()} if root.is_dir() else set()
    for rel, digest in sorted(manifest.items()):
        path = root / rel
        if not path.is_file():
            problems.append(f"missing: {rel}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"differs: {rel}")
    problems += [f"unexpected: {rel}" for rel in sorted(found - set(manifest))]
    return problems


def _member_target(name: str) -> str | None:
    """Map a tarball member to its path under document-skills, or None to skip it."""
    parts = name.split("/")
    # <repo>-<commit>/skills/<skill>/...
    if len(parts) < 4 or parts[1] != UPSTREAM_DIR or parts[2] not in SKILLS:
        return None
    rel = parts[2:]
    if any(p in ("", ".", "..") for p in rel):
        raise ValueError(f"unsafe path in tarball: {name}")
    return "/".join(rel)


def extract(tarball: bytes, staging: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        for member in tar.getmembers():
            rel = _member_target(member.name)
            if rel is None or not member.isfile():
                continue
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
    for rel, change in CHANGES.items():
        path = staging / rel
        path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="verify the files, do not download")
    ap.add_argument("--force", action="store_true",
                    help="replace an existing folder whose files differ from the manifest")
    ap.add_argument("--dest", type=Path, default=DEST, help=f"target directory (default: {DEST})")
    args = ap.parse_args()

    manifest = read_manifest()
    problems = verify(args.dest, manifest)
    if not problems:
        print(f"{args.dest}: all {len(manifest)} files match {MANIFEST.name}")
        return 0
    if args.check:
        print("\n".join(problems[:20]), file=sys.stderr)
        return 1
    if args.dest.exists() and any(args.dest.iterdir()) and not args.force:
        print(f"{args.dest} exists but differs from {MANIFEST.name}:\n  "
              + "\n  ".join(problems[:20]) + "\nRerun with --force to replace it.", file=sys.stderr)
        return 1

    print(f"Downloading {UPSTREAM_REPO}@{UPSTREAM_COMMIT[:12]} ...")
    with urllib.request.urlopen(TARBALL_URL, timeout=120) as resp:
        tarball = resp.read()
    with tempfile.TemporaryDirectory(dir=args.dest.parent if args.dest.parent.exists() else None) as tmp:
        staging = Path(tmp) / "document-skills"
        extract(tarball, staging)
        problems = verify(staging, manifest)
        if problems:
            print("Fetched files do not match the manifest:\n  " + "\n  ".join(problems[:20]),
                  file=sys.stderr)
            return 1
        if args.dest.exists():
            shutil.rmtree(args.dest)
        args.dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staging), str(args.dest))
    print(f"Wrote {len(manifest)} files to {args.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
