Fetch $tracker_label ticket $ticket and return its implementation context.

Use the Atlassian connector: call getJiraIssue with cloudId "$cloud_id", issueIdOrKey "$ticket",
fields ["summary","description","status","issuetype","priority","parent","issuelinks","comment","labels","components"],
responseContentFormat "markdown". Do not change anything in $tracker_label.

Rules:
- `description`: copy the ticket description verbatim (markdown). Do not summarize it.
- `acceptance_criteria`: the acceptance criteria items as written (they usually live in the description under
  "Acceptance criteria"). Empty list if there are none.
- `relevant_comments`: only comments with information that matters for implementing the ticket (decisions,
  answers to questions, event names, constraints, clarifications). Copy their text faithfully. Skip status
  chatter.
- `open_questions`: questions from the ticket (e.g. a "Questions for grooming" section) or real ambiguities that the
  description and comments do NOT answer. If a later comment answers a question, it is not open.
- `target_repo`: which codebase the work happens in. The repository this pipeline works on is "$repo_id".
  $repo_routing Explain briefly in `target_repo_reason`.
