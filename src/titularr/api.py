"""The HTTP API: list saved queries, preview one, and read the run history and the
blacklist. It also serves the web page (built from web/, optional) at /.

Read-only unless created with `allow_changes`: then titles approved by hand can be added
to Radarr and Sonarr, and the blacklist edited. Otherwise those routes answer 403. Every
route under /api except /api/health needs the `X-Api-Key` header; the page itself holds
nothing private and asks for the key. Start it with `titularr serve`; the interactive
docs are at /docs.

The config file is read on every request, so edits show up without a restart. Routes
are plain functions, which FastAPI runs in a thread pool, so previews can overlap.
"""

import secrets
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from titularr import service
from titularr.arr import ArrError, RadarrClient, SonarrClient
from titularr.blacklist import Blacklist, BlacklistError, Rule, UnknownRule, read_rules
from titularr.config import Config, ConfigError, load_config
from titularr.exclusions import Exclusions
from titularr.history import Command, History, HistoryError, RecordedTitle, Result, Run
from titularr.models import Decision, Kind
from titularr.sources.tmdb import TmdbClient

# Where `npm run build` in web/ puts the page, inside the package so it's installed too.
WEB_DIR = Path(__file__).parent / "web"

# The page only loads its own files and only talks to this server.
_PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-cache",
}


class Health(BaseModel):
    status: str


class ServerSettings(BaseModel):
    """Whether titles can be added and the blacklist edited (`serve --allow-changes`)."""

    allow_changes: bool


class SavedQueryInfo(BaseModel):
    """A saved query: its name, and its settings with the defaults filled in."""

    name: str
    settings: dict[str, Any]


class Counts(BaseModel):
    """How many titles of one kind were found, matched the title check, and of those,
    were excluded, kept, or already in the library (the rest were filtered out)."""

    found: int
    matched: int
    excluded: int
    kept: int
    in_library: int


class AddSettings(BaseModel):
    """How a query's titles of one kind would be added. Tags change what the app grabs,
    so show them before adding. `problem` says why adding can't work (e.g. no quality
    profile in the config); the rest is then null or empty."""

    kind: Kind
    problem: str | None = None
    quality_profile: str | None = None
    root_folder: str | None = None
    tags: list[str] = []
    search_on_add: bool = False


class Preview(BaseModel):
    """What a saved query finds and would add. `error` is set when the search stopped
    part-way (a TMDB or network error); everything else is then up to that point."""

    query: str
    decisions: list[Decision]
    counts: dict[Kind, Counts]
    library_checked: dict[Kind, bool]
    adding: list[AddSettings]
    warnings: list[str]
    error: str | None


class ResultCount(BaseModel):
    kind: Kind
    result: Result
    count: int


class RunInfo(BaseModel):
    """One recorded --apply run. `finished_at` is null if it stopped before finishing."""

    id: int
    started_at: datetime
    finished_at: datetime | None
    command: Command
    query_name: str | None
    query_text: str
    counts: list[ResultCount]

    @classmethod
    def of(cls, run: Run) -> "RunInfo":
        counts = [
            ResultCount(kind=kind, result=result, count=count)
            for (kind, result), count in sorted(run.counts.items())
        ]
        return cls(**{**asdict(run), "counts": counts})


class RunDetail(RunInfo):
    """A run and what it did with each title, in order."""

    titles: list[RecordedTitle]


class Title(BaseModel):
    kind: Kind
    tmdb_id: int


class Approved(BaseModel):
    """The titles to add, from the query's preview."""

    titles: list[Title] = Field(min_length=1)


class SkippedTitle(Title):
    reason: str


class AddOutcome(BaseModel):
    """What happened to each approved title. `skipped` ones weren't tried, because the
    query no longer keeps them (e.g. blacklisted, or in the library by now)."""

    results: list[RecordedTitle]
    skipped: list[SkippedTitle]


class NewRules(BaseModel):
    """Rules to add to the blacklist, as in the config's `exclusions:`."""

    ids: list[str] = []
    titles: list[str] = []
    regexes: list[str] = []
    note: str | None = None


class AddedRules(BaseModel):
    added: list[Rule]
    existing: list[Rule]


