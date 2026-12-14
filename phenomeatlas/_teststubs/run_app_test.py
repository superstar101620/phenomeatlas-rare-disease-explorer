"""
Test harness: exercises app.py's control flow across many simulated
Streamlit reruns using the stub streamlit/plotly modules + the real
project code + the real, already-built rare_disease.db. Not a substitute
for `streamlit run app.py`, but catches Python-level bugs (undefined
names, wrong arg counts, exceptions, KeyErrors) cheaply and repeatedly.
"""
import io
import os
import sys
import time
import traceback
import unittest.mock as mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUBS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, STUBS)   # streamlit.py, plotly/, fpdf.py stubs
sys.path.insert(0, ROOT)    # src/, app.py

import streamlit as st_stub  # noqa: E402

APP_PATH = os.path.join(ROOT, "app.py")
with open(APP_PATH, "r", encoding="utf-8") as f:
    APP_SOURCE = compile(f.read(), APP_PATH, "exec")

RESULTS = []


def run(label, mutate=None):
    """Execute app.py fresh (simulating one Streamlit rerun). `mutate` is
    an optional callback to set up session_state/clicks/selects before
    running. Captures stdout, reports PASS/FAIL."""
    st_stub.reset_run()
    if mutate:
        mutate()
    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    ok, err = True, None
    try:
        exec(APP_SOURCE, {"__name__": "__main__", "__file__": APP_PATH})
    except st_stub.StreamlitStopException:
        pass
    except Exception:
        ok = False
        err = traceback.format_exc()
    finally:
        sys.stdout = old_stdout
    RESULTS.append((label, ok, err))
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {label}")
    if not ok:
        print(err)
    return ok


# ---------------------------------------------------------------------------
# 1. App startup / Database present
# ---------------------------------------------------------------------------
run("App startup with existing database")

# ---------------------------------------------------------------------------
# 1b. Landing tab ("PhenomeAtlas") -- real "Run Example" button, no mocking.
#     Must match app.py's EXAMPLE_SYMPTOMS exactly.
# ---------------------------------------------------------------------------
EXAMPLE_SYMPTOMS = ["Hearing impairment", "Abnormal vestibular function"]
example_button_label = f"▶ Run Example: {' + '.join(EXAMPLE_SYMPTOMS)} →"

run(
    "Landing tab: click 'Run Example' -> real search runs against the live DB",
    lambda: st_stub.click(example_button_label),
)
assert st_stub.session_state["last_search_symptoms"] == EXAMPLE_SYMPTOMS, (
    "expected _run_example() to set last_search_symptoms to the exact example symptoms"
)
assert st_stub.session_state["selected_symptoms"] == EXAMPLE_SYMPTOMS
assert st_stub.session_state["last_results"], "expected the example to return real results from the live DB"
print(
    f"  -> example run found {len(st_stub.session_state['last_results'])} disease(s); "
    f"top = {st_stub.session_state['last_results'][0]['disease_name']!r}"
)

run("Landing tab renders the post-example success summary without error")

# Reset selection/results so later scenarios (which build their own two-symptom
# selection from scratch below) aren't affected by this run.
st_stub.session_state["selected_symptoms"] = []
st_stub.session_state["last_results"] = None
st_stub.session_state["last_search_symptoms"] = []

# ---------------------------------------------------------------------------
# 2. Symptom autocomplete (no selection made yet)
# ---------------------------------------------------------------------------
def _set_query(q):
    def m():
        st_stub.session_state["symptom_query"] = q
    return m


run("Symptom autocomplete renders suggestions for 'seiz'", _set_query("seiz"))
run("Symptom autocomplete: no matches for gibberish query", _set_query("zzzzznotarealsymptom"))

from src.matcher import search_symptom_names  # noqa: E402

