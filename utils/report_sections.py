"""Read report cards from saved reports."""

from typing import Optional, Tuple

PUBLIC_REPORT_SOURCE = "Source: Public Team ID (deadline picks)"
WILDCARD_TITLES = {
    "GKP": "TOP GOALKEEPERS",
    "DEF": "TOP DEFENDERS",
    "MID": "TOP MIDFIELDERS",
    "FWD": "TOP FORWARDS",
}


def extract_section(
    content: str,
    title: str,
    captions: dict,
    *,
    retired_caption: str = "",
    retired_notes: Tuple[str, ...] = (),
) -> Tuple[Optional[dict], str]:
    """Split card summaries, comparison notes, and tables from a saved report."""
    if not content.startswith(f"{title}\n"):
        return None, content

    block, _, rest = content.partition("\n\n")
    notes, tables = [], []
    for line in block.splitlines()[1:]:
        if line == retired_caption:
            break  # The retired preview was always the last table in the card.
        if line == "Compare options:":
            continue
        if line in captions:
            tables.append({"caption": line, "headers": captions[line], "rows": []})
        elif tables:
            tables[-1]["rows"].append(line.split("\t"))
        elif not line.startswith(retired_notes) and not (
            retired_caption and line.startswith("GW ") and line.endswith(" preview.")
        ):
            notes.append(line)
    return {"title": title, "notes": notes, "tables": tables}, rest
