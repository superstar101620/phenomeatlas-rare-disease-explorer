"""
parse_genes.py
---------------
Reads genes_to_disease.txt, the HPO file that links DISEASES to the
GENES known to cause them.

Typical format (tab-separated):

    ncbi_gene_id   gene_symbol   association_type   disease_id   source
    NCBIGene:64170  CARD9        MENDELIAN          OMIM:212050  ftp://...

Key columns we use:
    gene_symbol      -> human-readable gene name, e.g. "FGD1"
    disease_id       -> e.g. "OMIM:305400" or "ORPHA:166024"
    association_type -> MENDELIAN / POLYGENIC / UNKNOWN. This tells you
                         how well-established the gene-disease link is:
                           MENDELIAN -> classic single-gene causal link
                           POLYGENIC -> contributes among multiple genes
                           UNKNOWN   -> link recorded but mechanism/
                                        strength not characterized
                         An earlier version of this project discarded
                         this column entirely. We keep it so the app can
                         show it as evidence about the gene-disease
                         relationship, instead of implying every gene
                         listed is an equally strong causal match.

Like parse_phenotype.py, we detect columns by name instead of assuming
a fixed order/format, since this file's exact columns can vary a bit
between HPO releases.
"""

from io import StringIO
import pandas as pd

from src.config import GENES_TO_DISEASE_PATH


def _find_column(columns, must_contain):
    must_contain = must_contain.lower()
    for col in columns:
        if must_contain in col.lower().replace("_", "").replace("-", ""):
            return col
    return None


def load_genes_to_disease(path=GENES_TO_DISEASE_PATH):
    """
    Parses genes_to_disease.txt and returns (clean_df, stats).

    clean_df columns:
        disease_id | gene_symbol | association_type

    (one row per disease-gene pair; association_type is "UNKNOWN" if the
    source file doesn't have that column at all, never fabricated.)
    """

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    header_idx = None
    for i, line in enumerate(lines):
        cleaned = line.lower().replace("_", "").replace("-", "")
        if "genesymbol" in cleaned or "diseaseid" in cleaned:
            header_idx = i
            break

    if header_idx is None:
        raise ValueError(
            "Could not find the header row in genes_to_disease.txt. "
            "Please check that the file is a real, unmodified HPO gene-to-disease file."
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

    col_gene_symbol = _find_column(columns, "genesymbol")
    col_disease_id = _find_column(columns, "diseaseid")
    col_assoc_type = _find_column(columns, "associationtype")

    if not all([col_gene_symbol, col_disease_id]):
        raise ValueError(
            f"genes_to_disease.txt is missing expected columns. Found columns: {columns}"
        )

    rename_map = {col_gene_symbol: "gene_symbol", col_disease_id: "disease_id"}
    keep_cols = ["disease_id", "gene_symbol"]
    if col_assoc_type:
        rename_map[col_assoc_type] = "association_type"
        keep_cols.append("association_type")

    clean_df = df.rename(columns=rename_map)[keep_cols]

    raw_row_count = len(clean_df)

    # ---- Parsing-integrity check: rows missing an essential identifier ----
    # A malformed/incomplete source row -- no disease_id or no gene_symbol --
    # can't be turned into a usable disease-gene fact. Counted as its own
    # named QA/QC check (separate from the placeholder-symbol and duplicate
    # filters below, which operate on otherwise-valid rows).
    clean_df = clean_df[
        (clean_df["disease_id"] != "") &
        (clean_df["gene_symbol"] != "")
    ]
    missing_identifier_rows_removed = raw_row_count - len(clean_df)

    # NCBI's gene-to-disease mapping uses a literal "-" as a placeholder
    # for "no gene symbol available" (the disease-gene link is recorded by
    # NCBI Gene ID only). That's not a usable gene symbol for a Gene
    # Explorer lookup, so we drop it here -- counted and reported, not
    # silently discarded, per this project's QC transparency standard.
    before_placeholder_filter = len(clean_df)
    clean_df = clean_df[clean_df["gene_symbol"] != "-"]
    placeholder_symbol_rows_removed = before_placeholder_filter - len(clean_df)

    if "association_type" not in clean_df.columns:
        clean_df["association_type"] = "UNKNOWN"
    else:
        clean_df["association_type"] = clean_df["association_type"].replace("", "UNKNOWN")

    before_dedup = len(clean_df)
    # If the same (disease, gene) pair appears more than once with
    # different association_type values, keep the strongest one
    # (MENDELIAN is the most established, then POLYGENIC, then UNKNOWN)
    # instead of an arbitrary row-order choice.
    strength_order = {"MENDELIAN": 2, "POLYGENIC": 1, "UNKNOWN": 0}
    clean_df["_strength"] = clean_df["association_type"].map(strength_order).fillna(0)
    clean_df = (
        clean_df.sort_values("_strength", ascending=False)
        .drop_duplicates(subset=["disease_id", "gene_symbol"], keep="first")
        .drop(columns="_strength")
        .reset_index(drop=True)
    )
    duplicate_rows_removed = before_dedup - len(clean_df)

    stats = {
        "raw_row_count": raw_row_count,
        "missing_identifier_rows_removed": missing_identifier_rows_removed,
        "placeholder_symbol_rows_removed": placeholder_symbol_rows_removed,
        "duplicate_rows_removed": duplicate_rows_removed,
        "clean_row_count": len(clean_df),
    }

    return clean_df, stats


if __name__ == "__main__":
    # Quick manual test: run "python -m src.parse_genes"
    df, stats = load_genes_to_disease()
    print(f"Loaded {len(df)} disease-gene rows for {df['disease_id'].nunique()} diseases.")
    print("Stats:", stats)
    print(df.head())
