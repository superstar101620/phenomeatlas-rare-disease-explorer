"""
app.py
------
PhenomeAtlas -- a student-built biomedical informatics platform connecting
symptoms, rare diseases, genes, and evidence using real HPO and Orphanet
data.

HOW TO RUN:
    streamlit run app.py

PhenomeAtlas is a data/bioinformatics platform, not an AI product. One
feature inside it (Research Chat) is AI-assisted; everything else --
search, ranking, gene lookups, data-quality reporting, downloadable
reports -- is deterministic code over real public biomedical data.

NAVIGATION
----------
Four primary areas: 🧬 PhenomeAtlas (landing), 🔎 Explore, 💬 Research
Chat, 📊 Data Quality -- plus 🧬 Gene Explorer, 📄 Reports, and
ℹ️ Methodology. There is exactly ONE Research AI implementation
(src/chat.py's chat_mod.ask(), backed by the single shared
st.session_state.chat_history): the landing page's "Research AI" feature
card is an ENTRY POINT ONLY (descriptive text + a pointer to the 💬
Research Chat tab), never a second chat surface. Streamlit has no stable
API to programmatically switch tabs, so that pointer is a plain-language
instruction, not a faked redirect.
"""

import os
import streamlit as st
import plotly.graph_objects as go

from src.config import DB_PATH
from src.theme import CSS, STATUS, SEQUENTIAL, badge_html, kpi_grid_html
from src.matcher import (
    get_all_symptom_names,
    search_symptom_names,
    search_symptoms,
    get_symptom_disease_counts,
    symptom_disease_gene_flow,
    get_disease_full_profile,
    get_all_gene_symbols,
    get_diseases_for_gene,
    get_data_quality_report,
    get_name_conflicts,
    get_build_meta,
)
from src.build_database import build_database
from src import chat as chat_mod
from src import reports as reports_mod

SOURCES_TEXT = (
    "Human Phenotype Ontology (hp.obo, phenotype.hpoa) - hpo.jax.org; "
    "HPO gene-to-disease associations (genes_to_disease.txt); "
    "Orphanet inheritance data (inheritance.xml) - orphadata.com."
)
METHODOLOGY_SUMMARY = (
    "Candidate diseases are ranked by a specificity/rarity-weighted phenotype score computed "
    "over matched HPO symptoms: rarity_weight(symptom) = ln((N_diseases+1)/(N_with_symptom+1)) + 1. "
    "Coverage = matched / symptoms you selected. Specificity = matched / disease's total "
    "known symptoms. Ranking always sorts on the full-precision weighted score, then matched-"
    "symptom count, then coverage, then disease name as a deterministic final tie-breaker -- "
    "diseases can genuinely tie on the underlying score, and the app says so when they do. "
    "The displayed \"Weighted Phenotype Score X.XX/10\" additionally rescales that raw score "
    "relative to the top result in the current search (the best match becomes 10.00) so it "
    "reads on a consistent, honestly-labeled scale -- ranking itself always uses the raw, "
    "full-precision score, never the rounded display value. None of this is a diagnostic "
    "probability or a medical prediction."
)

# A real, working example for the landing page -- both of these are exact
# HPO term names present in this project's live database (verified against
# disease_phenotype at build time), not placeholder text.
EXAMPLE_SYMPTOMS = ["Hearing impairment", "Abnormal vestibular function"]


def _ensure_relative_scores(results):
    """search_symptoms() (src/matcher.py) always sets a "relative_score_10"
    field on every result it returns -- but this app has already broken
    once in production because that guarantee silently didn't hold (a
    KeyError on this exact field, meaning whatever matcher.py was actually
    running at the time -- e.g. a stale cached/compiled copy after an
    upgrade -- predated that field). Rather than trust the guarantee again,
    or paper over a missing field with a fake "0.0" (the ORIGINAL version
    of this bug), this recomputes the field here from "weighted_score" --
    which every version of search_symptoms() has always returned -- using
    the exact same relative-to-this-batch's-top-result formula matcher.py
    itself uses. If matcher.py already provided it, this is a no-op.

    Also defensively backfills "weighted_score_precise" -- the unrounded,
    full-precision weighted score matcher.py now sorts on and the UI uses
    to tell a genuine tie apart from two results that merely display the
    same rounded score -- for the exact same staleness reasons. The true
    unrounded sum can't be reconstructed after the fact, so the fallback
    is the already-rounded "weighted_score" itself: correct enough to
    preserve rank order for any non-tied result, it just can't distinguish
    two results that would only have differed past the 3rd decimal place.
    If matcher.py already provided the real field, this is a no-op.

    Called immediately after every `search_symptoms(...)` call in this
    file so every downstream consumer (Explore cards, the landing-page
    summary, and Research Chat's Research Context panel, which all read
    from these same dicts) sees correct, present values no matter which
    version of matcher.py actually ran the search."""
    if not results:
        return results
    best = results[0].get("weighted_score", 0.0) or 1.0
    for r in results:
        if "relative_score_10" not in r:
            r["relative_score_10"] = round((r.get("weighted_score", 0.0) / best) * 10, 1)
        if "weighted_score_precise" not in r:
            r["weighted_score_precise"] = r.get("weighted_score", 0.0)
    return results


def _why_ranked_explanation(disease, used_symptoms):
    """Builds a short, always-visible explanation of why a candidate disease
    ranked where it did, using ONLY fields search_symptoms() already put on
    this result dict (matched_symptoms, coverage_score, matched_count,
    total_user_symptoms) plus the caller's own list of searched symptom
    names -- never invented text or general AI knowledge, per this
    project's safety policy. Vocabulary is deliberately restricted to
    "candidate disease" / "phenotype match" / "weighted phenotype score" /
    "evidence" / "data quality", and deliberately avoids "probability",
    "diagnosis", "likelihood [the user has]", or "medical prediction" --
    see Methodology for the full policy this mirrors."""
    matched = disease.get("matched_count", 0)
    total_user = disease.get("total_user_symptoms", len(used_symptoms)) or len(used_symptoms)
    coverage_pct = round(disease.get("coverage_score", 0.0) * 100)
    matched_names = {m["name"] for m in disease.get("matched_symptoms", [])}
    unmatched = [s for s in used_symptoms if s not in matched_names]

    if total_user and matched == total_user:
        subject = "Your selected symptom" if total_user == 1 else f"All {total_user} of your selected symptoms"
        return (
            f"{subject} matched this candidate disease. The weighted phenotype score reflects "
            "the specificity/rarity of the matched phenotype associations and their evidence."
        )
    if matched == 0:
        return (
            "None of your selected symptoms are recorded against this candidate disease in the "
            "current dataset, so it has no phenotype match and a weighted phenotype score of 0."
        )
    unmatched_str = ", ".join(unmatched)
    return (
        f"{matched} of your {total_user} selected symptoms matched this candidate disease. "
        f"The unmatched symptom{'s' if len(unmatched) != 1 else ''} ({unmatched_str}) "
        f"{'are' if len(unmatched) != 1 else 'is'} not associated with this disease in the "
        f"current dataset, so coverage is {coverage_pct}%."
    )


