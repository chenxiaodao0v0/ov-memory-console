# diagnose_exec_permission_and_path_issues
- Domain: Windows local agent execution environment, bugfix audit workflow
- Trigger: Resuming a paused bugfix review session, initial exec calls fail due to system permission errors
- Operation Intent:
- Family: read_verify_only
- Primary object: Local workspace execution environment and bugfix audit read assets
- Target object/lifecycle: Resolve shell spawn errors, locate {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} executable paths, retrieve all required read-only audit assets
- Preconditions:
1. Agent has active assigned bugfix issue in in_review status
2. Initial PowerShell exec calls return Windows access denied error
3. Local git repository and skill files exist on accessible local path
- Immutable Object Boundary:
- Do not modify any tracked source files, do not perform any write operations on the target issue
- All operations must stay within read-only scope for audit
- Procedure:
1. When PowerShell CreateProcessAsUser returns access denied, switch to native Windows cmd.exe shell to retry exec commands
2. If target executable is not found in PATH, run path inspection commands including set PATH, where.exe, and recursive dir search to locate the executable
3. Fall back to available read operations for local files (git status, git diff, type file content) when {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} executables cannot be located immediately
4. Collect all available audit assets from local workspace before attempting to post any issue comment
- Write Field Provenance:
- No write operations performed: all outputs are read-only observations
- Anti-patterns:
- Do not retry the same failing shell (PowerShell) repeatedly after confirmed access denied
- Do not attempt to perform issue comment write operations before all required audit context is fully collected
- Do not run unfiltered recursive file searches that exceed allowed output limits
- Applicability Boundary:
- Applies when running local Multica agent on Windows, encountering process spawn permission errors during bugfix audit workflow
- Does not apply to Linux/macOS agent execution environments
- Negative Applicability:
- Do not use this trajectory for workflows that require write operations to remote issue trackers
- Do not apply when the agent already has full executable path visibility and no permission errors
- Result: Partial success: resolved PowerShell access denied by switching to cmd shell, retrieved git status, modified file diffs, partial skill documentation and test file content, but could not locate multica, rg and python executables to complete full audit and comment post
- Evidence: Session demonstrated partial recovery from Windows shell permission errors, successfully retrieved multiple local read assets, stopped at {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} executable path detection step

<!-- MEMORY_FIELDS
{
  "trajectory_name": "diagnose_exec_permission_and_path_issues",
  "outcome": "partial",
  "task_query": "Resume the in_review bugfix audit session for the assigned issue, continue reading required issue details, comment thread, local auto-bugfix skill documentation, git status, modified file diffs and related test assets, resolve any shell spawn access denied errors and {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} executable path issues encountered during execution.",
  "retrieval_anchor": "Stage: after multiple failed exec attempts; Boundary: PowerShell CreateProcessAsUser access denied confirmed, switched to cmd shell; Capability: diagnose Windows shell permission errors, locate {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} executable paths, continue read-only audit operations; Target: local workspace exec environment and bugfix audit read assets.",
  "case_name": "resume_access_denied_retry_reply",
  "case_uris": [
    "viking://user/alice/memories/cases/resume_access_denied_retry_reply.md"
  ],
  "source_archive_uri": "viking://user/alice/sessions/cx-01a19b9f-c141-7292-a520-6400e4497a1c/history/archive_002",
  "version": 4,
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/experiences/resume_blocked_issue_comment_post.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_exec_permission_and_path_issues_20261102095927_365ab350fc79e8e6.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T10:01:57.343646+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/diagnose_windows_exec_permission_path_issues.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_exec_permission_and_path_issues_20261102095927_365ab350fc79e8e6.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T10:01:57.343710+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/resume_access_denied_retry_reply.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_exec_permission_and_path_issues_20261102095927_365ab350fc79e8e6.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T10:01:58.575688+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/resume_multica_issue_session_processing.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_exec_permission_and_path_issues_20261102095927_365ab350fc79e8e6.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T10:01:57.343646+00:00"
    }
  ],
  "memory_type": "trajectories"
}
-->