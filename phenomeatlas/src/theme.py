"""
theme.py
--------
PhenomeAtlas's visual design system: a small, self-contained CSS block
plus color constants shared across app.py. Kept separate from app.py so
the page logic isn't buried under styling.

Design intent (per the PhenomeAtlas brief): a polished, calm biotech/
bioinformatics look -- light gradient background, clean cards, readable
typography, restrained color -- NOT stock photography, NOT giant DNA
art, NOT busy backgrounds or heavy animation. Colors follow the same
system used throughout this project's charts (see src/matcher.py /
app.py chart code and the project's dataviz notes): a single blue
sequential ramp for magnitude, and a fixed status palette (green/amber/
red) for evidence-strength tiers, never re-used for anything else.
"""

# Status palette -- fixed meaning everywhere in the app: Strong / Moderate / Limited.
STATUS = {
    "Strong": {"color": "#0ca30c", "bg": "#0ca30c14", "icon": "✅"},
    "Moderate": {"color": "#b5790a", "bg": "#b5790a14", "icon": "⚠️"},
    "Limited": {"color": "#c43d3d", "bg": "#c43d3d14", "icon": "❗"},
    "Unspecified": {"color": "#767468", "bg": "#76746814", "icon": "➖"},
}

# Sequential blue ramp (light -> dark), used for magnitude bars/tiles.
SEQUENTIAL = ["#cde2fb", "#9ec5f4", "#5598e7", "#2a78d6", "#184f95"]

ASSOC_COLORS = {"MENDELIAN": "#0ca30c", "POLYGENIC": "#b5790a", "UNKNOWN": "#767468"}

PRIMARY = "#1c4f82"       # PhenomeAtlas primary ink/accent (deep clinical blue)
SURFACE = "#fcfcfb"
PAGE_BG_TOP = "#f7fafc"
PAGE_BG_BOTTOM = "#eef3f8"

