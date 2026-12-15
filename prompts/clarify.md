Start on ticket $ticket. This step covers warm-up and clarifying questions only. Do not modify any files and do not plan yet.

1. Read $ticket_dir/context.md and the repository's $conventions_file.
2. Find the code this ticket touches: relevant files, similar existing implementations, conventions, and the
   tests that cover them. Stay scoped to the ticket. Do not survey the whole repository.
3. List the questions whose answers would give you better context for implementing this ticket well:
   - the ticket's own open/grooming questions that the description, comments, and code do not settle;
   - unclear expected behaviour, edge cases, or scope boundaries;
   - product choices (copy, defaults, who is affected, existing data, backwards compatibility);
   - technical choices where the codebase offers more than one reasonable pattern.
   For each question, give the options you see and the assumption you will follow if nobody answers.
   Answer from the codebase yourself whatever the codebase can answer; do not ask those.
4. Set `changes_implementation: true` only when a different answer would make you write materially different
   code, data handling, or user-visible behaviour. A question that is merely nice to confirm is `false`.

The pipeline stops for a human only when at least one question has `changes_implementation: true`.
The other questions and your assumptions are written into the pull request for the reviewer to confirm.
Return an empty `questions` list if the ticket is fully clear.
