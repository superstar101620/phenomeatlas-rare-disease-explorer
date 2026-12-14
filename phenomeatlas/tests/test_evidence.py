"""
tests/test_evidence.py
-----------------------
Unit tests for src/evidence.py -- the evidence-code / frequency / match-
confidence logic. Pure functions, no database or network required.
"""

from src.evidence import evidence_tier, resolve_frequency, match_confidence


# ---------------------------------------------------------------------------
# evidence_tier()
# ---------------------------------------------------------------------------

def test_evidence_tier_pcs_is_strong():
    label, rank, desc = evidence_tier("PCS")
    assert label == "Strong"
    assert rank == 3
    assert "clinical study" in desc.lower()


def test_evidence_tier_tas_is_moderate():
    label, rank, _ = evidence_tier("TAS")
    assert label == "Moderate"
    assert rank == 2


def test_evidence_tier_iea_is_limited():
    label, rank, _ = evidence_tier("IEA")
    assert label == "Limited"
    assert rank == 1


def test_evidence_tier_is_case_insensitive_and_trims_whitespace():
    assert evidence_tier(" pcs ")[0] == "Strong"
    assert evidence_tier("tas")[0] == "Moderate"


def test_evidence_tier_unknown_code_is_unspecified_not_guessed():
    label, rank, _ = evidence_tier("XYZ")
    assert label == "Unspecified"
    assert rank == 0


def test_evidence_tier_blank_is_unspecified():
    assert evidence_tier("")[0] == "Unspecified"
    assert evidence_tier(None)[0] == "Unspecified"


# ---------------------------------------------------------------------------
# resolve_frequency()
# ---------------------------------------------------------------------------

_HPO_TERMS = {
    "HP:0040281": {"name": "Very frequent (80-99%)"},
    "HP:0040284": {"name": "Very rare (1-4%)"},
}


def test_resolve_frequency_empty_is_not_specified():
    pct, label = resolve_frequency("", _HPO_TERMS)
    assert pct is None
    assert label == "Not specified in source data"


def test_resolve_frequency_hpo_term_id_resolves_to_real_name_and_midpoint():
    pct, label = resolve_frequency("HP:0040281", _HPO_TERMS)
    assert pct == 90.0
    assert label == "Very frequent (80-99%)"


def test_resolve_frequency_hpo_term_id_falls_back_to_raw_code_if_name_unknown():
    pct, label = resolve_frequency("HP:0040281", {})  # no hpo_terms dict entry
    assert pct == 90.0
    assert label == "HP:0040281"


def test_resolve_frequency_patient_ratio():
    pct, label = resolve_frequency("7/13", _HPO_TERMS)
    assert pct == round(7 / 13 * 100, 1)
    assert "7 of 13 patients" in label


def test_resolve_frequency_percent_string():
    pct, label = resolve_frequency("50%", _HPO_TERMS)
    assert pct == 50.0
    assert "50%" in label


def test_resolve_frequency_never_fabricates_a_number_for_unknown_format():
    # An unrecognized raw value is shown honestly as-is, not guessed at.
    pct, label = resolve_frequency("some free-text frequency note", _HPO_TERMS)
    assert pct is None
    assert label == "some free-text frequency note"


# ---------------------------------------------------------------------------
# match_confidence()
# ---------------------------------------------------------------------------

def test_match_confidence_all_strong_with_frequency_is_strong():
    details = [
        {"evidence_rank": 3, "frequency_pct": 90.0},
        {"evidence_rank": 3, "frequency_pct": 50.0},
    ]
    label, rank = match_confidence(details)
    assert label == "Strong"
    assert rank == 3


def test_match_confidence_all_unspecified_no_frequency_is_limited():
    details = [
        {"evidence_rank": 0, "frequency_pct": None},
        {"evidence_rank": 0, "frequency_pct": None},
    ]
    label, rank = match_confidence(details)
    assert label == "Limited"
    assert rank == 1


def test_match_confidence_empty_list_is_limited_not_an_error():
    label, rank = match_confidence([])
    assert label == "Limited"
    assert rank == 1


def test_match_confidence_mixed_is_moderate():
    # 1 of 2 strong/moderate, 1 of 2 with frequency -> combined ratio 0.5 -> Moderate
    details = [
        {"evidence_rank": 3, "frequency_pct": None},
        {"evidence_rank": 0, "frequency_pct": 20.0},
    ]
    label, rank = match_confidence(details)
    assert label == "Moderate"
    assert rank == 2
