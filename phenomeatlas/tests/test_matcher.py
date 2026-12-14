"""
tests/test_matcher.py
-----------------------
Tests for src/matcher.py -- symptom search and the ranking algorithm.
These run against the REAL, already-built rare_disease.db (the same
database the app itself queries), since the ranking logic is a set of
live SQL queries, not something meaningfully mockable without just
re-implementing it. If no database has been built yet (e.g. a fresh
clone of this repo before running `python -m src.build_database`), these
tests skip with a clear reason instead of failing.
"""

import os

import pytest

from src.config import DB_PATH
from src.matcher import (
    get_all_symptom_names,
    search_symptom_names,
    search_symptoms,
)

pytestmark = pytest.mark.skipif(
    not os.path.exists(DB_PATH),
    reason="rare_disease.db not built yet -- run `python -m src.build_database` first",
)


# ---------------------------------------------------------------------------
# get_all_symptom_names / search_symptom_names
# ---------------------------------------------------------------------------

def test_get_all_symptom_names_returns_real_sorted_names():
    names = get_all_symptom_names()
    assert names, "expected at least one real symptom name from the live database"
    assert names == sorted(names)


def test_search_symptom_names_direct_match():
    results = search_symptom_names("Hearing impairment", limit=5)
    assert any(r["name"] == "Hearing impairment" for r in results)
    exact = next(r for r in results if r["name"] == "Hearing impairment")
    assert exact["matched_via_synonym"] is None


def test_search_symptom_names_is_case_insensitive():
    lower = search_symptom_names("hearing impairment", limit=5)
    upper = search_symptom_names("HEARING IMPAIRMENT", limit=5)
    assert {r["name"] for r in lower} == {r["name"] for r in upper}
    assert lower, "expected at least one match"


def test_search_symptom_names_synonym_match_is_transparent():
    # "deafness" is a real hp.obo synonym of "Hearing impairment" and its
    # variants, but not itself a symptom name in this dataset.
    results = search_symptom_names("deafness", limit=10)
    assert results, "expected synonym-based matches for 'deafness'"
    synonym_hits = [r for r in results if r["matched_via_synonym"]]
    assert synonym_hits, "expected at least one result to carry which synonym matched"
    for r in synonym_hits:
        assert "deaf" in r["matched_via_synonym"].lower()
        # The returned name is always the REAL current HPO term, never the
        # synonym text itself substituted in as if it were the term name.
        assert r["name"] != r["matched_via_synonym"]


def test_search_symptom_names_excludes_already_selected():
    first_pass = search_symptom_names("hearing", limit=20)
    assert first_pass
    already_selected = [first_pass[0]["name"]]
    second_pass = search_symptom_names("hearing", limit=20, exclude=already_selected)
    assert already_selected[0] not in {r["name"] for r in second_pass}


def test_search_symptom_names_empty_query_returns_nothing():
    assert search_symptom_names("", limit=5) == []
    assert search_symptom_names("   ", limit=5) == []


# ---------------------------------------------------------------------------
# search_symptoms() -- the ranking algorithm
# ---------------------------------------------------------------------------

def test_search_symptoms_empty_input_returns_empty_list():
    assert search_symptoms([], top_n=10) == []


def test_search_symptoms_unknown_symptom_returns_empty_list():
    assert search_symptoms(["Not a real symptom name at all xyz"], top_n=10) == []


def test_search_symptoms_ranking_and_scoring_fields_are_consistent():
    results = search_symptoms(["Hearing impairment", "Abnormal vestibular function"], top_n=10)
    assert results, "expected real ranked results for two common real symptoms"

    # Results must be sorted best-first by weighted_score (then matched_count,
    # then coverage_score, all descending) -- the documented ranking order.
    keys = [(r["weighted_score"], r["matched_count"], r["coverage_score"]) for r in results]
    assert keys == sorted(keys, reverse=True)

    for r in results:
        assert 0.0 <= r["coverage_score"] <= 1.0
        assert 0.0 <= r["specificity_score"] <= 1.0
        assert r["matched_count"] == len(r["matched_symptoms"])
        assert r["matched_count"] <= r["total_user_symptoms"]
        assert r["matched_count"] <= r["total_disease_symptoms"]
        assert r["confidence_label"] in ("Strong", "Moderate", "Limited")

    # The top result's relative_score_10 is always exactly 10.0 (it's scaled
    # relative to itself); every other result's is <= 10.0.
    assert results[0]["relative_score_10"] == 10.0
    for r in results:
        assert 0.0 <= r["relative_score_10"] <= 10.0


def test_search_symptoms_matched_symptoms_carry_real_evidence_and_weight():
    results = search_symptoms(["Hearing impairment"], top_n=3)
    assert results
    for r in results:
        for m in r["matched_symptoms"]:
            assert m["evidence_label"] in ("Strong", "Moderate", "Limited", "Unspecified")
            assert isinstance(m["rarity_weight"], float)
            assert m["rarity_weight"] > 0


def test_search_symptoms_partial_match_is_reported_honestly():
    # A disease matching only 1 of 2 searched symptoms must report that
    # honestly via matched_count/total_user_symptoms, never claim full coverage.
    results = search_symptoms(["Hearing impairment", "Abnormal vestibular function"], top_n=25)
    partial = [r for r in results if r["matched_count"] < r["total_user_symptoms"]]
    for r in partial:
        assert r["coverage_score"] < 1.0
