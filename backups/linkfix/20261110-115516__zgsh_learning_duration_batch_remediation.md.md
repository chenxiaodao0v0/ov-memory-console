# zgsh_learning_duration_batch_remediation

## Task Signature
Design safe batch split SQL remediation script for zgsh tenant to fill zero watch duration rows in learning summary tables, avoid resource exhaustion on low work_mem PostgreSQL instance with 16GB temp_file_limit

## Input
{"summary":"Generate 3-node batch SQL script to remediate 1.6 million zero watch duration rows for zgsh tenant learning tables, avoid outlier pollution and query timeout","preconditions":["DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible, PostgreSQL instance has 4MB default work_mem and 16GB temp_file_limit"]}

## Rubric
{"name":"zgsh learning duration batch remediation script evaluation","description":"Verify the generated batch script is safe, idempotent, avoids resource exhaustion, and will not overwrite existing valid data","criteria":[{"name":"Resource exhaustion avoided","description":"No heavy count distinct operations that cause large temporary file generation, query execution time is under 20 minutes","required":true,"weight":0.3},{"name":"Batch split design valid","description":"3 nodes with 32/64 SQL statements each, no more than 25k rows processed per statement, no 100+ separate DS nodes required","required":true,"weight":0.3},{"name":"Data safety guaranteed","description":"Only update rows with curr_stud_status='2' and all_watch_duration=0, never overwrite existing valid duration values, filter out learned_secs > 86400 outliers","required":true,"weight":0.4}]}

## Evidence
This session completed full coverage assessment for zgsh tenant learning duration remediation, confirmed 1.84 million rows are eligible for remediation, identified the root cause of heavy scale assessment query timeout (5 count distinct operations exhausted 16GB temp file limit), designed 3-node 32-batch split approach that is fully {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ri6Jbrc0}}lable and safe.

## Linked Experiences
- [validate_pre_patch_assessment_sql](../experiences/validate_pre_patch_assessment_sql.md)
- [large_scale_learning_duration_backfill](../experiences/large_scale_learning_duration_backfill.md)

<!-- MEMORY_FIELDS
{
  "case_name": "zgsh_learning_duration_batch_remediation",
  "task_signature": "Design safe batch split SQL remediation script for zgsh tenant to fill zero watch duration rows in learning summary tables, avoid resource exhaustion on low work_mem PostgreSQL instance with 16GB temp_file_limit",
  "input": "{\"summary\":\"Generate 3-node batch SQL script to remediate 1.6 million zero watch duration rows for zgsh tenant learning tables, avoid outlier pollution and query timeout\",\"preconditions\":[\"DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible, PostgreSQL instance has 4MB default work_mem and 16GB temp_file_limit\"]}",
  "rubric": "{\"name\":\"zgsh learning duration batch remediation script evaluation\",\"description\":\"Verify the generated batch script is safe, idempotent, avoids resource exhaustion, and will not overwrite existing valid data\",\"criteria\":[{\"name\":\"Resource exhaustion avoided\",\"description\":\"No heavy count distinct operations that cause large temporary file generation, query execution time is under 20 minutes\",\"required\":true,\"weight\":0.3},{\"name\":\"Batch split design valid\",\"description\":\"3 nodes with 32/64 SQL statements each, no more than 25k rows processed per statement, no 100+ separate DS nodes required\",\"required\":true,\"weight\":0.3},{\"name\":\"Data safety guaranteed\",\"description\":\"Only update rows with curr_stud_status='2' and all_watch_duration=0, never overwrite existing valid duration values, filter out learned_secs > 86400 outliers\",\"required\":true,\"weight\":0.4}]}",
  "evidence": "This session completed full coverage assessment for zgsh tenant learning duration remediation, confirmed 1.84 million rows are eligible for remediation, identified the root cause of heavy scale assessment query timeout (5 count distinct operations exhausted 16GB temp file limit), designed 3-node 32-batch split approach that is fully {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ri6Jbrc0}}lable and safe.",
  "source_extraction_id": "2b484864bc1343bbb0d7acdcefbb7a63",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_learning_duration_batch_remediation.md",
      "to_uri": "viking://user/alice/memories/trajectories/zgsh_tenant_learning_duration_backfill_20261103131213_bd6f969074d47755.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T14:03:39.066275+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_learning_duration_batch_remediation.md",
      "to_uri": "viking://user/alice/memories/experiences/validate_pre_patch_assessment_sql.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T14:03:39.066316+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_learning_duration_batch_remediation.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T14:03:39.066322+00:00"
    }
  ],
  "memory_type": "cases"
}
-->