# ---------------------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------------------
st.set_page_config(page_title="PhenomeAtlas", page_icon="\U0001f52c", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Make sure the database exists. If not, offer to build it right here.
# ---------------------------------------------------------------------------
if not os.path.exists(DB_PATH):
    st.title("PhenomeAtlas")
    st.markdown(
        '<div class="pa-tagline">A student-built biomedical informatics platform connecting '
        "symptoms, rare diseases, genes, and evidence using real biomedical data.</div>",
        unsafe_allow_html=True,
    )
    st.warning(
        "No database found yet. Make sure your 4 real data files are in the "
        "`data/` folder (see README.md), then click the button below to build "
        "the searchable database. This only needs to be done once."
    )
    if st.button("Build database now", type="primary"):
        with st.spinner("Building database from your local data files... this can take a few minutes."):
            try:
                build_database()
                st.success("Database built successfully! Please refresh the page.")
            except Exception as e:
                st.error(f"Something went wrong while building the database:\n\n{e}")
    st.stop()


# ---------------------------------------------------------------------------
# Cached loaders
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner="Loading symptom list...")
def load_symptom_options():
    return get_all_symptom_names()


@st.cache_data(show_spinner="Loading gene list...")
def load_gene_options():
    return get_all_gene_symbols()


@st.cache_data(show_spinner=False)
def load_quality_report():
    return get_data_quality_report()


@st.cache_data(show_spinner=False)
def load_build_meta():
    return get_build_meta()


symptom_options = load_symptom_options()
gene_options = load_gene_options()
quality_report = load_quality_report()
build_meta = load_build_meta()

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------
st.session_state.setdefault("selected_symptoms", [])
st.session_state.setdefault("symptom_query", "")
st.session_state.setdefault("last_results", None)
st.session_state.setdefault("last_search_symptoms", [])
st.session_state.setdefault("research_mode", False)
st.session_state.setdefault("chat_history", [])
st.session_state.setdefault("chat_focus", None)
st.session_state.setdefault("pending_research_question", None)


def _add_symptom(name):
    if name not in st.session_state.selected_symptoms:
        st.session_state.selected_symptoms.append(name)
    st.session_state.symptom_query = ""


def _remove_symptom(name):
    st.session_state.selected_symptoms = [
        s for s in st.session_state.selected_symptoms if s != name
    ]


def _clear_all_symptoms():
    st.session_state.selected_symptoms = []
    st.session_state.symptom_query = ""


def _run_example():
    """Callback for the landing page's "Run Example" button. Runs a REAL
    search against the live database (the same search_symptoms() the
    Explore tab uses) rather than showing a canned/fabricated result.
    Streamlit has no supported way to switch the active tab from a
    callback, so this sets session state and tells the user (via a toast,
    which is safe to call from a callback) to open Explore themselves --
    consistent with how "Ask about this in Research Chat" is handled."""
    st.session_state.selected_symptoms = list(EXAMPLE_SYMPTOMS)
    st.session_state.symptom_query = ""
    st.session_state.last_results = _ensure_relative_scores(search_symptoms(EXAMPLE_SYMPTOMS, top_n=20))
    st.session_state.last_search_symptoms = list(EXAMPLE_SYMPTOMS)
    st.toast("Example search run on the real database -- open the \U0001f50e Explore tab to see the ranked results.", icon="\U0001f50e")


def _focus_chat_on(disease):
    st.session_state.chat_focus = disease
    # Lets a click on a disease card (in Explore) load that disease's
    # context into Research Chat -- st.toast is safe to call from a widget
    # callback (unlike most st.* output calls) since it queues a
    # notification rather than needing a spot in the page's render tree.
    st.toast(f'Research Chat context set to "{disease["disease_name"]}" -- open the \U0001f4ac Research Chat tab to ask about it.', icon="\U0001f4ac")


# ---------------------------------------------------------------------------
# Research AI -- shared submission/rendering helpers.
#
# These back the ONE Research AI implementation in the app: the dedicated
# Research Chat tab. (The landing page's "Research AI" feature card is a
# non-interactive entry point that links to this tab -- it has no input
# box, no button, and no conversation state of its own.)
# ---------------------------------------------------------------------------

def _clear_research_chat():
    st.session_state.chat_history = []
    st.session_state.chat_focus = None
    st.session_state.pending_research_question = None


def _build_research_ai_context():
    return {
        "selected_symptoms": st.session_state.last_search_symptoms,
        "disease": st.session_state.chat_focus,
        "top_results": (st.session_state.last_results or [])[:5],
        "sources": SOURCES_TEXT,
    }


def _process_pending_research_question():
    """The single place that actually calls chat_mod.ask(). Call this
    AFTER rendering any pre-existing conversation history (via
    _render_research_ai_conversation()) -- it renders the new question
    and answer itself, immediately (question first, then two real loading
    stages, then the answer), so don't also re-render history afterward
    or the new turn will show up twice."""
    pending = st.session_state.get("pending_research_question")
    if not pending:
        return
    st.session_state.chat_history.append({"role": "user", "content": pending})
    with st.chat_message("user"):
        st.markdown(pending)
    with st.chat_message("assistant"):
        with st.spinner("Preparing Research AI context..."):
            context = _build_research_ai_context()
            history = st.session_state.chat_history[:-1][-6:]
        with st.spinner("Research AI is analyzing..."):
            try:
                answer = chat_mod.ask(pending, context=context, history=history)
            except Exception as e:  # belt-and-suspenders -- chat_mod.ask() already
                # catches its own API errors, but this guarantees the app itself
                # never crashes on an unexpected Research AI failure either.
                answer = (
                    "Research AI hit an unexpected error and couldn't respond: "
                    f"`{type(e).__name__}: {e}`. Every other part of PhenomeAtlas "
                    "is unaffected -- try asking again."
                )
        st.markdown(answer)
    st.session_state.chat_history.append({"role": "assistant", "content": answer})
    st.session_state.pending_research_question = None


