The orchestrator's validation gate failed on your changes (round $round of $max_rounds).

$output

Find the root cause and fix it. Do not weaken, skip or delete tests to get green unless the test itself is
wrong. If so, say why in `reviewer_notes`. Re-run the failing command(s) with `ferry-run`, then return the same
structured output as before. Keep `commit_subject`/`commit_body` describing the whole change.
