"""
build_database.py
------------------
This is the "glue" script. It:

  1. Loads all 4 raw data files using the parsers in this folder
     (which now also clean out invalid rows -- see parse_phenotype.py)
  2. Connects them together using disease IDs (e.g. "OMIM:154700",
     "ORPHA:166024") as the common key
  3. Computes a rarity weight for every symptom (how many diseases share
     it) so the search/ranking algorithm can weigh specific symptoms
     more heavily than common ones
  4. Runs the data-quality report (src/data_quality.py) and stores it
  5. Saves everything into ONE SQLite database file: data/rare_disease.db

WHY THE BUILD IS "ATOMIC" NOW
-------------------------------
This script builds into a separate temporary file
(rare_disease.db.building) and only swaps it into place with
os.replace() once EVERY step has succeeded. If anything fails partway
through, the last known-good database is left completely untouched.

WINDOWS FILE-LOCK SAFETY (WinError 32)
-----------------------------------------
Windows enforces mandatory file locking: a rename/replace fails with
"[WinError 32] The process cannot access the file because it is being
used by another process" if ANY handle -- ours or another program's --
is still open on either file at that instant. Three things make the
swap step safe here:

  1. The cursor AND the connection are explicitly closed in a `finally`
     block (guaranteed even if something above raises), and a
     `gc.collect()` runs immediately after -- on Windows, a lingering
     Python reference to a closed connection object can delay the
     underlying OS handle release by a few milliseconds; gc.collect()
     forces that release before we touch the file again.
  2. We force `PRAGMA journal_mode=DELETE` on the temp database (rather
     than leaving SQLite's default, which can vary by build) so no
     `-wal`/`-shm` sidecar files are ever created for this single-writer
     batch build, and we proactively remove any `-journal`/`-wal`/`-shm`
     sidecars left behind by a previous crashed run before starting.
  3. `_replace_with_retry()` retries the actual swap for a few seconds
     with a short backoff. This is the standard, correct mitigation for
     WinError 32 on a just-written file: Windows Defender's real-time
     scanner and the Search Indexer routinely take a brief (usually
     well under a second) read lock on newly-closed files, especially
     in folders like Downloads. That lock is outside this process's
     control and clears on its own -- retrying past it (rather than
     failing immediately) is exactly what production Windows software
     (pip, VS Code, Git) does in this situation.

HOW TO RUN THIS:
    python -m src.build_database

Run this ONCE after you place your 4 real data files in data/.
Re-run it any time you update those files.
"""

import gc
import math
import os
import sqlite3
import time

from src.config import DB_PATH, MAX_QUALITY_EXAMPLES
from src.parse_hpo import load_hpo_terms, resolve_hpo_id
from src.parse_phenotype import load_phenotype_hpoa
from src.parse_genes import load_genes_to_disease
from src.parse_inheritance import load_inheritance
from src.data_quality import (
    detect_name_inconsistencies,
    detect_cross_source_name_conflicts,
    compute_quality_report,
)


def _remove_sqlite_file_and_sidecars(path):
    """
    Removes `path` plus any SQLite sidecar files that might be sitting
    next to it (-journal from rollback-journal mode, -wal/-shm from WAL
    mode). Safe to call even if none of these exist. A crashed previous
    run (or an older version of this script) can leave these behind, and
    a stale sidecar sitting next to a *new* file of the same name can
    confuse SQLite or hold an extra Windows file handle open.
    """
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = path + suffix
        if os.path.exists(candidate):
            try:
                os.remove(candidate)
            except FileNotFoundError:
                pass  # removed by something else between the check and now -- fine