def _render_research_ai_conversation():
    for turn in st.session_state.chat_history:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### PhenomeAtlas")
    st.caption("Phenotype → disease → gene → evidence, built on real HPO + Orphanet data.")
    st.toggle(
        "Research Mode",
        key="research_mode",
        help="Off = plain-language view. On = shows HPO IDs, evidence codes, raw "
             "frequency values, raw scores, dataset version, and extra QC detail "
             "throughout the app.",
    )
    st.divider()
    st.markdown(
        f"**{int(quality_report.get('coverage', {}).get('total_diseases', 0)):,}** diseases &nbsp;·&nbsp; "
        f"**{len(symptom_options):,}** symptoms &nbsp;·&nbsp; **{len(gene_options):,}** genes"
    )
    if st.session_state.research_mode:
        st.caption(
            f"HPO release: {build_meta.get('phenotype_hpoa_version', 'unknown')} · "
            f"DB built: {build_meta.get('built_at_utc', 'unknown')}"
        )
    if st.button("Rebuild database from data/ files"):
        with st.spinner("Rebuilding database..."):
            try:
                build_database()
                st.cache_data.clear()
                st.success("Rebuilt! Please refresh the page.")
            except Exception as e:
                st.error(f"Something went wrong while rebuilding the database:\n\n{e}")

# ---------------------------------------------------------------------------
# Header -- always-visible brand line + safety disclaimer (every tab)
# ---------------------------------------------------------------------------
st.markdown(
    '<div style="font-size:1.05rem;font-weight:700;color:#1c4f82;">\U0001f9ec PhenomeAtlas</div>',
    unsafe_allow_html=True,
)
st.warning(
    "**PhenomeAtlas does not diagnose anyone.** It ranks candidate diseases by "
    "phenotype overlap and shows the underlying evidence for educational and "
    "research exploration. Always consult a qualified clinician or genetic "
    "counselor.",
    icon="⚠️",
)

tab_home, tab_explore, tab_chat, tab_quality, tab_genes, tab_reports, tab_methods = st.tabs(
    ["\U0001f9ec PhenomeAtlas", "\U0001f50e Explore", "\U0001f4ac Research Chat",
     "\U0001f4ca Data Quality", "\U0001f9ec Gene Explorer", "\U0001f4c4 Reports", "ℹ️ Methodology"]
)

# ===========================================================================
# TAB: PhenomeAtlas (landing)
# ===========================================================================
with tab_home:
    st.markdown('<div class="pa-hero">', unsafe_allow_html=True)
    st.markdown('<div class="pa-hero-title">PHENOMEATLAS</div>', unsafe_allow_html=True)
    st.markdown('<div class="pa-hero-flow">From phenotype → disease → gene → evidence.</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="pa-hero-desc">A biomedical informatics platform that connects clinical '
        "symptoms to candidate rare diseases, the genes known to cause them, and the underlying "
        "evidence -- computed entirely from real, public biomedical datasets (the Human Phenotype "
        "Ontology and Orphanet). Built as a research and education exploration tool, not a "
        "diagnostic product.</div>",
        unsafe_allow_html=True,
    )
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)

    fcol1, fcol2, fcol3 = st.columns(3)
    with fcol1:
        with st.container(border=True):
            st.markdown('<div class="pa-feature-icon">\U0001f50e</div>', unsafe_allow_html=True)
            st.markdown('<div class="pa-feature-title">Phenotype Explorer</div>', unsafe_allow_html=True)
            st.markdown(
                '<div class="pa-feature-desc">Select the symptoms you want to investigate and get a '
                "ranked list of candidate rare diseases, scored by an evidence-weighted phenotype match "
                "-- with the exact matched and unmatched symptoms shown for every result.</div>",
                unsafe_allow_html=True,
            )
            st.caption("Open the **\U0001f50e Explore** tab above to use it.")
    with fcol2:
        with st.container(border=True):
            st.markdown('<div class="pa-feature-icon">\U0001f9ec</div>', unsafe_allow_html=True)
            st.markdown('<div class="pa-feature-title">Gene & Disease Explorer</div>', unsafe_allow_html=True)
            st.markdown(
                '<div class="pa-feature-desc">Look up a gene directly and see every disease it is '
                "linked to, the strength of that association (Mendelian / Polygenic / Unknown), and "
                "each disease's known symptom profile and inheritance pattern.</div>",
                unsafe_allow_html=True,
            )
            st.caption("Open the **\U0001f9ec Gene Explorer** tab above to use it.")
    with fcol3:
        with st.container(border=True):
            st.markdown('<div class="pa-accent-bar"></div>', unsafe_allow_html=True)
            st.markdown(
                '<div class="pa-feature-title">\U0001f916 Research AI'
                '<span class="pa-ai-badge">AI-assisted feature</span></div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                '<div class="pa-feature-desc">Ask questions about your search results, a gene, or an '
                "inheritance pattern, grounded in PhenomeAtlas's own data. It never diagnoses or "
                "estimates personal risk -- see Methodology for the full safety policy.</div>",
                unsafe_allow_html=True,
            )
            if chat_mod.is_available():
                st.caption("Open the **\U0001f4ac Research Chat** tab above to use it.")
            else:
                st.caption(chat_mod.unavailable_reason())

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### How it works")
    steps = [
        ("1", "Enter symptoms", "Select one or more real HPO symptoms in Explore."),
        ("2", "Rank candidate diseases", "PhenomeAtlas scores every disease by evidence-weighted phenotype overlap."),
        ("3", "Explore genes & evidence", "See the genes, inheritance pattern, and evidence tier behind each match."),
        ("4", "Ask Research AI", "Get a grounded, plain-language explanation of any result."),
    ]
    step_cols = st.columns(4)
    for col, (num, title, desc) in zip(step_cols, steps):
        with col:
            st.markdown(
                f'<span class="pa-step-num">{num}</span><span class="pa-step-title">{title}</span>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<div class="pa-step-desc">{desc}</div>', unsafe_allow_html=True)

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### See it in action")
    st.caption("This runs a real search against PhenomeAtlas's live database -- not a canned screenshot.")
    st.button(
        f"▶ Run Example: {' + '.join(EXAMPLE_SYMPTOMS)} →",
        type="primary", on_click=_run_example,
    )
    if st.session_state.last_search_symptoms == EXAMPLE_SYMPTOMS and st.session_state.last_results is not None:
        if st.session_state.last_results:
            top = st.session_state.last_results[0]
            st.success(
                f"Found {len(st.session_state.last_results)} candidate disease(s). Top match: "
                f"**{top['disease_name']}** (Weighted Phenotype Score {top['relative_score_10']:.2f}/10, "
                f"matched {top['matched_count']}/{top['total_user_symptoms']} symptoms). Open the "
                "**\U0001f50e Explore** tab above to see the full ranked list and every disease card."
            )
        else:
            st.info("The example search ran but found no matching diseases in the current database.")

