"""Optional one-shot FPL renewal for a single external scheduler."""

import os
import sys

from dotenv import load_dotenv

from config.fpl_account import AccountError


def main() -> int:
    """Run an opted-in check using the web app's account configuration."""
    load_dotenv()
    if os.getenv("FPL_SCHEDULED_RENEWAL") != "1":
        print("Scheduled FPL renewal is disabled.")
        return 0

    from web import app

    account = app.extensions.get("fpl_account")
    if account is None:
        print("The private FPL connection is not configured.", file=sys.stderr)
        return 1
    try:
        print(account.renew_if_due())
    except AccountError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
