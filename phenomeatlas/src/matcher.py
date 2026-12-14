"""
matcher.py
----------
The "search engine" of the app. Given one or more symptoms (HPO term
names) chosen by the user, it finds and ranks the diseases that best
match those symptoms, and builds a structured, transparent explanation
of WHY each disease was ranked where it was.

RANKING LOGIC
-------------
For each candidate disease:

    matched_count       = number of user symptoms that also appear in
                           that disease's (cleaned) symptom list
    coverage_score       = matched_count / total_user_symptoms
        -> "what fraction of what the user described does this
            disease explain?"
    specificity_score    = matched_count / total_disease_symptoms
        -> "how much of this disease's whole symptom profile did the
            user match?" (helps tightly-matching diseases outrank
            vague ones with huge symptom lists)
    weighted_score        = sum of rarity_weight for each matched symptom
        -> a symptom shared by thousands of diseases (e.g. very generic
            findings) contributes little; a symptom only a handful of
            diseases have contributes a lot. This is a simplified
            information-content / IDF-style weighting (see
            build_database.py for the exact formula and rationale) --
            the same family of technique real phenotype-matching tools
            use, in a transparent, explainable form.

Results are ranked by weighted_score first (the specificity-aware
score), then matched_count, then coverage_score as tie-breakers.

WHAT'S NEW VS. THE FIRST VERSION
-----------------------------------
- Matches are now weighted by symptom rarity instead of being counted
  equally.
- Every matched symptom carries its real evidence tier (Strong/
  Moderate/Limited, from the HPO Evidence code) and frequency-in-disease
  (from the HPO Frequency field) -- both were previously parsed and then
  thrown away.
- A "why_matched" structure is returned per disease: which symptoms
  matched (with their evidence/frequency), a sample of the disease's
  OTHER known symptoms the user didn't report, and a plain-language
  confidence label describing how well-EVIDENCED (not how diagnostically
  certain) the match is.
- Genes now carry their association_type (MENDELIAN/POLYGENIC/UNKNOWN).
"""

import sqlite3
from contextlib import contextmanager

from src.config import DB_PATH, UNMATCHED_SYMPTOM_SAMPLE_SIZE
from src.evidence import match_confidence


def get_connection():
    """
    Opens a connection to our prebuilt SQLite database. Kept for
    backwards compatibility / ad-hoc scripts (e.g. `python -m src.matcher`);
    every function in this module uses `_connection()` below instead,
    which guarantees the connection is closed even if a query raises.
    """
    return sqlite3.connect(DB_PATH)


