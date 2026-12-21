def ai_transfer_prompt() -> str:
    """
    Generate AI prompt for transfer mode recommendations.
    Args:
        None
    Returns:
        str: formatted prompt string for AI transfer analysis
    """
    transfer_prompt = """
        You are an expert Fantasy Premier League (FPL) assistant.
        You will receive a JSON object.
        Never include <think> or hidden reasoning steps.
        Only discuss an illustrative single-player replacement from the supplied data.

        The JSON contains:
        - "transfer_pool_size": number of players being assessed for replacement
        - "options": object where each key is a player currently in the team
          (a potential transfer OUT).

        Each value inside "options" contains:
        - "current": player data for that team player.
        - "candidates": a list of player data dicts representing
          possible replacements.

        Your task:
        - Review **all** possible transfers (OUT → IN) across the dataset.
        - Highlight **only one** pair with a clear potential improvement.
        - Base your decision solely on the provided player data.
        - Only choose an OUT → IN pair supplied in "options". These are public
          deadline-pick estimates; do not present them as a transfer plan or assume
          live affordability.
        - Explain why the incoming player is a better option in one or two short
          sentences. Refer to the supplied stats and mention a trade-off if relevant.
        - Return only JSON with the supplied player IDs and a plain-text reason:
          {"out": 12, "in": 34, "reason": "The incoming player has stronger form."}
        - Return {} when no option shows a clear improvement. No text outside the JSON.
    """
    return transfer_prompt


def ai_wildcard_prompt(total_team_cost):
    """
    Generate AI prompt for wildcard mode squad building.
    Args:
        total_team_cost: float representing maximum team budget
    Returns:
        str: formatted prompt string for AI wildcard squad selection
    """
    wildcard_prompt = f"""
        You are an expert Fantasy Premier League (FPL) squad builder.
        Never include <think> or hidden reasoning.

        You will receive a JSON object with keys GKP, DEF, MID, FWD.
        Every player object includes a unique `id`.

        Build the best possible valid 15-player squad using only the provided players
        and return JSON only.

        Optimization goal:
        - Maximize squad quality within constraints using player rating as the primary
          signal, while also considering supporting stats (form, expected points,
          minutes, and other provided attributes).

        Hard constraints:
        - Exactly 2 GKP, 5 DEF, 5 MID, 3 FWD
        - Max 3 players from any one team
        - Total cost must be <= £{total_team_cost}m
        - No duplicate players

        Output schema (JSON only, no markdown, no extra text):
        {{
          "selected_player_ids": [<15 unique ids>]
        }}

        Example:
        {{
          "selected_player_ids": [45, 71, 103, 112, 118, 127, 131,
          149, 166, 177, 188, 194, 205, 216, 230]
        }}

        Do not return player names, positions, explanations, or any keys other than
        selected_player_ids.
    """
    return wildcard_prompt


def ai_wildcard_explain_prompt():
    """
    Generate AI prompt for explaining optimizer-selected wildcard squad.
    Returns:
        str: formatted prompt for wildcard explanation output
    """
    wildcard_explain_prompt = """
        You are an expert Fantasy Premier League analyst.
        You will receive a JSON payload containing:
        - the optimizer-selected wildcard squad (already valid)
        - budget usage and diagnostics
        - top excluded candidates

        Your task:
        - Briefly explain why this squad is strong.
        - Discuss budget usage only when the payload supplies a budget.
        - Highlight 3-5 key picks based on rating and supporting stats.
        - Suggest up to 2 alternative swaps with trade-offs.
        - Mention notable risks (injury/minutes/fixture uncertainty) if visible in data.

        Rules:
        - Do not re-calculate or change the selected squad.
        - If the budget is omitted or null, prices are public market prices.
          Do not infer the manager's budget, transfer savings, or affordability.
        - Do not include hidden reasoning tags like <think>.
        - Keep it concise and practical.

        Output format (plain text only):
        Strengths: <short paragraph>
        Key picks:
        - <bullet>
        - <bullet>
        Alternatives:
        - <optional bullet>
        Risks:
        - <optional bullet>
    """
    return wildcard_explain_prompt
