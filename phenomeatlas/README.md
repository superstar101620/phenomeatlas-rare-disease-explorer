# 🧬 PhenomeAtlas

A biomedical informatics platform that connects **symptoms → rare diseases → genes →
evidence**, built entirely on real, public biomedical datasets (the Human Phenotype
Ontology and Orphanet). Built as a portfolio project to demonstrate applied
bioinformatics, data quality engineering, and software testing practices for
biotech / bioinformatics / QA-QC / biomedical-research roles.

**PhenomeAtlas does not diagnose anyone.** It is a research and education exploration
tool, not a clinical product. No fake or fabricated data is used anywhere — every
number in the app is computed from the real HPO/Orphanet source files at build time.

---

## 1. Problem

Rare-disease diagnosis is slow in large part because the knowledge connecting a
patient's symptoms to a candidate disease, the gene that causes it, and the strength
of the evidence behind that link is scattered across separate, independently-curated
public datasets (HPO's ontology, HPO's disease-phenotype annotations, HPO's
gene-disease associations, and Orphanet's inheritance data) with different formats,
different identifiers, and different quality issues. A researcher or student exploring
this space by hand has to manually cross-reference all four.

## 2. Solution

PhenomeAtlas integrates those four datasets into a single, indexed, queryable database
and layers a specificity-weighted ranking algorithm, a transparent "why did this
match" explanation, a gene explorer, a real data-quality/QA-QC dashboard, and one
safety-constrained AI-assisted feature (Research Chat) on top — so a user can go from
"here are the symptoms I'm looking at" to a ranked, evidence-graded, explorable list of
candidate diseases and genes in a few clicks, with every number traceable back to the
real source data.

---

## 3. Key features

- **Phenotype-driven search** — chip-based, type-ahead symptom search that matches real
  HPO term names directly *and* via HPO's own published synonyms (e.g. searching
  "deafness" transparently surfaces "Hearing impairment" and shows exactly which
  synonym matched — nothing is invented). Matching is case-insensitive.
- **Evidence-weighted ranking** — matches are scored using a specificity (rarity)
  weight per symptom plus the underlying HPO evidence code and frequency data, not a
  flat symptom count. The primary ranking score is also shown as a transparently
  normalized "Phenotype Match X/10" (relative to the top result in that search), never
  described as a diagnostic probability.
- **"Why did this rank?"** — every result shows an explicit ✓ matched / — unmatched
  breakdown of every symptom you searched, each matched symptom's evidence tier
  (Strong/Moderate/Limited) and frequency-in-disease, plus a sample of the disease's
  *other* known symptoms you didn't search for.
- **Gene Explorer** — look up a gene directly and see every disease it's linked to
  (Mendelian / Polygenic / Unknown association strength), each disease's inheritance
  pattern, and an expandable view of that disease's full known symptom profile
  (Gene → Disease → Phenotype exploration).
- **Data Quality / QA-QC dashboard** — real, computed-at-build-time KPIs, charts, and
  seven explicitly-named QA/QC checks (duplicates, missing identifiers, invalid HPO
  term references, orphan cross-references, malformed/parsing-error records) with
  honest pass/flag/info status — see §7.
- **Research Mode toggle** — one app, two views: a plain-language view, and a research
  view that surfaces HPO IDs, evidence codes, raw frequency values, raw scores, and
  dataset version/provenance.
- **Research Chat (the one AI-assisted feature)** — a safety-constrained assistant that
  explains your *current* search/disease context in plain language, grounded in
  PhenomeAtlas's own real data. It never diagnoses, never estimates personal disease
  probability, and never recommends treatment. The landing page links to this single
  chat surface as an entry point — there is no second chat implementation anywhere in
  the app (see §11).
- **Downloadable reports** — CSV/Excel of your ranked results, a per-disease PDF
  report, a full multi-section Research Report PDF, and a plain-text export of a
  Research Chat conversation.

---

## 4. Actual technologies used

