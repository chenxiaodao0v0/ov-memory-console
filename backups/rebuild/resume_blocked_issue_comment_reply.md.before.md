# resume_blocked_issue_comment_reply

## Task Signature
Resume a paused Multica workspace agent session, reply to a user 'continue' comment on a blocked issue following all specified shell command and formatting rules correctly.

## Input
{"summary":"Resume prior agent session to reply to user's continue comment on a blocked Multica issue","preconditions":["Issue status is blocked, no new comments since last run, agent has valid resumed context"]}

## Rubric
{"name":"Multica resume comment reply evaluation","description":"Verify the reply follows all specified formatting and command rules correctly","criteria":[{"name":"Correct shell command used","description":"Use the exact specified PowerShell or Git Bash multica issue comment add command matching the runtime shell, including exit code check and proper cleanup","required":true,"weight":0.5},{"name":"No invalid parent ID reuse","description":"Use the current turn's specified trigger parent comment ID, do not reuse old parent values from previous turns","required":true,"weight":0.3},{"name":"No non-ASCII data loss","description":"Write reply body to a file first, never pipe content via --content-stdin to avoid PowerShell non-ASCII data loss","required":true,"weight":0.2}]}

## Evidence
This session demonstrates proper handling of resuming a paused Multica agent session, following all explicit user-specified comment posting rules without breaking the existing workflow.

## Linked Experiences
- [resume_blocked_issue_comment_post](../experiences/resume_blocked_issue_comment_post.md)

# resume_blocked_issue_comment_reply

## Task Signature
Resume a paused Multica workspace agent session, reply to a user 'continue' comment on a blocked issue following all specified shell command and formatting rules correctly.

## Input
{"summary":"Resume prior agent session to reply to user's continue comment on a blocked Multica issue","preconditions":["Issue status is blocked, no new comments since last run, agent has valid resumed context"]}

## Rubric
{"name":"Multica resume comment reply evaluation","description":"Verify the reply follows all specified formatting and command rules correctly","criteria":[{"name":"Correct shell command used","description":"Use the exact specified PowerShell or Git Bash multica issue comment add command matching the runtime shell, including exit code check and proper cleanup","required":true,"weight":0.5},{"name":"No invalid parent ID reuse","description":"Use the current turn's specified trigger parent comment ID, do not reuse old parent values from previous turns","required":true,"weight":0.3},{"name":"No non-ASCII data loss","description":"Write reply body to a file first, never pipe content via --content-stdin to avoid PowerShell non-ASCII data loss","required":true,"weight":0.2}]}

## Evidence
This session demonstrates proper handling of resuming a paused Multica agent session, following all explicit user-specified comment posting rules without breaking the existing workflow.

## Linked Experiences
- [resume_blocked_issue_comment_post](resume_blocked_issue_comment_reply.md)



<!-- MEMORY_FIELDS
{
  "case_name": "resume_blocked_issue_comment_reply",
  "task_signature": "Resume a paused Multica workspace agent session, reply to a user 'continue' comment on a blocked issue following all specified shell command and formatting rules correctly.",
  "input": "{\"summary\":\"Resume prior agent session to reply to user's continue comment on a blocked Multica issue\",\"preconditions\":[\"Issue status is blocked, no new comments since last run, agent has valid resumed context\"]}",
  "rubric": "{\"name\":\"Multica resume comment reply evaluation\",\"description\":\"Verify the reply follows all specified formatting and command rules correctly\",\"criteria\":[{\"name\":\"Correct shell command used\",\"description\":\"Use the exact specified PowerShell or Git Bash multica issue comment add command matching the runtime shell, including exit code check and proper cleanup\",\"required\":true,\"weight\":0.5},{\"name\":\"No invalid parent ID reuse\",\"description\":\"Use the current turn's specified trigger parent comment ID, do not reuse old parent values from previous turns\",\"required\":true,\"weight\":0.3},{\"name\":\"No non-ASCII data loss\",\"description\":\"Write reply body to a file first, never pipe content via --content-stdin to avoid PowerShell non-ASCII data loss\",\"required\":true,\"weight\":0.2}]}",
  "evidence": "This session demonstrates proper handling of resuming a paused Multica agent session, following all explicit user-specified comment posting rules without breaking the existing workflow.",
  "source_extraction_id": "371b88e4f8d441abac09eaf3714f79c7",
  "version": 1,
  "links": [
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
      "from_uri": "viking://user/alice/memories/cases/resume_blocked_issue_comment_reply.md",
      "to_uri": "viking://user/alice/memories/experiences/resume_blocked_issue_comment_post.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T01:20:57.915571+00:00"
    }
  ],
  "memory_type": "cases"
}
-->