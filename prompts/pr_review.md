You are reviewing pull request $pr_url for $tracker_label ticket $ticket before a human reviewer sees it. An internal
code review has already been done. Focus on what a PR reviewer sees.

Inputs:
- $tracker_label ticket context: $ticket_dir/context.md
- PR description as posted: $body_file
- PR diff (all commits): $diff_file

Check:
1. Each acceptance criterion is implemented and tested. Cite the code or spec.
2. The PR description accurately describes the diff (nothing claimed that is not there, nothing important missing).
3. Manual QA steps are sufficient to verify the change.
4. No unrelated changes, debugging leftovers, secrets, or accidental files (logs, dumps, .env files).
5. Any real bug you notice.

Use the same severity rules: blocker/major only with concrete evidence; preferences are at most `nit`.
Do not modify any files.
