"""What Titularr does, as functions that return data: shared by the CLI and the API.

Nothing here prints, asks, or exits. Problems are exceptions or fields of the result,
and each interface decides how to show them.
"""

import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx2

from titularr.arr import (
    AddResult,
    ArrError,
    RadarrAdd,
    RadarrAddOptions,
    RadarrClient,
    SonarrAdd,
    SonarrAddOptions,
    SonarrClient,
)
from titularr.config import ArrSettings, Config
from titularr.history import History, Result
from titularr.models import Candidate, Decision, Kind
from titularr.pipeline import Library, Query, Summary, TitleSource, run
from titularr.sources.tmdb import TmdbError

log = logging.getLogger("titularr")


@dataclass
class PreviewResult:
    """What one query found, and what was decided about each title.

    `error` is set when the search stopped part-way (a TMDB or network error): the
    decisions and counts are then the partial ones up to that point.
    """

    decisions: list[Decision]
    summary: Summary
    library: Library
    warnings: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def kept(self) -> list[Candidate]:
        """The titles that would be added."""
        return [d.candidate for d in self.decisions if d.status == "kept"]


class _ThreadWarnings(logging.Handler):
    """Keeps the warning messages logged by one thread, so overlapping calls (the
    API serves several at once) each get only their own."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.thread = threading.get_ident()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.thread:
            self.messages.append(record.getMessage())


@contextmanager
def collect_warnings() -> Iterator[list[str]]:
    """Collect the warnings Titularr logs in this thread while the block runs."""
    handler = _ThreadWarnings()
    log.addHandler(handler)
    try:
        yield handler.messages
    finally:
        log.removeHandler(handler)


def load_library(
    query: Query,
    config: Config | None,
    *,
    radarr: Callable[[str, str], RadarrClient] = RadarrClient,
    sonarr: Callable[[str, str], SonarrClient] = SonarrClient,
) -> Library:
    """What's already in Radarr/Sonarr, for the kinds this query searches.

    `radarr` and `sonarr` make the clients (url, API key); tests pass fakes. Raises
    ArrError if an app can't be reached or rejects the API key.
    """
    if config is None:
        return Library()
    for warning in config.warnings:
        # Only mention an app whose kind this query actually searches.
        app_kind = "movie" if warning.startswith("radarr") else "series"
        if app_kind in query.kinds:
            log.warning(warning)

    movie_ids = series_ids = None
    if "movie" in query.kinds and config.radarr:
        with radarr(config.radarr.url, config.radarr.api_key) as client:
            movie_ids = frozenset(client.library_tmdb_ids())
    if "series" in query.kinds and config.sonarr:
        with sonarr(config.sonarr.url, config.sonarr.api_key) as client:
            sonarr_library = client.library()
        series_ids = sonarr_library.tmdb_ids
        if missing := sonarr_library.titles_without_tmdb_id:
            shown = ", ".join(missing[:10])
            more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
            log.warning(
                "%d series in Sonarr %s no TMDB ID and can't be recognized in results: %s%s",
                len(missing),
                "has" if len(missing) == 1 else "have",
                shown,
                more,
            )
    return Library(movie_ids=movie_ids, series_ids=series_ids)


def search(
    query: Query,
    source: TitleSource,
    library: Library,
    on_decision: Callable[[Decision], None] | None = None,
) -> PreviewResult:
    """Search `source` and decide about every title. `on_decision` is called with each
    decision as it arrives (the CLI prints them live). A TMDB or network error stops
    the search and is returned in `error`, with the decisions made so far."""
    result = PreviewResult(decisions=[], summary=Summary(kinds=query.kinds), library=library)
    try:
        for decision in run(query, source, library):
            result.decisions.append(decision)
            result.summary.add(decision)
            if on_decision is not None:
                on_decision(decision)
    except (TmdbError, httpx2.HTTPError) as e:
        result.error = str(e)
    return result


def preview(
    query: Query,
    source: TitleSource,
    config: Config | None,
    *,
    radarr: Callable[[str, str], RadarrClient] = RadarrClient,
    sonarr: Callable[[str, str], SonarrClient] = SonarrClient,
) -> PreviewResult:
    """Load the library, then search: everything a preview shows, with the warnings
    logged along the way. Raises ArrError (before searching) like `load_library`."""
    with collect_warnings() as warnings:
        library = load_library(query, config, radarr=radarr, sonarr=sonarr)
        result = search(query, source, library)
    result.warnings = list(warnings)
    return result


def dropped_reason(decision: Decision) -> str | None:
    """Why a title won't be added, in a few words. None if it was kept."""
    if decision.status == "kept":
        return None
    if decision.status == "no_match":
        return "no match"
    if decision.status == "in_library":
        return "in library"
    return f"{decision.status}: {'; '.join(decision.reasons)}"


class SetupError(Exception):
    """The config doesn't have what adding needs. The message continues a sentence that
    starts with what was tried, e.g. "--apply" or "adding"."""


@dataclass
class Target:
    """Where titles of one kind are added: Radarr for movies, Sonarr for series.

    The client, settings and options always belong to the same app: all come from `kind`.
    """

    kind: Kind
    connection: ArrSettings
    add: RadarrAdd | SonarrAdd
    connect: Callable[[str, str], RadarrClient | SonarrClient]
    # Set by prepare(), once the settings are checked against the app.
    options: RadarrAddOptions | SonarrAddOptions | None = None

    def client(self) -> RadarrClient | SonarrClient:
        return self.connect(self.connection.url, self.connection.api_key)

    def prepare(self) -> None:
        """Check the settings against the app. Raises ArrError."""
        with self.client() as client:
            self.options = client.prepare(self.add)

    def add_one(self, client: RadarrClient | SonarrClient, tmdb_id: int) -> AddResult:
        if self.kind == "movie":
            return client.add_movie(tmdb_id, self.options)
        return client.add_series(tmdb_id, self.options)


