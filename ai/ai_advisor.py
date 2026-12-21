import logging
import re
import textwrap

from openai import OpenAI

from config import constants

logger = logging.getLogger(__name__)


def model_label(api_key_available: bool) -> str:
    if not api_key_available:
        return "disabled (no API key)"
    return (constants.AI_MODEL or "").strip() or "unconfigured"


def _extract_responses_text(resp):
    """Extract text output from OpenAI Responses API result."""
    output_text = getattr(resp, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    outputs = getattr(resp, "output", None) or []
    chunks = []
    for item in outputs:
        for content in getattr(item, "content", []) or []:
            text_value = getattr(content, "text", None)
            if isinstance(text_value, str) and text_value.strip():
                chunks.append(text_value)
    return "\n".join(chunks).strip()


def request_ai_text(payload: str, prompt: str, client: OpenAI, model: str) -> str:
    """Fetch provider text without converting SDK exceptions into report text."""
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": payload},
    ]
    # Zen GPT models use /responses; some reject custom sampling settings.
    if model.lower().startswith("gpt-"):
        resp = client.responses.create(
            model=model,
            input=messages,
            max_output_tokens=600,
        )
        return _extract_responses_text(resp)
    resp = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=0.3,
        max_tokens=600,
    )
    return (resp.choices[0].message.content or "").strip() if resp.choices else ""


def strip_thinking(raw: str) -> str:
    """Remove private thinking blocks from the provider's text."""
    return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()


def ai_fpl_helper(prompt, SYSTEM_PROMPT, client, API_KEY):
    """
    Get AI recommendations for FPL transfers.
    Args:
        prompt: json of players with replacements
        SYSTEM_PROMPT: system prompt for AI model
        client: OpenAI client instance
        API_KEY: boolean indicating if API key is available
    Returns:
        str: formatted AI response text
    """
    # No keys configured
    if not API_KEY:
        return "AI features disabled — No API key found in .env."
    try:
        if not client:
            return "AI Error: No available client."

        model = (constants.AI_MODEL or "").strip()
        if not model:
            return "AI Error: AI_MODEL is not configured in .env."

        raw = request_ai_text(prompt, SYSTEM_PROMPT, client, model)
        if not raw:
            return "AI Error: Empty response from AI provider."
    except Exception as error:
        logger.warning("AI explanation request failed (%s)", type(error).__name__)
        return "AI Error: Analysis explanation unavailable."

    cleaned = strip_thinking(raw)
    # Preserve JSON selections for public transfer commentary.
    if cleaned.startswith("{") or cleaned.startswith("["):
        return cleaned

    wrapped = "\n".join(textwrap.fill(line, width=120) for line in cleaned.splitlines())
    return wrapped
