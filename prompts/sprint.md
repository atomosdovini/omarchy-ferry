List the $tracker_label tickets assigned to the current user in the open sprint.

Use the Atlassian connector: call searchJiraIssuesUsingJql with cloudId "$cloud_id", fields
["summary","status","priority","issuetype","customfield_10020"], maxResults 50 and exactly this JQL:

$jql

Do not change anything in $tracker_label.

Rules:
- Return every issue the search returned, once each, in the order returned. Do not invent, merge or drop issues.
- `status` and `priority` are the names as shown in $tracker_label (priority may be empty).
- `sprint` is the name of the sprint the issue is in, taken from the search result when it shows it; otherwise "".
- If the search returns no issues, return an empty list.
- If the searchJiraIssuesUsingJql tool is not available to you, or the call fails or is blocked, do NOT
  return an empty list: return `{"tickets": [], "error": "<what went wrong, in one short sentence>"}`.
  Only an actual successful search with zero results may produce an empty list without `error`.
