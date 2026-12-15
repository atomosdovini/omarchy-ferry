Implement ticket $ticket now, following your plan (also saved at $ticket_dir/plan.md).
$answers
- Make the change and add/update tests.
- Run the relevant tests with `$test_command` and `$lint_command`, and fix what fails.
- If the project needs a generation step after your change (migrations, lockfiles, schema dumps), run it through `ferry-run`, as described in your instructions.
- Do not stage or commit.

When the work is complete and the targeted tests and lint pass, return `status: "done"` with the PR texts
(`summary`, `implementation_notes`, `manual_qa`) and the commit message (`commit_subject` without the ticket key,
`commit_body` explaining why). Use `needs_input` or `blocked` only if you truly cannot proceed. Explain why
in `questions`.
