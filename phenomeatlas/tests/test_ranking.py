"""
tests/test_ranking.py
-----------------------
Focused tests for the rarity-weighted ranking math itself: the IDF-style
specificity formula computed in build_database.py and stored in
symptom_stats, and how it composes into search_symptoms()'s weighted_score.
Runs against the real, already-built database; skips with a clear reason
if it hasn't been built yet.
"""

import math
import os
import sqlite3

import pytest

from src.config import DB_PATH
from src.matcher import get_symptom_disease_counts, search_symptoms, get_data_quality_report

pytestmark = pytest.mark.skipif(
    not os.path.exists(DB_PATH),
    reason="rare_disease.db not built yet -- run `python -m src.build_database` first",
)


def _total_diseases():
    report = get_data_quality_report()
    return int(report["coverage"]["total_diseases"])


def test_rarity_weight_formula_matches_documented_idf_formula():
    """rarity_weight(symptom) = ln((N_diseases+1)/(N_with_symptom+1)) + 1,
    exactly as documented in matcher.py / build_database.py / README."""
    total_diseases = _total_diseases()

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT hpo_name, disease_count, rarity_weight FROM symptom_stats LIMIT 25")
    rows = cur.fetchall()
    conn.close()

    assert rows, "expected at least one row in symptom_stats"
    for name, disease_count, rarity_weight in rows:
        expected = math.log((total_diseases + 1) / (disease_count + 1)) + 1
        assert abs(rarity_weight - round(expected, 4)) < 1e-6, (
            f"{name}: stored rarity_weight={rarity_weight} != expected {round(expected, 4)}"
        )


def test_rarer_symptom_has_higher_weight_than_common_symptom():
    counts = get_symptom_disease_counts(["Hearing impairment", "Abnormal vestibular function"])
    by_name = {c["name"]: c for c in counts}
    a, b = by_name["Hearing impairment"], by_name["Abnormal vestibular function"]
    # Whichever symptom is associated with fewer diseases must have the
    # higher rarity_weight -- that's the entire point of the weighting.
    if a["disease_count"] < b["disease_count"]:
        assert a["rarity_weight"] > b["rarity_weight"]
    elif b["disease_count"] < a["disease_count"]:
        assert b["rarity_weight"] > a["rarity_weight"]


def test_weighted_score_equals_sum_of_matched_rarity_weights():
    results = search_symptoms(["Hearing impairment", "Abnormal vestibular function"], top_n=10)
    assert results
    for r in results:
        expected = round(sum(m["rarity_weight"] for m in r["matched_symptoms"]), 3)
        assert abs(r["weighted_score"] - expected) < 1e-6


def test_every_result_carries_a_relative_score_10_field():
    """Regression test for a reported bug: app.py used to read
    disease.get('relative_score_10', 0), which silently rendered a
    misleading "0.0/10" next to a fully-matched result whenever this field
    was unexpectedly absent (e.g. a stale/pre-upgrade matcher.py in a
    cached process), instead of surfacing the real problem. search_symptoms()
    must ALWAYS set this field on every result it returns -- app.py now
    indexes it directly (`disease["relative_score_10"]`) specifically so a
    genuine regression here raises a loud KeyError instead of a silent 0.0."""
    for symptoms in (
        ["Hearing impairment"],
        ["Hearing impairment", "Abnormal vestibular function"],
        ["Seizure", "Hypotonia", "Short stature"],
    ):
        results = search_symptoms(symptoms, top_n=25)
        assert results, f"expected real results for {symptoms}"
        for r in results:
            assert "relative_score_10" in r, f"missing relative_score_10 for {r['disease_name']!r}"
            assert isinstance(r["relative_score_10"], float)


def test_full_match_always_scores_exactly_10_out_of_10():
    """Regression test for the reported bug: "Phenotype Match 0.0/10,
    matched 2/2 symptoms" is a mathematical impossibility if the ranking
    code is correct. A disease that matches ALL of the user's searched
    symptoms achieves the maximum possible weighted_score any candidate
    could achieve for that search (weighted_score can only ever be the sum
    of a SUBSET of the searched symptoms' rarity weights, and matching
    every symptom sums all of them) -- so it must always be tied for rank
    #1, and relative_score_10 (which scales every result relative to the
    real rank-#1 score) must always be exactly 10.0 for it. This holds
    across single- and multi-symptom searches, and for every full-match
    result in the set, not just the first one."""
    symptom_sets = [
        ["Hearing impairment"],
        ["Hearing impairment", "Abnormal vestibular function"],
        ["Seizure", "Hypotonia", "Short stature"],
        ["Global developmental delay", "Intellectual disability", "Seizure", "Hypotonia"],
    ]
    checked_at_least_one_full_match = False
    for symptoms in symptom_sets:
        results = search_symptoms(symptoms, top_n=50)
        assert results, f"expected real results for {symptoms}"

        full_matches = [r for r in results if r["matched_count"] == r["total_user_symptoms"]]
        for r in full_matches:
            checked_at_least_one_full_match = True
            assert r["relative_score_10"] == 10.0, (
                f"{r['disease_name']!r} matched {r['matched_count']}/{r['total_user_symptoms']} "
                f"(a full match) but relative_score_10={r['relative_score_10']} != 10.0 -- "
                f"weighted_score={r['weighted_score']}, top result's weighted_score="
                f"{results[0]['weighted_score']}"
            )
            # A full match's weighted_score must equal the batch's own max
            # (results[0], since results are sorted best-first) -- the
            # underlying invariant relative_score_10 is derived from.
            assert abs(r["weighted_score"] - results[0]["weighted_score"]) < 1e-9

    assert checked_at_least_one_full_match, "test setup problem: no symptom set produced a full match to check"


