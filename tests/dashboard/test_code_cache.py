"""Cached query results must not outlive the code that produced them."""

import os

import pytest

st = pytest.importorskip("streamlit")

import database  # noqa: E402


def test_code_version_changes_when_a_file_changes(tmp_path):
    module = tmp_path / "queries.py"
    module.write_text("COLUMNS = 'a'\n")
    before = database.code_version(tmp_path)
    assert database.code_version(tmp_path) == before

    module.write_text("COLUMNS = 'a, b'\n")
    os.utime(module, ns=(module.stat().st_atime_ns, module.stat().st_mtime_ns + 1_000_000))
    assert database.code_version(tmp_path) != before


def test_new_code_is_not_served_results_cached_by_the_old(monkeypatch):
    # The bug: a cached query's SQL came from a module constant. The constant
    # changed with a deploy, the function's own source didn't, so the old
    # result (without the new columns) kept being served.
    constants = {"columns": ["a"]}

    @st.cache_data
    def get_rating() -> list[str]:
        return list(constants["columns"])

    monkeypatch.setattr(database, "code_version", lambda: "old")
    database.drop_cache_if_code_changed()
    assert get_rating() == ["a"]

    constants["columns"] = ["a", "start_prob_next_gw"]  # the deploy
    database.drop_cache_if_code_changed()  # same code: the cache stays
    assert get_rating() == ["a"]

    monkeypatch.setattr(database, "code_version", lambda: "new")
    database.drop_cache_if_code_changed()
    assert get_rating() == ["a", "start_prob_next_gw"]
