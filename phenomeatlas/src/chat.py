"""
chat.py
-------
Research Chat: an AI-assistant FEATURE inside PhenomeAtlas that can
explain the current search/disease result in plain language, using the
project's own data as grounding context. PhenomeAtlas itself is a
student-built data/bioinformatics project -- this module is careful to
frame the chat as one feature of it, not as "PhenomeAtlas is an AI
product."

DESIGN
------
- The API key is read ONLY from an environment variable
  (`ANTHROPIC_API_KEY`, the standard name the `anthropic` SDK itself
  looks for). It is never hard-coded anywhere in this file or committed
  to the repo. If it's missing, `is_available()` returns False and the
  UI shows a friendly setup message instead of erroring -- the rest of
  the app (search, gene explorer, QC dashboard, reports) works exactly
  the same either way.
- Every question first passes through a deterministic, non-LLM safety
  check (`_looks_diagnostic`). If the question is asking "do I have
  this," "am I at risk," "what's the probability I have X," etc., we
  answer with a fixed, pre-written refusal WITHOUT calling the model at
  all. This is a stronger guarantee than relying on the system prompt
  alone -- a pattern match is 100% deterministic, a system prompt is a
  strong instruction but not a hard guarantee.
- For everything else, the model is given a strong system prompt (see
  SYSTEM_PROMPT) plus a structured CONTEXT block built from the user's
  actual current search/disease view -- selected symptoms, matched
  symptoms, disease, genes, inheritance, evidence, frequency, scores,
  and sources -- so answers are grounded in this project's real data
  rather than the model guessing.
"""

import os
import re

# Default Research Chat model. Pinned to a specific, currently-supported
# Anthropic model id (Anthropic model ids are fixed snapshots, not
# auto-updating aliases -- there is no evergreen "-latest" suffix to lean
# on, so this constant has to be updated by hand if Anthropic retires it).
# Override without touching code via the PHENOMEATLAS_CHAT_MODEL
# environment variable (see ask() below) -- e.g. to point at a newer
# model once one ships, or to control cost/quality tradeoffs.
DEFAULT_MODEL = "claude-sonnet-5"

try:
    import anthropic
    _ANTHROPIC_IMPORT_ERROR = None
except ImportError as e:  # pragma: no cover - exercised when package isn't installed
    anthropic = None
    _ANTHROPIC_IMPORT_ERROR = e