# ===========================================================================
# TAB: Explore
# ===========================================================================
with tab_explore:
    st.subheader("Search symptoms")
    st.caption(
        "Type a symptom name or a common alternate term -- PhenomeAtlas matches real HPO "
        "terms directly and via HPO's own published synonyms (never an invented synonym)."
    )

    query = st.text_input(
        "Type a symptom...",
        key="symptom_query",
        placeholder="e.g. seiz, hearing loss, deafness, short stature",
        label_visibility="collapsed",
    )

    if query and len(query) >= 2:
        suggestions = search_symptom_names(query, limit=8, exclude=st.session_state.selected_symptoms)
        if suggestions:
            st.caption("Select a symptom:")
            cols = st.columns(min(len(suggestions), 4))
            for i, s in enumerate(suggestions):
                col = cols[i % len(cols)]
                label = s["name"] if not st.session_state.research_mode else f"{s['name']}  ({s['hpo_id']})"
                col.button(
                    label, key=f"suggest_{s['hpo_id']}_{i}", on_click=_add_symptom, args=(s["name"],)
                )
                if s.get("matched_via_synonym"):
                    col.caption(
                        f'You searched "{query}" → Matched HPO term via synonym '
                        f'"{s["matched_via_synonym"]}"'
                    )
        else:
            st.caption("No matching symptoms found.")

    if st.session_state.selected_symptoms:
        st.write("")
        chip_cols = st.columns(min(len(st.session_state.selected_symptoms), 6) or 1)
        for i, name in enumerate(st.session_state.selected_symptoms):
            chip_cols[i % len(chip_cols)].button(
                f"{name}  ✕", key=f"chip_{name}", on_click=_remove_symptom, args=(name,)
            )
        c1, c2, c3 = st.columns([1, 1, 3])
        c1.button("Clear all", on_click=_clear_all_symptoms)
        search_clicked = c2.button("Search", type="primary")
    else:
        st.caption("No symptoms selected yet.")
        search_clicked = False

    top_n = st.slider("Number of diseases to display", min_value=5, max_value=50, value=20)

    if search_clicked:
        with st.spinner("Analyzing phenotypes and ranking disease candidates..."):
            st.session_state.last_results = _ensure_relative_scores(
                search_symptoms(st.session_state.selected_symptoms, top_n=top_n)
            )
            st.session_state.last_search_symptoms = list(st.session_state.selected_symptoms)

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)

    results = st.session_state.last_results
    used_symptoms = st.session_state.last_search_symptoms

    if results is None:
        st.info("Select one or more symptoms above, then click **Search** (or try the example on the **PhenomeAtlas** tab).")
    elif not results:
        st.info("No diseases found matching those symptoms. Try different or fewer symptoms.")
    else:
        st.success(f"Found {len(results)} candidate disease(s), ranked by phenotype-matching score.")

        # ---- Chart A: Top Phenotype Matches ----
        top_for_chart = results[: min(10, len(results))]
        fig_a = go.Figure(go.Bar(
            x=[r["weighted_score"] for r in top_for_chart][::-1],
            y=[r["disease_name"] for r in top_for_chart][::-1],
            orientation="h",
            marker_color=SEQUENTIAL[3],
            text=[f"{r['weighted_score']:.1f}" for r in top_for_chart][::-1],
            textposition="outside",
            hovertemplate="%{y}<br>Phenotype-matching score: %{x:.2f}<extra></extra>",
        ))
        fig_a.update_layout(
            title="Top Phenotype Matches — relative phenotype-matching score (NOT a probability)",
            height=80 + 32 * len(top_for_chart),
            margin=dict(l=10, r=30, t=45, b=10),
            plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb",
            xaxis_title="Relative phenotype-matching score",
        )
        st.plotly_chart(fig_a, use_container_width=True)

        # ---- Chart E: Symptom Specificity ----
        specificity = get_symptom_disease_counts(used_symptoms)
        specificity_sorted = sorted(specificity, key=lambda s: (s["disease_count"] is None, s["disease_count"]))
        fig_e = go.Figure(go.Bar(
            x=[s["disease_count"] for s in specificity_sorted],
            y=[s["name"] for s in specificity_sorted],
            orientation="h",
            marker_color=SEQUENTIAL[2],
            text=[f"{s['disease_count']:,}" if s["disease_count"] is not None else "n/a" for s in specificity_sorted],
            textposition="outside",
            hovertemplate="%{y}<br>Associated with %{x} disease(s) in the database<extra></extra>",
        ))
        fig_e.update_layout(
            title="Symptom Specificity — fewer diseases = rarer symptom = more weight in ranking",
            height=80 + 32 * len(specificity_sorted),
            margin=dict(l=10, r=30, t=45, b=10),
            plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb",
            xaxis_title="Number of diseases associated with this symptom",
        )
        st.plotly_chart(fig_e, use_container_width=True)

        # ---- Chart F: Symptom -> Disease -> Gene (current results only) ----
        flow = symptom_disease_gene_flow(results, max_diseases=min(5, len(results)))
        if flow["nodes"]:
            kind_color = {"symptom": SEQUENTIAL[1], "disease": SEQUENTIAL[3], "gene": "#0ca30c"}
            node_colors = [kind_color[k] for k in flow["node_kind"]]
            fig_f = go.Figure(go.Sankey(
                node=dict(
                    label=flow["nodes"], color=node_colors, pad=14, thickness=14,
                    line=dict(color="white", width=0.5),
                ),
                link=dict(
                    source=[l["source"] for l in flow["links"]],
                    target=[l["target"] for l in flow["links"]],
                    value=[l["value"] for l in flow["links"]],
                ),
            ))
            fig_f.update_layout(
                title="Current Symptom → Disease → Gene (top results only)",
                height=90 + 26 * len(flow["nodes"]),
                margin=dict(l=10, r=10, t=45, b=10),
                font_size=12,
            )
            st.plotly_chart(fig_f, use_container_width=True)
            st.caption("Blue = your symptoms, dark blue = top matched diseases, green = associated genes.")

        st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
        st.subheader("Ranked candidate diseases")
        st.caption(
            "Results are ordered using the full-precision weighted score. Displayed scores "
            "are rounded for readability."
        )

        # Ranking order is fixed by matcher.py: full-precision weighted score (desc),
        # then matched-symptom count (desc), then coverage (desc), then disease name
        # (asc) as a deterministic final tie-breaker -- the UI below only ever
        # *reports* on that order, never re-sorts. This walk detects genuine ties
        # (same weighted_score_precise to within float noise) so the card for #2 can
        # say plainly "tied with #1" instead of implying a real gap that isn't there.
        group_start_rank = 1
        group_score = None
        for rank, disease in enumerate(results, start=1):
            precise = disease.get("weighted_score_precise", disease.get("weighted_score", 0.0))
            if group_score is None or abs(precise - group_score) >= 1e-9:
                group_score = precise
                group_start_rank = rank
            tied_with_earlier = rank != group_start_rank

            with st.container(border=True):
                header_col, badge_col = st.columns([4, 1])
                header_col.markdown(f"#### #{rank} — {disease['disease_name']}")
                badge_col.markdown(badge_html(disease["confidence_label"]), unsafe_allow_html=True)

                if st.session_state.research_mode:
                    st.caption(f"Disease ID: `{disease['disease_id']}`")

                # search_symptoms() always sets relative_score_10 on every result it
                # returns (see matcher.py) -- indexed directly rather than via
                # .get(..., 0) so a genuinely missing field fails loudly instead of
                # silently rendering a misleading "0.0/10" next to a real match.
                st.metric("Weighted Phenotype Score", f"{disease['relative_score_10']:.2f} / 10")
                if tied_with_earlier:
                    st.caption(
                        f"Same weighted score as #{group_start_rank} — ordered using "
                        "matched-symptom count, coverage, and final deterministic tie-breaker."
                    )
                if st.session_state.research_mode:
                    st.caption(
                        f"Raw full-precision weighted phenotype score (the actual ranking key): "
                        f"`{precise:.6f}`"
                    )

                m2, m3, m4 = st.columns(3)
                m2.metric("Coverage", f"{disease['coverage_score']*100:.0f}%")
                m3.metric("Specificity", f"{disease['specificity_score']*100:.0f}%")
                m4.metric("Matched", f"{disease['matched_count']}/{disease['total_user_symptoms']}")

                gene_str = (
                    ", ".join(f"{g['symbol']} ({g['association_type'].title()})" for g in disease["genes"])
                    if disease["genes"] else "No known gene recorded in this dataset"
                )
                st.markdown(f"**Genes:** {gene_str}")
                st.markdown(
                    f"**Inheritance:** {disease['inheritance']}"
                    + (f" _(source: {disease['inheritance_source']})_" if disease["inheritance_source"] else "")
                )

                st.markdown("**Why did this rank?**")
                st.write(_why_ranked_explanation(disease, used_symptoms))

                with st.expander("Matched symptoms & evidence"):
                    matched_names = {m["name"] for m in disease["matched_symptoms"]}
                    matched_by_name = {m["name"]: m for m in disease["matched_symptoms"]}
                    st.markdown("**Your searched symptoms:**")
                    for name in used_symptoms:
                        if name in matched_names:
                            m = matched_by_name[name]
                            extra = f" · HPO: `{m['hpo_id']}`" if st.session_state.research_mode else ""
                            st.markdown(
                                f'<span class="pa-match-yes">✓</span> **{name}** — {badge_html(m["evidence_label"])} '
                                f'&nbsp; frequency: {m["frequency_label"]} &nbsp; '
                                f'score contribution: `{m["rarity_weight"]}`{extra}',
                                unsafe_allow_html=True,
                            )
                        else:
                            st.markdown(
                                f'<span class="pa-match-no">—</span> {name} '
                                f'_(not in this disease\'s known symptom profile)_',
                                unsafe_allow_html=True,
                            )

                    st.caption(
                        f"This candidate disease matched {disease['matched_count']} of your "
                        f"{disease['total_user_symptoms']} searched symptom(s). Coverage = fraction of "
                        "your searched symptoms this disease explains. Specificity = fraction of this "
                        "disease's total symptom profile you matched. The weighted phenotype score "
                        "additionally up-weights rarer, more specific symptoms and their evidence, then "
                        "is shown here relative to this search's top result on a 0–10 scale. None of "
                        "these is a diagnostic probability."
                    )

                if disease["unmatched_disease_symptoms"]:
                    with st.expander("Other known symptoms"):
                        st.caption("_(not part of your search)_")
                        st.write(", ".join(disease["unmatched_disease_symptoms"]))

                st.button(
                    "\U0001f4ac Ask about this in Research Chat",
                    key=f"chatbtn_{disease['disease_id']}",
                    on_click=_focus_chat_on, args=(disease,),
                )

