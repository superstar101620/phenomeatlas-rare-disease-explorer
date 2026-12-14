"""
reports.py
----------
Downloadable-report generation for PhenomeAtlas: CSV and Excel exports
of search results, a per-disease PDF report, a full research-session
PDF report, and a plain-text export of a Research Chat conversation.

Every function here takes already-computed data from src/matcher.py
(search results, disease profiles, the data-quality report) and formats
it -- nothing in this module invents or recomputes scientific content.

PDF generation uses fpdf2 (pure-Python, no system dependencies, so it
installs reliably on Windows/Anaconda without a C compiler). Excel
export uses pandas + openpyxl.
"""

import io
from datetime import datetime

import pandas as pd

try:
    from fpdf import FPDF
    _FPDF_IMPORT_ERROR = None
except ImportError as e:  # pragma: no cover - exercised when package isn't installed
    FPDF = None
    _FPDF_IMPORT_ERROR = e


DISCLAIMER = (
    "PhenomeAtlas is a student-built bioinformatics project for educational and "
    "research exploration only. It is NOT a diagnostic tool and does not estimate "
    "the probability that any person has a given disease. Always consult a "
    "qualified clinician or genetic counselor for actual diagnosis, risk "
    "assessment, or medical guidance."
)


# ---------------------------------------------------------------------------
# A. Search results -> CSV / Excel
# ---------------------------------------------------------------------------

def results_to_dataframe(results):
    """
    Converts search_symptoms() results into a flat DataFrame matching
    the columns requested for the Reports tab: Rank, Disease, Disease ID,
    Matched symptoms, Coverage, Specificity, Weighted score, Evidence,
    Genes, Inheritance.
    """
    rows = []
    for rank, r in enumerate(results, start=1):
        rows.append({
            "Rank": rank,
            "Disease": r["disease_name"],
            "Disease ID": r["disease_id"],
            "Matched Symptoms": "; ".join(m["name"] for m in r["matched_symptoms"]),
            "Coverage": r["coverage_score"],
            "Specificity": r["specificity_score"],
            "Weighted Score": r["weighted_score"],
            "Evidence (Match Confidence)": r["confidence_label"],
            "Genes": "; ".join(f"{g['symbol']} ({g['association_type']})" for g in r["genes"]),
            "Inheritance": r["inheritance"],
        })
    return pd.DataFrame(rows)


def export_csv(results):
    """Returns CSV bytes for st.download_button."""
    df = results_to_dataframe(results)
    return df.to_csv(index=False).encode("utf-8")


def export_excel(results):
    """
    Returns .xlsx bytes for st.download_button. Uses openpyxl as the
    write engine (declared in requirements.txt) via an in-memory buffer
    -- nothing is written to disk.
    """
    df = results_to_dataframe(results)
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="PhenomeAtlas Results")
        # Light column-width auto-fit -- purely cosmetic, safe to skip if it fails.
        try:
            ws = writer.sheets["PhenomeAtlas Results"]
            for col_cells in ws.columns:
                length = max(len(str(c.value)) if c.value is not None else 0 for c in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max(length + 2, 10), 60)
        except Exception:
            pass
    buffer.seek(0)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------

def pdf_available():
    return FPDF is not None