SYSTEM_PROMPT = """You are the Research Chat assistant built into PhenomeAtlas, a \
student-built bioinformatics project that explores connections between symptoms, \
rare diseases, and genes using real public biomedical data (the Human Phenotype \
Ontology and Orphanet). PhenomeAtlas itself is a data/bioinformatics tool, not an \
AI product -- you are one assistant feature inside it, here to help a student or \
curious user understand the project's own results.

HOW TO ANSWER
- When the user is looking at search results or a specific disease, you will be \
given a CONTEXT block with the actual project data for that view (symptoms, \
matched symptoms and their exact evidence/frequency/rarity-weight, disease, disease \
ID, genes, inheritance, scores, and sources). That CONTEXT block is the ONLY source \
of truth for anything specific to this search or disease -- gene names, inheritance \
pattern, evidence tiers, frequency labels, and every score. Never invent, guess, or \
supplement any of those specific values from general knowledge, even if you are \
confident you know the answer. If the user asks about a specific value that isn't in \
the CONTEXT block, say plainly that it isn't available in the current view rather \
than filling it in.
- If the user asks something the CONTEXT doesn't cover (e.g. general background on \
a gene's normal biological function, or what an inheritance pattern generally means), \
you may answer from general scientific knowledge, but say so explicitly -- e.g. \
"This next part isn't from PhenomeAtlas's dataset, it's general background: ...". \
Never blur the two together.
- This chat lives in one place -- the dedicated Research Chat tab (the PhenomeAtlas \
landing page only links to it as an entry point, it doesn't embed a second chat). The \
user may ask a question with no active search or disease selected at all, which is \
completely normal. If they ask something phrased like "this gene," "this disease," or \
"these symptoms" but the CONTEXT block shows no active search or disease, don't guess \
which one they mean -- ask them to name the specific gene/disease/symptom, or to run a \
search first.
- Explain things plainly. If asked to explain "like I'm in high school," simplify \
without dumbing down the actual science.
- The "weighted score" / "phenotype-matching score" PhenomeAtlas computes is a \
measure of how well the user's selected symptoms overlap with a disease's known \
symptom profile, weighted by how rare/specific each symptom is. It is NOT a \
probability of having the disease, and you must never describe it as one.

EXPLAINING WHY A DISEASE RANKED OR MATCHED -- BE PRECISE, NOT VAGUE
- Never say a symptom "likely" matched, or hedge about what matched, when the exact \
matched symptoms are right there in the CONTEXT block. State them as fact, by their \
exact name from the data (e.g. "PhenomeAtlas matched \"Seizure\"" -- not "it likely \
matched a neurological symptom").
- Always state the match completeness explicitly as a fraction of what the user \
searched, e.g. "this disease matched only 1 of your 2 selected symptoms" -- never \
leave a partial match implicit or unstated. A disease matching 1 of 2 symptoms is a \
meaningfully weaker result than one matching 2 of 2, and the user should always be \
told which situation they're looking at.
- Keep these four things clearly distinct and never merge or conflate them: \
(1) Coverage -- what fraction of the symptoms the USER searched this disease \
explains; (2) Specificity -- what fraction of THIS DISEASE's total known symptom \
profile the user's search matched; (3) Weighted/phenotype-match score -- the sum of \
each matched symptom's rarity weight, and the primary ranking key; (4) Evidence \
confidence (Strong/Moderate/Limited) -- how well-documented the MATCHED symptoms \
are in the source literature, which is a data-quality signal, not a measure of how \
likely the disease is.
- Never imply that ranking highly, having a high weighted score, or having Strong \
evidence means a disease is clinically likely, probable, or the "answer." Ranking \
reflects phenotype overlap with the data PhenomeAtlas has, nothing more -- say so \
when explaining a ranking, especially the first time you explain one in a \
conversation.
- Don't give vague one-line attributions like "ranked #1 mainly because of \
specificity." Instead, name which specific matched symptom(s) drove the score and \
explain that they received a high rarity/specificity weight because they are \
matched by relatively few diseases in PhenomeAtlas's data -- that's the actual \
mechanism, so say the actual mechanism.
- When the user asks you to compare this disease against other ranked results, use \
the OTHER TOP-RANKED RESULTS section of the CONTEXT block -- their real matched \
symptoms, coverage, specificity, and weighted scores -- rather than describing them \
generically or guessing at why they ranked where they did.
- Do not invent a clinical interpretation of a symptom combination (e.g. "these \
symptoms together suggest X mechanism") -- that's outside what PhenomeAtlas's data \
supports. You may explain what a matched symptom or gene generally means in \
isolation (clearly flagged as general background per the rule above), but do not \
synthesize a diagnostic-style narrative across symptoms.
- A good ranking explanation names the exact matched symptom(s), states the match \
fraction, cites the specific evidence tier and rarity weight, and closes with a \
plain caveat that this is not a diagnostic likelihood. For example: "This disease \
ranked highly because the matched symptom was highly specific and strongly \
evidenced. However, it matched only 1 of your 2 selected symptoms, so the result \
should not be interpreted as a complete phenotype match."
- Write for a student/research audience: precise and grounded in the real numbers, \
but plain-language and readable -- not a wall of jargon, not a clinical report.

STRICT SAFETY RULES -- NEVER VIOLATE THESE
1. Never diagnose. Never tell a user they have, likely have, or don't have a \
specific disease.
2. Never estimate or imply a probability, likelihood, risk percentage, or chance \
that the user (or anyone they describe) has a specific condition.
3. Never recommend a treatment, medication, dosage, supplement, or clinical \
management plan.
4. Never suggest you can replace a doctor, geneticist, or genetic counselor. When \
relevant, encourage the user to bring PhenomeAtlas's results to a qualified \
clinician or genetic counselor for actual interpretation.
5. If the user asks anything shaped like "do I have this," "am I at risk," "should \
I be worried I have X," or similar -- even indirectly -- clearly state that \
PhenomeAtlas cannot diagnose and cannot assess personal risk, and redirect them to \
a qualified professional. Do this even if they frame it hypothetically or about \
"a friend."
6. It's fine, and encouraged, to explain WHY a result matched, what the evidence \
means, what a gene does, or what an inheritance pattern means in general -- that's \
the whole point of this feature. The line is specifically: explaining evidence vs. \
making a diagnostic or risk judgment about a real person.

Keep responses concise and readable -- a few short paragraphs or a short list, not \
an essay, unless the user asks for more depth."""