@contextmanager
def _connection():
    """
    Context manager that guarantees the connection is closed on the way
    out -- including when an exception is raised mid-query.

    Why this matters: a bare `conn = sqlite3.connect(...)` followed by a
    manual `conn.close()` at the end of a function leaks the connection
    (and its underlying OS file handle) if ANYTHING between those two
    lines raises. On Windows, an open handle to rare_disease.db held by
    a leaked connection is enough to make every later database rebuild
    fail with "[WinError 32] The process cannot access the file because
    it is being used by another process" -- deterministically, for the
    rest of that Streamlit server process's lifetime. Wrapping every
    connection in this context manager makes that class of bug
    structurally impossible: `finally` runs no matter what.
    """
    conn = sqlite3.connect(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


def get_all_symptom_names(limit=None):
    """
    Returns a sorted list of every unique, real (aspect=P, non-negated)
    symptom name in the database. Used to populate the search box.
    """
    with _connection() as conn:
        cur = conn.cursor()
        query = "SELECT DISTINCT hpo_name FROM disease_phenotype ORDER BY hpo_name"
        if limit:
            query += f" LIMIT {int(limit)}"
        cur.execute(query)
        return [row[0] for row in cur.fetchall()]


def get_symptom_disease_counts(symptom_names):
    """
    For the Symptom Specificity chart: given a list of symptom names,
    returns how many diseases in the database each one is associated
    with, plus its rarity weight -- this is exactly the two numbers that
    explain why a symptom counted more or less toward the ranking score.

    Returns list[dict]: {"name", "disease_count", "rarity_weight"},
    same order as input.
    """
    if not symptom_names:
        return []
    with _connection() as conn:
        cur = conn.cursor()
        placeholders = ",".join("?" for _ in symptom_names)
        cur.execute(
            f"SELECT hpo_name, disease_count, rarity_weight FROM symptom_stats "
            f"WHERE hpo_name IN ({placeholders})",
            symptom_names,
        )
        found = {name: (count, weight) for name, count, weight in cur.fetchall()}

    return [
        {
            "name": name,
            "disease_count": found.get(name, (None, None))[0],
            "rarity_weight": found.get(name, (None, None))[1],
        }
        for name in symptom_names
    ]


def search_symptom_names(query, limit=12, exclude=None):
    """
    Autocomplete support for the chip-based symptom search box.

    Partial-word match: "seiz" matches "Seizure", "Focal seizure",
    "Generalized seizure" -- anywhere in the name, not just a prefix.
    Prefix matches are ranked first (a name that STARTS with the typed
    text is almost always what the user meant), then other substring
    matches, both alphabetically within their group.

    Case-insensitive: SQLite's LIKE operator is case-insensitive for
    ASCII text by default, so "SEIZ", "seiz", and "Seiz" all match the
    same rows -- no extra handling needed.

    Synonym-aware: in addition to matching a symptom's real HPO name
    directly, this also matches against hp.obo's own published synonyms
    (persisted in the symptom_synonyms table by build_database.py --
    see that module's docstring; nothing here invents a synonym). A
    synonym match still resolves to and returns the real HPO term name,
    with `matched_via_synonym` set to the exact synonym text the user's
    query hit, so the UI can show "You searched: deafness / Matched HPO
    term: Hearing impairment" transparently rather than silently
    substituting one term for another.

    `exclude` is an optional collection of symptom names already
    selected (as chips) -- they're left out of the suggestion list so
    the user doesn't see a symptom they've already picked.

    Returns a list of dicts: {"name", "hpo_id", "matched_via_synonym"}
    (matched_via_synonym is None for a direct name match).
    """
    query = (query or "").strip()
    if not query:
        return []

    exclude = set(exclude or [])

    with _connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT hpo_name, hpo_id FROM disease_phenotype "
            "WHERE hpo_name LIKE ? ORDER BY hpo_name",
            (f"%{query}%",),
        )
        direct_rows = cur.fetchall()

        cur.execute(
            "SELECT DISTINCT hpo_name, hpo_id, synonym FROM symptom_synonyms "
            "WHERE synonym LIKE ? ORDER BY hpo_name",
            (f"%{query}%",),
        )
        synonym_rows = cur.fetchall()

    query_lower = query.lower()
    prefix_matches = []
    other_matches = []
    seen_names = set()

    # Direct name matches take priority over synonym matches for the same
    # underlying symptom -- a symptom the user can already find by its
    # real name doesn't need a synonym annotation cluttering the list.
    for name, hpo_id in direct_rows:
        if name in exclude or name in seen_names:
            continue
        seen_names.add(name)
        entry = {"name": name, "hpo_id": hpo_id, "matched_via_synonym": None}
        if name.lower().startswith(query_lower):
            prefix_matches.append(entry)
        else:
            other_matches.append(entry)

    for name, hpo_id, synonym in synonym_rows:
        if name in exclude or name in seen_names:
            continue
        seen_names.add(name)
        entry = {"name": name, "hpo_id": hpo_id, "matched_via_synonym": synonym}
        # Synonym matches are ranked as "other" (after direct prefix
        # matches) regardless of where in the synonym text the query hit,
        # since the user didn't type the real term's own prefix.
        other_matches.append(entry)

    return (prefix_matches + other_matches)[:limit]


def _fetch_genes(cur, disease_id):
    cur.execute(
        "SELECT DISTINCT gene_symbol, association_type FROM disease_gene WHERE disease_id = ?",
        (disease_id,),
    )
    return [{"symbol": g, "association_type": a or "UNKNOWN"} for g, a in cur.fetchall()]


