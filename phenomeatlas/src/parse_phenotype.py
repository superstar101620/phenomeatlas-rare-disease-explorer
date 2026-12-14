"""
parse_phenotype.py
-------------------
Reads phenotype.hpoa, the official HPO annotation file that links
DISEASES to the SYMPTOMS (HPO terms) they cause.

File format (tab-separated). It starts with several comment lines
beginning with "#" (metadata like version/date), followed by a header
row, followed by the actual data rows. The real header (2026 HPO
release) is:

    database_id  disease_name  qualifier  hpo_id  reference  evidence
    onset  frequency  sex  modifier  aspect  biocuration

Key columns we use:
    database_id -> the disease ID, like "OMIM:154700" or "ORPHA:166024"
    disease_name -> human-readable disease name
    hpo_id      -> the symptom (HPO term) linked to that disease
    qualifier   -> "" (present) or "NOT" (this symptom is explicitly
                   ABSENT in this disease -- see below, this matters a lot)
    evidence    -> PCS / TAS / IEA annotation confidence code
    frequency   -> how often the symptom occurs in affected patients
    aspect      -> "P" (phenotypic abnormality), or "I" / "C" / "M" / "H"
                   for inheritance / clinical-course / modifier / history
                   annotations that live in the SAME file but are NOT
                   symptoms at all.

WHY THIS VERSION IS DIFFERENT FROM A NAIVE PARSE
--------------------------------------------------
An earlier version of this project loaded every row in this file as if
it were a "disease has symptom X" fact. Two real correctness bugs came
from that:

1. Rows where qualifier == "NOT" mean the disease's symptom list was
   explicitly checked and this symptom was NOT observed. Counting those
   as a "match" when a user reports that symptom is backwards -- it
   would make an unrelated disease look like it matches. We filter
   these out (727 of 285,598 rows in the 2026-06 HPO release -- about
   0.25%, but affecting 352 distinct diseases).

2. Rows where aspect != "P" are not symptoms at all -- "P" rows are
   phenotypic abnormalities; "I" rows are inheritance-pattern
   annotations, "C" is clinical course, "M"/"H" are modifiers/history.
   Without filtering by aspect, things like inheritance-pattern HPO
   terms show up in the symptom search box as if a user could "have"
   them as a symptom. We keep only aspect == "P" rows for the symptom
   table (17,816 non-"P" rows filtered out in the 2026-06 release,
   ~6.2% of the file).

Both filtered counts are returned alongside the cleaned data so
build_database.py can log them into the data-quality report -- this is
a real, auditable data-cleaning step, not a cosmetic one.
"""

from io import StringIO
import pandas as pd

from src.config import PHENOTYPE_HPOA_PATH


def _find_column(columns, must_contain):
    """
    Finds the real column name in `columns` that contains `must_contain`
    (case-insensitive). Returns None if not found.
    """
    must_contain = must_contain.lower()
    for col in columns:
        if must_contain in col.lower().replace("_", "").replace("-", ""):
            return col
    return None