# ---------------------------------------------------------------------------
# 2b. Synonym-aware search: "deafness" isn't itself an HPO term name in this
#     dataset, but hp.obo publishes it as a real synonym of "Hearing
#     impairment" and its variants -- confirm the transparency data is
#     present (name != query, matched_via_synonym set) before exercising it
#     through the full app control flow.
# ---------------------------------------------------------------------------
synonym_hits = search_symptom_names("deafness", limit=8, exclude=[])
assert synonym_hits, "expected at least one real synonym match for 'deafness'"
assert any(s.get("matched_via_synonym") for s in synonym_hits), (
    "expected at least one result to be matched via an hp.obo synonym, not a direct name match"
)
print(f"  -> 'deafness' resolved via synonym to real HPO term(s): "
      f"{sorted({s['name'] for s in synonym_hits if s.get('matched_via_synonym')})[:3]}")

run("Explore tab renders synonym-match transparency caption without error", _set_query("deafness"))

# ---------------------------------------------------------------------------
# 3. Multiple symptom selection via real suggestion buttons
# ---------------------------------------------------------------------------
from src.matcher import search_symptom_names, get_all_symptom_names  # noqa: E402

suggestions_1 = search_symptom_names("seiz", limit=8, exclude=[])
assert suggestions_1, "expected at least one real 'seiz' suggestion from the live DB"
first = suggestions_1[0]
key_1 = f"suggest_{first['hpo_id']}_0"


def _pick_first_seizure_suggestion():
    st_stub.session_state["symptom_query"] = "seiz"
    st_stub.click(key_1)


run(f"Click suggestion button to add symptom '{first['name']}'", _pick_first_seizure_suggestion)
assert first["name"] in st_stub.session_state["selected_symptoms"], (
    "expected _add_symptom callback to add the clicked symptom to selected_symptoms"
)
assert st_stub.session_state["symptom_query"] == "", "expected _add_symptom to clear the query box"

suggestions_2 = search_symptom_names("loss", limit=8, exclude=st_stub.session_state["selected_symptoms"])
assert suggestions_2, "expected at least one real 'loss' suggestion from the live DB"
second = suggestions_2[0]
key_2 = f"suggest_{second['hpo_id']}_0"


def _pick_second_suggestion():
    st_stub.session_state["symptom_query"] = "loss"
    st_stub.click(key_2)


run(f"Click suggestion button to add second symptom '{second['name']}'", _pick_second_suggestion)
assert first["name"] in st_stub.session_state["selected_symptoms"]
assert second["name"] in st_stub.session_state["selected_symptoms"]
assert len(st_stub.session_state["selected_symptoms"]) == 2

# ---------------------------------------------------------------------------
# 4. Search / ranking / disease cards / why-result / charts
# ---------------------------------------------------------------------------
run("Click Search with 2 symptoms selected -> ranking, cards, charts", lambda: st_stub.click("Search"))
last_results = st_stub.session_state.get("last_results")
assert last_results, "expected search_symptoms() to return real results for these two common symptoms"
print(f"  -> got {len(last_results)} ranked disease(s); top = {last_results[0]['disease_name']!r}")

# ---------------------------------------------------------------------------
# 5. Remove a symptom chip
# ---------------------------------------------------------------------------
chip_key = f"chip_{first['name']}"
run("Click chip 'x' to remove a symptom", lambda: st_stub.click(chip_key))
assert first["name"] not in st_stub.session_state["selected_symptoms"]
assert second["name"] in st_stub.session_state["selected_symptoms"]

# put it back and re-search so later scenarios have real last_results again
st_stub.session_state["selected_symptoms"].append(first["name"])
run("Re-search after restoring symptom", lambda: st_stub.click("Search"))
assert st_stub.session_state.get("last_results")

# ---------------------------------------------------------------------------
# 6. Research Mode toggle
# ---------------------------------------------------------------------------
def _toggle_research_mode(value):
    def m():
        st_stub.session_state["research_mode"] = value
    return m


run("Toggle Research Mode ON", _toggle_research_mode(True))
run("Toggle Research Mode back OFF", _toggle_research_mode(False))

