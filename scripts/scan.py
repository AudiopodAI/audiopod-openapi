#!/usr/bin/env python3
"""Fail (exit 1) if the public spec contains a blocked term, or anything admin or internal.

The blocked terms are not in this repo. Pass a plaintext list, one term per line:

    python scripts/scan.py --terms PATH [spec.json|spec.yaml ...]
    AUDIOPOD_SCAN_TERMS=PATH python scripts/scan.py

With no spec files given, scans openapi.json and openapi.yaml.
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TERMS_ENV = "AUDIOPOD_SCAN_TERMS"
ALWAYS_BLOCKED = ["admin", "internal"]
BANNED_PATH_RE = re.compile(r"/(admin|internal)", re.IGNORECASE)
# The one exception: these exact values may appear as enum values of an audio format schema.
AUDIO_FORMAT_VALUES = {"opus"}


def terms_path(cli_path: str | None) -> Path:
    path = cli_path or os.environ.get(TERMS_ENV)
    if not path:
        raise SystemExit(f"scan: no term list. Pass --terms PATH or set {TERMS_ENV}; refusing to run without it.")
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"scan: term list {p} not found")
    return p


def load_terms(path: Path) -> list[str]:
    terms = [t.strip() for t in path.read_text().splitlines() if t.strip() and not t.lstrip().startswith("#")]
    if not terms:
        raise SystemExit(f"scan: term list {path} is empty")
    return terms + ALWAYS_BLOCKED


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class Matcher:
    """Case-insensitive, word-aware matching. Any non-alphanumeric character separates words, so
    "x_model" and "x-4" contain "x" but "multix" does not. Multi-word terms also match joined
    ("x y" matches "xy", "x-y", "x_y"), and CamelCase is checked both whole and split."""

    def __init__(self, terms: list[str]):
        self.by_first: dict[str, list[tuple[str, ...]]] = {}
        self.joined: set[str] = set()
        for term in terms:
            toks = tuple(_tokens(term))
            if not toks:
                continue
            self.by_first.setdefault(toks[0], []).append(toks)
            self.joined.add("".join(toks))

    def find(self, text: str) -> list[str]:
        hits = set()
        for variant in {text, re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)}:
            toks = _tokens(variant)
            for i, tok in enumerate(toks):
                if tok in self.joined:
                    hits.add(tok)
                for term in self.by_first.get(tok, ()):
                    if tuple(toks[i : i + len(term)]) == term:
                        hits.add(" ".join(term))
        return sorted(hits)


def _pointer(parts) -> str:
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def walk(node, parts=(), allowed=frozenset()):
    """Yield (json_pointer, string) for every key and string value, skipping allowed audio format enum values."""
    if isinstance(node, dict):
        is_audio_format = re.sub(r"[^a-z]", "", str(node.get("title", "")).lower()) == "audioformat"
        for k, v in node.items():
            yield _pointer(parts + (k,)), str(k)
            if is_audio_format and k == "enum" and isinstance(v, list):
                v = [x for x in v if x not in AUDIO_FORMAT_VALUES]
            yield from walk(v, parts + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, parts + (i,))
    elif isinstance(node, str):
        yield _pointer(parts), node


def scan_spec(spec, matcher: Matcher) -> list[str]:
    problems = []
    for path in spec.get("paths", {}):
        if BANNED_PATH_RE.search(path):
            problems.append(f"path {path}: contains /admin or /internal")
    for pointer, text in walk(spec):
        for term in matcher.find(text):
            problems.append(f"{pointer or '/'}: blocked term {term!r}")
    return problems


def load(path: Path):
    if path.suffix in (".yaml", ".yml"):
        import yaml

        return yaml.safe_load(path.read_text())
    return json.loads(path.read_text())


def main(argv: list[str]) -> int:
    cli_terms = None
    if argv[:1] == ["--terms"]:
        if len(argv) < 2:
            raise SystemExit("scan: --terms needs a path")
        cli_terms, argv = argv[1], argv[2:]
    matcher = Matcher(load_terms(terms_path(cli_terms)))
    files = [Path(a) for a in argv] or [p for p in (ROOT / "openapi.json", ROOT / "openapi.yaml") if p.exists()]
    if not files:
        print("scan: no spec files found; run scripts/build.py first", file=sys.stderr)
        return 1
    failed = False
    for f in files:
        problems = scan_spec(load(f), matcher)
        for p in problems:
            print(f"{f.name}: {p}")
        print(f"scan: {f.name}: {'FAIL, ' + str(len(problems)) + ' problem(s)' if problems else 'clean'}")
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