class _PhenomeAtlasPDF(FPDF if FPDF is not None else object):
    """Shared page chrome (header/footer/page numbers) for every PDF this
    module produces, so all reports look consistent."""

    def __init__(self, title):
        super().__init__()
        self._report_title = title
        self.set_auto_page_break(auto=True, margin=18)
        self.alias_nb_pages()

    def header(self):
        self.set_font("Helvetica", "B", 16)
        self.set_text_color(20, 60, 90)
        self.cell(0, 10, "PhenomeAtlas", ln=True)
        self.set_font("Helvetica", "", 11)
        self.set_text_color(90, 90, 90)
        self.cell(0, 6, self._report_title, ln=True)
        self.set_font("Helvetica", "", 9)
        self.cell(0, 5, datetime.now().strftime("Generated %Y-%m-%d %H:%M"), ln=True)
        self.set_draw_color(200, 200, 200)
        self.line(10, self.get_y() + 2, 200, self.get_y() + 2)
        self.ln(8)
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-20)
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(120, 120, 120)
        self.multi_cell(0, 3.5, DISCLAIMER)
        self.set_y(-6)
        self.set_font("Helvetica", "", 8)
        self.cell(0, 4, f"Page {self.page_no()}/{{nb}}", align="C")

    def section_heading(self, text):
        self.ln(3)
        self.set_font("Helvetica", "B", 13)
        self.set_text_color(20, 60, 90)
        self.cell(0, 8, text, ln=True)
        self.set_text_color(0, 0, 0)
        self.set_font("Helvetica", "", 10)

    def body_text(self, text):
        self.set_font("Helvetica", "", 10)
        self.multi_cell(0, 5.5, text)
        self.ln(1)

    def key_value(self, key, value):
        self.set_font("Helvetica", "B", 10)
        self.write(5.5, f"{key}: ")
        self.set_font("Helvetica", "", 10)
        self.write(5.5, f"{value}\n")

    def bullet_list(self, items):
        self.set_font("Helvetica", "", 10)
        for item in items:
            self.multi_cell(0, 5.5, f"- {item}")
        self.ln(1)


def _require_fpdf():
    if FPDF is None:
        raise RuntimeError(
            "The `fpdf2` package isn't installed, so PDF reports can't be "
            "generated. Run `pip install fpdf2` and try again. CSV/Excel "
            "downloads don't need this package and work regardless."
        )


# ---------------------------------------------------------------------------
# B. Disease report PDF
# ---------------------------------------------------------------------------

def generate_disease_report_pdf(disease, selected_symptoms, sources_text):
    """
    disease: one result dict from search_symptoms() (or
             get_disease_full_profile() merged with match info).
    Returns PDF bytes.
    """
    _require_fpdf()
    pdf = _PhenomeAtlasPDF(f"Disease Report - {disease.get('disease_name', '')}")
    pdf.add_page()

    pdf.section_heading(disease.get("disease_name", "Unknown disease"))
    pdf.key_value("Disease ID", disease.get("disease_id", "n/a"))
    pdf.key_value("Inheritance", disease.get("inheritance", "Not available") +
                  (f" (source: {disease['inheritance_source']})" if disease.get("inheritance_source") else ""))
    pdf.key_value("Match-evidence confidence", disease.get("confidence_label", "n/a"))
    pdf.ln(2)

    pdf.section_heading("Your search")
    pdf.body_text("Symptoms searched: " + (", ".join(selected_symptoms) if selected_symptoms else "n/a"))

    pdf.section_heading("Why this disease matched")
    matched = disease.get("matched_symptoms", [])
    if matched:
        pdf.bullet_list([
            f"{m['name']} - evidence: {m['evidence_label']}, frequency: {m['frequency_label']}, "
            f"specificity weight: {m['rarity_weight']}"
            for m in matched
        ])
    else:
        pdf.body_text("No matched symptoms recorded.")

    pdf.key_value("Coverage score", disease.get("coverage_score", "n/a"))
    pdf.key_value("Specificity score", disease.get("specificity_score", "n/a"))
    pdf.key_value("Weighted score", disease.get("weighted_score", "n/a"))
    pdf.body_text(
        "Coverage = fraction of the searched symptoms this disease explains. "
        "Specificity = fraction of this disease's total known symptom profile that "
        "was matched. Weighted score additionally up-weights rarer, more specific "
        "symptoms. None of these are a diagnostic probability."
    )

    other = disease.get("unmatched_disease_symptoms", [])
    if other:
        pdf.section_heading("Other known symptoms of this disease")
        pdf.body_text(
            "(Not part of your search, shown for the fuller clinical picture): " + ", ".join(other)
        )

    genes = disease.get("genes", [])
    if genes:
        pdf.section_heading("Associated genes")
        pdf.bullet_list([f"{g['symbol']} — {g['association_type'].title()} association" for g in genes])

    pdf.section_heading("Sources")
    pdf.body_text(sources_text)

    pdf.section_heading("Limitations")
    pdf.body_text(
        "Frequency and evidence data reflect what is documented in the curated source "
        "literature; small sample sizes (e.g. \"1 of 1 patients\") reflect a single "
        "case report, not a population statistic. Inheritance data is only available "
        "for Orphanet-coded (ORPHA) diseases; OMIM-coded diseases without an Orphanet "
        "cross-reference will show \"Not available\" for structural reasons, not "
        "because the data was omitted by accident."
    )

    pdf.section_heading("Disclaimer")
    pdf.body_text(DISCLAIMER)

    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# C. Full research report PDF