# ---------------------------------------------------------------------------
# 7. Clear all symptoms
# ---------------------------------------------------------------------------
run("Click Clear all", lambda: st_stub.click("Clear all"))
assert st_stub.session_state["selected_symptoms"] == []

# restore selection + results for the remaining scenarios
def _restore_selection():
    st_stub.session_state["selected_symptoms"] = [first["name"], second["name"]]


run("Restore selection", _restore_selection)
run("Re-search to restore last_results", lambda: st_stub.click("Search"))
assert st_stub.session_state.get("last_results")

# ---------------------------------------------------------------------------
# 8. "Ask about this in Research Chat" from a disease card
# ---------------------------------------------------------------------------
top_disease_id = st_stub.session_state["last_results"][0]["disease_id"]
chatbtn_key = f"chatbtn_{top_disease_id}"
run("Click 'Ask about this in Research Chat' on top disease card", lambda: st_stub.click(chatbtn_key))
assert st_stub.session_state["chat_focus"] is not None
assert st_stub.session_state["chat_focus"]["disease_id"] == top_disease_id

# ---------------------------------------------------------------------------
# 9. Gene Explorer
# ---------------------------------------------------------------------------
from src.matcher import get_all_gene_symbols  # noqa: E402

real_genes = get_all_gene_symbols()
assert real_genes, "expected at least one real gene symbol from the live DB"
sample_gene = real_genes[0]


def _select_gene():
    st_stub._SELECT_OVERRIDES["Gene symbol"] = sample_gene


run(f"Gene Explorer: select real gene '{sample_gene}'", _select_gene)
del st_stub._SELECT_OVERRIDES["Gene symbol"]

# ---------------------------------------------------------------------------
# 10. Data Quality dashboard -- exercised on every run already (all tab
#     bodies execute every rerun, mirroring real Streamlit); run once more
#     explicitly for the record.
# ---------------------------------------------------------------------------
run("Data Quality dashboard renders (KPI grid, charts B/C/D, funnel, conflicts)")

# ---------------------------------------------------------------------------
# 11. Reports: CSV / Excel (eager, no click needed) + Disease PDF + Research PDF
# ---------------------------------------------------------------------------
run("Reports tab: CSV/Excel download buttons build with real results")

disease_pdf_key = "Download Disease Report"
run("Reports tab: click 'Download Disease Report' -> real PDF bytes", lambda: st_stub.click(disease_pdf_key))

research_pdf_key = "Generate Research Report"
run("Reports tab: click 'Generate Research Report' -> real PDF bytes", lambda: st_stub.click(research_pdf_key))

# ---------------------------------------------------------------------------
# 12. Research Chat -- missing API key behavior (real path, no mocking)
# ---------------------------------------------------------------------------
os.environ.pop("ANTHROPIC_API_KEY", None)
run("Research Chat: missing API key shows friendly setup message")

# ---------------------------------------------------------------------------
# 13. Research Chat -- available (mocked is_available/ask, no real network
#     call) + suggested-question click + chat history + TXT export
# ---------------------------------------------------------------------------
import src.chat as chat_mod  # noqa: E402

with mock.patch.object(chat_mod, "is_available", return_value=True), \
     mock.patch.object(chat_mod, "ask", return_value="Mocked grounded answer about your search."):
    suggested_q = chat_mod.SUGGESTED_QUESTIONS[0]
    run(f"Research Chat: click suggested question '{suggested_q}'", lambda: st_stub.click(f"sq_0"))

assert st_stub.session_state["chat_history"], "expected the suggested-question click to add chat turns"
assert st_stub.session_state["chat_history"][-1]["role"] == "assistant"
print(f"  -> chat_history now has {len(st_stub.session_state['chat_history'])} turn(s)")

run("Reports tab: Chat TXT download now available (chat_history non-empty)")