def _replace_with_retry(src, dst, attempts=10, initial_delay=0.25, max_delay=2.0):
    """
    Windows-safe wrapper around os.replace(). Retries on WinError 32
    (ERROR_SHARING_VIOLATION) with a growing backoff, since that error
    almost always means a THIRD PARTY (antivirus real-time scan, Search
    Indexer, a backup/sync agent) briefly opened the just-written file --
    not that our own code left it open. On Linux/Mac this exception
    essentially never fires for this pattern, so the retry loop is a
    no-op there.
    """
    delay = initial_delay
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            last_error = e
            gc.collect()  # release any lingering Python-held handle before retrying
            if attempt < attempts:
                time.sleep(delay)
                delay = min(delay * 1.5, max_delay)

    raise RuntimeError(
        f"Could not replace '{dst}' with the newly-built database after "
        f"{attempts} attempts over ~{sum(min(initial_delay * (1.5 ** i), max_delay) for i in range(attempts)):.1f}s.\n"
        f"The new database is safely sitting at '{src}' -- your previous "
        f"database (if any) was NOT touched or corrupted.\n\n"
        f"This is almost always caused by another program briefly holding "
        f"the file open right after it was written -- most commonly "
        f"Windows Defender's real-time scanner or the Windows Search "
        f"Indexer, especially for files in Downloads/OneDrive-synced "
        f"folders. To confirm what's holding it, open Resource Monitor "
        f"(resmon.exe) -> CPU tab -> Associated Handles, type "
        f"'rare_disease.db', and search -- whatever shows up is the "
        f"culprit. Waiting a few seconds and clicking the build/rebuild "
        f"button again usually succeeds once that scan finishes.\n\n"
        f"Original error: {last_error}"
    ) from last_error