CSS = f"""
<style>
/* ---------- Background: very light gradient, no imagery ---------- */
[data-testid="stAppViewContainer"] > .main {{
    background: linear-gradient(180deg, {PAGE_BG_TOP} 0%, {PAGE_BG_BOTTOM} 100%);
}}
[data-testid="stHeader"] {{
    background: transparent;
}}

/* ---------- Typography ---------- */
html, body, [class*="css"] {{
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
}}
h1, h2, h3 {{
    color: {PRIMARY};
    letter-spacing: -0.01em;
}}

/* ---------- Buttons: small rounded "pill" look, used for chips too ---------- */
.stButton > button {{
    border-radius: 999px;
    border: 1px solid #d8dee6;
    padding: 0.25rem 0.9rem;
    font-size: 0.88rem;
    transition: all 0.15s ease;
}}
.stButton > button:hover {{
    border-color: {PRIMARY};
    color: {PRIMARY};
}}
div[data-testid="stButton"][data-primary="true"] .stButton > button,
.stButton > button[kind="primary"] {{
    border-radius: 10px;
}}

/* ---------- KPI tiles ---------- */
.pa-kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
    gap: 0.75rem;
    margin: 0.5rem 0 1rem 0;
}}
.pa-kpi {{
    background: {SURFACE};
    border: 1px solid #e1e6ec;
    border-radius: 14px;
    padding: 1rem 1.1rem;
    box-shadow: 0 1px 2px rgba(11,11,11,0.04);
}}
.pa-kpi-value {{
    font-size: 1.6rem;
    font-weight: 700;
    color: {PRIMARY};
    line-height: 1.15;
}}
.pa-kpi-label {{
    font-size: 0.82rem;
    color: #5a6472;
    margin-top: 0.15rem;
}}

/* ---------- Symptom chips ---------- */
.pa-chip-label {{
    display: inline-block;
    background: {PRIMARY}12;
    color: {PRIMARY};
    border: 1px solid {PRIMARY}33;
    border-radius: 999px;
    padding: 0.15rem 0.7rem;
    font-size: 0.85rem;
    margin: 0.1rem 0.2rem 0.1rem 0;
}}

/* ---------- Badges (evidence tiers, association types) ---------- */
.pa-badge {{
    display: inline-block;
    border-radius: 999px;
    padding: 0.15rem 0.65rem;
    font-size: 0.82rem;
    font-weight: 600;
    border: 1px solid currentColor;
}}

/* ---------- Header / tagline ---------- */
.pa-tagline {{
    color: #5a6472;
    font-size: 1.02rem;
    margin-top: -0.6rem;
    margin-bottom: 0.9rem;
}}

/* ---------- Subtle divider ---------- */
.pa-divider {{
    border: none;
    border-top: 1px solid #e1e6ec;
    margin: 1.1rem 0;
}}

/* ---------- Featured-section accent (e.g. the Research AI entry-point card) ---------- */
.pa-accent-bar {{
    height: 3px;
    border-radius: 2px;
    margin-bottom: 0.7rem;
    background: linear-gradient(90deg, {PRIMARY} 0%, #5598e7 100%);
}}
.pa-ai-badge {{
    display: inline-block;
    background: {PRIMARY};
    color: #ffffff;
    border-radius: 999px;
    padding: 0.1rem 0.6rem;
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.03em;
    text-transform: uppercase;
    vertical-align: middle;
    margin-left: 0.5rem;
}}

/* ---------- Landing page: hero ---------- */
.pa-hero {{
    padding: 1.4rem 0 0.6rem 0;
}}
.pa-hero-title {{
    font-size: 2.6rem;
    font-weight: 800;
    letter-spacing: -0.02em;
    color: {PRIMARY};
    margin-bottom: 0.1rem;
}}
.pa-hero-flow {{
    font-size: 1.15rem;
    font-weight: 600;
    color: #2a4a68;
    margin-bottom: 0.6rem;
}}
.pa-hero-desc {{
    font-size: 1.0rem;
    color: #4a5563;
    max-width: 800px;
    line-height: 1.5;
}}

/* ---------- Landing page: feature cards ---------- */
.pa-feature-icon {{
    font-size: 1.6rem;
    margin-bottom: 0.2rem;
}}
.pa-feature-title {{
    font-size: 1.05rem;
    font-weight: 700;
    color: {PRIMARY};
    margin-bottom: 0.25rem;
}}
.pa-feature-desc {{
    font-size: 0.9rem;
    color: #5a6472;
    line-height: 1.45;
}}

/* ---------- Landing page: How It Works steps ---------- */
.pa-step-num {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 1.6rem;
    height: 1.6rem;
    border-radius: 50%;
    background: {PRIMARY};
    color: #fff;
    font-weight: 700;
    font-size: 0.85rem;
    margin-right: 0.5rem;
}}
.pa-step-title {{
    font-weight: 600;
    color: #22344a;
}}
.pa-step-desc {{
    font-size: 0.85rem;
    color: #5a6472;
    margin-left: 2.1rem;
}}

/* ---------- Phenotype match fraction chips: ✓ matched / — unmatched ---------- */
.pa-match-yes {{
    color: #0ca30c;
    font-weight: 700;
}}
.pa-match-no {{
    color: #9aa2ad;
    font-weight: 700;
}}
</style>
"""


def badge_html(label, kind="status"):
    """Small pill badge, e.g. an evidence tier or association type."""
    if kind == "status":
        s = STATUS.get(label, STATUS["Unspecified"])
        color = s["color"]
        icon = s["icon"]
        text = f"{icon} {label}"
    else:  # association type
        color = ASSOC_COLORS.get(label, "#767468")
        text = label.title()
    return f'<span class="pa-badge" style="color:{color};background:{color}14;">{text}</span>'


def chip_html(label):
    return f'<span class="pa-chip-label">{label}</span>'


def kpi_grid_html(tiles):
    """tiles: list of (value, label) tuples."""
    cells = "".join(
        f'<div class="pa-kpi"><div class="pa-kpi-value">{value}</div>'
        f'<div class="pa-kpi-label">{label}</div></div>'
        for value, label in tiles
    )
    return f'<div class="pa-kpi-grid">{cells}</div>'