# ---------------------------------------------------------------------------
# 14. Research Chat -- diagnostic safety refusal (real _looks_diagnostic + ask())
# ---------------------------------------------------------------------------
with mock.patch.object(chat_mod, "is_available", return_value=True):
    def _ask_diagnostic():
        st_stub._TEXT_OVERRIDES["__chat_input__"] = "Do I have this disease based on my symptoms?"

    run("Research Chat: diagnostic question triggers deterministic refusal (real ask())", _ask_diagnostic)
    del st_stub._TEXT_OVERRIDES["__chat_input__"]

last_turn = st_stub.session_state["chat_history"][-1]
assert last_turn["role"] == "assistant"
assert "can't diagnose" in last_turn["content"], f"expected refusal message, got: {last_turn['content'][:200]!r}"
print("  -> refusal message correctly returned without any model call")

# ---------------------------------------------------------------------------
# 14b. Landing tab's Research AI feature card is a NON-interactive entry
#      point -- confirm there is exactly ONE Research AI surface (the
#      Research Chat tab) by asserting the old homepage-chat widget keys no
#      longer exist anywhere in app.py's source, and that the landing tab
#      still renders cleanly with no active chat widgets of its own.
# ---------------------------------------------------------------------------
with open(APP_PATH, "r", encoding="utf-8") as _f:
    _app_source_text = _f.read()

for _removed_symbol in ("home_ai_query", "home_ai_ask_btn", "home_example_", "home_clear_chat", "_submit_research_ai", "HOMEPAGE_EXAMPLE_QUESTIONS"):
    assert _removed_symbol not in _app_source_text, (
        f"found leftover homepage-chatbox symbol {_removed_symbol!r} in app.py -- the landing page's "
        "Research AI card must be a non-interactive entry point only, per spec"
    )
print("  -> confirmed no second Research AI implementation / homepage chatbox remains in app.py")

run("Landing tab renders cleanly with a non-interactive Research AI entry-point card")

# ---------------------------------------------------------------------------
# 14c. Research Context panel in the Research Chat tab: renders with an
#      active disease focus (real disease from the live DB, set via
#      "Ask about this in Research Chat" in scenario 8 above), including the
#      relative_score_10 / matched / unmatched fields the panel depends on.
# ---------------------------------------------------------------------------
assert st_stub.session_state["chat_focus"] is not None, "expected an active disease focus from scenario 8"
assert "relative_score_10" in st_stub.session_state["chat_focus"], (
    "expected search_symptoms() results to carry relative_score_10 for the Research Context panel"
)
with mock.patch.object(chat_mod, "is_available", return_value=True):
    run("Research Chat tab: Research Context panel renders with an active disease focus", None)

# ---------------------------------------------------------------------------
# 14d. Full Research Chat tab -- ask a question (real chat surface, mocked
#      network call only)
# ---------------------------------------------------------------------------
with mock.patch.object(chat_mod, "is_available", return_value=True), \
     mock.patch.object(chat_mod, "ask", return_value="Mocked grounded answer about your search."):

    run("Clear chat before full-tab tests", lambda: st_stub.click("full_clear_chat"))
    assert st_stub.session_state["chat_history"] == []

    def _ask_from_full_tab():
        st_stub._TEXT_OVERRIDES["__chat_input__"] = "What are the limitations?"

    run("Research Chat tab: ask a question via st.chat_input", _ask_from_full_tab)
    del st_stub._TEXT_OVERRIDES["__chat_input__"]
    assert st_stub.session_state["chat_history"][-2]["content"] == "What are the limitations?"
    assert len(st_stub.session_state["chat_history"]) == 2
    print("  -> Research Chat tab question/answer round-tripped through the one shared conversation")

    run("Research Chat tab 'New Question / Clear Chat' resets the conversation", lambda: st_stub.click("full_clear_chat"))
    assert st_stub.session_state["chat_history"] == []
    assert st_stub.session_state["chat_focus"] is None
    print("  -> Clear Chat correctly reset the shared conversation and focus")