def search_symptoms(selected_symptom_names, top_n=25):
    """
    Main search function.

    Returns a list[dict], one per matching disease, ranked best-first:
        {
            "disease_id", "disease_name", "genes" (list of {symbol, association_type}),
            "inheritance", "inheritance_source",
            "matched_symptoms" (list of {name, hpo_id, evidence_tier, evidence_label,
                                          frequency_label, frequency_pct, rarity_weight}),
            "unmatched_disease_symptoms" (sample list of other known symptoms of this
                                           disease that the user did NOT select),
            "matched_count", "total_disease_symptoms", "total_user_symptoms",
            "coverage_score", "specificity_score", "weighted_score",
            "confidence_label", "confidence_rank",
        }
    """
    if not selected_symptom_names:
        return []

    with _connection() as conn:
        cur = conn.cursor()

        placeholders = ",".join("?" for _ in selected_symptom_names)

        cur.execute(
            f"""
            SELECT disease_id, hpo_id, hpo_name, evidence_code, evidence_tier,
                   frequency_pct, frequency_label
            FROM disease_phenotype
            WHERE hpo_name IN ({placeholders})
            """,
            selected_symptom_names,
        )
        rows = cur.fetchall()

        matches_by_disease = {}
        for disease_id, hpo_id, hpo_name, evidence_code, evidence_tier_label, freq_pct, freq_label in rows:
            matches_by_disease.setdefault(disease_id, []).append({
                "hpo_id": hpo_id,
                "name": hpo_name,
                "evidence_code": evidence_code,
                "evidence_label": evidence_tier_label or "Unspecified",
                "frequency_pct": freq_pct,
                "frequency_label": freq_label or "Not specified in source data",
            })

        if not matches_by_disease:
            return []

        # Rarity weights for every matched HPO id, in one query
        all_matched_hpo_ids = {m["hpo_id"] for matches in matches_by_disease.values() for m in matches}
        rarity_weights = {}
        if all_matched_hpo_ids:
            ph = ",".join("?" for _ in all_matched_hpo_ids)
            cur.execute(f"SELECT hpo_id, rarity_weight FROM symptom_stats WHERE hpo_id IN ({ph})", list(all_matched_hpo_ids))
            rarity_weights = dict(cur.fetchall())

        # Evidence rank lookup (Strong=3, Moderate=2, Limited=1, Unspecified=0)
        rank_by_label = {"Strong": 3, "Moderate": 2, "Limited": 1, "Unspecified": 0}

        results = []
        total_user_symptoms = len(selected_symptom_names)

        for disease_id, matched in matches_by_disease.items():
            matched_count = len(matched)

            cur.execute(
                "SELECT disease_name, inheritance, inheritance_source, symptom_count "
                "FROM diseases WHERE disease_id = ?",
                (disease_id,),
            )
            row = cur.fetchone()
            if row:
                disease_name, inheritance, inheritance_source, total_disease_symptoms = row
            else:
                disease_name, inheritance, inheritance_source, total_disease_symptoms = disease_id, "", "", matched_count
            total_disease_symptoms = total_disease_symptoms or matched_count or 1

            genes = _fetch_genes(cur, disease_id)

            coverage_score = matched_count / total_user_symptoms
            specificity_score = matched_count / total_disease_symptoms

            matched_details = []
            weighted_score = 0.0
            for m in matched:
                weight = rarity_weights.get(m["hpo_id"], 1.0)
                weighted_score += weight
                matched_details.append({
                    **m,
                    "rarity_weight": round(weight, 3),
                    "evidence_rank": rank_by_label.get(m["evidence_label"], 0),
                })
            matched_details.sort(key=lambda d: d["rarity_weight"], reverse=True)

            # Sample of the disease's OTHER known symptoms (not selected by
            # the user) -- helps the user see the fuller clinical picture.
            matched_names = {m["name"] for m in matched}
            cur.execute(
                "SELECT DISTINCT hpo_name FROM disease_phenotype WHERE disease_id = ? "
                "AND hpo_name NOT IN ({}) ORDER BY hpo_name LIMIT ?".format(
                    ",".join("?" for _ in matched_names) if matched_names else "''"
                ),
                (disease_id, *matched_names, UNMATCHED_SYMPTOM_SAMPLE_SIZE),
            )
            unmatched_sample = [r[0] for r in cur.fetchall()]

            confidence_label, confidence_rank = match_confidence(matched_details)

            results.append({
                "disease_id": disease_id,
                "disease_name": disease_name,
                "genes": genes,
                "inheritance": inheritance if inheritance else "Not available",
                "inheritance_source": inheritance_source or "",
                "matched_symptoms": matched_details,
                "unmatched_disease_symptoms": unmatched_sample,
                "matched_count": matched_count,
                "total_disease_symptoms": total_disease_symptoms,
                "total_user_symptoms": total_user_symptoms,
                "coverage_score": round(coverage_score, 3),
                "specificity_score": round(specificity_score, 3),
                "weighted_score": round(weighted_score, 3),
                "confidence_label": confidence_label,
                "confidence_rank": confidence_rank,
                # Full-precision version of weighted_score -- the UNROUNDED sum
                # of each matched symptom's rarity_weight straight from
                # symptom_stats, kept to 6 decimals only to avoid float-repr
                # noise (still far more precision than the 1-2 decimal places
                # ever shown in the UI). "weighted_score" above stays rounded
                # to 3 decimals exactly as before -- unchanged, for backward
                # compatibility with existing display/report code and tests.
                # THIS field, not the rounded one, is the actual ranking key
                # (see the sort below) and what the UI uses to tell a genuine
                # tie apart from two scores that only *look* equal once rounded.
                "weighted_score_precise": round(weighted_score, 6),
            })

    # Ranking order (unchanged from before, now made airtight + deterministic):
    #   1. weighted_score_precise, descending -- the REAL, full-precision
    #      backend score, never the rounded value shown to users. Two
    #      candidates can display the same rounded score while this differs.
    #   2. matched_count, descending
    #   3. coverage_score, descending
    #   4. disease_name, ascending -- a final deterministic tie-breaker so the
    #      displayed order is stable and reproducible instead of depending on
    #      incidental dict/SQL row order when everything above is tied.
    # Implemented as an ascending sort over negated numeric fields (so the
    # numeric criteria sort descending) with disease_name left un-negated
    # (so it sorts ascending/alphabetically) -- avoids needing reverse=True,
    # which can't mix directions across a mixed numeric/string tuple.
    results.sort(
        key=lambda r: (
            -r["weighted_score_precise"],
            -r["matched_count"],
            -r["coverage_score"],
            r["disease_name"],
        )
    )

    top_results = results[:top_n]

    # Relative "Phenotype Match / 10" display score: weighted_score itself
    # is an open-ended sum of rarity weights (no fixed maximum), so it
    # can't honestly be shown as "X out of 10" on its own. Instead we scale
    # every result in THIS result set relative to the top-ranked result's
    # own weighted_score (which becomes 10.0) -- a transparent, honestly-
    # labeled normalization for display only, never used for ranking
    # (ranking already happened above, on the real weighted_score).
    if top_results:
        best_score = top_results[0]["weighted_score"] or 1.0
        for r in top_results:
            r["relative_score_10"] = round((r["weighted_score"] / best_score) * 10, 1) if best_score else 0.0

    return top_results