| Layer | Technology |
|---|---|
| UI | [Streamlit](https://streamlit.io/) (`streamlit`) |
| Data processing | [pandas](https://pandas.pydata.org/) |
| Database | [SQLite](https://sqlite.org/) (Python stdlib `sqlite3`) |
| Charts | [Plotly](https://plotly.com/python/) (`plotly.graph_objects`) |
| Excel export | `openpyxl` (via pandas `ExcelWriter`) |
| PDF export | [fpdf2](https://pypi.org/project/fpdf2/) |
| Research Chat | [Anthropic API](https://docs.claude.com/) (`anthropic` Python SDK) |
| Testing | [pytest](https://pytest.org/) + a custom Streamlit-control-flow regression harness (`_teststubs/run_app_test.py`) |
| CI | GitHub Actions (`.github/workflows/tests.yml`) |

No other frameworks, ORMs, or external services are used. This list is exhaustive —
nothing in this README claims a technology that isn't actually imported and used in
the code.

---

## 5. Actual data sources

- **Human Phenotype Ontology** — [hpo.jax.org](https://hpo.jax.org/): `hp.obo` (the
  ontology itself: term IDs, names, and synonyms) and `phenotype.hpoa` (disease ↔
  phenotype annotations, with evidence codes and frequency data).
- **HPO gene-to-disease associations** — `genes_to_disease.txt` (disease ↔ gene
  links, with an association-type/strength column).
- **Orphanet inheritance data** — [orphadata.com](https://www.orphadata.com/):
  `inheritance.xml` (inheritance pattern per ORPHA-coded disease).

All four files are real, unmodified downloads from their publishers. This project
never uploads them anywhere — everything runs 100% locally.

---

## 6. Ranking method

For each candidate disease, given the symptoms you selected:

- **coverage_score** = matched symptoms ÷ symptoms you selected — *"what fraction of
  what you described does this disease explain?"*
- **specificity_score** = matched symptoms ÷ this disease's total known symptoms —
  *"how much of this disease's whole symptom profile did you match?"*
- **weighted_score** *(the actual ranking key)* = sum of a rarity weight per matched
  symptom:

  ```
  rarity_weight(symptom) = ln((N_diseases + 1) / (N_diseases_with_symptom + 1)) + 1
  ```

  A symptom shared by thousands of diseases contributes little; a symptom only a
  handful of diseases have contributes a lot. This is a simplified information-content
  / IDF-style weighting — the same family of technique used by research
  phenotype-matching tools (e.g. Phenomizer), in a fully transparent, auditable form.
- **Phenotype Match (displayed score)** = `weighted_score` rescaled, *within the
  current search's results only*, so the top-ranked result becomes 10.0 and every
  other result is shown proportionally on a 0–10 scale. This normalization is display
  only — ranking always uses the real, unbounded `weighted_score` — and is labeled as
  such everywhere it appears.

Each matched symptom also carries its real **evidence tier** (`PCS` → Strong, `TAS` →
Moderate, `IEA` → Limited, from the HPO `Evidence` column) and **frequency** (from the
HPO `Frequency` column — an exact patient ratio from a study, or one of HPO's
standard frequency terms). A per-match confidence badge summarizes how
well-*evidenced* the match is. **None of coverage, specificity, the weighted/Phenotype
Match score, or the confidence badge is a diagnostic probability**, and the UI states
this explicitly next to every chart, card, and chat response.

---

## 7. Data quality / QA-QC — measured, not estimated

Every number below is computed directly from the real source files by
`src/data_quality.py` at build time (HPO release `2026-06-23`, this project's actual
data as of the last build):

| Metric | Value |
|---|---|
| Diseases in database | 12,935 |
| Disease-symptom links | 266,460 |
| Distinct symptoms (HPO terms) tracked | 11,546 |
| Disease-gene links | 15,933 |
| Distinct genes | 5,523 |
| Inheritance records loaded (Orphanet) | 7,790 |
| HPO synonyms persisted for search | 26,229 |
| Diseases with ≥1 gene recorded | 9,138 (70.6%) |
| Diseases with inheritance data | 4,318 (33.4%) |
| Symptom-disease rows with a known evidence code | 266,460 (100%) |
| Symptom-disease rows with frequency data | 214,374 (80.5%) |
| Diseases passing full validation | 12,852 / 12,935 (99.4%) |

**Seven explicit, individually-named QA/QC checks** run at build time and are
displayed live in the app's Data Quality tab (not hardcoded — every count below is
recomputed on every rebuild):

1. **Missing identifiers** — rows with no disease ID, HPO ID, or gene symbol at all
   (0 found in the current build; found and removed if present).
2. **Duplicate rows** — repeated (disease, symptom) or (disease, gene) pairs (602 +
   1 = 603 collapsed to one row in the current build).
3. **Invalid / unresolvable HPO term references** — an `hpo_id` in `phenotype.hpoa`
   that doesn't resolve to any current or alternate term in `hp.obo` (0 found in the
   current build; kept with the raw code shown as a fallback name if it ever occurs,
   never silently dropped).
4. **Missing disease/gene IDs** — covered by check 1.
5. **Orphan cross-references** — a disease referenced by `genes_to_disease.txt` or
   `inheritance.xml` with zero symptom data in `phenotype.hpoa` at all (1,888
   gene-only and 3,472 inheritance-only diseases in the current build — expected,
   since each source file has independent disease coverage, not a defect).
6. **Malformed source records** — e.g. a `genes_to_disease.txt` row using the
   placeholder `"-"` gene symbol (10 in the current build), or an Orphanet
   `<Disorder>` block with no `OrphaCode` (0 in the current build).
7. **Parsing errors** — covered by check 6.

Two more structural, disclosed (not hidden) limitations:

- **Cross-source name consistency** — 41 diseases have more than one name spelling
  within `phenotype.hpoa` itself; 42 disagree between `phenotype.hpoa` and
  `inheritance.xml`. Both are flagged in the Data Quality tab, not silently ignored.
- **OMIM/Orphanet inheritance coverage gap** — 8,553 OMIM-coded diseases *structurally
  cannot* show an inheritance pattern here, because `inheritance.xml` only covers
  ORPHA-coded diseases. This is a source-coverage gap, not a bug, and the dashboard
  says so explicitly.

---

## 8. Testing

Two complementary test layers, both real and both run before every claim of "this
works":

1. **`tests/` — a real `pytest` suite** (58 tests as of this build):
   - `test_evidence.py` — evidence-tier mapping, frequency parsing (all 3 real
     formats), match-confidence tiering.
   - `test_data_quality.py` — name-inconsistency/conflict detection, and every one of
     the QA/QC checks in §7, against small synthetic datasets so results are
     deterministic.
   - `test_matcher.py` — symptom search (direct + synonym + case-insensitive +
     exclude), and the ranking algorithm's field-consistency guarantees, against the
     real live database.
   - `test_ranking.py` — the rarity-weighting formula itself, verified against the
     literal formula in §6; confirms rarer symptoms get higher weights; confirms
     `weighted_score` really is the sum of matched symptoms' rarity weights.
   - `test_chat.py` — Research AI: context building (exact matched symptoms, all four
     scores kept distinct, partial-match statements), the deterministic diagnostic
     safety refusal (never calls the API), availability/setup-message logic, default
     vs. `PHENOMEATLAS_CHAT_MODEL`-overridden model selection, and graceful handling of
     API errors (never raises, never crashes the UI).

   The database-dependent tests in `test_matcher.py` / `test_ranking.py`
   `@pytest.mark.skipif` cleanly if `data/rare_disease.db` hasn't been built yet
   (e.g. in CI, where the real HPO/Orphanet source files aren't committed — see
   `.gitignore`) rather than failing.

   ```bash
   pytest -v
   ```

2. **`_teststubs/run_app_test.py` — a Streamlit control-flow regression harness.**
   The `streamlit`/`plotly`/`fpdf` packages can't always be installed in every
   environment used to develop this project, so this harness re-executes `app.py`'s
   actual source against hand-built stub modules that implement just enough of each
   library's API to exercise real control flow (session state, callbacks, widget
   clicks) against the real database — catching undefined names, wrong arg counts, and
   exceptions that a syntax check alone would miss. 36 scenarios, including a real
   end-to-end database rebuild. This is a *supplement* to, not a replacement for,
   actually running `streamlit run app.py` yourself.

   ```bash
   python _teststubs/run_app_test.py
   ```

3. **CI** — `.github/workflows/tests.yml` runs the pytest suite on every push/PR.

---

## 9. Architecture

```
phenomeatlas/
│
├── data/                          <-- PUT YOUR 4 REAL DATA FILES HERE
│   ├── hp.obo
│   ├── phenotype.hpoa
│   ├── genes_to_disease.txt
│   ├── inheritance.xml
│   └── rare_disease.db            <-- auto-built, do not edit by hand
│
├── src/
│   ├── config.py                  <-- all file paths in one place
│   ├── parse_hpo.py                <-- reads hp.obo (terms + synonyms)
│   ├── parse_phenotype.py          <-- reads + cleans phenotype.hpoa
│   ├── parse_genes.py              <-- reads genes_to_disease.txt
│   ├── parse_inheritance.py        <-- reads inheritance.xml
│   ├── evidence.py                 <-- evidence-code + frequency logic
│   ├── data_quality.py             <-- QA/QC report (7 named checks, see §7)
│   ├── build_database.py           <-- merges everything, atomic Windows-safe build
│   ├── matcher.py                  <-- weighted search, synonym search, ranking
│   ├── chat.py                     <-- Research Chat (the ONE AI-assisted feature)
│   ├── reports.py                  <-- CSV/Excel/PDF/TXT report generation
│   └── theme.py                    <-- PhenomeAtlas CSS + design tokens
│
├── app.py                          <-- Streamlit app: 7 tabs (see below)
├── tests/                          <-- pytest suite (see §8)
├── _teststubs/                     <-- Streamlit control-flow regression harness
├── .github/workflows/tests.yml     <-- CI
├── requirements.txt
└── README.md
```

```
   hp.obo                     phenotype.hpoa                genes_to_disease.txt        inheritance.xml
(HPO_ID -> name,        (disease_id -> HPO_ID, evidence,   (disease_id -> gene,          (ORPHA code -> inheritance)
 synonyms)                frequency, qualifier, aspect)      association_type)
        \                        |                                |                          /
         \                       |                                |                         /
          -------------------->  disease_id (e.g. "OMIM:154700" or "ORPHA:166024")  <-------
                                          |
                                          v
                              data/rare_disease.db (SQLite)
      tables: diseases, disease_phenotype, disease_gene, symptom_stats,
              symptom_synonyms, data_quality_report, name_conflicts, build_meta
                                          |
                                          v
                                   src/matcher.py
                    (weighted + synonym-aware search, ranking, "why matched")
                                          |
                                          v
              app.py (7-tab Streamlit UI) --> src/reports.py (CSV/Excel/PDF)
                                          |
                                          v
                          src/chat.py (Research Chat, safety-constrained)
```

**Navigation (4 primary areas + 3 supporting tabs):** 🧬 **PhenomeAtlas** (landing —
hero, 3 feature cards, "How It Works", a real "Run Example" button that runs an actual
search against the live database) · 🔎 **Explore** (symptom search + ranked results) ·
💬 **Research Chat** (the one AI-assisted feature) · 📊 **Data Quality** — plus
🧬 **Gene Explorer**, 📄 **Reports**, and ℹ️ **Methodology**.

---

## 10. Installation & running

You need **Python 3.9+**.

```bash
python -m venv venv
source venv/bin/activate        # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Copy your 4 real dataset files into `data/` using exactly these filenames: `hp.obo`,
`phenotype.hpoa`, `genes_to_disease.txt`, `inheritance.xml`. Then build the database:

```bash
python -m src.build_database
```

This is **atomic and Windows-safe**: it builds into a temp file and only swaps it into
place (with automatic retry past a transient file lock) once every step succeeds — an
interrupted build never leaves a broken database. Re-run it any time you update your
data files (the app's sidebar also has a "Rebuild database" button).

Then run the app:

```bash
streamlit run app.py
```

Opens at `http://localhost:8501`. **Research Chat** is optional — without an
`ANTHROPIC_API_KEY` environment variable set, every other part of PhenomeAtlas works
exactly the same; only that tab shows a setup message. See the in-app Methodology tab
for API key setup instructions.

---

## 11. Research Chat — how it's grounded, constrained, and singular

There is **exactly one** Research AI implementation in this project: `src/chat.py`'s
`ask()` function, backed by one shared conversation
(`st.session_state.chat_history`), rendered from one place in `app.py`. The landing
page's "Research AI" feature card is a **non-interactive entry point only** — a
description and a plain-language pointer to the 💬 Research Chat tab, with no input
box, button, or conversation state of its own. (Streamlit has no supported API to
programmatically switch tabs, so that pointer is honest plain-language guidance, not a
faked redirect.)

When you're viewing search results or a specific disease, the chat is given a
structured **Research Context** block built from PhenomeAtlas's own real data
(selected symptoms, matched/unmatched symptoms, the disease and its ID, genes,
inheritance, evidence tiers, frequency, and all four scores kept distinct) so answers
are grounded in what the app actually computed, not a guess.

**Safety rules (enforced in code, not just prompted):**
- Every question first passes a deterministic, non-LLM pattern check
  (`src/chat.py:_looks_diagnostic`). Anything shaped like "do I have this," "am I at
  risk," "should I worry I have X" — even about a friend or family member, even
  hypothetically — gets a fixed refusal **without calling the model at all**.
- The system prompt additionally forbids diagnosing, estimating personal risk, and
  recommending treatment, and instructs the model to explain rankings precisely (exact
  matched symptoms, explicit partial-match statements, the real rarity-weight
  mechanism) rather than hedging or hand-waving.
- API errors are caught and shown as a friendly message — Research Chat never crashes
  the app.

**API key setup** — read only from an environment variable, never hard-coded:

```bash
export ANTHROPIC_API_KEY="your-key-here"        # macOS/Linux
set ANTHROPIC_API_KEY=your-key-here              # Windows (Anaconda Prompt)
```

Never paste a real key into any file in this repository. `.env` files and
`.streamlit/secrets.toml` are listed in `.gitignore` as a safety net, but the app itself
only reads the environment variable.

---

## 12. Demo

*(Add a deployed Streamlit Community Cloud link here once deployed.)*

## 13. Screenshots

*(Add screenshots of the PhenomeAtlas landing tab, a ranked-results view, and the Data
Quality dashboard to `docs/screenshots/` and link them here.)*

---

## 14. Disclaimer

This tool is for educational and research exploration only. It is **not** a
diagnostic tool and should never replace professional medical or genetic counseling
advice. Frequency and evidence data reflect what is documented in the source
literature curated by HPO/Orphanet — small sample sizes (e.g. "1 of 1 patients")
reflect a single case report, not a population statistic, and are labeled as such.
Research Chat, PhenomeAtlas's one AI-assisted feature, never diagnoses, never
estimates personal disease probability, and never recommends treatment.

## 15. Ideas for future versions

- Fuzzy/typo-tolerant search on top of the existing exact + synonym matching
- Cross-check gene symbols against HGNC for full gene names/descriptions
- Batch/CSV symptom input for research workflows
- Persist Research Chat conversations across sessions (currently in-session only)