def create_app(
    config_path: Path,
    api_key: str,
    *,
    allow_changes: bool = False,
    web_dir: Path = WEB_DIR,
    tmdb: Callable[[str], TmdbClient] = TmdbClient,
    radarr: Callable[[str, str], RadarrClient] = RadarrClient,
    sonarr: Callable[[str, str], SonarrClient] = SonarrClient,
) -> FastAPI:
    """The API app. `api_key` is what the X-Api-Key header must be. Without
    `allow_changes`, every route that changes something answers 403. `web_dir` holds the
    built web page, if there is one. `tmdb`, `radarr` and `sonarr` make the clients;
    tests pass fakes."""
    expected_key = api_key.encode("utf-8")
    key_header = APIKeyHeader(name="X-Api-Key", auto_error=False)

    def check_key(key: Annotated[str | None, Security(key_header)]) -> None:
        if key is None or not secrets.compare_digest(key.encode("utf-8"), expected_key):
            raise HTTPException(401, "missing or wrong X-Api-Key header")

    def check_changes_allowed() -> None:
        if not allow_changes:
            raise HTTPException(403, "this server is read-only; start it with --allow-changes")

    def config(*, need_secrets: bool) -> Config:
        return load_config(config_path, need_secrets=need_secrets)

    app = FastAPI(
        title="Titularr",
        summary="Preview saved title queries, add approved titles, and edit the blacklist."
        if allow_changes
        else "Preview saved title queries and read the run history (read-only).",
    )

    @app.exception_handler(BlacklistError)
    @app.exception_handler(ConfigError)
    @app.exception_handler(HistoryError)
    def server_problem(request: Request, error: Exception) -> JSONResponse:
        # A config file that broke after startup, or an unusable history or
        # blacklist file.
        return JSONResponse(status_code=500, content={"detail": str(error)})

    @app.get("/api/health", tags=["status"])
    def health() -> Health:
        """Whether the service is up. Needs no API key."""
        return Health(status="ok")

    api = APIRouter(prefix="/api", dependencies=[Depends(check_key)])
    # Runs after the key check, so a request without the key learns nothing more.
    changes = {"dependencies": [Depends(check_changes_allowed)]}
    read_only = {403: {"description": "The server is read-only (no --allow-changes)"}}

    @api.get("/settings", tags=["status"])
    def settings() -> ServerSettings:
        """What this server allows. Also a way to check the API key."""
        return ServerSettings(allow_changes=allow_changes)

    def add_settings(kind: Kind, loaded: Config, query_name: str) -> AddSettings:
        try:
            add = service.make_target(kind, loaded, query_name).add
        except service.SetupError as e:
            return AddSettings(kind=kind, problem=f"adding {e}")
        return AddSettings(
            kind=kind,
            quality_profile=add.quality_profile,
            root_folder=add.root_folder,
            tags=list(add.tags),
            search_on_add=add.search_on_add,
        )

    @api.get("/queries", tags=["queries"])
    def list_queries() -> list[SavedQueryInfo]:
        """The queries saved in the config file."""
        # Listing contacts nothing, so the TMDB/Radarr/Sonarr secrets needn't be set.
        loaded = config(need_secrets=False)
        return [
            SavedQueryInfo(
                name=name,
                settings=saved.model_dump(mode="json", exclude={"global_exclusions", "blacklist"}),
            )
            for name, saved in loaded.queries.items()
        ]

    @api.get(
        "/queries/{name}/preview",
        tags=["queries"],
        responses={
            404: {"description": "No saved query by that name"},
            502: {"description": "Radarr or Sonarr can't be used"},
        },
    )
    def preview(name: str) -> Preview:
        """Search for a saved query's titles and say what would be added, and why each
        other title was dropped. Changes nothing."""
        loaded = config(need_secrets=True)
        try:
            query = loaded.query(name)
        except ConfigError as e:
            raise HTTPException(404, str(e)) from e
        try:
            with tmdb(loaded.sources.tmdb.token) as source:
                result = service.preview(query, source, loaded, radarr=radarr, sonarr=sonarr)
        except ArrError as e:
            raise HTTPException(502, str(e)) from e
        return Preview(
            query=name,
            decisions=result.decisions,
            counts={kind: Counts(**asdict(c)) for kind, c in result.summary.counts.items()},
            library_checked={kind: result.library.checks(kind) for kind in query.kinds},
            adding=[add_settings(kind, loaded, name) for kind in query.kinds],
            warnings=result.warnings,
            error=result.error,
        )

    @api.post(
        "/queries/{name}/add",
        tags=["queries"],
        **changes,
        responses={
            **read_only,
            404: {"description": "No saved query by that name"},
            409: {"description": "The config lacks settings that adding needs"},
            502: {"description": "TMDB, Radarr or Sonarr can't be used; nothing was added"},
        },
    )
    def add(name: str, approved: Approved) -> AddOutcome:
        """Add approved titles to Radarr and Sonarr, and record the run in the history.
        The query is searched again, and titles it no longer keeps are skipped."""
        loaded = config(need_secrets=True)
        if name not in loaded.queries:
            raise HTTPException(404, f"no saved query named {name!r}")
        keys = [(title.kind, title.tmdb_id) for title in approved.titles]
        try:
            with tmdb(loaded.sources.tmdb.token) as source:
                outcome = service.add_approved(
                    keys, name, source, loaded, radarr=radarr, sonarr=sonarr
                )
        except service.SetupError as e:
            raise HTTPException(409, f"adding {e}") from e
        except ArrError as e:
            raise HTTPException(502, f"{e}; nothing was added") from e
        except service.SearchIncomplete as e:
            raise HTTPException(502, f"the search didn't finish, so nothing was added: {e}") from e
        return AddOutcome(
            results=[
                RecordedTitle(
                    kind=r.title.kind,
                    tmdb_id=r.title.tmdb_id,
                    title=r.title.title,
                    year=r.title.year,
                    result=r.result,
                    error=r.error,
                )
                for r in outcome.results
            ],
            skipped=[
                SkippedTitle(kind=kind, tmdb_id=tmdb_id, reason=reason)
                for (kind, tmdb_id), reason in outcome.skipped
            ],
        )

    @api.get("/blacklist", tags=["blacklist"])
    def list_rules() -> list[Rule]:
        """The blacklist's rules, oldest first."""
        return read_rules(config(need_secrets=False).blacklist_path)

    @api.post(
        "/blacklist",
        tags=["blacklist"],
        **changes,
        responses={**read_only, 422: {"description": "A rule isn't valid, or none was given"}},
    )
    def add_rules(new: NewRules) -> AddedRules:
        """Add rules, all or none. Every later preview and run respects them."""
        try:
            rules = Exclusions(
                ids=frozenset(new.ids), titles=tuple(new.titles), regexes=tuple(new.regexes)
            )
        except ValidationError as e:
            problems = [error["msg"].removeprefix("Value error, ") for error in e.errors()]
            raise HTTPException(422, "; ".join(problems)) from e
        if not rules.active:
            raise HTTPException(422, "give at least one rule")
        with Blacklist.open(config(need_secrets=False).blacklist_path) as blacklist:
            added, existing = blacklist.add(rules, new.note)
        return AddedRules(added=added, existing=existing)

    @api.delete(
        "/blacklist/{rule_id}",
        tags=["blacklist"],
        **changes,
        responses={**read_only, 404: {"description": "No rule with that number"}},
    )
    def remove_rule(rule_id: int) -> Rule:
        """Remove one rule, and return it."""
        path = config(need_secrets=False).blacklist_path
        try:
            if not read_rules(path):  # so removing doesn't create the file
                raise UnknownRule(f"no rule #{rule_id} in the blacklist")
            with Blacklist.open(path) as blacklist:
                return blacklist.remove([rule_id])[0]
        except UnknownRule as e:
            raise HTTPException(404, str(e)) from e

    @api.get("/history", tags=["history"])
    def list_runs(limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[RunInfo]:
        """The latest --apply runs, newest first."""
        path = config(need_secrets=False).history_path
        if not path.exists():
            return []
        with History.open(path) as recorded:
            return [RunInfo.of(run) for run in recorded.recent_runs(limit)]

    @api.get(
        "/history/{run_id}",
        tags=["history"],
        responses={404: {"description": "No run with that ID"}},
    )
    def get_run(run_id: int) -> RunDetail:
        """One run, with what it did with each title."""
        path = config(need_secrets=False).history_path
        if not path.exists():
            raise HTTPException(404, f"no run #{run_id} in the run history")
        with History.open(path) as recorded:
            run = recorded.get_run(run_id)
            if run is None:
                raise HTTPException(404, f"no run #{run_id} in the run history")
            titles = recorded.run_titles(run_id)
        return RunDetail(**RunInfo.of(run).model_dump(), titles=titles)

    app.include_router(api)

    @app.get("/", include_in_schema=False)
    def page() -> Response:
        """The web page, or how to get it if it isn't built."""
        if not (web_dir / "index.html").is_file():
            return PlainTextResponse(
                "The web page isn't built (see README.md). The API docs are at /docs.\n", 404
            )
        return FileResponse(web_dir / "index.html", headers=_PAGE_HEADERS)

    if (web_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web_dir / "assets"))
    return app