# ===========================================================================
# TAB: Research Chat  (the ONE Research AI implementation)
# ===========================================================================
with tab_chat:
    st.subheader("Research Chat")
    st.caption(
        "The one AI-assisted feature of PhenomeAtlas -- it can explain your current search "
        "results in plain language, grounded in this project's actual data. It cannot "
        "diagnose, estimate personal risk, or recommend treatment — see Methodology "
        "for the full safety policy."
    )

    if not chat_mod.is_available():
        st.info(chat_mod.unavailable_reason(), icon="\U0001f511")
        st.caption("Every other part of PhenomeAtlas works normally without this key.")
    else:
        focus = st.session_state.chat_focus
        if focus:
            with st.container(border=True):
                st.markdown("##### Research Context")
                st.markdown(f"**Disease:** {focus['disease_name']}  ·  `{focus['disease_id']}`")

                matched_names = [m["name"] for m in focus.get("matched_symptoms", [])]
                unmatched_selected = [
                    s for s in st.session_state.last_search_symptoms
                    if s not in {m["name"] for m in focus.get("matched_symptoms", [])}
                ]
                st.markdown(
                    "**Matched phenotypes:** "
                    + (", ".join(f"✓ {n}" for n in matched_names) if matched_names else "(none)")
                )
                if unmatched_selected:
                    st.markdown("**Not matched:** " + ", ".join(f"— {n}" for n in unmatched_selected))

                cq1, cq2, cq3, cq4 = st.columns(4)
                # Same guarantee as the Explore disease cards -- indexed directly,
                # not defaulted, so staleness/bugs surface instead of hiding as "0.0".
                cq1.metric("Weighted Phenotype Score", f"{focus['relative_score_10']:.2f}/10")
                cq2.metric("Coverage", f"{focus.get('coverage_score', 0)*100:.0f}%")
                cq3.metric("Specificity", f"{focus.get('specificity_score', 0)*100:.0f}%")
                cq4.metric("Evidence", focus.get("confidence_label", "n/a"))

                gene_str = (
                    ", ".join(f"{g['symbol']} ({g['association_type'].title()})" for g in focus.get("genes", []))
                    if focus.get("genes") else "No known gene recorded"
                )
                st.markdown(
                    f"**Genes:** {gene_str}  ·  **Inheritance:** {focus.get('inheritance', 'Not available')}"
                )
        elif st.session_state.last_results:
            st.caption(
                "Chat context: your most recent search results (click \"Ask about this in Research "
                "Chat\" on a specific disease card in Explore for a focused Research Context view)."
            )
        else:
            st.caption("No active search yet — run a search in Explore for grounded answers, or ask a general question.")

        st.markdown("**Suggested questions:**")
        sq_cols = st.columns(len(chat_mod.SUGGESTED_QUESTIONS))
        clicked_suggestion = None
        for i, q in enumerate(chat_mod.SUGGESTED_QUESTIONS):
            if sq_cols[i].button(q, key=f"sq_{i}"):
                clicked_suggestion = q
        if clicked_suggestion:
            st.session_state.pending_research_question = clicked_suggestion

        _render_research_ai_conversation()  # pre-existing turns, if any

        user_question = st.chat_input("Ask about your results, a gene, or an inheritance pattern...")
        if user_question:
            st.session_state.pending_research_question = user_question

        _process_pending_research_question()  # renders the new turn itself, if any

        if st.session_state.chat_history:
            st.button("New Question / Clear Chat", key="full_clear_chat", on_click=_clear_research_chat)

