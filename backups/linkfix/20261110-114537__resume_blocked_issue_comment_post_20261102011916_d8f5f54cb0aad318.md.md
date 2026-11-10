# resume_blocked_issue_comment_post
- Domain: Multica workspace issue management
- Trigger: User sends a "continue" comment to resume a paused blocked issue processing session
- Operation Intent:
- Family: final_response_only
- Primary object: Multica issue follow-up comment
- Target object/lifecycle: Successfully post the valid follow-up comment to the specified issue thread with correct parent reference, no leftover temporary files
- Preconditions:
1. Assigned issue ID, trigger parent comment ID, and active shell type are explicitly provided
2. Resumed prior session context is confirmed sufficient to continue processing
3. No new unprocessed comments exist on the target issue outside the triggering thread
- Immutable Object Boundary:
- Issue ID, parent comment ID, and assignee identity must not be modified or inferred from unrelated prior runs
- Exit code check and temporary file cleanup step must not be skipped
- Procedure:
1. Confirm resumed prior session context is sufficient, only run multica issue get or multica issue comment list commands to fetch {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} context if resumed memory is incomplete
2. Write the full reply comment body to a local temporary markdown file, do not use stdin for content input
3. Select the correct shell command variant matching the current active shell (PowerShell or Git Bash) that includes the correct issue ID, parent comment ID, content file path, output format, exit code check, and temporary file cleanup step
4. Execute the constructed shell command to post the comment and clean up the temporary file
- Write Field Provenance:
- Issue ID, parent comment ID, shell type: latest user provided runtime parameters
- Reply content: derived from resumed prior session processing context
- Anti-patterns:
- Reuse parent comment ID values from previous turns in the same session instead of the specified current trigger parent ID
- Pipe comment content directly via --content-stdin which breaks non-ASCII characters in PowerShell
- Run temporary file cleanup unconditionally before verifying the comment post command succeeded
- Applicability Boundary:
- Applies when resuming a paused blocked Multica issue processing session triggered by a user "continue" comment
- Applies when the target issue has no new unprocessed comments outside the triggering thread
- Negative Applicability:
- Do not use this procedure for new unstarted issue processing sessions
- Do not use this procedure when resumed context is completely {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} and no prior session state is available
- Result: The follow-up comment is successfully posted to the target issue thread, no leftover temporary content files remain on the system
- Evidence: Session demonstrates the correct workflow for resuming a blocked Multica issue run triggered by a continue comment, following all specified comment posting rules for different shell environments.

<!-- MEMORY_FIELDS
{
  "trajectory_name": "resume_blocked_issue_comment_post",
  "outcome": "success",
  "task_query": "Resume the paused blocked Multica issue processing session when user sends a 'continue' comment, verify if resumed context is sufficient, fetch full issue or comment thread only if context is {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}, then post the reply comment using the correct specified parent comment ID, write reply content to a local file first, run the appropriate shell command matching the active shell type, check exit code before cleaning up the temporary content file.",
  "retrieval_anchor": "Stage: after user sends continue trigger comment; Boundary: resumed session context is verified sufficient; Capability: resume blocked issue processing and post valid follow-up comment; Target: Multica issue comment thread.",
  "case_name": "resume_blocked_issue_comment_reply",
  "case_uris": [
    "viking://user/alice/memories/cases/resume_blocked_issue_comment_reply.md"
  ],
  "source_archive_uri": "viking://user/alice/sessions/cx-01a18148-bca0-78a2-a7b6-ef756f43083f/history/archive_002",
  "version": 4,
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/experiences/resume_blocked_issue_comment_post.md",
      "to_uri": "viking://user/alice/memories/trajectories/resume_blocked_issue_comment_post_20261102011916_d8f5f54cb0aad318.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T01:20:57.274919+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/resume_blocked_issue_comment_reply.md",
      "to_uri": "viking://user/alice/memories/trajectories/resume_blocked_issue_comment_post_20261102011916_d8f5f54cb0aad318.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T01:20:57.915508+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/resume_multica_issue_session_processing.md",
      "to_uri": "viking://user/alice/memories/trajectories/resume_blocked_issue_comment_post_20261102011916_d8f5f54cb0aad318.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T01:20:57.274919+00:00"
    }
  ],
  "memory_type": "trajectories"
}
-->