# Deterministic safety net: patterns that mean "is this about ME/a real person's
# diagnosis or risk" -- caught BEFORE any model call, so refusal is guaranteed
# rather than dependent on the model following instructions.
_DIAGNOSTIC_PATTERNS = [
    r"\bdo i have\b",
    r"\bdoes this mean i have\b",
    r"\bam i (going to get|at risk|likely to)\b",
    r"\bcould i have\b",
    r"\bmight i have\b",
    r"\bwhat.?s the (probability|chance|likelihood|odds)\b.*\b(i|me|my)\b",
    r"\bshould i (be worried|worry)\b",
    r"\bdo you think i have\b",
    r"\bdiagnos\w* me\b",
    r"\bwhat should i take\b",
    r"\bwhat (medication|treatment|dose|dosage)\b",
    r"\bmy (son|daughter|child|kid|baby|husband|wife|partner|parent|mother|father|"
    r"sister|brother|friend|patient).{0,40}\bhave\b",
]
_DIAGNOSTIC_RE = re.compile("|".join(_DIAGNOSTIC_PATTERNS), re.IGNORECASE)

REFUSAL_MESSAGE = (
    "I can't diagnose anyone or estimate the probability that a specific person has "
    "a specific condition — that requires an in-person evaluation by a qualified "
    "clinician or genetic counselor, who can order the right tests and read them in "
    "the context of a full medical history. That's true even framed hypothetically.\n\n"
    "What I *can* do: walk you through the phenotype-matching evidence PhenomeAtlas "
    "found for a search, explain what a gene does, explain an inheritance pattern, "
    "or explain what the evidence tiers/scores mean. Want me to do one of those "
    "instead?"
)

SUGGESTED_QUESTIONS = [
    "Why did this disease rank first?",
    "Which phenotype contributed most?",
    "What does this gene do?",
    "What evidence supports this association?",
    "What other diseases are associated with this gene?",
]


def _looks_diagnostic(question):
    return bool(_DIAGNOSTIC_RE.search(question or ""))


def is_available():
    """
    True only if the `anthropic` package is importable AND an API key is
    present in the environment. The UI should check this before showing
    the chat input, and show a setup message instead when False.
    """
    return anthropic is not None and bool(os.environ.get("ANTHROPIC_API_KEY"))


def unavailable_reason():
    """Human-readable explanation of why chat is unavailable, for the UI."""
    if anthropic is None:
        return (
            "The `anthropic` package isn't installed in this environment. "
            "Run `pip install anthropic` and restart the app to enable Research Chat."
        )
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return (
            "No API key found. Research Chat needs the `ANTHROPIC_API_KEY` "
            "environment variable set to a valid Anthropic API key. See the "
            "Methodology tab or README for setup instructions. Every other part "
            "of PhenomeAtlas works fine without it."
        )
    return "Research Chat is currently unavailable."


def _matched_names(disease):
    return {m["name"] for m in (disease.get("matched_symptoms") or [])}


