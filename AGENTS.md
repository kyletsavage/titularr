# AGENTS.md

Titularr: a Python CLI, HTTP API and small web page that finds every movie and series whose title matches a keyword (searching TMDB) and bulk-adds them to Radarr and Sonarr. Python 3.12, uv, Typer, FastAPI, httpx2; the page is Svelte, built with Vite.

## Most important
- **Every command is a preview unless it has `--apply`** (`titularr blacklist` edits only its own local file). `titularr serve` is read-only unless it has `--allow-changes`; every route that changes something must check that. Never run `--apply` against the real Radarr or Sonarr without the user's go-ahead: it adds titles to their library, and tags change what gets grabbed.
- **Titularr never creates tags.** A missing tag is an error that lists the app's real tags; keep it that way.
- Secrets come from environment variables (`${TMDB_API_TOKEN}`, `${RADARR_API_KEY}`, `${SONARR_API_KEY}`, `TITULARR_API_KEY`). `config.yaml`, `titularr.db` and `blacklist.db` are git-ignored. Never commit them, and never print a key.
- Pushes to `main` publish the Docker image `ghcr.io/kyletsavage/titularr` (`latest` + `sha-<commit>`) through `.github/workflows/docker.yml`. The API on ashe runs `latest`.

## Commands
Run checks on the files you touched first, then the full set CI runs (`.github/workflows/ci.yml`) before pushing.

```bash
uv sync                                    # install, including dev tools
uv run ruff check src/titularr/filters.py  # lint one file
uv run ruff format src/titularr/filters.py # format one file
uv run pytest tests/test_filters.py        # one test file (add -k name for one test)

uv run ruff check && uv run ruff format --check && uv run pytest   # what CI runs
```

For the web page, in `web/` (CI runs the same): `npm ci`, `npm test`, `npm run build`. `npm run dev` proxies `/api` to a running `titularr serve`.

CI installs with `uv sync --locked`, so after changing dependencies, commit the updated `uv.lock`.

## Layout
- `src/titularr/cli.py` is the `titularr` command and `api.py` is the HTTP API (`titularr serve`). Both are thin layers over `service.py`, which returns data and never prints, asks or exits.
- `pipeline.py` decides what to keep, in a fixed order: match the title (`matching.py`), then `exclusions.py`, `filters.py`, the library check, then adding (`arr.py`). Every dropped title gets a short reason.
- `config.py` handles the YAML config: `${NAME}` substitution, and unknown keys are errors. `config.example.yaml` documents every option, so update it alongside the code.
- `blacklist.py` is the SQLite file of never-keep rules (`titularr blacklist`), checked before the config's exclusions. Runs only read it, and an unreadable file is an error, never an empty list.
- `history.py` is the SQLite record of `--apply` runs. `sources/tmdb.py` is the TMDB source.
- `web/` is the page's source. It builds into `src/titularr/web/` (git-ignored, included in the wheel and the Docker image), and `api.py` serves it if it's there. Logic worth testing goes in `web/src/review.js`.
- `tests/test_<module>.py` mirrors each module.

## Conventions
- Tests never touch the network: they mock HTTP with `httpx2.MockTransport` (see `tests/test_arr.py`). No live-API tests in CI.
- Module docstrings say what the module is for and its rules (see `service.py`, `pipeline.py`); keep them current.
- Every user-facing decision has a reason the user can see (`--show-dropped`, the preview's counts and warnings). Don't add silent drops.
- Line length is 100 (`[tool.ruff]` in `pyproject.toml`).
- User-facing changes (options, config keys, output) also update `README.md` and `config.example.yaml`.

## Pull requests
One concern per PR. The description says what changed, why, and reviewer notes. CI runs lint, format and tests, and the Docker workflow builds the image and checks that `--help` runs.

## Live testing
Use a git-ignored `config.yaml` with `${...}` placeholders only. The user sets the Radarr/Sonarr keys in their own terminal. Use `search_on_add: false`, and get the user's go-ahead before any `--apply`.

## For Claude Code
- Radarr and Sonarr details (profiles, tags, API quirks): the `arr-apis` skill.
- The scheduled run on ashe is an Airflow DAG in kyletsavage/airflow (`dags/docker_titularr/`).
