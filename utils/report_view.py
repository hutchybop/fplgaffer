"""Read current and archived report text for the report page."""

import re

from utils import chip_report, free_transfer_report, lineup_report, live_wildcard_report
from utils.report_sections import PUBLIC_REPORT_SOURCE, WILDCARD_TITLES


def report_name(filename: str) -> str:
    transfer = re.fullmatch(r"GW_(\d+)_report(?:_(\d+))?\.txt", filename)
    live = re.fullmatch(r"Live_Wildcard_GW_(\d+)_report(?:_(\d+))?\.txt", filename)
    wildcard = re.fullmatch(r"Wildcard_report(?:_(\d+))?\.txt", filename)
    if transfer:
        gw, run = transfer.groups()
        name = f"Transfer Report - GW {gw}"
    elif live:
        gw, run = live.groups()
        name = f"Live Wildcard Report - GW {gw}"
    elif wildcard:
        name = "Wildcard Report"
        (run,) = wildcard.groups()
    else:
        return filename.removesuffix(".txt").replace("_", " ")
    return f"{name} (Run {run})" if run else name


def parse_report(content: str) -> tuple[list, list]:
    """Read provenance, formatted report cards, and legacy player tables."""
    details = []
    if content.startswith("Report details:\n"):
        header, _, content = content.partition("\n\n")
        details = header.splitlines()[1:]

    public = PUBLIC_REPORT_SOURCE in details
    if public:
        details = [
            line
            for line in details
            if line == PUBLIC_REPORT_SOURCE
            or line.startswith(
                (
                    "Target gameweek: ",
                    "Snapshot gameweek: ",
                    "Snapshot retrieved: ",
                    "Fixture data unavailable: ",
                )
            )
        ]
    sections = []
    for extract in (
        lineup_report.extract_lineup,
        free_transfer_report.extract_comparison,
        free_transfer_report.extract_paid_comparison,
        chip_report.extract_chips,
    ):
        section, content = extract(content)
        if section and not public:
            sections.append(section)
    live_sections, content = live_wildcard_report.extract_comparison(content)
    sections.extend(live_sections)
    sections.extend(_legacy_sections(content))
    return details, sections


def _legacy_sections(content: str) -> list:
    lines = content.splitlines()
    sections = []
    current = None
    table = None
    for index, row in enumerate(lines):
        line = row.strip()
        if line == "AI Response":
            text = "\n".join(
                row
                for row in lines[index + 1 :]
                if not re.fullmatch(r"=+", row.strip())
            ).strip()
            if text:
                sections.append({"title": "AI Recommendations", "ai_response": text})
            break
        if line == "FPL TEAM ASSESSMENT" or line in WILDCARD_TITLES.values():
            title = "My Team" if line == "FPL TEAM ASSESSMENT" else line
            current = {"title": title, "tables": []}
            sections.append(current)
            table = None
        elif line.startswith("REPLACEMENT SUGGESTIONS"):
            current = None
        elif line.startswith("REPLACEMENT OPTIONS FOR:"):
            player = line.partition(":")[2].strip()
            current = {
                "title": f"Replace: {player}",
                "tables": [],
                "recommendations": "",
            }
            sections.append(current)
            table = None
        elif current is not None:
            if line.startswith("|") and line.endswith("|"):
                maxsplit = len(table["headers"]) - 1 if table is not None else -1
                cells = [cell.strip() for cell in line[1:-1].split("|", maxsplit)]
                if cells[0] == "Name":
                    table = {"headers": cells, "rows": []}
                    current["tables"].append(table)
                elif table is not None:
                    table["rows"].append(cells)
            elif "recommendations" in current:
                if line.startswith("Affordability: "):
                    current["note"] = line.partition(": ")[2]
                elif re.match(r"\d+\.\s", line):
                    current["recommendations"] += line + "\n"

    for section in sections:
        if "tables" in section:
            section["tables"] = [table for table in section["tables"] if table["rows"]]
    return [
        section
        for section in sections
        if section.get("tables")
        or "recommendations" in section
        or "ai_response" in section
    ] or [{"title": "Report", "tables": [], "ai_response": content}]