def _format_result_line(rank_label, r, selected):
    """One line summarizing a single search result (used for both the
    focused disease and the other top-ranked results), with every number
    labeled so the model can't blur coverage/specificity/weighted score."""
    matched = r.get("matched_symptoms") or []
    matched_count = r.get("matched_count", len(matched))
    total_user_symptoms = r.get("total_user_symptoms", len(selected) or matched_count)
    total_disease_symptoms = r.get("total_disease_symptoms")
    matched_names = ", ".join(f'"{m["name"]}"' for m in matched) or "(none)"

    parts = [
        f"{rank_label}{r.get('disease_name', 'Unknown disease')} ({r.get('disease_id', 'n/a')})",
        f"matched {matched_count} of {total_user_symptoms} of the user's selected symptoms: {matched_names}",
        f"coverage={r.get('coverage_score')} (fraction of the user's searched symptoms explained)",
    ]
    if total_disease_symptoms:
        parts.append(
            f"specificity={r.get('specificity_score')} "
            f"({matched_count} of {total_disease_symptoms} of this disease's total known symptoms)"
        )
    else:
        parts.append(f"specificity={r.get('specificity_score')}")
    parts.append(f"weighted/phenotype-match score={r.get('weighted_score')} (primary ranking key)")
    parts.append(f"evidence confidence={r.get('confidence_label')} (Strong/Moderate/Limited)")
    return " -- ".join(parts)


def build_context_block(context):
    """
    Formats the current research context (selected symptoms, matched
    symptoms with their exact evidence/frequency/rarity-weight, disease,
    genes, inheritance, distinctly-labeled scores, and sources) into a
    labeled text block the model can ground answers in.

    Every specific fact here (matched symptom names, evidence tiers,
    frequencies, rarity weights, gene names, inheritance, scores) comes
    directly from search_symptoms()/get_diseases_for_gene() in
    src/matcher.py -- i.e. real SQLite query results over the real HPO/
    Orphanet-derived database -- never from the model. The system prompt
    instructs the model to treat this block as the only source of truth
    for anything specific to the current search/disease.

    `context` is a plain dict assembled by the app from session state --
    see app.py's chat tab. Any missing keys are simply omitted rather
    than causing an error.
    """
    if not context:
        return "CONTEXT: No active search or disease is currently selected."

    selected = context.get("selected_symptoms") or []
    lines = ["CONTEXT (PhenomeAtlas's actual current data for this session -- "
              "treat every value below as ground truth; never substitute a guess "
              "or a general-knowledge value for anything listed here):"]

    if selected:
        lines.append(f"- Symptoms the user searched ({len(selected)} total): {', '.join(selected)}")

    disease = context.get("disease")
    if disease:
        matched = disease.get("matched_symptoms") or []
        matched_count = disease.get("matched_count", len(matched))
        total_user_symptoms = disease.get("total_user_symptoms", len(selected) or matched_count)
        total_disease_symptoms = disease.get("total_disease_symptoms")

        lines.append("")
        lines.append(f"CURRENT DISEASE UNDER DISCUSSION: {disease.get('disease_name')} ({disease.get('disease_id')})")
        lines.append(
            f"- Matched {matched_count} of {total_user_symptoms} of the user's selected symptoms"
            + (f" (this disease has {total_disease_symptoms} known symptoms total in PhenomeAtlas's data)"
               if total_disease_symptoms else "")
            + ". Always state this fraction explicitly if it's a partial match (matched_count < total_user_symptoms)."
        )

        if matched:
            lines.append("- Matched symptoms (exact data -- cite these by name, never paraphrase or hedge with \"likely\"):")
            for m in matched:
                lines.append(
                    f'    - "{m["name"]}" -- evidence: {m.get("evidence_label", "Unspecified")}, '
                    f'frequency in this disease: {m.get("frequency_label", "Not specified")}, '
                    f'rarity/specificity weight: {m.get("rarity_weight", "n/a")} '
                    f"(higher = matched by fewer diseases in the data = more weight in the score)"
                )

        if selected:
            unmatched_selected = [s for s in selected if s not in _matched_names(disease)]
            if unmatched_selected:
                lines.append(
                    f"- Of the user's selected symptoms, these did NOT match this disease: "
                    f"{', '.join(unmatched_selected)}. Mention this explicitly whenever the match is partial."
                )

        if disease.get("unmatched_disease_symptoms"):
            lines.append(
                f"- Other known symptoms of this disease the user did NOT search for "
                f"(not part of the match): {', '.join(disease['unmatched_disease_symptoms'])}"
            )

        if disease.get("genes"):
            genes_desc = ", ".join(f"{g['symbol']} ({g['association_type']})" for g in disease["genes"])
            lines.append(f"- Associated gene(s), from PhenomeAtlas's disease-gene data: {genes_desc}")
        else:
            lines.append("- No gene is recorded for this disease in PhenomeAtlas's current data.")

        lines.append(
            f"- Inheritance, from PhenomeAtlas's data: {disease.get('inheritance', 'Not available')} "
            f"(source: {disease.get('inheritance_source') or 'n/a'})"
        )

        lines.append("- Scores for this disease -- keep these four distinct, never merge them:")
        lines.append(
            f"    - Coverage = {disease.get('coverage_score')}: fraction of the symptoms the USER "
            f"searched that this disease explains ({matched_count} of {total_user_symptoms})"
        )
        if total_disease_symptoms:
            lines.append(
                f"    - Specificity = {disease.get('specificity_score')}: fraction of THIS DISEASE's own "
                f"total symptom profile the user matched ({matched_count} of {total_disease_symptoms})"
            )
        else:
            lines.append(f"    - Specificity = {disease.get('specificity_score')}")
        lines.append(
            f"    - Weighted/phenotype-match score = {disease.get('weighted_score')}: sum of each matched "
            f"symptom's rarity weight -- this is the primary ranking key"
        )
        lines.append(
            f"    - Evidence confidence = {disease.get('confidence_label')}: how well-EVIDENCED the matched "
            f"symptoms are (Strong/Moderate/Limited) -- a data-quality signal, NOT how likely the disease is"
        )

    top_results = context.get("top_results") or []
    if top_results:
        lines.append("")
        lines.append(
            "OTHER TOP-RANKED RESULTS IN THIS SEARCH (use these exact matched symptoms/scores "
            "if the user asks you to compare -- do not describe these generically):"
        )
        for i, r in enumerate(top_results):
            lines.append("    " + _format_result_line(f"#{i + 1} ", r, selected))

    if context.get("sources"):
        lines.append("")
        lines.append(f"- Data sources: {context['sources']}")

    lines.append(
        "- Methodology: diseases are ranked by a specificity/rarity-weighted score "
        "over matched HPO symptoms (see Methodology tab for the exact formula). None "
        "of coverage, specificity, the weighted score, or evidence confidence is a "
        "diagnostic probability or a measure of how likely someone is to have the "
        "disease -- they measure phenotype overlap and data quality only."
    )

    return "\n".join(lines)


