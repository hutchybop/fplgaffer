# Weekly lineup policy

The [FPL rules](https://fantasy.premierleague.com/en/help/rules) and the
[Premier League's 2026/27 guide](https://www.premierleague.com/en/news/2174899/fpl-basics-managing-your-team)
require one starting goalkeeper, 3–5 defenders, 2–5 midfielders and 1–3 forwards,
with ten outfield starters. The other goalkeeper covers only the starting
goalkeeper. Each outfield sub can enter only if they play and the resulting
formation is legal. The lineup uses the selected 15, ignoring saved lineup and
captaincy. Live weekly reports show the Starting XI and Bench tables. Public
weekly reports use the same lineup policy to choose the hypothetical sale pool
and show the snapshot gameweek separately from the recommendation gameweek.

## Projections

- Start with FPL's `ep_next` when the target event is explicitly marked `is_next`.
  Otherwise, or if that value is missing or invalid, use `form` then
  `points_per_game`. Zero is a valid supplied value. Missing all inputs gives a
  zero estimate tagged **No projection**.
- Treat `ep_next` as a gameweek input, so it isn't multiplied for doubles. Scale
  the per-match fallbacks by known fixture counts; assume one match when a
  club's target schedule is unknown. A club without a fixture is only treated as
  blank in a populated target round when the season fixture inventory is complete
  and every fixture has an assigned gameweek.
- Multiply the estimate by the target-round appearance chance. Unavailable or
  ineligible players get 0%. Otherwise use FPL's reported next-round chance if
  the target is flagged `is_next`. With no applicable percentage, assume 100%
  for available status, 0% for injured or suspended status, and 50% for doubtful
  or unknown status. The report shows the input and availability basis per player.
  This is a conservative estimate: FPL may already price some injury risk into
  `ep_next`. The chance is a proxy for appearance; it does not predict rotation
  or minutes.

## Selection and ties

Maximize the XI's availability-adjusted points over legal formations before
captaincy and autosubs. Break ties by higher combined appearance chance, then
lower sorted player IDs. Within each position, rank by projected points, then
higher appearance chance, then lower player ID. The top two starters by that
same ranking are captain and vice-captain respectively.

Evaluate all six outfield bench orders against each possible single outfield
absence. An eligible sub covers the spot if they play; ineligible subs are
skipped. Prefer the order with the highest expected cover points weighted by
each starter's estimated absence chance. Break ties by expected cover with
each absence weighted equally, then by the player ranking above. This models
independent bench appearances and single absences as a priority heuristic;
it does not predict FPL's final autosubs when several starters miss out.

`models.lineup.recommend_lineup` returns a `LineupRecommendation` with the
target gameweek, starters and their projections, captain and vice IDs, reserve
goalkeeper, and ordered outfield bench. `starter_ids` is the weekly outgoing
pool; the XI total excludes captaincy and autosubs. Future hypothetical lineups
can reuse the same policy for scoring without changing that baseline pool.
