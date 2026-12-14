"""
evidence.py
-----------
Shared, documented logic for turning the raw annotation-quality columns
that ship inside phenotype.hpoa (Evidence, Frequency) and
genes_to_disease.txt (association_type) into something a human can read
and a ranking algorithm can weigh.

Nothing here is invented. Every mapping below is the standard vocabulary
published by the Human Phenotype Ontology project / GO-style evidence
codes used across biomedical annotation files:

EVIDENCE CODES (phenotype.hpoa "Evidence" column)
--------------------------------------------------
    PCS  Published Clinical Study   -- traceable to a specific published
                                       clinical case study / cohort paper.
                                       The strongest evidence category here.
    TAS  Traceable Author Statement -- a curator/author assertion that is
                                       traceable to a cited source, but not
                                       a dedicated clinical study.
    IEA  Inferred from Electronic
         Annotation                 -- generated automatically (e.g. from
                                       OMIM's clinical synopsis) without a
                                       manual curator review. Weakest tier.

This strong > moderate > limited ordering mirrors how these same codes
(PCS/TAS/IEA) are described in the official HPO annotation documentation
and is the same convention used for evidence codes in Gene Ontology (GO)
annotations, where IEA is explicitly the lowest-confidence, "not manually
reviewed" tier.

FREQUENCY VOCABULARY (phenotype.hpoa "Frequency" column)
----------------------------------------------------------
Frequency values in phenotype.hpoa are one of two things:
  1. An exact patient ratio reported in the source study, e.g. "7/13"
     (7 of 13 patients in that study had the symptom).
  2. One of HPO's own controlled "Frequency" ontology terms (these are
     themselves rows inside hp.obo, under the HP:0040279 sub-hierarchy):

        HP:0040280  Obligate      100%
        HP:0040281  Very frequent 80-99%
        HP:0040282  Frequent      30-79%
        HP:0040283  Occasional    5-29%
        HP:0040284  Very rare     1-4%
        HP:0040285  Excluded      0%  (symptom explicitly NOT seen)

We resolve case (2) by looking the HPO ID up in the hp.obo term
dictionary that's already loaded for symptom names -- no separate lookup
table is invented, we reuse the same ontology file, since the frequency
terms live in the same file as the symptom terms.
"""

import re

# (tier_label, tier_rank, description) -- rank used for sorting/weighting,
# higher = stronger evidence.
EVIDENCE_TIERS = {
    "PCS": ("Strong", 3, "Published clinical study"),
    "TAS": ("Moderate", 2, "Traceable author statement"),
    "IEA": ("Limited", 1, "Automated / electronic inference"),
}
DEFAULT_EVIDENCE = ("Unspecified", 0, "No evidence code recorded")

# Approximate midpoint percentage for each HPO frequency ontology term,
# used ONLY as a numeric weight for ranking -- never shown to the user as
# a fabricated precise number. The user-facing label always uses the
# official HPO term name (e.g. "Very frequent (80-99%)"), taken from
# hp.obo itself.
_FREQUENCY_TERM_MIDPOINT = {
    "HP:0040280": 100.0,   # Obligate (100%)
    "HP:0040281": 90.0,    # Very frequent (80-99%)
    "HP:0040282": 55.0,    # Frequent (30-79%)
    "HP:0040283": 17.0,    # Occasional (5-29%)
    "HP:0040284": 2.5,     # Very rare (1-4%)
    "HP:0040285": 0.0,     # Excluded (0%)
}

_FRACTION_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
_PERCENT_RE = re.compile(r"^\s*([\d.]+)\s*%\s*$")


def evidence_tier(evidence_code):
    """
    Given a raw Evidence code (e.g. "PCS", "TAS", "IEA", or ""), returns
    (tier_label, tier_rank, description). Unknown/blank codes are labeled
    "Unspecified" rather than silently guessed at.
    """
    if not evidence_code:
        return DEFAULT_EVIDENCE
    return EVIDENCE_TIERS.get(evidence_code.strip().upper(), DEFAULT_EVIDENCE)


def resolve_frequency(frequency_raw, hpo_terms):
    """
    Normalizes a raw phenotype.hpoa Frequency value into:
        (frequency_pct, frequency_label)

    frequency_pct   : float 0-100 (approximate, for ranking/weighting) or
                       None if we can't determine one.
    frequency_label : human-readable string for display, or
                       "Not specified in source data" if empty.

    Handles all 3 real formats found in the data: HPO frequency term IDs,
    "n/m" patient ratios, and empty values. Never fabricates a number --
    if the source is blank, we say so plainly.
    """
    if not frequency_raw:
        return None, "Not specified in source data"

    raw = frequency_raw.strip()

    # Case 1: HPO frequency ontology term, e.g. "HP:0040281"
    if raw in _FREQUENCY_TERM_MIDPOINT:
        pct = _FREQUENCY_TERM_MIDPOINT[raw]
        term_name = None
        if hpo_terms and raw in hpo_terms:
            term_name = hpo_terms[raw]["name"]
        label = term_name if term_name else raw
        return pct, label

    # Case 2: "n/m" patient ratio reported directly in a study
    frac_match = _FRACTION_RE.match(raw)
    if frac_match:
        n, m = int(frac_match.group(1)), int(frac_match.group(2))
        if m > 0:
            pct = round((n / m) * 100, 1)
            return pct, f"Reported in {n} of {m} patients in source study ({pct:.0f}%)"

    # Case 3: an explicit percentage string, e.g. "50%"
    pct_match = _PERCENT_RE.match(raw)
    if pct_match:
        pct = float(pct_match.group(1))
        return pct, f"{pct:.0f}% of patients (source study)"

    # Unknown format -- show the raw value rather than hide it
    return None, raw


def match_confidence(matched_symptom_details):
    """
    Given the list of per-symptom detail dicts for a disease match (each
    with an "evidence_rank" and "frequency_pct" key, see matcher.py),
    returns a confidence tier describing how well-EVIDENCED (not how
    diagnostically certain) this match is, based on:
      - what fraction of matched symptoms carry Strong/Moderate evidence
      - what fraction have a known frequency value

    This is a transparency signal about DATA QUALITY for this specific
    match, not a clinical probability. It is surfaced to the user with
    that exact framing in the UI.

    Returns (tier_label, tier_rank) where tier_rank is 3/2/1.
    """
    if not matched_symptom_details:
        return "Limited", 1

    n = len(matched_symptom_details)
    strong_or_moderate = sum(
        1 for s in matched_symptom_details if s["evidence_rank"] >= 2
    )
    has_frequency = sum(
        1 for s in matched_symptom_details if s["frequency_pct"] is not None
    )

    evidence_ratio = strong_or_moderate / n
    frequency_ratio = has_frequency / n

    combined = (evidence_ratio + frequency_ratio) / 2

    if combined >= 0.66:
        return "Strong", 3
    elif combined >= 0.33:
        return "Moderate", 2
    else:
        return "Limited", 1
