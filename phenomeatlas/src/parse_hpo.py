"""
parse_hpo.py
------------
Reads the hp.obo file (Human Phenotype Ontology) and turns it into a
simple Python dictionary that maps:

    HPO ID (e.g. "HP:0001250")  ->  human-readable name (e.g. "Seizure")

WHY WE NEED THIS:
The other files (phenotype.hpoa, etc.) mostly refer to symptoms using
their HPO ID codes, not plain English names. This parser lets us turn
those codes into names that users can search for and read.

hp.obo file format (OBO format) looks like this:

    [Term]
    id: HP:0001250
    name: Seizure
    def: "A seizure is ..." [HPO:probinson]
    synonym: "Fits" EXACT []
    alt_id: HP:0002385
    is_a: HP:0012638 ! Abnormality of the nervous system

We only need a few of these fields for this project: id, name,
alt_id (older/replaced IDs that still show up in data files), and
synonym (helps searching).
"""

from src.config import HPO_OBO_PATH


def load_hpo_terms(path=HPO_OBO_PATH):
    """
    Parses hp.obo and returns a dictionary:

        {
            "HP:0001250": {
                "name": "Seizure",
                "synonyms": ["Fits", "Seizures"],
                "alt_ids": ["HP:0002385"],
            },
            ...
        }

    It ALSO returns a second dictionary that maps any "alt_id" back to
    the main/current HPO ID, because some data files use old, retired
    IDs that were later merged into a current term.
    """

    hpo_terms = {}       # main_id -> {name, synonyms, alt_ids}
    alt_id_to_main = {}  # alt_id  -> main_id

    current_term = None  # holds the term we are currently reading

    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()

            # A new [Term] block is starting -> save the previous one first
            if line == "[Term]":
                if current_term is not None and current_term.get("id"):
                    _save_term(current_term, hpo_terms, alt_id_to_main)
                current_term = {"id": None, "name": None, "synonyms": [], "alt_ids": []}
                continue

            # Any other block type (e.g. [Typedef]) means we are done
            # reading Term blocks for now, so flush the last one.
            if line.startswith("[") and line != "[Term]":
                if current_term is not None and current_term.get("id"):
                    _save_term(current_term, hpo_terms, alt_id_to_main)
                current_term = None
                continue

            if current_term is None:
                continue  # we're not inside a [Term] block, skip this line

            if line.startswith("id:"):
                current_term["id"] = line.replace("id:", "", 1).strip()

            elif line.startswith("name:"):
                current_term["name"] = line.replace("name:", "", 1).strip()

            elif line.startswith("alt_id:"):
                current_term["alt_ids"].append(line.replace("alt_id:", "", 1).strip())

            elif line.startswith("synonym:"):
                # synonym lines look like: synonym: "Fits" EXACT []
                # we just want the text between the first pair of quotes
                text = line.replace("synonym:", "", 1).strip()
                if '"' in text:
                    syn = text.split('"')[1]
                    current_term["synonyms"].append(syn)

            elif line.startswith("is_obsolete:") and "true" in line:
                current_term["obsolete"] = True

    # Don't forget to save the very last term in the file
    if current_term is not None and current_term.get("id"):
        _save_term(current_term, hpo_terms, alt_id_to_main)

    return hpo_terms, alt_id_to_main


def _save_term(term, hpo_terms, alt_id_to_main):
    """Small helper that stores a finished term into our dictionaries."""
    if term.get("obsolete"):
        return  # skip obsolete/retired terms

    hpo_id = term["id"]
    hpo_terms[hpo_id] = {
        "name": term["name"],
        "synonyms": term["synonyms"],
        "alt_ids": term["alt_ids"],
    }
    for alt in term["alt_ids"]:
        alt_id_to_main[alt] = hpo_id


def resolve_hpo_id(hpo_id, hpo_terms, alt_id_to_main):
    """
    Given any HPO id (current or an old alt_id), returns the CURRENT id.
    Returns None if the id is unknown.
    """
    if hpo_id in hpo_terms:
        return hpo_id
    if hpo_id in alt_id_to_main:
        return alt_id_to_main[hpo_id]
    return None


if __name__ == "__main__":
    # Quick manual test: run "python -m src.parse_hpo" to try this file alone
    terms, alt_ids = load_hpo_terms()
    print(f"Loaded {len(terms)} HPO terms and {len(alt_ids)} alternate IDs.")
    # Print a couple of examples
    for i, (hpo_id, info) in enumerate(terms.items()):
        print(hpo_id, "->", info["name"])
        if i >= 4:
            break
