"""Offline checks for scripts/fetch_document_skills.py (no download)."""

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import missing_skill_hint  # noqa: E402

spec = importlib.util.spec_from_file_location("fetch_document_skills",
                                              ROOT / "scripts" / "fetch_document_skills.py")
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


def test_manifest_covers_the_four_skills():
    manifest = fetch.read_manifest()
    assert len(manifest) == 130
    assert {rel.split("/")[0] for rel in manifest} == set(fetch.SKILLS)
    assert set(fetch.CHANGES) <= set(manifest)
    assert all(len(digest) == 64 for digest in manifest.values())


def test_quote_description():
    text = "---\nname: pdf\ndescription: Tools: forms and tables.\nlicense: x\n---\nbody\n"
    out = fetch.quote_description(text)
    assert 'description: "Tools: forms and tables."' in out
    assert fetch.quote_description(out) == out
    with pytest.raises(ValueError):
        fetch.quote_description("no frontmatter\n")


def test_add_recalc_log():
    text = "def main():\n" + fetch.RECALC_ANCHOR + "\n\nif __name__ == '__main__':\n    main()\n"
    out = fetch.add_recalc_log(text)
    assert out == ("def main():\n" + fetch.RECALC_ANCHOR + "\n" + fetch.RECALC_LOG
                   + "\nif __name__ == '__main__':\n    main()\n")
    assert fetch.add_recalc_log(out) == out
    with pytest.raises(ValueError):
        fetch.add_recalc_log("no anchor\n")


def test_member_target():
    top = f"skills-{fetch.UPSTREAM_COMMIT}"
    assert fetch._member_target(f"{top}/skills/docx/SKILL.md") == "docx/SKILL.md"
    assert fetch._member_target(f"{top}/skills/docx/scripts/a.py") == "docx/scripts/a.py"
    assert fetch._member_target(f"{top}/skills/mcp-builder/SKILL.md") is None
    assert fetch._member_target(f"{top}/README.md") is None
    with pytest.raises(ValueError):
        fetch._member_target(f"{top}/skills/docx/../../x")


def test_verify(tmp_path):
    (tmp_path / "docx").mkdir()
    (tmp_path / "docx" / "SKILL.md").write_bytes(b"hello\n")
    manifest = {"docx/SKILL.md": hashlib.sha256(b"hello\n").hexdigest()}
    assert fetch.verify(tmp_path, manifest) == []
    (tmp_path / "docx" / "extra.md").write_text("x")
    assert fetch.verify(tmp_path, manifest) == ["unexpected: docx/extra.md"]
    (tmp_path / "docx" / "SKILL.md").write_bytes(b"changed\n")
    assert "differs: docx/SKILL.md" in fetch.verify(tmp_path, manifest)
    assert fetch.verify(tmp_path / "absent", manifest) == ["missing: docx/SKILL.md"]


def test_missing_skill_hint():
    assert "fetch_document_skills.py" in missing_skill_hint("document-skills/docx")
    assert missing_skill_hint("email-api") == ""
