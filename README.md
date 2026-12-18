# AudioPod OpenAPI spec

A machine-readable OpenAPI 3.1 description of the public AudioPod API, for code generators, API clients and API directories.

- `openapi.json`
- `openapi.yaml` (same content)

## What it covers

The spec holds the endpoints the official SDKs call, 118 paths and 135 operations:

| Area | Tag | Operations |
|---|---|---|
| Audiobook narration | `audiobook` | 28 |
| Podcasts | `podcast` | 28 |
| Music generation | `music` | 22 |
| API wallet and usage | `api-wallet`, `credits` | 12 |
| AudioStems stem separation | `stem-extraction` | 9 |
| Voices, speech and voice design | `voice`, `voice-design` | 9 |
| Audio reader | `reader` | 6 |
| Audio to MIDI | `midi` | 5 |
| Speaker diarization and extraction | `speaker` | 5 |
| Noise removal | `denoiser` | 4 |
| AudioTranscribe speech to text | `transcription` | 6 |
| Account | `auth` | 1 |

## Base URL and authentication

- Base URL: `https://api.audiopod.ai` (every path starts with `/api/v1`)
- Auth: send your API key in the `X-API-Key` header on every request.

```bash
curl https://api.audiopod.ai/api/v1/credits -H "X-API-Key: $AUDIOPOD_API_KEY"
```

Create an API key at [go2.gg/ap-gh-keys](https://go2.gg/ap-gh-keys).

Most generation endpoints start a job and return its id. Poll that job's status endpoint until it reports `COMPLETED`, then read the output URLs.

## Docs and SDKs

- Docs: [go2.gg/ap-gh-docs](https://go2.gg/ap-gh-docs)
- Python SDK: [go2.gg/ap-gh-sdk-py](https://go2.gg/ap-gh-sdk-py) (`pip install audiopod`)
- Node SDK: [go2.gg/ap-gh-sdk-node](https://go2.gg/ap-gh-sdk-node) (`npm install audiopod`)
- AudioPod: [go2.gg/ap-gh-home](https://go2.gg/ap-gh-home)

## Pricing

The free plan includes 1,000 credits a month with no card. Paid plans start at $20 a month, or pay as you go from $5 with no subscription. See [go2.gg/ap-gh-pricing](https://go2.gg/ap-gh-pricing).

## How the spec is made

The source of truth is the live API and its spec at [go2.gg/ap-oa-live-spec](https://go2.gg/ap-oa-live-spec). This repo publishes a curated subset of it:

- `allowlist.json` lists every path and method that is published. It was derived from the endpoints the Python and Node SDKs call.
- `scripts/build.py` keeps only those operations and the schemas they reference, and sets the server and the `X-API-Key` security scheme.
- `scripts/scan.py` fails if the output contains any term on a blocked-term list, which is kept outside this repo.

Regenerate with:

```bash
python -m venv .venv && .venv/bin/pip install openapi-spec-validator pytest pyyaml
export AUDIOPOD_SCAN_TERMS=/path/to/terms.txt   # or pass --terms PATH to each script
python scripts/build.py && python scripts/scan.py
python -m pytest
```

Maintainers run the build with the internal term list; without a term list, `build.py` and `scan.py` refuse to run. `build.py` fetches the live spec by default, or takes a local file path as its argument.

## License

MIT. See [LICENSE](LICENSE).