# ---------------------------------------------------------------------------
# 15. Empty search results ("no diseases found" branch), via monkeypatch
#     so it's deterministic regardless of what's in the real DB
# ---------------------------------------------------------------------------
import src.matcher as matcher_mod  # noqa: E402

with mock.patch.object(matcher_mod, "search_symptoms", return_value=[]):
    run("Empty search results -> 'No diseases found' info branch", lambda: st_stub.click("Search"))
assert st_stub.session_state["last_results"] == []

# restore real results for anything after this
run("Re-search to restore real last_results", lambda: st_stub.click("Search"))
assert st_stub.session_state.get("last_results")

# ---------------------------------------------------------------------------
# 15b. Regression test for a real bug that reached production: a stale
#      matcher.py (or a stale cached/compiled copy) can return result dicts
#      that predate the "relative_score_10" field. app.py's own direct
#      dict-indexing then raised `KeyError: 'relative_score_10'` on the
#      landing page's post-example summary. Fixed via _ensure_relative_scores()
#      in app.py, which recomputes the field from weighted_score if a
#      search_symptoms() result is ever missing it. Simulate exactly that
#      stale-matcher shape here (real field values, just without the one
#      field) and confirm the app runs cleanly end-to-end -- landing page,
#      Explore cards, and Research Chat's Research Context panel -- with a
#      correctly recomputed score rather than a crash or a fake "0.0".
# ---------------------------------------------------------------------------
_stale_matcher_results = [
    {
        "disease_id": "OMIM:999001", "disease_name": "Stale-Matcher Top Match",
        "genes": [{"symbol": "TESTGENE", "association_type": "MENDELIAN"}],
        "inheritance": "Autosomal recessive", "inheritance_source": "Orphanet",
        "matched_symptoms": [
            {"name": "Hearing impairment", "hpo_id": "HP:0000365", "evidence_code": "PCS",
             "evidence_label": "Strong", "frequency_pct": 90.0, "frequency_label": "Very frequent (80-99%)",
             "rarity_weight": 4.88, "evidence_rank": 3},
            {"name": "Abnormal vestibular function", "hpo_id": "HP:0011398", "evidence_code": "TAS",
             "evidence_label": "Moderate", "frequency_pct": None, "frequency_label": "Not specified in source data",
             "rarity_weight": 4.88, "evidence_rank": 2},
        ],
        "unmatched_disease_symptoms": [], "matched_count": 2, "total_disease_symptoms": 2,
        "total_user_symptoms": 2, "coverage_score": 1.0, "specificity_score": 1.0,
        "weighted_score": 9.76, "confidence_label": "Strong", "confidence_rank": 3,
        # NOTE: no "relative_score_10" key -- this is the exact stale shape.
    },
    {
        "disease_id": "OMIM:999002", "disease_name": "Stale-Matcher Partial Match",
        "genes": [], "inheritance": "Not available", "inheritance_source": "",
        "matched_symptoms": [
            {"name": "Hearing impairment", "hpo_id": "HP:0000365", "evidence_code": "PCS",
             "evidence_label": "Strong", "frequency_pct": 90.0, "frequency_label": "Very frequent (80-99%)",
             "rarity_weight": 4.88, "evidence_rank": 3},
        ],
        "unmatched_disease_symptoms": [], "matched_count": 1, "total_disease_symptoms": 3,
        "total_user_symptoms": 2, "coverage_score": 0.5, "specificity_score": 0.333,
        "weighted_score": 4.88, "confidence_label": "Strong", "confidence_rank": 3,
        # NOTE: no "relative_score_10" key here either.
    },
]

with mock.patch.object(matcher_mod, "search_symptoms", return_value=list(_stale_matcher_results)):
    run(
        "Stale matcher.py shape (no relative_score_10): Search doesn't crash",
        lambda: st_stub.click("Search"),
    )