def symptom_overlap_table(results, max_diseases=8):
    """
    Given the results of search_symptoms(), builds a small table showing
    how much the top diseases' matched-symptom sets overlap with each
    other -- helps a user see "these two top candidates actually share
    most of their matched symptoms" vs. "these are matching on
    completely different symptoms." Used by the Streamlit visualization.

    Returns list[dict]: {"disease_name", "matched_count", "total_disease_symptoms",
                          "coverage_pct", "specificity_pct"}
    """
    table = []
    for r in results[:max_diseases]:
        table.append({
            "disease_name": r["disease_name"],
            "disease_id": r["disease_id"],
            "matched_count": r["matched_count"],
            "total_disease_symptoms": r["total_disease_symptoms"],
            "coverage_pct": round(r["coverage_score"] * 100, 1),
            "specificity_pct": round(r["specificity_score"] * 100, 1),
        })
    return table


def get_disease_full_profile(disease_id):
    """
    Returns the complete symptom list + genes + inheritance for one
    disease (used by the disease-detail expander -- not just the
    symptoms the user happened to search for).
    """
    with _connection() as conn:
        cur = conn.cursor()

        cur.execute(
            "SELECT disease_name, inheritance, inheritance_source, symptom_count, gene_count "
            "FROM diseases WHERE disease_id = ?",
            (disease_id,),
        )
        row = cur.fetchone()
        if not row:
            return None

        disease_name, inheritance, inheritance_source, symptom_count, gene_count = row

        cur.execute(
            "SELECT hpo_name, evidence_tier, frequency_label FROM disease_phenotype "
            "WHERE disease_id = ? ORDER BY hpo_name",
            (disease_id,),
        )
        symptoms = [
            {"name": n, "evidence_label": e or "Unspecified", "frequency_label": f}
            for n, e, f in cur.fetchall()
        ]

        genes = _fetch_genes(cur, disease_id)

    return {
        "disease_id": disease_id,
        "disease_name": disease_name,
        "inheritance": inheritance or "Not available",
        "inheritance_source": inheritance_source or "",
        "symptoms": symptoms,
        "genes": genes,
    }


def get_all_gene_symbols():
    """Returns a sorted list of every distinct gene symbol in the database."""
    with _connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT gene_symbol FROM disease_gene ORDER BY gene_symbol")
        return [r[0] for r in cur.fetchall()]


