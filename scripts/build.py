#!/usr/bin/env python3
"""Build the curated public OpenAPI spec from the live AudioPod API spec.

Usage: python scripts/build.py [--terms PATH] [path-or-url]   (default: the live spec)

Needs the blocked-term list (--terms PATH or AUDIOPOD_SCAN_TERMS) and refuses to run without it.

Keeps only the paths and methods in allowlist.json, the components they reference,
and rewrites or drops any description text that names a vendor or a model we run.
Writes openapi.json, and openapi.yaml when PyYAML is installed.
"""
import copy
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan import Matcher, load_terms, scan_spec, terms_path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LIVE_URL = "https://api.audiopod.ai/api/v1/openapi.json"
METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}
TEXT_KEYS = {"description", "summary"}

INFO = {
    "title": "AudioPod API",
    "description": (
        "Public API for AudioPod: text to speech and voice cloning, AudioTranscribe speech to text, "
        "AudioStems stem separation, music generation, speaker diarization and extraction, noise removal, "
        "audio to MIDI, audiobook narration, podcasts and the audio reader.\n\n"
        "Authenticate every request with your API key in the `X-API-Key` header. "
        "Create a key at https://go2.gg/ap-gh-keys.\n\n"
        "Most generation endpoints start a job and return its id. Poll the job's status endpoint until it "
        "reports COMPLETED, then read the output URLs.\n\n"
        "Docs: https://go2.gg/ap-gh-docs"
    ),
    "contact": {"name": "AudioPod support", "email": "support@audiopod.ai", "url": "https://docs.audiopod.ai"},
    "license": {"name": "MIT", "identifier": "MIT"},
}
SERVERS = [{"url": "https://api.audiopod.ai", "description": "Production"}]
SECURITY_SCHEME = {
    "type": "apiKey",
    "in": "header",
    "name": "X-API-Key",
    "description": "Your AudioPod API key, sent as `X-API-Key: ap_...`.",
}

# Neutral rewrites, applied (case-insensitive regex) before any remaining sentence is dropped.
REWRITES = [
    # stem-extraction/modes: the clause only existed to mention backend model names.
    (r"\s+instead of\s+internal model names\.", "."),
    # ReaderGenerateRequest.engine listed vendor engine ids; point at the engine list instead.
    (r"TTS engine to read the article with: `audiosonic`, `[a-z_]+` or `[a-z_]+`\.",
     "TTS engine to read the article with, as an engine id from `GET /api/v1/voice/tts-engines` "
     "(for example `audiosonic`)."),
    # Storage, cost and code-layout details that are not banned terms but are not public either.
    (r"direct-to-R2 upload", "direct upload"),
    (r"When R2 output files", "When output files"),
    (r"(?s)\n\nDeliberately minimal .*?doesn't already imply\.", ""),
    (r"(?s)\s*See\s+``app\.services\.[a-z_]+``\s+for resolution logic\.", ""),
    (r"(?s)FREE on every tier, deliberately .*?not the post-parse run\.", "Free on every plan."),
    # model_type is not in the public request bodies (DROP_PROPERTIES), so its docs go too.
    (r"(?s)## Accuracy tiers \(`model_type`\).*?(?=^## )", ""),
]

# Sentences that document a dropped request field are removed like blocked-term sentences.
DROPPED_FIELD_RE = re.compile(r"model_type")

# Request fields left out of the public contract: (schema, property). Neither SDK sends them and the
# server applies its default when they are omitted.
DROP_PROPERTIES = [
    ("TranscriptionRequest", "model_type"),
    ("Body_create_transcription_job_upload_api_v1_transcription_transcribe_upload_post", "model_type"),
]

# Component names that are blocked terms: (section, old name) -> new name. Refs are rewritten too.
RENAMES = {("responses", "InternalError"): "ServerError"}

# A sentence ends at . ! or ? followed by whitespace, at a blank line, or before a list item.
SENTENCE_BREAK = re.compile(r"((?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s))")


def load_source(src: str | None) -> dict:
    src = src or LIVE_URL
    if src.startswith(("http://", "https://")):
        with urllib.request.urlopen(src, timeout=60) as r:
            return json.load(r)
    return json.loads(Path(src).read_text())


def strip_extensions(node):
    if isinstance(node, dict):
        return {k: strip_extensions(v) for k, v in node.items() if not str(k).startswith("x-")}
    if isinstance(node, list):
        return [strip_extensions(v) for v in node]
    return node


def collect_refs(node, out: set):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.add(ref)
        for v in node.values():
            collect_refs(v, out)
    elif isinstance(node, list):
        for v in node:
            collect_refs(v, out)