# ---------------------------------------------------------------------------

def generate_research_report_pdf(
    selected_symptoms,
    results,
    quality_report,
    methodology_text,
    sources_text,
):
    """
    Full multi-section research report covering the whole search
    session, per the 12-section spec (Search Overview, Selected
    Symptoms, Ranked Diseases, Phenotype Matching, Evidence, Genes,
    Inheritance, Data Quality, Methodology, Limitations, Sources,
    Disclaimer).
    """
    _require_fpdf()
    pdf = _PhenomeAtlasPDF("Research Report")
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 12, "PhenomeAtlas Research Report", ln=True)
    pdf.set_font("Helvetica", "", 10)
    pdf.ln(4)

    # 1. Search Overview
    pdf.section_heading("1. Search Overview")
    pdf.key_value("Symptoms searched", len(selected_symptoms))
    pdf.key_value("Diseases matched", len(results))
    pdf.ln(1)

    # 2. Selected Symptoms
    pdf.section_heading("2. Selected Symptoms")
    pdf.bullet_list(selected_symptoms if selected_symptoms else ["(none)"])

    # 3. Ranked Diseases
    pdf.section_heading("3. Ranked Diseases")
    if results:
        with pdf.table(col_widths=(8, 55, 22, 15, 15, 15, 20), text_align="LEFT") as table:
            header = table.row()
            for col in ["#", "Disease", "Disease ID", "Cov.", "Spec.", "Score", "Evidence"]:
                header.cell(col)
            for i, r in enumerate(results[:25], start=1):
                row = table.row()
                row.cell(str(i))
                row.cell(r["disease_name"][:40])
                row.cell(r["disease_id"])
                row.cell(f"{r['coverage_score']:.2f}")
                row.cell(f"{r['specificity_score']:.2f}")
                row.cell(f"{r['weighted_score']:.2f}")
                row.cell(r["confidence_label"])
        if len(results) > 25:
            pdf.body_text(f"(showing top 25 of {len(results)} matches)")
    else:
        pdf.body_text("No results.")

    # 4. Phenotype Matching
    pdf.add_page()
    pdf.section_heading("4. Phenotype Matching")
    pdf.body_text(
        "Diseases are ranked by a specificity/rarity-weighted score computed over "
        "matched HPO symptoms. A symptom shared by thousands of diseases contributes "
        "little to the score; a symptom only a handful of diseases share contributes "
        "a lot. This score reflects phenotype overlap and evidence quality -- it is "
        "NOT a diagnostic probability."
    )
    for r in results[:10]:
        matched_str = ", ".join(m["name"] for m in r["matched_symptoms"])
        pdf.key_value(r["disease_name"], f"matched [{matched_str}]")

    # 5. Evidence
    pdf.section_heading("5. Evidence")
    ev = quality_report.get("evidence", {})
    pdf.key_value("Symptom rows with a known evidence code", ev.get("pct_symptom_rows_with_evidence_code", "n/a") + "%" if ev.get("pct_symptom_rows_with_evidence_code") else "n/a")
    pdf.key_value("Symptom rows with frequency data", ev.get("pct_symptom_rows_with_frequency_data", "n/a") + "%" if ev.get("pct_symptom_rows_with_frequency_data") else "n/a")
    pdf.body_text(
        "Evidence tiers: PCS (Published Clinical Study) = Strong, TAS (Traceable "
        "Author Statement) = Moderate, IEA (Inferred from Electronic Annotation, "
        "automated) = Limited."
    )

    # 6. Genes
    pdf.section_heading("6. Genes")
    all_genes = sorted({g["symbol"] for r in results for g in r["genes"]})
    pdf.body_text(f"{len(all_genes)} distinct gene(s) associated with matched diseases: " + ", ".join(all_genes[:60]))

    # 7. Inheritance
    pdf.section_heading("7. Inheritance")
    inh_counts = {}
    for r in results:
        inh_counts[r["inheritance"]] = inh_counts.get(r["inheritance"], 0) + 1
    pdf.bullet_list([f"{k}: {v} disease(s)" for k, v in sorted(inh_counts.items(), key=lambda kv: -kv[1])])

    # 8. Data Quality
    pdf.add_page()
    pdf.section_heading("8. Data Quality")
    cov = quality_report.get("coverage", {})
    pdf.key_value("Total diseases in database", cov.get("total_diseases", "n/a"))
    pdf.key_value("Total symptom-disease links", cov.get("total_symptom_links", "n/a"))
    pdf.key_value("Total gene-disease links", cov.get("total_gene_links", "n/a"))
    pdf.key_value("Diseases with gene data", cov.get("pct_diseases_with_gene_data", "n/a") + "%" if cov.get("pct_diseases_with_gene_data") else "n/a")
    pdf.key_value("Diseases with inheritance data", cov.get("pct_diseases_with_inheritance_data", "n/a") + "%" if cov.get("pct_diseases_with_inheritance_data") else "n/a")
    validation = quality_report.get("validation", {})
    pdf.key_value("Records passing full validation", validation.get("pct_diseases_passing_validation", "n/a") + "%" if validation.get("pct_diseases_passing_validation") else "n/a")

    # 9. Methodology
    pdf.section_heading("9. Methodology")
    pdf.body_text(methodology_text)

    # 10. Limitations
    pdf.section_heading("10. Limitations")
    pdf.bullet_list([
        "This tool is not a diagnostic tool and must never be treated as one.",
        "Inheritance data comes only from Orphanet (ORPHA-coded diseases); "
        "OMIM-coded diseases structurally cannot show an inheritance pattern here.",
        "A disease appearing without a gene means 'not yet linked in these source "
        "files,' not 'no genetic cause exists.'",
        "Frequency data is only available for a subset of symptom-disease links; "
        "the rest are shown honestly as 'not specified.'",
    ])

    # 11. Sources
    pdf.section_heading("11. Sources")
    pdf.body_text(sources_text)

    # 12. Disclaimer
    pdf.section_heading("12. Disclaimer")
    pdf.body_text(DISCLAIMER)

    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# D. Research Chat transcript -> TXT
# ---------------------------------------------------------------------------

def export_chat_txt(history):
    """
    history: list of {"role": "user"|"assistant", "content": str}.
    Returns plain-text bytes for st.download_button.
    """
    lines = [
        "PhenomeAtlas Research Chat Transcript",
        f"Exported {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "=" * 50,
        "",
    ]
    for turn in history:
        speaker = "You" if turn.get("role") == "user" else "PhenomeAtlas Research Chat"
        lines.append(f"[{speaker}]")
        lines.append(turn.get("content", ""))
        lines.append("")
    lines.append("=" * 50)
    lines.append(DISCLAIMER)
    return "\n".join(lines).encode("utf-8")