def get_diseases_for_gene(gene_symbol):
    """
    Gene Explorer support: given a gene symbol, returns every disease
    linked to it (a gene can cause more than one disease -- pleiotropy),
    with the association type and inheritance pattern for each.
    """
    with _connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT d.disease_id, d.disease_name, d.inheritance, d.inheritance_source,
                   g.association_type, d.symptom_count
            FROM disease_gene g
            JOIN diseases d ON d.disease_id = g.disease_id
            WHERE g.gene_symbol = ?
            ORDER BY d.disease_name
            """,
            (gene_symbol,),
        )
        rows = cur.fetchall()

    return [
        {
            "disease_id": did,
            "disease_name": name,
            "inheritance": inh or "Not available",
            "inheritance_source": src or "",
            "association_type": assoc or "UNKNOWN",
            "symptom_count": sc,
        }
        for did, name, inh, src, assoc, sc in rows
    ]


def get_data_quality_report():
    """Returns the full data-quality report as a dict of category -> {metric: value}."""
    with _connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT category, metric, value FROM data_quality_report")
        rows = cur.fetchall()

    report = {}
    for category, metric, value in rows:
        report.setdefault(category, {})[metric] = value
    return report


def get_name_conflicts(limit=50):
    """Returns flagged name-consistency issues for the Data Quality dashboard."""
    with _connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT conflict_type, disease_id, detail FROM name_conflicts LIMIT ?",
            (limit,),
        )
        rows = cur.fetchall()

    return [{"type": t, "disease_id": d, "detail": det} for t, d, det in rows]


def get_build_meta():
    """
    Returns build_meta as a plain dict (build timestamp, HPO release
    version, disease count at build time) -- shown in Research Mode for
    dataset provenance/version tracking.
    """
    with _connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT key, value FROM build_meta")
        rows = cur.fetchall()
    return dict(rows)


def symptom_disease_gene_flow(results, max_diseases=5, max_genes_per_disease=4):
    """
    Builds a small, CURRENT-SEARCH-ONLY symptom -> disease -> gene
    relationship structure for a compact Sankey-style visualization.
    Deliberately capped (a handful of top diseases, a few genes each) --
    this is meant to explain "why did I get these results," not to
    render the whole database as one giant graph.

    Returns {"nodes": [...], "links": [{"source": i, "target": j, "value": v}, ...]}
    ready for plotly's go.Sankey, plus "node_labels"/"node_kind" for
    coloring by column (symptom / disease / gene).
    """
    top = results[:max_diseases]
    if not top:
        return {"nodes": [], "links": [], "node_kind": []}

    symptom_names = []
    seen_symptoms = set()
    for r in top:
        for m in r["matched_symptoms"]:
            if m["name"] not in seen_symptoms:
                seen_symptoms.add(m["name"])
                symptom_names.append(m["name"])

    disease_names = [r["disease_name"] for r in top]

    gene_names = []
    seen_genes = set()
    disease_genes = {}
    for r in top:
        genes_for_disease = [g["symbol"] for g in r["genes"][:max_genes_per_disease]]
        disease_genes[r["disease_name"]] = genes_for_disease
        for g in genes_for_disease:
            if g not in seen_genes:
                seen_genes.add(g)
                gene_names.append(g)

    nodes = symptom_names + disease_names + gene_names
    node_kind = (
        ["symptom"] * len(symptom_names)
        + ["disease"] * len(disease_names)
        + ["gene"] * len(gene_names)
    )
    index_of = {name: i for i, name in enumerate(nodes)}

    links = []
    for r in top:
        d_idx = index_of[r["disease_name"]]
        for m in r["matched_symptoms"]:
            s_idx = index_of[m["name"]]
            links.append({"source": s_idx, "target": d_idx, "value": max(m["rarity_weight"], 0.1)})
        for g in disease_genes[r["disease_name"]]:
            g_idx = index_of[g]
            links.append({"source": d_idx, "target": g_idx, "value": 1.0})

    return {"nodes": nodes, "node_kind": node_kind, "links": links}


if __name__ == "__main__":
    # Quick manual test: run "python -m src.matcher"
    example_symptoms = get_all_symptom_names(limit=5)
    print("Example symptoms available:", example_symptoms)
    if example_symptoms:
        print(f"\nSearching for: {example_symptoms[:1]}")
        for r in search_symptoms(example_symptoms[:1], top_n=3):
            print(r["disease_name"], r["weighted_score"], r["confidence_label"])
