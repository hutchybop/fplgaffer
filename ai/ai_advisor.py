import json
import re
import textwrap
from typing import Optional

#  Local imports
from config import constants, settings


def request_transfer_selection(payload: dict, prompt: str) -> Optional[dict]:
    """Request a strict option/reason selection without surfacing provider errors."""
    try:
        available, client = settings.ai_client()
        if not available or not client:
            return None
        response = ai_fpl_helper(
            json.dumps(payload, ensure_ascii=False),
            prompt,
            client.with_options(timeout=8.0, max_retries=0),
            available,
        )
        selection = json.loads(response)
    except Exception:
        return None
    if isinstance(selection, dict) and selection.keys() == {"option_id", "reason"}:
        return selection
    return None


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
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    # No keys configured
    if not API_KEY:
        return "AI features disabled — No API key found in .env."
    try:
        if not client:
            return "AI Error: No available client."

        raw = ""
        model = (constants.AI_MODEL or "").strip()
        if not model:
            return "AI Error: AI_MODEL is not configured in .env."

        model_name = (constants.AI_MODEL or "").lower()

        # Zen GPT models are served via /responses endpoint.
        if model_name.startswith("gpt-"):
            resp = client.responses.create(
                model=model,
                input=messages,
                temperature=0.3,
                max_output_tokens=600,
            )
            raw = _extract_responses_text(resp)
        else:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=0.3,
                max_tokens=600,
            )
            raw = (resp.choices[0].message.content or "").strip()

        if not raw:
            return "AI Error: Empty response from AI provider."
    except Exception as e:
        return f"AI Error: {e}\nDo you have VPN on..."

    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()

    # Preserve strict JSON-like outputs (used by wildcard validation).
    if cleaned.startswith("{") or cleaned.startswith("["):
        return cleaned

    wrapped = "\n".join(textwrap.fill(line, width=120) for line in cleaned.splitlines())
    return wrapped
