import re
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
EXTERNAL_RE = re.compile(r"^(?:https?://|mailto:|tel:|#)", re.I)


def current_docs():
    docs = [
        ROOT / "README.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "AGENTS.md",
        ROOT / "dmem-priority/README.md",
        ROOT / "tools/README.md",
    ]
    docs.extend(sorted((ROOT / "docs").rglob("*.md")))
    return docs


def reachable_docs():
    docs = sorted((ROOT / "docs").rglob("*.md"))
    docs.extend([
        ROOT / "CONTRIBUTING.md",
        ROOT / "AGENTS.md",
        ROOT / "dmem-priority/README.md",
        ROOT / "tools/README.md",
    ])
    return docs


def strip_code(text):
    text = FENCE_RE.sub("", text)
    return INLINE_CODE_RE.sub("", text)


def link_targets(text):
    for raw in LINK_RE.findall(strip_code(text)):
        dest = raw.strip()
        if not dest:
            continue
        if dest.startswith("<"):
            end = dest.find(">")
            if end == -1:
                continue
            dest = dest[1:end]
        else:
            dest = dest.split()[0]
        if not dest or EXTERNAL_RE.match(dest):
            continue
        path_part = unquote(dest.split("#", 1)[0])
        if not path_part:
            continue
        yield dest, path_part


def resolved_target(doc, path_part):
    if path_part.startswith("/"):
        return None
    return (doc.parent / path_part).resolve()


class DocumentationLinkTests(unittest.TestCase):
    def test_relative_links_resolve(self):
        failures = []
        for doc in current_docs():
            for original, path_part in link_targets(doc.read_text()):
                target = resolved_target(doc, path_part)
                if (
                    target is None
                    or not target.is_relative_to(ROOT)
                    or not target.exists()
                ):
                    failures.append(f"{doc.relative_to(ROOT)} -> {original}")
        self.assertEqual([], failures)

    def test_every_doc_is_reachable_from_readme(self):
        start = (ROOT / "README.md").resolve()
        seen = {start}
        queue = [start]
        while queue:
            doc = queue.pop(0)
            if doc.suffix != ".md" or not doc.is_file():
                continue
            for _, path_part in link_targets(doc.read_text()):
                target = resolved_target(doc, path_part)
                if (
                    target is None
                    or not target.is_relative_to(ROOT)
                    or not target.exists()
                ):
                    continue
                if target.suffix == ".md" and target not in seen:
                    seen.add(target)
                    queue.append(target)
        missing = [
            doc.relative_to(ROOT).as_posix()
            for doc in reachable_docs()
            if doc.resolve() not in seen
        ]
        self.assertEqual([], missing)


if __name__ == "__main__":
    unittest.main()
