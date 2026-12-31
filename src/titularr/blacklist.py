"""The blacklist: never-keep rules that are edited while Titularr is in use, kept in a
SQLite file. Every query respects them, like the config's global exclusions.

It's a separate file from the run history, so either can change without the other.
Runs only read it (`load_blacklist`), which works on a read-only folder and never
creates the file; `Blacklist.open` is for editing. No file means no rules, but a file
that can't be read is an error, never an empty blacklist: a run must not add titles
that were blacklisted.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Literal, Self

from pydantic import ValidationError

from titularr.exclusions import Exclusions

RuleType = Literal["id", "title", "regex"]
"""What a rule's value is: a TMDB ID ("movie:1399"), text in a title, or a regex."""

# Raised by one each time the table changes, with a migration from the previous version.
SCHEMA_VERSION = 1

# AUTOINCREMENT: a removed rule's number is never reused, so removing by a number from
# an old listing can't remove a different rule. One transaction, and IF NOT EXISTS, so
# two programs creating the file at once both succeed.
_SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,         -- id, title or regex
    value TEXT NOT NULL,
    note TEXT,                  -- why, or which title an ID is
    added_at TEXT NOT NULL,     -- UTC, ISO 8601
    UNIQUE (type, value)
);
PRAGMA user_version = {SCHEMA_VERSION};
COMMIT;
"""


class BlacklistError(Exception):
    """The blacklist file can't be opened or used. The message says why."""


class UnknownRule(BlacklistError):
    """There's no rule with a number that was to be removed."""


@dataclass(frozen=True)
class Rule:
    """One saved rule. `id` is its number, for removing it."""

    id: int
    type: RuleType
    value: str
    note: str | None
    added_at: datetime


class Blacklist:
    """The blacklist file, for editing. Use `Blacklist.open(path)` in a `with` block."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._db = connection
        self.path = path

    @classmethod
    def open(cls, path: Path) -> Self:
        """Open the blacklist at `path`, creating it if needed."""
        try:
            connection = sqlite3.connect(path)
        except sqlite3.Error as e:
            raise BlacklistError(f"can't open blacklist {path}: {e}") from e
        try:
            if _version(connection, path) == 0:
                connection.executescript(_SCHEMA)
        except sqlite3.Error as e:
            connection.close()
            raise BlacklistError(f"can't use blacklist {path}: {e}") from e
        except BlacklistError:
            connection.close()
            raise
        return cls(connection, path)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def rules(self) -> list[Rule]:
        """Every rule, oldest first."""
        try:
            return _read_rules(self._db)
        except sqlite3.Error as e:
            raise BlacklistError(f"can't read blacklist {self.path}: {e}") from e

    def add(self, exclusions: Exclusions, note: str | None = None) -> tuple[list[Rule], list[Rule]]:
        """Save every rule in `exclusions` (already validated), all or none.

        Returns the rules that are new, and those that were already there (left as they
        were, note included).
        """
        wanted = _as_pairs(exclusions)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        new = set()
        try:
            with self._db:
                for pair in wanted:
                    cursor = self._db.execute(
                        "INSERT INTO rules (type, value, note, added_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT (type, value) DO NOTHING",
                        (*pair, note, now),
                    )
                    if cursor.rowcount:
                        new.add(pair)
        except sqlite3.Error as e:
            raise BlacklistError(f"can't change blacklist {self.path}: {e}") from e
        saved = [rule for rule in self.rules() if (rule.type, rule.value) in wanted]
        return (
            [rule for rule in saved if (rule.type, rule.value) in new],
            [rule for rule in saved if (rule.type, rule.value) not in new],
        )

    def remove(self, rule_ids: Iterable[int]) -> list[Rule]:
        """Remove rules by number, and return them. If any number isn't there, that's
        an error and none are removed."""
        wanted = set(rule_ids)
        removed = [rule for rule in self.rules() if rule.id in wanted]
        if missing := wanted - {rule.id for rule in removed}:
            numbers = ", ".join(f"#{n}" for n in sorted(missing))
            raise UnknownRule(f"no rule {numbers} in the blacklist; nothing was removed")
        try:
            with self._db:
                self._db.executemany("DELETE FROM rules WHERE id = ?", [(r.id,) for r in removed])
        except sqlite3.Error as e:
            raise BlacklistError(f"can't change blacklist {self.path}: {e}") from e
        return removed


def read_rules(path: Path) -> list[Rule]:
    """Every rule in the file at `path`, oldest first, without changing or creating it.

    No file means no rules. A missing folder is an error, though: it's more likely a
    wrong path or an unmounted disk than a blacklist nobody has started.
    """
    if not path.parent.is_dir():
        raise BlacklistError(f"can't open blacklist {path}: its folder doesn't exist")
    try:
        path.stat()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise BlacklistError(f"can't open blacklist {path}: {e}") from e
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise BlacklistError(f"can't open blacklist {path}: {e}") from e
    try:
        _version(connection, path)
        return _read_rules(connection)
    except sqlite3.Error as e:
        raise BlacklistError(f"can't read blacklist {path}: {e}") from e
    finally:
        connection.close()


def load_blacklist(path: Path) -> Exclusions:
    """The rules in the file at `path`, as exclusions to check titles against."""
    rules = read_rules(path)
    try:
        return Exclusions(
            ids=frozenset(r.value for r in rules if r.type == "id"),
            titles=tuple(r.value for r in rules if r.type == "title"),
            regexes=tuple(r.value for r in rules if r.type == "regex"),
        )
    except ValidationError as e:
        # Rules are validated before they're saved, so the file was changed by hand.
        problem = e.errors()[0]["msg"].removeprefix("Value error, ")
        raise BlacklistError(f"blacklist {path} has an invalid rule: {problem}") from e


def _version(connection: sqlite3.Connection, path: Path) -> int:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise BlacklistError(
            f"blacklist {path} was written by a newer Titularr "
            f"(version {version}); update Titularr to use it"
        )
    return version


def _read_rules(connection: sqlite3.Connection) -> list[Rule]:
    rows = connection.execute("SELECT id, type, value, note, added_at FROM rules ORDER BY id")
    return [
        Rule(rule_id, rule_type, value, note, datetime.fromisoformat(added_at))
        for rule_id, rule_type, value, note, added_at in rows
    ]


def _as_pairs(exclusions: Exclusions) -> list[tuple[RuleType, str]]:
    return [
        *(("id", value) for value in sorted(exclusions.ids)),
        *(("title", value) for value in exclusions.titles),
        *(("regex", value) for value in exclusions.regexes),
    ]
