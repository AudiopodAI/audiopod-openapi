import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from openapi_spec_validator import validate

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from build import METHODS, build  # noqa: E402
from scan import Matcher, load_terms, scan_spec  # noqa: E402

SPEC = json.loads((ROOT / "openapi.json").read_text())
ALLOWLIST = json.loads((ROOT / "allowlist.json").read_text())

# Made-up terms, so the tests never name a real vendor. "opus" is here only to test the
# audio-format enum allowance: the codec value is allowed there and nowhere else.
FAKE_TERMS = ["zorblax", "quux engine", "opus"]


@pytest.fixture
def terms_file(tmp_path):
    f = tmp_path / "terms.txt"
    f.write_text("# test terms\n" + "\n".join(FAKE_TERMS) + "\n")
    return f


@pytest.fixture
def matcher(terms_file):
    return Matcher(load_terms(terms_file))


def operations(spec):
    return {(p, m) for p, item in spec["paths"].items() for m in item if m in METHODS}


def run(script, *args, env_terms=None):
    env = {k: v for k, v in os.environ.items() if k != "AUDIOPOD_SCAN_TERMS"}
    if env_terms:
        env["AUDIOPOD_SCAN_TERMS"] = str(env_terms)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], capture_output=True, text=True, env=env)


def test_committed_spec_is_clean(matcher):
    real = os.environ.get("AUDIOPOD_SCAN_TERMS")
    assert scan_spec(SPEC, Matcher(load_terms(Path(real))) if real else matcher) == []


@pytest.mark.parametrize(
    "plant",
    [
        lambda s: s["info"].__setitem__("description", "Powered by Zorblax."),
        lambda s: next(iter(s["components"]["schemas"].values())).__setitem__("title", "zorblax-4o result"),
        lambda s: s["components"]["schemas"].__setitem__("quux_engine_options", {"type": "object"}),
        lambda s: s["components"]["schemas"].__setitem__("QuuxEngine", {"enum": ["a"]}),
        lambda s: s["components"]["schemas"].__setitem__("ZorblaxConfig", {"type": "object"}),
        lambda s: s["paths"].__setitem__("/api/v1/admin/users", {}),
        lambda s: s["info"].__setitem__("summary", "Internal use only"),
        lambda s: s["components"]["schemas"].__setitem__("Flags", {"properties": {"is_admin": {}}}),
    ],
)
def test_scan_catches_planted_term(plant, matcher):
    spec = copy.deepcopy(SPEC)
    plant(spec)
    assert scan_spec(spec, matcher)


def test_scan_cli_exits_1_on_planted_term(tmp_path, terms_file):
    spec = copy.deepcopy(SPEC)
    spec["info"]["description"] = "Built on Zorblax."
    f = tmp_path / "planted.json"
    f.write_text(json.dumps(spec))
    assert run("scan.py", "--terms", str(terms_file), str(f)).returncode == 1
    assert run("scan.py", str(f), env_terms=terms_file).returncode == 1


def test_scan_and_build_refuse_without_terms(tmp_path):
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(SPEC))
    for script in ("scan.py", "build.py"):
        result = run(script, str(f))
        assert result.returncode != 0
        assert "AUDIOPOD_SCAN_TERMS" in result.stderr


def test_scan_is_word_aware(matcher):
    spec = {"info": {"description": "Multizorblax audio for administrators, quux engines, magnum opuses and internals."}}
    assert scan_spec(spec, matcher) == []


def test_codec_allowed_only_as_audio_format_enum_value(matcher):
    audio_format = {"type": "string", "title": "AudioFormat", "enum": ["mp3", "opus", "wav"]}
    assert scan_spec({"components": {"schemas": {"AudioFormat": audio_format}}}, matcher) == []
    for planted in [
        {"AudioFormat": {**audio_format, "description": "Opus gives the smallest files."}},
        {"AudioFormat": {**audio_format, "default": "opus"}},
        {"AudioFormat": {**audio_format, "enum": ["mp3", "opus-hd"]}},
        {"Codec": {"type": "string", "title": "Codec", "enum": ["opus"]}},
        {"Notes": {"type": "string", "description": "We use opus for quality."}},
    ]:
        assert scan_spec({"components": {"schemas": planted}}, matcher), planted


def test_committed_spec_has_only_allowlisted_operations():
    assert operations(SPEC) == {(p, m) for p, ms in ALLOWLIST["paths"].items() for m in ms}


def test_build_filters_refs_extensions_and_dropped_fields(matcher):
    source = {
        "openapi": "3.1.0",
        "info": {"title": "x", "version": "9", "description": "Not for admin use."},
        "paths": {
            "/api/v1/keep": {
                "get": {
                    "summary": "Keep me. Uses an internal engine.",
                    "description": "Start a job. Set `model_type` to pick a tier.",
                    "x-internal-id": "abc",
                    "security": [{"OAuth2PasswordBearer": []}],
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/TranscriptionRequest"}}}},
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/A"}}}}},
                },
                "delete": {"responses": {"200": {"description": "ok"}}},
            },
            "/api/v1/admin/stats": {"get": {"responses": {"200": {"description": "ok"}}}},
        },
        "components": {
            "schemas": {
                "A": {"type": "object", "properties": {"b": {"$ref": "#/components/schemas/B"}}},
                "B": {"type": "string"},
                "TranscriptionRequest": {
                    "type": "object",
                    "properties": {"language": {"type": "string"}, "model_type": {"$ref": "#/components/schemas/Tier"}},
                },
                "Tier": {"type": "string", "enum": ["zorblax-fast"]},
                "Unused": {"type": "string", "description": "Internal admin model."},
            },
            "securitySchemes": {"OAuth2PasswordBearer": {"type": "oauth2", "flows": {}}},
        },
    }
    out = build(source, {"paths": {"/api/v1/keep": ["get"]}}, matcher)
    assert operations(out) == {("/api/v1/keep", "get")}
    assert set(out["components"]["schemas"]) == {"A", "B", "TranscriptionRequest"}
    assert set(out["components"]["schemas"]["TranscriptionRequest"]["properties"]) == {"language"}
    assert out["components"]["securitySchemes"]["apiKeyAuth"]["name"] == "X-API-Key"
    op = out["paths"]["/api/v1/keep"]["get"]
    assert "x-internal-id" not in op
    assert op["summary"] == "Keep me."
    assert op["description"] == "Start a job."
    assert op["security"] == [{"apiKeyAuth": []}]
    assert out["servers"] == [{"url": "https://api.audiopod.ai", "description": "Production"}]
    assert scan_spec(out, matcher) == []
    validate(out)


def test_build_fails_on_unknown_allowlisted_path(matcher):
    with pytest.raises(SystemExit):
        build({"paths": {}, "components": {}}, {"paths": {"/api/v1/gone": ["get"]}}, matcher)


def test_spec_validates():
    validate(SPEC)


def test_yaml_matches_json():
    yaml = pytest.importorskip("yaml")
    path = ROOT / "openapi.yaml"
    if not path.exists():
        pytest.skip("openapi.yaml not built")
    assert yaml.safe_load(path.read_text()) == SPEC


def test_committed_spec_has_no_em_dashes():
    for name in ("openapi.json", "openapi.yaml"):
        assert "\u2014" not in (ROOT / name).read_text(), name
