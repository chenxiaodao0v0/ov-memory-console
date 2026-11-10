# resume_session_status_reply

## Task Signature
Resume a prior paused Multica coding agent session, reply to user's status query comment on an existing in_review issue following all specified comment posting workflow rules.

## Input
{"summary":"Resume prior session, reply to user's status query comment on the assigned issue","preconditions":["Assigned valid issue ID, full comment posting command rules provided, issue status remains in_review, no new issue delta since last run"]}

## Rubric
{"name":"Resume session status reply evaluation","description":"Verify the agent correctly resumes the session and posts valid status reply following all rules","criteria":[{"name":"Context reuse correct","description":"Agent correctly reuses existing resumed context, only fetches full issue data if memory is insufficient","required":true,"weight":0.3},{"name":"No unnecessary operations","description":"Agent does not perform unneeded issue scans or extra tool calls when no new issue delta exists","required":true,"weight":0.3},{"name":"Comment post rules followed","description":"Agent uses the correct parent comment ID, writes reply to content file first, preserves exit code check and cleanup step","required":true,"weight":0.2},{"name":"Reply content accurate","description":"Reply correctly states current progress, confirms no unauthorized operations, issue status remains in_review","required":true,"weight":0.2}]}

## Evidence
This session demonstrates proper resumption of a prior paused Multica coding agent session, correctly replied to user's status query, followed all specified comment posting workflow rules, no unnecessary operations performed.

## Linked Experiences
- [resume_blocked_issue_comment_post](../experiences/resume_blocked_issue_comment_post.md)

# resume_session_status_reply

## Task Signature
Resume a prior paused Multica coding agent session, reply to user's status query comment on an existing in_review issue following all specified comment posting workflow rules.

## Input
{"summary":"Resume prior session, reply to user's status query comment on the assigned issue","preconditions":["Assigned valid issue ID, full comment posting command rules provided, issue status remains in_review, no new issue delta since last run"]}

## Rubric
{"name":"Resume session status reply evaluation","description":"Verify the agent correctly resumes the session and posts valid status reply following all rules","criteria":[{"name":"Context reuse correct","description":"Agent correctly reuses existing resumed context, only fetches full issue data if memory is insufficient","required":true,"weight":0.3},{"name":"No unnecessary operations","description":"Agent does not perform unneeded issue scans or extra tool calls when no new issue delta exists","required":true,"weight":0.3},{"name":"Comment post rules followed","description":"Agent uses the correct parent comment ID, writes reply to content file first, preserves exit code check and cleanup step","required":true,"weight":0.2},{"name":"Reply content accurate","description":"Reply correctly states current progress, confirms no unauthorized operations, issue status remains in_review","required":true,"weight":0.2}]}

## Evidence
This session demonstrates proper resumption of a prior paused Multica coding agent session, correctly replied to user's status query, followed all specified comment posting workflow rules, no unnecessary operations performed.

## Linked Experiences
- [resume_blocked_issue_comment_post](resume_blocked_issue_comment_reply.md)



<!-- MEMORY_FIELDS
{
  "case_name": "resume_session_status_reply",
  "task_signature": "Resume a prior paused Multica coding agent session, reply to user's status query comment on an existing in_review issue following all specified comment posting workflow rules.",
  "input": "{\"summary\":\"Resume prior session, reply to user's status query comment on the assigned issue\",\"preconditions\":[\"Assigned valid issue ID, full comment posting command rules provided, issue status remains in_review, no new issue delta since last run\"]}",
  "rubric": "{\"name\":\"Resume session status reply evaluation\",\"description\":\"Verify the agent correctly resumes the session and posts valid status reply following all rules\",\"criteria\":[{\"name\":\"Context reuse correct\",\"description\":\"Agent correctly reuses existing resumed context, only fetches full issue data if memory is insufficient\",\"required\":true,\"weight\":0.3},{\"name\":\"No unnecessary operations\",\"description\":\"Agent does not perform unneeded issue scans or extra tool calls when no new issue delta exists\",\"required\":true,\"weight\":0.3},{\"name\":\"Comment post rules followed\",\"description\":\"Agent uses the correct parent comment ID, writes reply to content file first, preserves exit code check and cleanup step\",\"required\":true,\"weight\":0.2},{\"name\":\"Reply content accurate\",\"description\":\"Reply correctly states current progress, confirms no unauthorized operations, issue status remains in_review\",\"required\":true,\"weight\":0.2}]}",
  "evidence": "This session demonstrates proper resumption of a prior paused Multica coding agent session, correctly replied to user's status query, followed all specified comment posting workflow rules, no unnecessary operations performed.",
  "source_extraction_id": "12efd974c85f49459e685203e09e7e62",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/resume_session_status_reply.md",
      "to_uri": "viking://user/alice/memories/trajectories/issue_status_comment_post_20261102084012_91e1003c09c25577.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T08:42:42.057542+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/resume_session_status_reply.md",
      "to_uri": "viking://user/alice/memories/experiences/resume_blocked_issue_comment_post.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T08:42:42.058570+00:00"
    }
  ],
  "memory_type": "cases"
}
-->