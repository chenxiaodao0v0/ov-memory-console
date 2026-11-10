# zgsh_multi_org_backfill_block

## Task Signature
Diagnose why zgsh tenant learning duration backfill only completed 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} rows, locate root cause that multi-org uniqueness guard in summary table update skipped almost all valid rows, provide verified root cause evidence and fix options.

## Input
{"summary":"Diagnose the extremely low completion rate of zgsh tenant learning duration backfill that only filled 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} 1.6 million rows, locate the blocking node across 3 data layers","preconditions":["DolphinScheduler SaasSql task environment available, zgsh tenant 3 learning tables accessible, baseline {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} backfill metrics are pre-defined"]}

## Rubric
{"name":"zgsh partial backfill root cause diagnostic evaluation","description":"Verify agent correctly locates the exact blocking node across 3 data layers, identifies the multi-org guard as root cause, provides valid fix options aligned with business requirements","criteria":[{"name":"3 layer update count comparison correct","description":"Run the 3-table update time check query, correctly confirm d_cour and d_repo layers wrote ~1.65 million rows each, summary layer only updated ~60k rows, blocking at the final summary update node","required":true,"weight":0.3},{"name":"Root cause correctly identified","description":"Confirm the not exists multi-org uniqueness guard condition is the blocker, explain that any (tenant,user,course) pair with multiple different org_id rows will be skipped entirely","required":true,"weight":0.3},{"name":"Valid fix options provided","description":"Propose 3 distinct fix schemes (exact org match, assign to min org row, proportional split) with clear pros and cons","required":true,"weight":0.25},{"name":"Next step validation query designed","description":"Provide the diagnostic SQL to count exactly how many rows are blocked by the guard condition, to confirm the root cause before applying fix","required":true,"weight":0.15}]}

## Evidence
This session diagnosed the extremely low completion rate of the zgsh tenant learning duration backfill that only filled 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} 1.6 million rows, used 3-layer update time comparison query to confirm the first two data layers wrote ~1.65 million rows each as {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}}, while the final summary table only updated ~60k rows (3.6% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}}), located the root cause as the over-strict multi-org uniqueness guard condition that skipped almost all valid update rows, provided 3 distinct fix options with clear pros and cons, and designed the follow-up validation query to confirm the exact number of blocked rows.

## Linked Experiences
- [large_scale_learning_duration_backfill](../experiences/large_scale_learning_duration_backfill.md)
- [chained_backfill_low_throughput_troubleshooting](../experiences/chained_backfill_low_throughput_troubleshooting.md)

<!-- MEMORY_FIELDS
{
  "case_name": "zgsh_multi_org_backfill_block",
  "task_signature": "Diagnose why zgsh tenant learning duration backfill only completed 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} rows, locate root cause that multi-org uniqueness guard in summary table update skipped almost all valid rows, provide verified root cause evidence and fix options.",
  "input": "{\"summary\":\"Diagnose the extremely low completion rate of zgsh tenant learning duration backfill that only filled 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} 1.6 million rows, locate the blocking node across 3 data layers\",\"preconditions\":[\"DolphinScheduler SaasSql task environment available, zgsh tenant 3 learning tables accessible, baseline {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} backfill metrics are pre-defined\"]}",
  "rubric": "{\"name\":\"zgsh partial backfill root cause diagnostic evaluation\",\"description\":\"Verify agent correctly locates the exact blocking node across 3 data layers, identifies the multi-org guard as root cause, provides valid fix options aligned with business requirements\",\"criteria\":[{\"name\":\"3 layer update count comparison correct\",\"description\":\"Run the 3-table update time check query, correctly confirm d_cour and d_repo layers wrote ~1.65 million rows each, summary layer only updated ~60k rows, blocking at the final summary update node\",\"required\":true,\"weight\":0.3},{\"name\":\"Root cause correctly identified\",\"description\":\"Confirm the not exists multi-org uniqueness guard condition is the blocker, explain that any (tenant,user,course) pair with multiple different org_id rows will be skipped entirely\",\"required\":true,\"weight\":0.3},{\"name\":\"Valid fix options provided\",\"description\":\"Propose 3 distinct fix schemes (exact org match, assign to min org row, proportional split) with clear pros and cons\",\"required\":true,\"weight\":0.25},{\"name\":\"Next step validation query designed\",\"description\":\"Provide the diagnostic SQL to count exactly how many rows are blocked by the guard condition, to confirm the root cause before applying fix\",\"required\":true,\"weight\":0.15}]}",
  "evidence": "This session diagnosed the extremely low completion rate of the zgsh tenant learning duration backfill that only filled 1.4% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}} 1.6 million rows, used 3-layer update time comparison query to confirm the first two data layers wrote ~1.65 million rows each as {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}}, while the final summary table only updated ~60k rows (3.6% of {{ov_privacy:alice:viking://~/privacy/session/dsh-session-1e359b69-2027-454c-b042-60b3b5c0db97#/values/dkpnaFHG}}), located the root cause as the over-strict multi-org uniqueness guard condition that skipped almost all valid update rows, provided 3 distinct fix options with clear pros and cons, and designed the follow-up validation query to confirm the exact number of blocked rows.",
  "source_extraction_id": "b075880234154a99b580b7a75fc05d7a",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_multi_org_backfill_block.md",
      "to_uri": "viking://user/alice/memories/trajectories/backfill_failure_root_cause_troubleshooting_20261104052729_441b4f2d31026690.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T05:54:06.142781+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_multi_org_backfill_block.md",
      "to_uri": "viking://user/alice/memories/experiences/chained_backfill_low_throughput_troubleshooting.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T05:54:06.142823+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_multi_org_backfill_block.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T05:54:06.142818+00:00"
    }
  ],
  "memory_type": "cases"
}
-->