patched_results = st_stub.session_state["last_results"]
assert patched_results, "expected the stale-shaped results to still populate last_results"
assert all("relative_score_10" in r for r in patched_results), (
    "expected _ensure_relative_scores() to backfill the missing field for every result"
)
assert patched_results[0]["relative_score_10"] == 10.0, (
    "expected the top (full-match) result to be recomputed as exactly 10.0, not left missing or defaulted to 0"
)
assert patched_results[1]["relative_score_10"] == 5.0, (
    f"expected the partial match (4.88/9.76 * 10 = 5.0) to be recomputed correctly, "
    f"got {patched_results[1]['relative_score_10']}"
)
print(f"  -> backfilled relative_score_10 correctly: top={patched_results[0]['relative_score_10']}, "
      f"partial={patched_results[1]['relative_score_10']}")

with mock.patch.object(matcher_mod, "search_symptoms", return_value=list(_stale_matcher_results)):
    run(
        "Stale matcher.py shape: landing-page 'Run Example' summary doesn't crash",
        lambda: st_stub.click(example_button_label),
    )

# "Ask about this in Research Chat" on the stale-shaped top result, then confirm
# the Research Context panel (which also indexes relative_score_10 directly)
# renders cleanly from the backfilled dict.
stale_chat_key = f"chatbtn_{_stale_matcher_results[0]['disease_id']}"
with mock.patch.object(matcher_mod, "search_symptoms", return_value=list(_stale_matcher_results)):
    run("Re-search stale shape before focusing a disease", lambda: st_stub.click("Search"))
    run("Focus Research Chat on the stale-shaped (now-backfilled) top result", lambda: st_stub.click(stale_chat_key))
    assert st_stub.session_state["chat_focus"]["relative_score_10"] == 10.0
    with mock.patch.object(chat_mod, "is_available", return_value=True):
        run("Research Context panel renders cleanly with the backfilled score", None)

# restore real results for anything after this
run("Re-search to restore real last_results after stale-matcher tests", lambda: st_stub.click("Search"))
assert st_stub.session_state.get("last_results")
assert st_stub.session_state["last_results"][0]["disease_id"] != "OMIM:999001"

# ---------------------------------------------------------------------------
# 16. Error handling: rebuild-database failure is caught, not a raw crash
# ---------------------------------------------------------------------------
import src.build_database as build_database_mod  # noqa: E402


def _boom():
    raise RuntimeError("simulated transient Windows file lock")


with mock.patch.object(build_database_mod, "build_database", side_effect=_boom):
    # app.py imported build_database via `from src.build_database import build_database`,
    # so we must patch the name inside app's own module namespace at exec time --
    # easiest is to patch the source module before exec, which we just did; but
    # `from x import y` binds at IMPORT time, and app.py re-imports fresh each
    # exec() via a fresh globals dict, so this patch is picked up correctly.
    run(
        "Sidebar 'Rebuild database' failure is caught with st.error(), not a crash",
        lambda: st_stub.click("Rebuild database from data/ files"),
    )

# ---------------------------------------------------------------------------
# 17. SQLite rebuild -- real end-to-end rebuild via the actual sidebar button,
#     proving the Windows-safe build_database() still works after Phase 3 edits
# ---------------------------------------------------------------------------
t0 = time.time()
run("Sidebar 'Rebuild database' -- REAL rebuild end-to-end", lambda: st_stub.click("Rebuild database from data/ files"))
print(f"  -> real rebuild took {time.time() - t0:.1f}s")

# app should still work immediately after a rebuild (no leaked connection blocking it)
run("App still works immediately after a real rebuild")

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
n_fail = sum(1 for _, ok, _ in RESULTS if not ok)
print("\n" + "=" * 60)
print(f"{len(RESULTS) - n_fail}/{len(RESULTS)} scenarios passed")
if n_fail:
    print("FAILED:")
    for label, ok, err in RESULTS:
        if not ok:
            print(f"  - {label}")
    sys.exit(1)
else:
    print("ALL SCENARIOS PASSED")
