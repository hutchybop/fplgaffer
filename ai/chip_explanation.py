"""Ground live chip commentary in the planner's decisions and availability."""

from typing import Tuple

from ai import live_commentary
from models.chip_advice import CHIP_NAMES, ChipAssessment

CHIP_PROMPT = """Explain the Fantasy Premier League chip comparisons.
Highlight the planner's Play/Hold decisions or why a chip could not be assessed.
Scores are projected incremental points over each stated horizon, with points
charges avoided already included. Only one chip may be played.
"""

REASONS = {"Play": "projected_gain", "Hold": "keep_chip"}


def explain(assessments: Tuple[ChipAssessment, ...]) -> live_commentary.Commentary:
    facts = {}
    picks = {}
    # Prefer the Play decision, then scored chips, for the planner fallback.
    ordered = sorted(
        assessments, key=lambda a: (a.decision != "Play", a.scenario is None)
    )
    for assessment in ordered:
        entry = assessment.availability
        chip = entry.chip
        name = CHIP_NAMES[chip]
        scenario = assessment.scenario
        if scenario is None:
            detail = assessment.rationale or entry.note
            facts[chip] = f"{name} could not be scored ({entry.status}). {detail}"
            continue
        reason = assessment.rationale
        if reason == "Gain is below the play threshold.":
            reason = "The projected gain is small enough to save the chip."
        elif reason == "Gain meets the play threshold.":
            reason = "The projected gain makes this a good week to use the chip."
        facts[chip] = f"{name}: {reason}"
        picks[chip] = (
            REASONS[assessment.decision],
            f"AI note — {name}: {assessment.decision}.",
        )
    return live_commentary.explain(CHIP_PROMPT, facts, picks, facts.keys())
