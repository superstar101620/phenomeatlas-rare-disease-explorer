"""
parse_inheritance.py
---------------------
Reads inheritance.xml, an Orphanet export that lists, for each rare
disease (identified by its "OrphaCode"), the type(s) of genetic
inheritance it follows (e.g. "Autosomal recessive", "X-linked recessive").

Typical Orphanet XML structure looks like this (simplified):

    <JDBOR>
      <DisorderList>
        <Disorder id="17601">
          <OrphaCode>166024</OrphaCode>
          <Name lang="en">Multiple sulfatase deficiency</Name>
          <TypeOfInheritanceList>
            <TypeOfInheritance>
              <Name lang="en">Autosomal recessive</Name>
            </TypeOfInheritance>
          </TypeOfInheritanceList>
        </Disorder>
        ...
      </DisorderList>
    </JDBOR>

We turn <OrphaCode>166024</OrphaCode> into the disease ID format used
everywhere else in this project: "ORPHA:166024". That's how we connect
inheritance data to the diseases coming from phenotype.hpoa /
genes_to_disease.txt.

NOTE FOR BEGINNERS:
Orphanet publishes several different XML products, and the exact tag
names can vary slightly between exports/years. If this parser doesn't
find any results on your file, open inheritance.xml in a text editor
and check the tag names match what's described above -- you may need
to tweak the tag names below (e.g. "Disorder", "OrphaCode",
"TypeOfInheritanceList", "TypeOfInheritance", "Name").
"""

import xml.etree.ElementTree as ET

from src.config import INHERITANCE_XML_PATH


def load_inheritance(path=INHERITANCE_XML_PATH):
    """
    Parses inheritance.xml and returns (inheritance_map, stats):

        inheritance_map = {
            "ORPHA:166024": {
                "name": "Multiple sulfatase deficiency",
                "inheritance": ["Autosomal recessive"],
            },
            ...
        }
        stats = {"disorder_blocks_seen": ..., "malformed_disorder_rows_removed": ...}

    We use ET.iterparse() instead of ET.parse() because Orphanet XML
    files can be large, and iterparse lets us process the file bit by
    bit instead of loading everything into memory at once.

    A <Disorder> block with no <OrphaCode> (or an empty one) can't be
    turned into a disease_id at all -- that's a malformed record, counted
    here as its own named QA/QC check rather than silently dropped.
    """

    inheritance_map = {}
    disorder_blocks_seen = 0
    malformed_disorder_rows_removed = 0

    # events=("end",) means: give us each element AFTER it's fully read
    context = ET.iterparse(path, events=("end",))

    for event, elem in context:
        # We only care about complete <Disorder> blocks
        if elem.tag != "Disorder":
            continue

        disorder_blocks_seen += 1

        orpha_elem = elem.find("OrphaCode")
        if orpha_elem is None or not orpha_elem.text:
            malformed_disorder_rows_removed += 1
            elem.clear()
            continue

        orpha_code = orpha_elem.text.strip()
        disease_id = f"ORPHA:{orpha_code}"

        name_elem = elem.find("Name")
        disease_name = name_elem.text.strip() if (name_elem is not None and name_elem.text) else ""

        inheritance_types = []
        inh_list_elem = elem.find("TypeOfInheritanceList")
        if inh_list_elem is not None:
            for inh_elem in inh_list_elem.findall("TypeOfInheritance"):
                inh_name_elem = inh_elem.find("Name")
                if inh_name_elem is not None and inh_name_elem.text:
                    inheritance_types.append(inh_name_elem.text.strip())

        inheritance_map[disease_id] = {
            "name": disease_name,
            "inheritance": inheritance_types,
        }

        # IMPORTANT: free memory for this element now that we're done with it
        elem.clear()

    stats = {
        "disorder_blocks_seen": disorder_blocks_seen,
        "malformed_disorder_rows_removed": malformed_disorder_rows_removed,
    }
    return inheritance_map, stats


if __name__ == "__main__":
    # Quick manual test: run "python -m src.parse_inheritance"
    data, stats = load_inheritance()
    print(f"Loaded inheritance info for {len(data)} Orphanet diseases. Stats: {stats}")
    for i, (disease_id, info) in enumerate(data.items()):
        print(disease_id, "->", info["name"], "->", info["inheritance"])
        if i >= 4:
            break