def read_file_version(path=PHENOTYPE_HPOA_PATH):
    """
    Reads the "#version: YYYY-MM-DD" comment line HPO stamps at the top
    of every phenotype.hpoa release, for data provenance / QC reporting.
    Returns None if not found (e.g. an older or hand-edited file).
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(10):
                line = f.readline()
                if not line:
                    break
                if line.lower().startswith("#version:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        return None
    return None


def load_phenotype_hpoa(path=PHENOTYPE_HPOA_PATH):
    """
    Parses phenotype.hpoa and returns (clean_df, stats):

    clean_df columns:
        disease_id | disease_name | hpo_id | evidence_code | frequency_raw

    Only rows with aspect == "P" (real phenotypic symptoms) AND
    qualifier != "NOT" (symptom actually present, not explicitly
    excluded) are included -- see module docstring for why.

    stats: dict with counts of what was filtered, for the data-quality
    report (raw_row_count, negative_qualifier_filtered,
    non_phenotype_aspect_filtered, duplicate_rows_removed,
    clean_row_count).
    """

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    # Step 1: find the header row. It's the first line that mentions
    # "DatabaseID" (works whether or not it starts with "#").
    header_idx = None
    for i, line in enumerate(lines):
        if "databaseid" in line.lower().replace("_", "").replace("-", ""):
            header_idx = i
            break

    if header_idx is None:
        raise ValueError(
            "Could not find the header row in phenotype.hpoa. "
            "Please check that the file is a real, unmodified HPO annotation file."
        )

    header_line = lines[header_idx].lstrip("#").strip()
    columns = header_line.split("\t")

    data_str = "".join(lines[header_idx + 1:])
    df = pd.read_csv(
        StringIO(data_str),
        sep="\t",
        names=columns,
        dtype=str,
        keep_default_na=False,
        engine="python",
    )

    col_disease_id = _find_column(columns, "databaseid")
    col_disease_name = _find_column(columns, "diseasename")
    col_hpo_id = _find_column(columns, "hpoid")
    col_qualifier = _find_column(columns, "qualifier")
    col_evidence = _find_column(columns, "evidence")
    col_frequency = _find_column(columns, "frequency")
    col_aspect = _find_column(columns, "aspect")

    if not all([col_disease_id, col_disease_name, col_hpo_id]):
        raise ValueError(
            f"phenotype.hpoa is missing expected columns. Found columns: {columns}"
        )

    raw_row_count = len(df)

    # ---- Parsing-integrity check: rows missing an essential identifier ----
    # A row with no disease_id or no hpo_id isn't a usable disease-symptom
    # fact at all (there's nothing to key it on) -- this is separate from
    # the two content-based filters below (negative qualifier, non-symptom
    # aspect), which operate on otherwise-valid rows. Counted here, before
    # any other filtering, so the Data Quality dashboard can report it as
    # its own named QA/QC check rather than folding it into "cleaning."
    _pre_identifier_filter = len(df)

    rename_map = {
        col_disease_id: "disease_id",
        col_disease_name: "disease_name",
        col_hpo_id: "hpo_id",
    }
    keep_cols = ["disease_id", "disease_name", "hpo_id"]

    if col_qualifier:
        rename_map[col_qualifier] = "qualifier"
        keep_cols.append("qualifier")
    if col_evidence:
        rename_map[col_evidence] = "evidence_code"
        keep_cols.append("evidence_code")
    if col_frequency:
        rename_map[col_frequency] = "frequency_raw"
        keep_cols.append("frequency_raw")
    if col_aspect:
        rename_map[col_aspect] = "aspect"
        keep_cols.append("aspect")

    df = df.rename(columns=rename_map)[keep_cols]

    # Drop rows missing essential identifiers
    df = df[(df["disease_id"] != "") & (df["hpo_id"] != "")]
    missing_identifier_rows_removed = _pre_identifier_filter - len(df)

    # ---- Filter 1: drop explicitly-negative annotations ----
    negative_filtered = 0
    if "qualifier" in df.columns:
        is_negative = df["qualifier"].str.upper() == "NOT"
        negative_filtered = int(is_negative.sum())
        df = df[~is_negative]

    # ---- Filter 2: keep only real phenotypic-abnormality rows ----
    non_phenotype_filtered = 0
    if "aspect" in df.columns:
        is_non_phenotype = df["aspect"] != "P"
        non_phenotype_filtered = int(is_non_phenotype.sum())
        df = df[~is_non_phenotype]

    # ---- Dedupe (same disease + same symptom reported twice) ----
    before_dedup = len(df)
    dedup_cols = ["disease_id", "hpo_id"]
    df = df.drop_duplicates(subset=dedup_cols)
    duplicate_rows_removed = before_dedup - len(df)

    keep_final = ["disease_id", "disease_name", "hpo_id"]
    if "evidence_code" in df.columns:
        keep_final.append("evidence_code")
    else:
        df["evidence_code"] = ""
        keep_final.append("evidence_code")
    if "frequency_raw" in df.columns:
        keep_final.append("frequency_raw")
    else:
        df["frequency_raw"] = ""
        keep_final.append("frequency_raw")

    clean_df = df[keep_final].reset_index(drop=True)

    stats = {
        "raw_row_count": raw_row_count,
        "missing_identifier_rows_removed": missing_identifier_rows_removed,
        "negative_qualifier_filtered": negative_filtered,
        "non_phenotype_aspect_filtered": non_phenotype_filtered,
        "duplicate_rows_removed": duplicate_rows_removed,
        "clean_row_count": len(clean_df),
        "source_version": read_file_version(path),
    }

    return clean_df, stats


if __name__ == "__main__":
    # Quick manual test: run "python -m src.parse_phenotype"
    df, stats = load_phenotype_hpoa()
    print(f"Loaded {len(df)} clean disease-symptom rows for {df['disease_id'].nunique()} diseases.")
    print("Stats:", stats)
    print(df.head())