def build_database():
    start = time.time()
    tmp_path = DB_PATH + ".building"

    print("Step 1/6: Loading hp.obo (HPO ontology terms)...")
    hpo_terms, alt_id_to_main = load_hpo_terms()
    print(f"  -> {len(hpo_terms)} HPO terms loaded.")

    print("Step 2/6: Loading phenotype.hpoa (disease <-> symptom links)...")
    phenotype_df, phenotype_stats = load_phenotype_hpoa()
    print(
        f"  -> {phenotype_stats['clean_row_count']} clean disease-symptom rows kept "
        f"(filtered {phenotype_stats['negative_qualifier_filtered']} negative annotations, "
        f"{phenotype_stats['non_phenotype_aspect_filtered']} non-symptom rows, "
        f"{phenotype_stats['duplicate_rows_removed']} duplicates)."
    )

    print("Step 3/6: Loading genes_to_disease.txt (disease <-> gene links)...")
    genes_df, genes_stats = load_genes_to_disease()
    print(f"  -> {genes_stats['clean_row_count']} disease-gene rows loaded.")

    print("Step 4/6: Loading inheritance.xml (Orphanet inheritance data)...")
    inheritance_map, inheritance_stats = load_inheritance()
    print(f"  -> inheritance info for {len(inheritance_map)} diseases loaded "
          f"(filtered {inheritance_stats['malformed_disorder_rows_removed']} malformed disorder records).")

    print("Step 5/6: Running data-quality checks...")
    same_source_conflicts = detect_name_inconsistencies(phenotype_df, limit=MAX_QUALITY_EXAMPLES)
    cross_source_conflicts = detect_cross_source_name_conflicts(
        phenotype_df, inheritance_map, limit=MAX_QUALITY_EXAMPLES
    )
    quality_report = compute_quality_report(
        hpo_terms,
        alt_id_to_main,
        phenotype_df,
        phenotype_stats,
        genes_df,
        genes_stats,
        inheritance_map,
        same_source_conflicts,
        cross_source_conflicts,
        inheritance_stats=inheritance_stats,
    )
    print(f"  -> {len(quality_report)} QC metrics computed, "
          f"{len(same_source_conflicts)} same-source + {len(cross_source_conflicts)} "
          f"cross-source name conflicts flagged.")

    print("Step 6/6: Building SQLite database (into a temp file, swapped in atomically)...")

    # Clean up anything left behind by a previous crashed/killed build --
    # both the temp file itself and any rollback-journal/WAL sidecars.
    _remove_sqlite_file_and_sidecars(tmp_path)

    from src.evidence import evidence_tier, resolve_frequency

    conn = None
    cur = None
    try:
        conn = sqlite3.connect(tmp_path)
        # Force rollback-journal mode (not WAL) so this single-writer batch
        # build never creates -wal/-shm sidecar files that could outlive
        # conn.close() and interfere with the rename below.
        conn.execute("PRAGMA journal_mode=DELETE;")
        cur = conn.cursor()

        cur.executescript("""
            CREATE TABLE diseases (
                disease_id      TEXT PRIMARY KEY,
                disease_name    TEXT,
                inheritance     TEXT,   -- comma-separated, e.g. "Autosomal recessive"
                inheritance_source TEXT, -- "Orphanet" or "" if unavailable
                symptom_count   INTEGER,
                gene_count      INTEGER,
                name_conflict   INTEGER DEFAULT 0  -- 1 if flagged by data_quality checks
            );

            CREATE TABLE disease_phenotype (
                disease_id      TEXT,
                hpo_id          TEXT,
                hpo_name        TEXT,
                evidence_code   TEXT,
                evidence_tier   TEXT,
                evidence_rank   INTEGER,
                frequency_pct   REAL,
                frequency_label TEXT
            );

            CREATE TABLE disease_gene (
                disease_id       TEXT,
                gene_symbol       TEXT,
                association_type  TEXT
            );

            CREATE TABLE symptom_stats (
                hpo_id         TEXT PRIMARY KEY,
                hpo_name       TEXT,
                disease_count  INTEGER,   -- how many diseases have this symptom
                rarity_weight  REAL       -- IDF-style specificity weight, see below
            );

            CREATE TABLE symptom_synonyms (
                hpo_id       TEXT,   -- the CURRENT (resolved) HPO id this synonym refers to
                hpo_name     TEXT,   -- that term's real, current HPO name (what search should surface)
                synonym      TEXT    -- an alternate lay/clinical term for it, verbatim from hp.obo
            );

            CREATE TABLE data_quality_report (
                category  TEXT,
                metric    TEXT,
                value     TEXT
            );

            CREATE TABLE name_conflicts (
                conflict_type   TEXT,   -- "same_source" or "cross_source"
                disease_id      TEXT,
                detail          TEXT
            );

            CREATE TABLE build_meta (
                key    TEXT PRIMARY KEY,
                value  TEXT
            );
        """)

        # ---- diseases table ----
        disease_names = (
            phenotype_df[["disease_id", "disease_name"]]
            .drop_duplicates(subset="disease_id")
            .set_index("disease_id")["disease_name"]
            .to_dict()
        )
        symptom_counts = phenotype_df.groupby("disease_id")["hpo_id"].nunique().to_dict()
        gene_counts = genes_df.groupby("disease_id")["gene_symbol"].nunique().to_dict()
        conflict_ids = {c["disease_id"] for c in same_source_conflicts} | {
            c["disease_id"] for c in cross_source_conflicts
        }

        disease_rows = []
        for disease_id, disease_name in disease_names.items():
            inheritance_info = inheritance_map.get(disease_id)
            if inheritance_info and inheritance_info["inheritance"]:
                inheritance_str = ", ".join(inheritance_info["inheritance"])
                inheritance_source = "Orphanet"
            else:
                inheritance_str = ""
                inheritance_source = ""
            disease_rows.append((
                disease_id,
                disease_name,
                inheritance_str,
                inheritance_source,
                symptom_counts.get(disease_id, 0),
                gene_counts.get(disease_id, 0),
                1 if disease_id in conflict_ids else 0,
            ))

        cur.executemany(
            "INSERT INTO diseases (disease_id, disease_name, inheritance, inheritance_source, "
            "symptom_count, gene_count, name_conflict) VALUES (?, ?, ?, ?, ?, ?, ?)",
            disease_rows,
        )

        # ---- disease_phenotype table (with evidence + frequency resolved) ----
        phenotype_rows = []
        for row in phenotype_df.itertuples(index=False):
            hpo_id = row.hpo_id
            resolved_id = resolve_hpo_id(hpo_id, hpo_terms, alt_id_to_main)
            if resolved_id and resolved_id in hpo_terms:
                hpo_name = hpo_terms[resolved_id]["name"]
            else:
                resolved_id = hpo_id
                hpo_name = hpo_id  # fallback: show the raw code if name is unknown

            tier_label, tier_rank, _ = evidence_tier(getattr(row, "evidence_code", ""))
            freq_pct, freq_label = resolve_frequency(getattr(row, "frequency_raw", ""), hpo_terms)

            phenotype_rows.append((
                row.disease_id, resolved_id, hpo_name,
                getattr(row, "evidence_code", "") or "",
                tier_label, tier_rank,
                freq_pct, freq_label,
            ))

        cur.executemany(
            "INSERT INTO disease_phenotype (disease_id, hpo_id, hpo_name, evidence_code, "
            "evidence_tier, evidence_rank, frequency_pct, frequency_label) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            phenotype_rows,
        )

        # ---- disease_gene table ----
        gene_rows = list(
            genes_df[["disease_id", "gene_symbol", "association_type"]]
            .itertuples(index=False, name=None)
        )
        cur.executemany(
            "INSERT INTO disease_gene (disease_id, gene_symbol, association_type) VALUES (?, ?, ?)",
            gene_rows,
        )

        # ---- symptom_stats table: rarity weighting for ranking ----
        # Standard information-retrieval-style specificity weighting (an IDF,
        # "inverse document frequency", formula) applied to symptoms instead
        # of documents/words: a symptom shared by almost every disease
        # (e.g. very generic findings) gets a LOW weight, while a symptom
        # only a handful of diseases have gets a HIGH weight. This is the
        # same family of technique used by real phenotype-matching research
        # tools (e.g. Phenomizer's information-content scoring) in a
        # simplified, fully transparent form.
        #
        # IMPORTANT: this groups by the RESOLVED (canonical) HPO id, not the
        # raw id straight from phenotype.hpoa. A retired/alternate id and its
        # current replacement can both appear as raw ids across different
        # disease records for what is really the SAME symptom -- grouping by
        # raw id first (and inserting one row per raw id into symptom_stats,
        # keyed by resolved id) would let a later raw-id group silently
        # overwrite an earlier one via INSERT OR REPLACE, undercounting
        # disease_count and skewing rarity_weight for that symptom. Resolving
        # BEFORE grouping guarantees every raw id that means the same real
        # symptom is counted together, exactly once, with no overwrite risk.
        total_diseases = len(disease_names)
        resolved_hpo_ids = phenotype_df["hpo_id"].map(
            lambda raw_id: resolve_hpo_id(raw_id, hpo_terms, alt_id_to_main) or raw_id
        )
        hpo_disease_counts = (
            phenotype_df.assign(resolved_hpo_id=resolved_hpo_ids)
            .groupby("resolved_hpo_id")["disease_id"].nunique()
        )
        symptom_rows = []
        for resolved_id, count in hpo_disease_counts.items():
            hpo_name = hpo_terms.get(resolved_id, {}).get("name", resolved_id)
            rarity_weight = math.log((total_diseases + 1) / (count + 1)) + 1
            symptom_rows.append((resolved_id, hpo_name, int(count), round(rarity_weight, 4)))

        cur.executemany(
            "INSERT INTO symptom_stats (hpo_id, hpo_name, disease_count, rarity_weight) "
            "VALUES (?, ?, ?, ?)",
            symptom_rows,
        )

        # ---- symptom_synonyms table: real hp.obo synonyms, for search only ----
        # hp.obo ships "synonym:" lines for many terms (e.g. "Deafness" as a
        # synonym of the current term "Hearing impairment"). These are
        # parsed by parse_hpo.py but were previously discarded after
        # building the ontology dict. We persist them here -- scoped to
        # only the HPO terms that actually appear as a symptom in this
        # database (the same set symptom_stats covers) -- so the Explore
        # search box can match a lay/alternate term and transparently show
        # which real HPO term it resolved to. No synonym is invented: every
        # row here is copied verbatim from hp.obo.
        synonym_rows = []
        for resolved_id in hpo_disease_counts.index:
            term = hpo_terms.get(resolved_id)
            if not term:
                continue
            hpo_name = term["name"]
            for syn in term.get("synonyms", []):
                if syn and syn.strip() and syn.strip().lower() != hpo_name.strip().lower():
                    synonym_rows.append((resolved_id, hpo_name, syn.strip()))

        cur.executemany(
            "INSERT INTO symptom_synonyms (hpo_id, hpo_name, synonym) VALUES (?, ?, ?)",
            synonym_rows,
        )

        # ---- data_quality_report table ----
        cur.executemany(
            "INSERT INTO data_quality_report (category, metric, value) VALUES (?, ?, ?)",
            [(r["category"], r["metric"], r["value"]) for r in quality_report],
        )

        # ---- name_conflicts table ----
        conflict_rows = []
        for c in same_source_conflicts:
            conflict_rows.append(("same_source", c["disease_id"], " | ".join(c["names"])))
        for c in cross_source_conflicts:
            conflict_rows.append((
                "cross_source", c["disease_id"],
                f"phenotype.hpoa: \"{c['phenotype_hpoa_name']}\" vs. "
                f"inheritance.xml: \"{c['inheritance_xml_name']}\"",
            ))
        cur.executemany(
            "INSERT INTO name_conflicts (conflict_type, disease_id, detail) VALUES (?, ?, ?)",
            conflict_rows,
        )

        # ---- build_meta table ----
        cur.executemany(
            "INSERT INTO build_meta (key, value) VALUES (?, ?)",
            [
                ("built_at_utc", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
                ("phenotype_hpoa_version", phenotype_stats.get("source_version") or "unknown"),
                ("total_diseases", str(total_diseases)),
            ],
        )

        # ---- Indexes ----
        cur.executescript("""
            CREATE INDEX idx_phenotype_disease ON disease_phenotype(disease_id);
            CREATE INDEX idx_phenotype_hpo_name ON disease_phenotype(hpo_name);
            CREATE INDEX idx_gene_disease ON disease_gene(disease_id);
            CREATE INDEX idx_gene_symbol ON disease_gene(gene_symbol);
            CREATE INDEX idx_symptom_stats_name ON symptom_stats(hpo_name);
            CREATE INDEX idx_synonym_text ON symptom_synonyms(synonym);
        """)

        conn.commit()
    finally:
        # Guaranteed cursor + connection close, even if something above
        # raised -- this is what actually releases the Windows file
        # handle. Closing the cursor first matters: a Cursor object still
        # holding a reference to the last executed statement can delay
        # sqlite3_close_v2()'s effect on some Windows/Python combinations.
        if cur is not None:
            cur.close()
        if conn is not None:
            conn.close()

    # Drop all references and force CPython to release them NOW, not
    # whenever the garbage collector next happens to run. On Windows,
    # this is the difference between the rename below succeeding
    # immediately vs. hitting a self-inflicted WinError 32.
    del cur, conn
    gc.collect()

    # Remove any sidecar files left next to the temp DB before the swap
    # (should be none, since journal_mode=DELETE + a clean commit already
    # removes them -- this is a defensive no-op in the normal case).
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = tmp_path + suffix
        if os.path.exists(sidecar):
            os.remove(sidecar)

    # Atomic swap: only now does the new database become "the" database.
    # Retries past transient Windows file locks (see module docstring).
    _replace_with_retry(tmp_path, DB_PATH)

    elapsed = time.time() - start
    print(f"\nDone! Database saved to: {DB_PATH}")
    print(
        f"({len(disease_rows)} diseases, {len(phenotype_rows)} symptom links, "
        f"{len(gene_rows)} gene links, {len(symptom_rows)} scored symptoms, "
        f"{len(synonym_rows)} symptom synonyms) in {elapsed:.1f} seconds."
    )


if __name__ == "__main__":
    build_database()
