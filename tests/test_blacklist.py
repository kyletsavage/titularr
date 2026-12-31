"""Tests for the blacklist file."""

import sqlite3
from contextlib import closing

import pytest

from titularr.blacklist import (
    SCHEMA_VERSION,
    Blacklist,
    BlacklistError,
    load_blacklist,
    read_rules,
)
from titularr.exclusions import Exclusions
from titularr.history import History


@pytest.fixture
def path(tmp_path):
    return tmp_path / "blacklist.db"


def add(path, note=None, **rules):
    with Blacklist.open(path) as blacklist:
        return blacklist.add(Exclusions(**rules), note)


def test_no_file_means_no_rules_and_reading_doesnt_create_it(path):
    assert read_rules(path) == []
    assert not load_blacklist(path).active
    assert not path.exists()


def test_a_missing_folder_is_an_error(tmp_path):
    with pytest.raises(BlacklistError, match="folder doesn't exist"):
        load_blacklist(tmp_path / "missing" / "blacklist.db")


def test_rules_round_trip(path):
    added, existing = add(
        path, "seen it", ids={"Movie:0012"}, titles=("sing-along",), regexes=("^the ",)
    )

    assert [(r.id, r.type, r.value, r.note) for r in added] == [
        (1, "id", "movie:12", "seen it"),
        (2, "title", "sing-along", "seen it"),
        (3, "regex", "^the ", "seen it"),
    ]
    assert existing == []
    assert read_rules(path) == added
    loaded = load_blacklist(path)
    assert loaded.ids == {"movie:12"}
    assert loaded.titles == ("sing-along",)
    assert loaded.regexes == ("^the ",)


def test_adding_a_rule_again_leaves_it_as_it_was(path):
    (first,), _ = add(path, "first", ids={"movie:1"})
    added, existing = add(path, "second", ids={"movie:1", "movie:2"})

    assert [r.value for r in added] == ["movie:2"]
    assert existing == [first]


def test_remove_returns_what_went_and_never_reuses_numbers(path):
    add(path, titles=("a", "b"))
    with Blacklist.open(path) as blacklist:
        assert [r.value for r in blacklist.remove([2])] == ["b"]
    (rule,), _ = add(path, titles=("c",))

    assert rule.id == 3
    assert [r.value for r in read_rules(path)] == ["a", "c"]


def test_removing_an_unknown_number_removes_nothing(path):
    add(path, titles=("a",))
    with Blacklist.open(path) as blacklist, pytest.raises(BlacklistError, match="no rule #8, #9"):
        blacklist.remove([1, 9, 8])
    assert len(read_rules(path)) == 1


def test_a_file_that_isnt_a_blacklist_is_an_error_not_empty(path):
    path.write_bytes(b"this is not a SQLite file at all, " * 10)
    with pytest.raises(BlacklistError, match="can't read"):
        load_blacklist(path)
    with pytest.raises(BlacklistError, match="can't use"):
        Blacklist.open(path)


def test_a_history_file_is_an_error_not_empty(path):
    History.open(path).close()
    with pytest.raises(BlacklistError, match="no such table"):
        load_blacklist(path)


def test_a_newer_file_is_refused(path):
    add(path, titles=("a",))
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(BlacklistError, match="newer Titularr"):
        load_blacklist(path)
    with pytest.raises(BlacklistError, match="newer Titularr"):
        Blacklist.open(path)


def test_an_invalid_rule_in_the_file_is_an_error(path):
    add(path, titles=("a",))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE rules SET type = 'regex', value = '('")
    with pytest.raises(BlacklistError, match="invalid rule"):
        load_blacklist(path)