# ===========================================================================
# TAB: Data Quality
# ===========================================================================
with tab_quality:
    st.subheader("Data quality & validation")
    st.caption("Every number here is computed directly from the raw source files at build time.")

    coverage = quality_report.get("coverage", {})
    cleaning = quality_report.get("cleaning", {})
    evidence = quality_report.get("evidence", {})
    validation = quality_report.get("validation", {})
    consistency = quality_report.get("consistency", {})
    integrity = quality_report.get("integrity", {})

    st.markdown(
        kpi_grid_html([
            (f"{int(quality_report.get('ontology', {}).get('hpo_terms_loaded', 0)):,}", "HPO Terms"),
            (f"{int(coverage.get('total_symptom_links', 0)):,}", "Disease-Symptom Links"),
            (f"{int(coverage.get('total_gene_links', 0)):,}", "Disease-Gene Links"),
            (f"{int(coverage.get('total_inheritance_records_loaded', 0)):,}", "Inheritance Records"),
            (f"{evidence.get('pct_symptom_rows_with_frequency_data', '0')}%", "Frequency Coverage"),
        ]),
        unsafe_allow_html=True,
    )

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("##### Evidence Quality")
        codes = [
            ("Strong (PCS)", int(evidence.get("symptom_rows_evidence_PCS", 0)), STATUS["Strong"]["color"]),
            ("Moderate (TAS)", int(evidence.get("symptom_rows_evidence_TAS", 0)), STATUS["Moderate"]["color"]),
            ("Limited (IEA)", int(evidence.get("symptom_rows_evidence_IEA", 0)), STATUS["Limited"]["color"]),
        ]
        fig_b = go.Figure(go.Bar(
            x=[c[0] for c in codes], y=[c[1] for c in codes], marker_color=[c[2] for c in codes],
            text=[f"{c[1]:,}" for c in codes], textposition="outside",
        ))
        fig_b.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10),
                             plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb",
                             yaxis_title="Symptom-disease annotation rows")
        st.plotly_chart(fig_b, use_container_width=True)

        st.markdown("##### Frequency Coverage")
        freq_specified = int(evidence.get("symptom_rows_with_frequency_data", 0))
        freq_total = int(coverage.get("total_symptom_links", 1)) or 1
        fig_c = go.Figure(go.Bar(
            x=["Frequency specified", "Frequency not specified"],
            y=[freq_specified, freq_total - freq_specified],
            marker_color=[SEQUENTIAL[3], "#d8dee6"],
            text=[f"{freq_specified:,}", f"{freq_total - freq_specified:,}"], textposition="outside",
        ))
        fig_c.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10),
                             plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb")
        st.plotly_chart(fig_c, use_container_width=True)

    with col_b:
        st.markdown("##### Disease-Gene Coverage")
        with_gene = int(coverage.get("diseases_with_gene_data", 0))
        without_gene = int(coverage.get("diseases_without_gene_data", 0))
        fig_d = go.Figure(go.Bar(
            x=["Diseases with genes", "Diseases without genes"],
            y=[with_gene, without_gene],
            marker_color=[SEQUENTIAL[3], "#d8dee6"],
            text=[f"{with_gene:,}", f"{without_gene:,}"], textposition="outside",
        ))
        fig_d.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10),
                             plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb")
        st.plotly_chart(fig_d, use_container_width=True)

        st.markdown("##### Cleaning pipeline")
        stages = [
            ("Raw rows", int(cleaning.get("phenotype_raw_rows", 0))),
            ("Negative annotations removed", -int(cleaning.get("phenotype_negative_qualifier_rows_removed", 0))),
            ("Non-symptom rows removed", -int(cleaning.get("phenotype_non_phenotypic_aspect_rows_removed", 0))),
            ("Duplicates removed", -int(cleaning.get("phenotype_duplicate_rows_removed", 0))),
            ("Clean rows kept", int(cleaning.get("phenotype_clean_rows", 0))),
        ]
        fig_clean = go.Figure(go.Bar(
            x=[s[1] for s in stages], y=[s[0] for s in stages], orientation="h",
            marker_color=[SEQUENTIAL[0], "#c43d3d", "#c43d3d", "#c43d3d", SEQUENTIAL[3]],
            text=[f"{s[1]:,}" for s in stages], textposition="outside",
        ))
        fig_clean.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10),
                                 plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb")
        st.plotly_chart(fig_clean, use_container_width=True)

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.info(coverage.get("note_omim_inheritance_structural_gap", ""), icon="\U0001f4cc")

    # ---- Explicit, individually-named QA/QC checks ----
    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### QA/QC checks")
    st.caption(
        "Named checks run against the real parsed data at build time (src/data_quality.py). "
        "A check reporting 0 problems is reported as 0, not omitted."
    )

    def _qc_row(icon, label, detail):
        st.markdown(f"{icon} **{label}** — {detail}")

    phen_missing = int(integrity.get("phenotype_rows_missing_identifiers_removed", 0))
    gene_missing = int(integrity.get("gene_rows_missing_identifiers_removed", 0))
    total_missing_id = phen_missing + gene_missing
    _qc_row(
        "✅" if total_missing_id == 0 else "⚠️",
        "Missing identifiers (disease/HPO/gene IDs)",
        f"{phen_missing} phenotype row(s) and {gene_missing} gene row(s) with no disease ID, HPO "
        "ID, or gene symbol were found and removed during parsing.",
    )

    dup_removed = int(cleaning.get("phenotype_duplicate_rows_removed", 0)) + int(cleaning.get("genes_duplicate_rows_removed", 0))
    _qc_row(
        "✅",
        "Duplicate rows",
        f"{dup_removed} duplicate (disease, symptom) or (disease, gene) row(s) detected and "
        "collapsed to a single row.",
    )

    invalid_hpo = int(integrity.get("phenotype_rows_with_unresolvable_hpo_id", 0))
    distinct_invalid = int(integrity.get("distinct_unresolvable_hpo_ids", 0))
    _qc_row(
        "✅" if invalid_hpo == 0 else "⚠️",
        "Invalid / unresolvable HPO term references",
        f"{invalid_hpo} disease-symptom row(s) reference {distinct_invalid} distinct HPO ID(s) that "
        "don't resolve to any current or alternate term in hp.obo (kept in the database with the "
        "raw code shown as a fallback name, never silently dropped).",
    )

    orphan_gene = int(integrity.get("gene_records_orphaned_from_phenotype_data", 0))
    orphan_inh = int(integrity.get("inheritance_records_orphaned_from_phenotype_data", 0))
    _qc_row(
        "ℹ️",
        "Orphan cross-references",
        f"{orphan_gene} disease(s) have gene data but no symptom data in phenotype.hpoa, and "
        f"{orphan_inh} have inheritance data but no symptom data — expected, since each source "
        "file has independent disease coverage, not a defect.",
    )

    placeholder_genes = int(cleaning.get("genes_placeholder_symbol_rows_removed", 0))
    malformed_inh = int(integrity.get("malformed_inheritance_disorder_rows_removed", 0))
    total_malformed = placeholder_genes + malformed_inh
    _qc_row(
        "✅" if total_malformed == 0 else "⚠️",
        "Malformed source records / parsing errors",
        f"{placeholder_genes} gene row(s) used a placeholder \"-\" symbol (no real gene symbol) and "
        f"{malformed_inh} Orphanet disorder record(s) had no OrphaCode — both removed during parsing.",
    )

    st.markdown("##### Flagged name inconsistencies")
    st.caption(
        f"{consistency.get('diseases_with_inconsistent_names_same_source', 0)} diseases have more than "
        f"one name spelling within phenotype.hpoa; "
        f"{consistency.get('diseases_with_name_conflict_across_sources', 0)} disagree between "
        f"phenotype.hpoa and inheritance.xml. Validation pass rate: "
        f"{validation.get('pct_diseases_passing_validation', '?')}%."
    )
    conflicts = get_name_conflicts(limit=25)
    if conflicts:
        st.dataframe(
            [{"Type": c["type"].replace("_", " ").title(), "Disease ID": c["disease_id"], "Detail": c["detail"]} for c in conflicts],
            use_container_width=True, hide_index=True,
        )