def test_ranking_uses_full_precision_score_and_deterministic_tiebreak():
    """Regression test for the ranking-transparency request: sorting must
    use weighted_score_precise (the unrounded backend score), not the
    rounded weighted_score/relative_score_10 shown to users -- and ties on
    every numeric key must break deterministically on disease_name so the
    displayed order is stable and reproducible.

    "Hearing impairment" + "Abnormal vestibular function" is a real search
    against the live database that produces multiple genuine full-match
    ties (several diseases matching both symptoms, therefore sharing the
    exact same maximum possible weighted_score -- see
    test_full_match_always_scores_exactly_10_out_of_10's proof)."""
    results = search_symptoms(
        ["Hearing impairment", "Abnormal vestibular function"], top_n=50
    )
    assert results

    # Every result must carry weighted_score_precise, and it must never be
    # less precise than the rounded weighted_score it's derived from.
    for r in results:
        assert "weighted_score_precise" in r
        assert abs(r["weighted_score_precise"] - r["weighted_score"]) < 5e-4

    # The full-precision score must be non-increasing down the list -- this
    # is what "sort by the backend score, not the rounded display score"
    # actually guarantees; rounded weighted_score alone could tie-and-swap
    # in a way that wouldn't be caught by re-sorting on itself.
    precise_scores = [r["weighted_score_precise"] for r in results]
    assert precise_scores == sorted(precise_scores, reverse=True), (
        "results are not sorted by full-precision weighted_score_precise, descending"
    )

    # Within any group of results that share the same full-precision score
    # (a genuine tie, not a rounding artifact), matched_count must be
    # non-increasing, then coverage_score non-increasing, then disease_name
    # strictly ascending (alphabetical) -- the documented 4-level order.
    i = 0
    found_a_real_tie_group = False
    while i < len(results):
        j = i
        while j + 1 < len(results) and abs(
            results[j + 1]["weighted_score_precise"] - results[i]["weighted_score_precise"]
        ) < 1e-9:
            j += 1
        group = results[i : j + 1]
        if len(group) > 1:
            found_a_real_tie_group = True
            matched_counts = [g["matched_count"] for g in group]
            assert matched_counts == sorted(matched_counts, reverse=True)
            # Sub-group further by matched_count, then check coverage and
            # finally alphabetical order within any still-tied sub-group.
            k = 0
            while k < len(group):
                m = k
                while m + 1 < len(group) and group[m + 1]["matched_count"] == group[k]["matched_count"]:
                    m += 1
                sub = group[k : m + 1]
                if len(sub) > 1:
                    coverages = [s["coverage_score"] for s in sub]
                    assert coverages == sorted(coverages, reverse=True)
                    p = 0
                    while p < len(sub):
                        q = p
                        while q + 1 < len(sub) and abs(sub[q + 1]["coverage_score"] - sub[p]["coverage_score"]) < 1e-9:
                            q += 1
                        final_tie = sub[p : q + 1]
                        if len(final_tie) > 1:
                            names = [f["disease_name"] for f in final_tie]
                            assert names == sorted(names), (
                                "final tie-breaker is not alphabetical disease name: "
                                f"{names} != {sorted(names)}"
                            )
                        p = q + 1
                k = m + 1
        i = j + 1

    assert found_a_real_tie_group, (
        "test setup problem: expected at least one genuine full-precision-score "
        "tie group in this search, to actually exercise the tie-break chain"
    )


def test_coverage_and_specificity_use_distinct_denominators():
    """Coverage divides by what the USER searched; specificity divides by
    the DISEASE's own total symptom count -- these must differ whenever a
    disease's total symptom count differs from the user's search size,
    proving the two scores aren't accidentally aliased to the same number."""
    results = search_symptoms(["Hearing impairment"], top_n=25)
    differing = [
        r for r in results
        if r["total_disease_symptoms"] != r["total_user_symptoms"]
    ]
    assert differing, "expected at least one result where the two denominators differ"
    for r in differing:
        assert r["coverage_score"] != r["specificity_score"] or r["matched_count"] == 0
