"""
config.py
---------
Central place that defines where all our files live.

Beginner note:
If you ever move the "data" folder or rename a file, you only need to
change the paths in THIS file. Nothing else in the project should need
to change.
"""

import os

# BASE_DIR = the root folder of the whole project
# (the folder that contains "src/", "data/", "app.py", etc.)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# DATA_DIR = the folder where you must put your 4 real dataset files
DATA_DIR = os.path.join(BASE_DIR, "data")

# ---- Raw input files (YOU place these here, see README.md) ----
HPO_OBO_PATH = os.path.join(DATA_DIR, "hp.obo")                     # Human Phenotype Ontology
PHENOTYPE_HPOA_PATH = os.path.join(DATA_DIR, "phenotype.hpoa")      # Disease <-> Phenotype (HPO) associations
GENES_TO_DISEASE_PATH = os.path.join(DATA_DIR, "genes_to_disease.txt")  # Disease <-> Gene associations
INHERITANCE_XML_PATH = os.path.join(DATA_DIR, "inheritance.xml")    # Orphanet inheritance data

# ---- Output file (created automatically by build_database.py) ----
DB_PATH = os.path.join(DATA_DIR, "rare_disease.db")  # SQLite database we build from the raw files

# Number of "other symptoms" (not selected by the user) to sample per
# disease when building a "why this matched" explanation in the UI.
UNMATCHED_SYMPTOM_SAMPLE_SIZE = 8

# Cap on how many name-conflict / data-quality example rows we persist
# for the Data Quality dashboard (keeps the DB small and the UI readable).
MAX_QUALITY_EXAMPLES = 200