# ===========================================================================
# TAB: Gene Explorer
# ===========================================================================
with tab_genes:
    st.subheader("Explore a gene directly")
    st.caption(
        "Many genes cause more than one disease (pleiotropy). Pick a gene to see "
        "every disease it's linked to, the strength of that association, and each "
        "disease's known phenotypes and inheritance pattern."
    )
    selected_gene = st.selectbox(
        "Gene symbol", options=gene_options, index=None, placeholder="e.g. FGFR3, COL2A1, LMNA"
    )

    if selected_gene:
        try:
            with st.spinner("Preparing evidence..."):
                gene_diseases = get_diseases_for_gene(selected_gene)
        except Exception as e:
            st.error(f"Couldn't load data for this gene: `{type(e).__name__}: {e}`")
            gene_diseases = []

        with st.container(border=True):
            st.markdown(f"### {selected_gene}")
            st.metric("Associated diseases", len(gene_diseases))

        if gene_diseases:
            fig_g = go.Figure(go.Bar(
                x=[d["symptom_count"] for d in gene_diseases][:15][::-1],
                y=[d["disease_name"] for d in gene_diseases][:15][::-1],
                orientation="h",
                marker_color=SEQUENTIAL[2],
                text=[str(d["symptom_count"]) for d in gene_diseases][:15][::-1],
                textposition="outside",
            ))
            fig_g.update_layout(
                title=f"Known phenotype-profile size per disease linked to {selected_gene}",
                height=80 + 30 * min(15, len(gene_diseases)),
                margin=dict(l=10, r=30, t=45, b=10),
                plot_bgcolor="#fcfcfb", paper_bgcolor="#fcfcfb",
                xaxis_title="Number of known symptoms recorded for the disease",
            )
            st.plotly_chart(fig_g, use_container_width=True)

        assoc_order = {"MENDELIAN": 0, "POLYGENIC": 1, "UNKNOWN": 2}
        for d in sorted(gene_diseases, key=lambda d: assoc_order.get(d["association_type"], 3)):
            with st.container(border=True):
                st.markdown(f"**{d['disease_name']}**" + (f"  `{d['disease_id']}`" if st.session_state.research_mode else ""))
                st.markdown(badge_html(d["association_type"], kind="assoc"), unsafe_allow_html=True)
                st.caption(
                    f"Inheritance: {d['inheritance']}"
                    + (f" (source: {d['inheritance_source']})" if d["inheritance_source"] else "")
                    + f" · {d['symptom_count']} known symptoms"
                )
                with st.expander(f"View known symptom profile — {d['disease_name']}"):
                    try:
                        profile = get_disease_full_profile(d["disease_id"])
                    except Exception as e:
                        profile = None
                        st.error(f"Couldn't load the symptom profile: `{type(e).__name__}: {e}`")
                    if profile and profile["symptoms"]:
                        names = [s["name"] for s in profile["symptoms"]]
                        st.write(", ".join(names[:40]))
                        if len(names) > 40:
                            st.caption(f"...and {len(names) - 40} more known symptom(s).")
                    elif profile is not None:
                        st.caption("No symptom profile recorded for this disease.")
        st.caption(
            "**Mendelian** = classic single-gene causal link. **Polygenic** = contributes among "
            "multiple genes. **Unknown** = link recorded but its mechanism/strength isn't "
            "characterized in the source data — shown honestly rather than implied equal."
        )