def make_target(
    kind: Kind,
    config: Config | None,
    query_name: str | None,
    *,
    radarr: Callable[[str, str], RadarrClient] = RadarrClient,
    sonarr: Callable[[str, str], SonarrClient] = SonarrClient,
) -> Target:
    """Where titles of this kind are added, with the saved query's settings if it's
    named. Raises SetupError if the config has no usable settings for that app."""
    section, titles = ("radarr", "movies") if kind == "movie" else ("sonarr", "series")
    connection = getattr(config, section) if config else None
    add: RadarrAdd | SonarrAdd | None = None
    if config is not None:
        add = config.radarr_add(query_name) if kind == "movie" else config.sonarr_add(query_name)
    if connection is None or add is None:
        if config is not None and (reason := config.unusable_reason(section)):
            # The section is in the file, but was left out (e.g. its API key isn't set).
            raise SetupError(
                f"needs a usable {section} section in the config to add {titles}"
                f" ({section} can't be used: {reason})"
            )
        raise SetupError(f"needs a {section} section in the config to add {titles}")
    missing = [key for key in ("quality_profile", "root_folder") if not getattr(add, key)]
    if missing:
        needed = " and ".join(f"{section}.{key}" for key in missing)
        raise SetupError(f"needs {needed} in the config")
    return Target(kind, connection, add, radarr if kind == "movie" else sonarr)


@dataclass(frozen=True)
class TitleResult:
    """What adding one title did. `error` says why, for "failed"."""

    title: Candidate
    result: Result
    error: str | None = None


def add_titles(
    batches: list[tuple[Target, list[Candidate]]],
    *,
    history_path: Path,
    query: Query,
    query_name: str | None,
    on_result: Callable[[TitleResult], None] | None = None,
) -> list[TitleResult]:
    """Add each batch's titles to its (prepared) target, recording a run in the history.

    One title failing doesn't stop the rest. `on_result` is called with each result as
    it's known. Raises HistoryError, before adding anything, if the history can't be
    written. The caller must have the user's go-ahead: nothing here asks.
    """
    results = []
    with History.open(history_path) as recorded:
        run_id = recorded.start_run(
            "run" if query_name is not None else "search", query.text, query_name
        )
        for target, titles in batches:
            with target.client() as client:
                for title in titles:
                    error = None
                    try:
                        outcome: Result = target.add_one(client, title.tmdb_id)
                    except ArrError as e:
                        outcome, error = "failed", str(e)
                    recorded.record(run_id, title, outcome, error)
                    result = TitleResult(title, outcome, error)
                    results.append(result)
                    if on_result is not None:
                        on_result(result)
        recorded.finish_run(run_id)
    return results


class SearchIncomplete(Exception):
    """The search stopped part-way, so nothing was added."""


TitleKey = tuple[Kind, int]
"""A title: its kind and TMDB ID."""


@dataclass
class ApprovedResult:
    """What happened to each title approved by hand: added (or tried), or skipped, with
    why, because the query no longer keeps it."""

    results: list[TitleResult]
    skipped: list[tuple[TitleKey, str]]


def add_approved(
    approved: Iterable[TitleKey],
    query_name: str,
    source: TitleSource,
    config: Config,
    *,
    radarr: Callable[[str, str], RadarrClient] = RadarrClient,
    sonarr: Callable[[str, str], SonarrClient] = SonarrClient,
) -> ApprovedResult:
    """Add the titles of a saved query that someone approved.

    The query is searched again, and only approved titles it still keeps are added, so
    a title that's been blacklisted (or added) since the preview, or that the query never
    found, is skipped. Raises SetupError, ArrError, SearchIncomplete or HistoryError
    before anything is added.
    """
    wanted = list(dict.fromkeys(approved))  # drop repeats, keep order
    query = config.query(query_name)
    kinds = tuple(k for k in query.kinds if any(k == kind for kind, _ in wanted))
    kept: dict[TitleKey, Candidate] = {}
    reasons: dict[TitleKey, str] = {}
    targets: list[Target] = []
    if kinds:
        query = query.model_copy(update={"kinds": kinds})
        targets = [make_target(k, config, query_name, radarr=radarr, sonarr=sonarr) for k in kinds]
        library = load_library(query, config, radarr=radarr, sonarr=sonarr)
        for target in targets:
            target.prepare()
        found = search(query, source, library)
        if found.error is not None:
            raise SearchIncomplete(found.error)
        for decision in found.decisions:
            key = (decision.candidate.kind, decision.candidate.tmdb_id)
            if reason := dropped_reason(decision):
                reasons[key] = reason
            else:
                kept[key] = decision.candidate
    batches = [(t, [kept[k] for k in wanted if k in kept and k[0] == t.kind]) for t in targets]
    batches = [(target, titles) for target, titles in batches if titles]
    results = []
    if batches:
        results = add_titles(
            batches, history_path=config.history_path, query=query, query_name=query_name
        )
    skipped = [(k, reasons.get(k, "not found by this query")) for k in wanted if k not in kept]
    return ApprovedResult(results, skipped)
