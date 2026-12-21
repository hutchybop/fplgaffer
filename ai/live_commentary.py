"""Validate live report picks and observations independently."""

import json
import logging
from dataclasses import dataclass
from typing import Collection, Dict, List, Optional, Tuple

from openai import APIConnectionError, APIStatusError, APITimeoutError

from ai import ai_advisor
from config import constants, settings

logger = logging.getLogger(__name__)

REPLY_FORMAT = """
Return only a JSON object with fields "pick" and "observations".
For "pick", copy the option_id and reason from one eligible_picks entry, or use null.
For "observations", return an array of fact IDs.
Independently choose up to three relevant observation IDs from facts, most
important first. Include observations even if you have no pick. Do not write
free text, invent facts, or change the planner's decisions.
"""
NO_DATA = "No planner data to explain."
UNUSABLE_REPLY = "The AI provider returned an unusable reply."
NO_OBSERVATIONS = "The AI reply contained no usable observations."


@dataclass(frozen=True)
class Commentary:
    pick: str = ""
    observations: Tuple[Tuple[str, str], ...] = ()
    rejection: str = ""
    failure: str = ""

    def render(
        self,
        summary: str,
        *,
        shown_facts: Collection[str] = (),
    ) -> str:
        """Show the decision and at most one observation that adds to it."""
        heading = summary if self.observations else f"Planner summary: {summary}"
        return "\n".join([heading, *self.notes(shown_facts=shown_facts)])

    def notes(self, *, shown_facts: Collection[str] = ()) -> List[str]:
        """Return the commentary and status lines separately from the summary."""
        lines = []
        if self.rejection:
            lines.append(f"AI pick rejected: {self.rejection}")
        observation = next(
            (fact for key, fact in self.observations if key not in shown_facts), ""
        )
        if observation:
            lines.append(f"AI commentary: {observation}")
        elif not self.observations:
            lines.append(
                f"AI commentary unavailable: {self.failure or NO_OBSERVATIONS}"
            )
        return lines

    def render_recommendation(self, fallback: str, *, on_new_line: bool = False) -> str:
        """Render a transfer pick or a separately labelled observation or fallback."""
        lines = []
        if self.pick:
            separator = "\n" if on_new_line else " "
            lines.append(f"AI Recommendation:{separator}{self.pick}")
        if self.rejection:
            lines.append(f"AI pick rejected: {self.rejection}")
        if not self.pick:
            if self.observations:
                lines.append(f"AI commentary: {self.observations[0][1]}")
            else:
                lines.append(f"Planner summary: {fallback}")
                lines.append(
                    f"AI commentary unavailable: {self.failure or NO_OBSERVATIONS}"
                )
        return "\n".join(lines)


def explain(
    prompt: str,
    facts: Dict[str, str],
    picks: Dict[str, Tuple[str, str]],
    option_ids: Collection[str],
    *,
    gameweek: Optional[int] = None,
) -> Commentary:
    """Request grounded commentary and render only locally supplied text."""
    if not facts:
        return Commentary(failure=NO_DATA)
    payload = {
        "facts": facts,
        "eligible_picks": [
            {"option_id": option, "reason": reason, "assessment": text}
            for option, (reason, text) in picks.items()
        ],
    }
    if gameweek is not None:
        payload["target_gameweek"] = gameweek
    return _request(payload, prompt, facts, picks, option_ids)


def _request(
    payload: dict,
    prompt: str,
    facts: Dict[str, str],
    picks: Dict[str, Tuple[str, str]],
    option_ids: Collection[str],
) -> Commentary:
    try:
        available, client = settings.ai_client()
        model = (constants.AI_MODEL or "").strip()
        if not available:
            return Commentary(failure="AI is disabled (no API key configured).")
        if not model or client is None:
            return Commentary(failure="AI client or model configuration is missing.")
        raw = ai_advisor.request_ai_text(
            json.dumps(payload, ensure_ascii=False),
            prompt + REPLY_FORMAT,
            client.with_options(timeout=settings.AI_TIMEOUT, max_retries=0),
            model,
        )
    except APITimeoutError:
        return Commentary(failure="The AI provider timed out.")
    except APIConnectionError:
        return Commentary(failure="The AI provider could not be reached.")
    except APIStatusError as error:
        return Commentary(
            failure=f"The AI provider rejected the request (HTTP {error.status_code})."
        )
    except Exception as error:
        logger.warning("Live AI commentary failed (%s)", type(error).__name__)
        return Commentary(failure="The AI request could not be completed.")

    try:
        reply = json.loads(ai_advisor.strip_thinking(raw))
    except (ValueError, TypeError, RecursionError):
        return Commentary(failure=UNUSABLE_REPLY)
    if not isinstance(reply, dict):
        return Commentary(failure=UNUSABLE_REPLY)

    observations = reply.get("observations")
    fact_ids = (
        dict.fromkeys(
            key for key in observations if isinstance(key, str) and key in facts
        )
        if isinstance(observations, list)
        else {}
    )
    pick, rejection = _validate_pick(reply.get("pick"), picks, option_ids)
    if not fact_ids and not pick:
        return Commentary(rejection=rejection, failure=UNUSABLE_REPLY)
    return Commentary(
        pick=pick,
        observations=tuple((key, facts[key]) for key in list(fact_ids)[:3]),
        rejection=rejection,
    )


def _validate_pick(
    pick: object, picks: Dict[str, Tuple[str, str]], option_ids: Collection[str]
) -> Tuple[str, str]:
    if pick is None:
        return "", ""
    if not isinstance(pick, dict) or not isinstance(pick.get("option_id"), str):
        return "", "invalid selection format."
    option = pick["option_id"]
    if option not in option_ids:
        return "", "option not in the report."
    if option not in picks or pick.get("reason") != picks[option][0]:
        return "", "option or reason does not meet the planner's criteria."
    return picks[option][1], ""