# ===========================================================================
# TAB: Reports
# ===========================================================================
with tab_reports:
    st.subheader("Downloadable reports")

    st.markdown("##### A. Search results")
    if st.session_state.last_results:
        colA1, colA2 = st.columns(2)
        try:
            csv_bytes = reports_mod.export_csv(st.session_state.last_results)
            colA1.download_button(
                "Download Results (CSV)", data=csv_bytes,
                file_name="phenomeatlas_results.csv", mime="text/csv",
            )
        except Exception as e:
            colA1.error(f"Couldn't generate the CSV file: `{type(e).__name__}: {e}`")
        try:
            xlsx_bytes = reports_mod.export_excel(st.session_state.last_results)
            colA2.download_button(
                "Download Results (Excel)", data=xlsx_bytes,
                file_name="phenomeatlas_results.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        except Exception as e:
            colA2.error(
                "Couldn't generate the Excel file -- this usually means the `openpyxl` package "
                f"isn't installed (`{type(e).__name__}`). Run `pip install openpyxl` and try again."
            )
    else:
        st.caption("Run a search in Explore first.")

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### B. Disease report (PDF)")
    if st.session_state.last_results:
        disease_choice = st.selectbox(
            "Choose a disease from your last search",
            options=st.session_state.last_results,
            format_func=lambda d: f"{d['disease_name']} ({d['disease_id']})",
        )
        if not reports_mod.pdf_available():
            st.info(
                "PDF generation needs the `fpdf2` package. Run `pip install fpdf2` "
                "and restart the app to enable this.", icon="\U0001f4e6",
            )
        elif st.button("Download Disease Report"):
            try:
                pdf_bytes = reports_mod.generate_disease_report_pdf(
                    disease_choice, st.session_state.last_search_symptoms, SOURCES_TEXT
                )
                st.download_button(
                    "Save PDF", data=pdf_bytes,
                    file_name=f"phenomeatlas_{disease_choice['disease_id'].replace(':', '_')}.pdf",
                    mime="application/pdf",
                )
            except Exception as e:
                st.error(f"Couldn't generate the PDF report: `{type(e).__name__}: {e}`")
    else:
        st.caption("Run a search in Explore first.")

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### C. Full research report (PDF)")
    if not reports_mod.pdf_available():
        st.info(
            "PDF generation needs the `fpdf2` package. Run `pip install fpdf2` and "
            "restart the app to enable this.", icon="\U0001f4e6",
        )
    elif st.session_state.last_results:
        if st.button("Generate Research Report"):
            try:
                pdf_bytes = reports_mod.generate_research_report_pdf(
                    st.session_state.last_search_symptoms,
                    st.session_state.last_results,
                    quality_report,
                    METHODOLOGY_SUMMARY,
                    SOURCES_TEXT,
                )
                st.download_button(
                    "Save Research Report PDF", data=pdf_bytes,
                    file_name="phenomeatlas_research_report.pdf", mime="application/pdf",
                )
            except Exception as e:
                st.error(f"Couldn't generate the research report: `{type(e).__name__}: {e}`")
    else:
        st.caption("Run a search in Explore first.")

    st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
    st.markdown("##### D. Research Chat transcript")
    if st.session_state.chat_history:
        try:
            txt_bytes = reports_mod.export_chat_txt(st.session_state.chat_history)
            st.download_button(
                "Download Chat (TXT)", data=txt_bytes,
                file_name="phenomeatlas_chat.txt", mime="text/plain",
            )
        except Exception as e:
            st.error(f"Couldn't generate the chat transcript: `{type(e).__name__}: {e}`")
    else:
        st.caption("No chat messages yet — ask something in Research Chat first.")

# ===========================================================================
# TAB: Methodology
# ===========================================================================
with tab_methods:
    st.subheader("How PhenomeAtlas works")
    st.markdown(METHODOLOGY_SUMMARY)

    st.subheader("Evidence tiers")
    st.markdown(
        """
| Code | Tier | Meaning |
|---|---|---|
| `PCS` | ✅ Strong | Published Clinical Study |
| `TAS` | ⚠️ Moderate | Traceable Author Statement |
| `IEA` | ❗ Limited | Inferred from Electronic Annotation (automated) |
"""
    )

    st.subheader("Symptom search")
    st.markdown(
        "Explore's search box matches real HPO term names directly, and also matches HPO's own "
        "published synonyms (e.g. searching \"deafness\" surfaces \"Hearing impairment\" and its "
        "sensorineural/conductive variants, with the matched synonym shown transparently). Every "
        "synonym is copied verbatim from `hp.obo` -- none are invented. Matching is case-insensitive."
    )

    st.subheader("Data sources")
    st.markdown(f"- {SOURCES_TEXT}")
    if st.session_state.research_mode:
        st.caption(
            f"HPO release version: `{build_meta.get('phenotype_hpoa_version', 'unknown')}` · "
            f"Database built: `{build_meta.get('built_at_utc', 'unknown')}` · "
            f"Total diseases at build time: `{build_meta.get('total_diseases', 'unknown')}`"
        )

    st.subheader("Research Chat & API key setup")
    st.markdown(
        """
Research Chat is the ONE AI-assisted **feature** of PhenomeAtlas (PhenomeAtlas itself is a
biomedical informatics platform, not an AI product). It uses the Anthropic API and reads
your API key from an environment variable — the key is **never** stored in this
project's code or files. The PhenomeAtlas landing page links to this same tab as an entry
point; it does not embed a second chat interface anywhere.

To enable it:

```bash
# macOS/Linux
export ANTHROPIC_API_KEY="your-key-here"

# Windows (Anaconda Prompt)
set ANTHROPIC_API_KEY=your-key-here
```

Then restart `streamlit run app.py`. Without a key, every other part of PhenomeAtlas
works exactly the same — only the Research Chat tab (and the entry-point card on the
landing page) shows a setup message instead.

Research Chat never diagnoses, never estimates personal disease probability, and
never recommends treatment. If asked "do I have this?", it will say plainly that it
cannot diagnose and point you to a qualified clinician or genetic counselor.
"""
    )

    st.subheader("Known limitations")
    st.markdown(
        """
- Not a diagnostic tool — never treat it as one.
- Inheritance data comes only from Orphanet (ORPHA-coded diseases); OMIM-coded
  diseases structurally cannot show an inheritance pattern here.
- A disease with no gene listed means "not yet linked in these source files," not
  "no genetic cause exists."
- Frequency data is only available for a subset of symptom-disease links; the rest
  are shown honestly as "not specified."
- Symptom-synonym matching only covers synonyms `hp.obo` itself publishes for a term
  actually used as a symptom in this database — it is not a general medical thesaurus.
"""
    )

st.markdown('<hr class="pa-divider">', unsafe_allow_html=True)
st.caption(
    "PhenomeAtlas — a student-built biomedical informatics platform. Data sources: Human "
    "Phenotype Ontology (hp.obo, phenotype.hpoa), HPO gene-to-disease associations "
    "(genes_to_disease.txt), Orphanet inheritance data (inheritance.xml). "
    "Educational/research exploration only — NOT a diagnostic tool. Always consult a "
    "qualified clinician or genetic counselor."
)
