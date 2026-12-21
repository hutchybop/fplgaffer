"""Make a small live request to the configured OpenCode Zen model.

Run from the repository root with:
    python design/checks/check_ai_connection.py
"""

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parents[2]
BASE_URL = "https://opencode.ai/zen/v1"
TEST_PROMPT = "Reply with exactly: FPLGaffer AI connection works."


def main() -> int:
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("ZEN_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "gpt-5.4").strip()

    if not api_key:
        print("AI connection test not run: ZEN_API_KEY is missing from .env.")
        return 1
    if not model:
        print("AI connection test not run: AI_MODEL is empty.")
        return 1

    print(f"Testing OpenCode Zen with model: {model}")
    try:
        client = OpenAI(
            base_url=BASE_URL,
            api_key=api_key,
            timeout=20.0,
            max_retries=0,
        )
        if model.lower().startswith("gpt-"):
            response = client.responses.create(
                model=model,
                input=[{"role": "user", "content": TEST_PROMPT}],
                max_output_tokens=80,
            )
            text = (getattr(response, "output_text", None) or "").strip()
        else:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": TEST_PROMPT}],
                max_tokens=80,
            )
            text = (response.choices[0].message.content or "").strip()

        if not text:
            print("Request reached the provider, but the response was empty.")
            return 1

        print("AI connection successful. Response:")
        print(text)
        return 0
    except Exception as error:
        message = str(error)
        message = message.replace(api_key, "[REDACTED]")
        message = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "[REDACTED]", message)
        print(f"AI connection failed ({type(error).__name__}): {message}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
