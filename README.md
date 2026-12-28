# CrawlerJus

**English** | [Português](README.pt-BR.md)

[![CI](https://github.com/Pauloh7/CrawlerJus/actions/workflows/ci.yml/badge.svg)](https://github.com/Pauloh7/CrawlerJus/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/release/python-3120/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

An API that reads court cases from the public search of a Brazilian state court (TJRS, Rio Grande do Sul). The site asks for a proof of work and for a secret computed by its own JavaScript. This project rebuilds both in Python with plain HTTP requests, no browser.

On top of the crawler there is a cache, explicit error handling and an AI agent that answers questions about a case.

It started as a technical challenge for Jusbrasil, a Brazilian legal-tech company, and grew into a portfolio project.

## The hard part: the court's authentication

Every query needs an `Authorization` header that the site computes in the browser:

1. **Proof of work (ALTCHA).** The server sends a salt, a SHA-256 hash and an upper limit. The client has to find the number that, appended to the salt, produces that hash.
2. **An anonymous ID.** The solved challenge is exchanged for an ID like `ChaAnon_123`. On its own it does not give access.
3. **A derived secret.** A function in the site's minified bundle turns the ID into a secret: a modulo and a sum with two hardcoded `BigInt` constants, a multiplication, a fixed string format and another SHA-256.
4. **The header.** ID and secret are joined and Base64-encoded as `Basic` credentials.

The constants live in a bundle whose file name can change, so they are not copied into the code. The crawler finds the current bundle in the page and reads them from it.

| What happens | What the crawler does |
|---|---|
| 401 or 403 | Reads the constants again, builds a new token and retries once |
| The function is no longer found in the bundle | Fails with an explicit error; it does not guess the constants |
| 429, as a status or inside a 200 response | Retries with exponential backoff and jitter |
| HTML where JSON was expected, an empty body or broken JSON | Counts as a failed attempt, never as "case not found" |
| An error inside a 200 response, or no list of data | Counts as a failed attempt, never as "case not found" or "no movements" |
| 404 with the court's own "no record found" message | "Case not found". Any other 404 is an error |
| 5xx or timeout | Retries, then returns a specific error |

The token is cached for 5 minutes behind an async lock, so concurrent requests do not solve the same challenge twice. Requests go out through `curl_cffi`, impersonating Chrome.

The code is in [`crawler_jus/crawler.py`](crawler_jus/crawler.py) and [`crawler_jus/util.py`](crawler_jus/util.py).

## How it works

```text
POST /search_npu                         POST /ask_ia
      │                                        │
      ▼                                        ▼
validate the case number               LangGraph agent (Qwen3 8B on Ollama)
      │                                        │
      ▼                                        ├── already has the data ──► answer
Redis ── hit ──► response                      │
      │                                        └── needs the case ──► same search service
     miss
      │
      ▼
authentication ──► details and movements ──► parsing ──► Redis ──► response
```

- **Case number:** accepted with or without punctuation. The check digits are validated (CNJ standard, mod 97) before any request.
- **Data returned:** class, subject, district, court division, status, parties, linked cases and movements.
- **Agent:** decides when it needs to query the court. Its state is kept in PostgreSQL, so a conversation goes on with the same `thread_id` even after the API restarts, without querying the court again. It works in Portuguese, so its prompts and skills are in Portuguese too.
- **Logs:** structured JSON with one `request_id` from the HTTP request to the court, with the time spent on the model and on the court.

**Stack:** Python 3.12, FastAPI, `curl_cffi`, HTTPX, BeautifulSoup, Tenacity, Redis, PostgreSQL, LangGraph, Ollama, Docker, Pytest, Ruff and GitHub Actions.

## Running it

You need Docker and Docker Compose.

```bash
git clone https://github.com/Pauloh7/CrawlerJus.git
cd CrawlerJus
docker compose up -d
```

The API is at `http://localhost:8000` and the interactive docs at `http://localhost:8000/docs`.

> The Compose file reserves an **NVIDIA GPU** for Ollama. Without one, remove the `deploy` block of the `ollama` service. The model then runs on the CPU, much slower. The crawler itself does not need a GPU.

To develop without Docker, use Python 3.12 and Poetry, and copy [`.env.example`](.env.example) to `.env`. For production there is `docker-compose.prod.yml`.

## API

### `POST /search_npu`

```bash
curl -X POST "http://localhost:8000/search_npu?force_refresh=false" \
  -H "Content-Type: application/json" \
  -d '{"npu": "5001646-66.2026.8.21.0008"}'
```

`npu` is the unified case number used by Brazilian courts. `force_refresh=true` skips the cache. Field names and values come from the court, in Portuguese:

```json
{
  "numeroProcesso": "5001646-66.2026.8.21.0008",
  "classeCNJ": "CUMPRIMENTO DE SENTENÇA",
  "comarca": "CANOAS",
  "partes": [{"descricaoTipo": "EXEQUENTE", "nome": "..."}],
  "movimentos": [{"data": "15/01/2026", "descricao": "Conclusos para decisão"}]
}
```

### `POST /ask_ia`

```bash
curl -X POST "http://localhost:8000/ask_ia" \
  -H "Content-Type: application/json" \
  -d '{"thread_id": "case-1", "question": "Consulte o processo 5001646-66.2026.8.21.0008 e me diga a classe."}'
```

The answer comes with counters of model calls, tool calls, court queries and cache hits.

### `GET /status`

Checks the API and whether the court's site is responding.

Error responses carry the `request_id`, so they can be matched to the logs.

## Tests

```bash
poetry run pytest tests/unit -q
poetry run pytest tests/integration/test_checkpoint_postgres.py -q   # needs PostgreSQL
poetry run ruff check .
```

CI runs 49 unit tests, 3 integration tests against a real PostgreSQL, Ruff and the package build. The agent evaluations need the local model and the court's site, so they stay out of CI.

## Limits

- It covers a single court. If the site changes the formula itself, queries fail with an authorization error until the code is updated.
- The constants are found with a regular expression, not by parsing the JavaScript.
- It is a study and portfolio project over public data. The API has no authentication or rate limiting of its own, so it should not be exposed to the internet as it is.

## License

[MIT](LICENSE)

## Author

**Paulo Henrique de Souza Gomes** · [LinkedIn](https://www.linkedin.com/in/paulo-henrique-4a849139/)