def resolve_components(paths: dict, components: dict) -> dict:
    """Return only the components reachable from `paths`, following $refs recursively."""
    kept: dict = {}
    pending: set = set()
    collect_refs(paths, pending)
    seen: set = set()
    while pending:
        ref = pending.pop()
        if ref in seen:
            continue
        seen.add(ref)
        if not ref.startswith("#/components/"):
            raise SystemExit(f"build: unsupported $ref {ref}")
        _, _, section, name = ref.split("/", 3)
        name = name.replace("~1", "/").replace("~0", "~")
        try:
            target = components[section][name]
        except KeyError:
            raise SystemExit(f"build: dangling $ref {ref}")
        kept.setdefault(section, {})[name] = target
        collect_refs(target, pending)
    return {s: dict(sorted(v.items())) for s, v in sorted(kept.items())}


def rename_components(paths: dict, components: dict) -> None:
    refs = {f"#/components/{sec}/{old}": f"#/components/{sec}/{new}" for (sec, old), new in RENAMES.items()}

    def fix(node):
        if isinstance(node, dict):
            if node.get("$ref") in refs:
                node["$ref"] = refs[node["$ref"]]
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)

    for (sec, old), new in RENAMES.items():
        if old in components.get(sec, {}):
            components[sec][new] = components[sec].pop(old)
    fix(paths)
    fix(components)


def drop_properties(components: dict) -> dict:
    components = copy.deepcopy(components)
    for schema, prop in DROP_PROPERTIES:
        target = components.get("schemas", {}).get(schema)
        if target and prop in target.get("properties", {}):
            del target["properties"][prop]
            if prop in target.get("required", []):
                target["required"].remove(prop)
    return components


def clean_text(text: str, matcher: Matcher) -> str:
    # House style for public copy: no em dashes.
    text = re.sub(r"\s*\u2014\s*", "; ", text)
    for pattern, repl in REWRITES:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE | re.MULTILINE)
    if not (matcher.find(text) or DROPPED_FIELD_RE.search(text)):
        return text
    # Drop each sentence that still names a banned term, with the whitespace after it.
    parts = SENTENCE_BREAK.split(text)
    kept = []
    for i in range(0, len(parts), 2):
        if not (matcher.find(parts[i]) or DROPPED_FIELD_RE.search(parts[i])):
            kept.append(parts[i] + (parts[i + 1] if i + 1 < len(parts) else ""))
    return "".join(kept).strip()


def clean_texts(node, matcher: Matcher):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in TEXT_KEYS and isinstance(v, str):
                v = clean_text(v, matcher)
                if v:
                    out[k] = v
            else:
                out[k] = clean_texts(v, matcher)
        return out
    if isinstance(node, list):
        return [clean_texts(v, matcher) for v in node]
    return node


def build(source: dict, allowlist: dict, matcher: Matcher) -> dict:
    src_paths = source["paths"]
    paths: dict = {}
    for path, methods in allowlist["paths"].items():
        if path not in src_paths:
            raise SystemExit(f"build: allowlisted path {path} is not in the source spec")
        item = src_paths[path]
        out = {k: copy.deepcopy(v) for k, v in item.items() if k == "parameters"}
        for m in methods:
            if m not in item:
                raise SystemExit(f"build: allowlisted {m.upper()} {path} is not in the source spec")
            op = copy.deepcopy(item[m])
            if "security" in op:
                op["security"] = [{"apiKeyAuth": []} if req else {} for req in op["security"]] or []
            out[m] = op
        paths[path] = out

    paths = clean_texts(strip_extensions(paths), matcher)
    components = drop_properties(source.get("components", {}))
    components = clean_texts(strip_extensions(resolve_components(paths, components)), matcher)
    rename_components(paths, components)
    components.pop("securitySchemes", None)
    components["securitySchemes"] = {"apiKeyAuth": SECURITY_SCHEME}

    tags = sorted({t for item in paths.values() for k, op in item.items() if k in METHODS for t in op.get("tags", [])})
    return {
        "openapi": source.get("openapi", "3.1.0"),
        "info": {**INFO, "version": source.get("info", {}).get("version", "1.0.0")},
        "servers": SERVERS,
        "security": [{"apiKeyAuth": []}],
        "tags": [{"name": t} for t in tags],
        "paths": paths,
        "components": components,
    }


def main(argv: list[str]) -> int:
    cli_terms = None
    if argv[:1] == ["--terms"]:
        if len(argv) < 2:
            raise SystemExit("build: --terms needs a path")
        cli_terms, argv = argv[1], argv[2:]
    matcher = Matcher(load_terms(terms_path(cli_terms)))
    allowlist = json.loads((ROOT / "allowlist.json").read_text())
    spec = build(load_source(argv[0] if argv else None), allowlist, matcher)
    (ROOT / "openapi.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
    written = ["openapi.json"]
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml:
        (ROOT / "openapi.yaml").write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=120))
        written.append("openapi.yaml")
    n_ops = sum(1 for item in spec["paths"].values() for k in item if k in METHODS)
    print(f"build: {len(spec['paths'])} paths, {n_ops} operations -> {', '.join(written)}")
    problems = scan_spec(spec, matcher)
    for p in problems:
        print(f"build: {p}", file=sys.stderr)
    if problems:
        print(f"build: FAIL, {len(problems)} blocked-term hit(s) remain in the output", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
