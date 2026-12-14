"""
tests/test_data_quality.py
----------------------------
Unit tests for src/data_quality.py against small, fully synthetic
datasets (not the real 35MB source files) so these run fast and
deterministically, while still exercising the exact same code path
build_database.py uses on the real data.
"""

import pandas as pd

from src.data_quality import (
    detect_name_inconsistencies,
    detect_cross_source_name_conflicts,
    compute_quality_report,
)


def _phenotype_df():
    return pd.DataFrame([
        {"disease_id": "OMIM:1", "disease_name": "Disease One", "hpo_id": "HP:0001", "evidence_code": "PCS", "frequency_raw": "5/10"},
        {"disease_id": "OMIM:1", "disease_name": "Disease One", "hpo_id": "HP:0002", "evidence_code": "TAS", "frequency_raw": ""},
        # A same-source name inconsistency: same disease_id, different spelling
        {"disease_id": "OMIM:2", "disease_name": "Disease Two", "hpo_id": "HP:0001", "evidence_code": "IEA", "frequency_raw": ""},
        {"disease_id": "OMIM:2", "disease_name": "Disease Two (alt spelling)", "hpo_id": "HP:0003", "evidence_code": "", "frequency_raw": ""},
        # A row whose hpo_id will NOT resolve to any known term (invalid HPO reference)
        {"disease_id": "ORPHA:9", "disease_name": "Disease Nine", "hpo_id": "HP:9999", "evidence_code": "PCS", "frequency_raw": ""},
    ])


def _genes_df():
    return pd.DataFrame([
        {"disease_id": "OMIM:1", "gene_symbol": "GENE1", "association_type": "MENDELIAN"},
        # Orphan: a gene record for a disease with no phenotype/symptom data at all
        {"disease_id": "OMIM:999", "gene_symbol": "GENE9", "association_type": "UNKNOWN"},
    ])


def _hpo_terms():
    return {
        "HP:0001": {"name": "Seizure", "synonyms": ["Fits"], "alt_ids": []},
        "HP:0002": {"name": "Hearing impairment", "synonyms": ["Deafness"], "alt_ids": []},
        "HP:0003": {"name": "Short stature", "synonyms": [], "alt_ids": []},
        # NOTE: no HP:9999 -- deliberately absent, so that id is "invalid"
    }


def _inheritance_map():
    return {
        "OMIM:2": {"name": "Disease Two - Orphanet name", "inheritance": ["Autosomal recessive"]},
        # Orphan: inheritance data for a disease with no phenotype/symptom data at all
        "ORPHA:777": {"name": "Some other disease", "inheritance": ["X-linked recessive"]},
    }


# ---------------------------------------------------------------------------
# detect_name_inconsistencies / detect_cross_source_name_conflicts
# ---------------------------------------------------------------------------

def test_detect_name_inconsistencies_finds_same_source_spelling_variants():
    result = detect_name_inconsistencies(_phenotype_df())
    ids = {r["disease_id"] for r in result}
    assert "OMIM:2" in ids
    assert "OMIM:1" not in ids  # only one spelling for OMIM:1


def test_detect_cross_source_name_conflicts_finds_mismatched_names():
    result = detect_cross_source_name_conflicts(_phenotype_df(), _inheritance_map())
    ids = {r["disease_id"] for r in result}
    assert "OMIM:2" in ids  # "Disease Two" vs "Disease Two - Orphanet name"


# ---------------------------------------------------------------------------
# compute_quality_report -- the QA/QC checks
# ---------------------------------------------------------------------------

def _report_dict():
    phenotype_df = _phenotype_df()
    genes_df = _genes_df()
    hpo_terms = _hpo_terms()
    inheritance_map = _inheritance_map()

    phenotype_stats = {
        "source_version": "test-version",
        "raw_row_count": 6,
        "missing_identifier_rows_removed": 1,
        "negative_qualifier_filtered": 0,
        "non_phenotype_aspect_filtered": 0,
        "duplicate_rows_removed": 0,
        "clean_row_count": len(phenotype_df),
    }
    genes_stats = {
        "raw_row_count": 3,
        "missing_identifier_rows_removed": 1,
        "placeholder_symbol_rows_removed": 0,
        "duplicate_rows_removed": 0,
        "clean_row_count": len(genes_df),
    }
    inheritance_stats = {"disorder_blocks_seen": 3, "malformed_disorder_rows_removed": 1}

    same_source = detect_name_inconsistencies(phenotype_df)
    cross_source = detect_cross_source_name_conflicts(phenotype_df, inheritance_map)

    rows = compute_quality_report(
        hpo_terms, {}, phenotype_df, phenotype_stats, genes_df, genes_stats,
        inheritance_map, same_source, cross_source, inheritance_stats=inheritance_stats,
    )
    report = {}
    for r in rows:
        report.setdefault(r["category"], {})[r["metric"]] = r["value"]
    return report


def test_compute_quality_report_flags_invalid_hpo_id():
    report = _report_dict()
    # HP:9999 appears in 1 row and isn't in hpo_terms -> flagged, not silently dropped
    assert report["integrity"]["phenotype_rows_with_unresolvable_hpo_id"] == "1"
    assert report["integrity"]["distinct_unresolvable_hpo_ids"] == "1"


def test_compute_quality_report_flags_missing_identifiers():
    report = _report_dict()
    assert report["integrity"]["phenotype_rows_missing_identifiers_removed"] == "1"
    assert report["integrity"]["gene_rows_missing_identifiers_removed"] == "1"


def test_compute_quality_report_flags_orphan_records():
    report = _report_dict()
    # OMIM:999 has a gene record but no phenotype/symptom row at all
    assert report["integrity"]["gene_records_orphaned_from_phenotype_data"] == "1"
    # ORPHA:777 has an inheritance record but no phenotype/symptom row at all
    assert report["integrity"]["inheritance_records_orphaned_from_phenotype_data"] == "1"


def test_compute_quality_report_flags_malformed_records():
    report = _report_dict()
    assert report["integrity"]["malformed_inheritance_disorder_rows_removed"] == "1"


def test_compute_quality_report_coverage_counts_are_real_not_hardcoded():
    report = _report_dict()
    assert report["coverage"]["total_diseases"] == "3"  # OMIM:1, OMIM:2, ORPHA:9
    assert report["coverage"]["total_symptom_links"] == "5"


def test_compute_quality_report_never_hides_a_zero_result():
    # If a check found zero problems, the metric must still be present (as "0"),
    # not omitted -- verified by checking the key exists even though this
    # synthetic dataset has zero raw duplicate rows.
    report = _report_dict()
    assert "phenotype_duplicate_rows_removed" in report["cleaning"]
    assert report["cleaning"]["phenotype_duplicate_rows_removed"] == "0"