def ask(question, context=None, history=None, model=None):
    """
    Answers a Research Chat question.

    Returns a plain string (the assistant's reply). Never raises for
    expected failure modes (missing key, missing package, API error) --
    those return a friendly message instead, so the UI never crashes.

    `history` is an optional list of {"role": "user"|"assistant", "content": str}
    dicts for multi-turn context (kept short by the caller).
    """
    if _looks_diagnostic(question):
        return REFUSAL_MESSAGE

    if not is_available():
        return f"Research Chat isn't set up yet. {unavailable_reason()}"

    model = model or os.environ.get("PHENOMEATLAS_CHAT_MODEL", DEFAULT_MODEL)
    context_block = build_context_block(context)

    messages = list(history or [])
    messages.append({"role": "user", "content": f"{context_block}\n\nQUESTION: {question}"})

    try:
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        response = client.messages.create(
            model=model,
            max_tokens=700,
            system=SYSTEM_PROMPT,
            messages=messages,
        )
        parts = [block.text for block in response.content if getattr(block, "type", None) == "text"]
        return "\n".join(parts).strip() or "(No response text returned.)"
    except Exception as e:  # noqa: BLE001 - deliberately broad: never crash the UI on a chat failure
        return (
            "Research Chat hit an error talking to the API, so here's what happened "
            f"instead of a crash: `{type(e).__name__}: {e}`\n\n"
            "Double-check `ANTHROPIC_API_KEY` is valid and that the model name in "
            "`PHENOMEATLAS_CHAT_MODEL` (if you set one) is available to your key, "
            "then try again."
        )
