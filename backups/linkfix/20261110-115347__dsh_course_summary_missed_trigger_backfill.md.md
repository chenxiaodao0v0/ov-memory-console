# dsh_course_summary_missed_trigger_backfill

## Task Signature
Diagnose exetest tenant two test courses that have complete upstream, L1 snapshot and L2 detail data but zero L3 summary rows, locate root cause that 30-minute incremental trigger window missed old detail updates, provide 3-node idempotent backfill script and impact assessment workflow.

## Input
{"summary":"Diagnose and fix exetest tenant two test courses (X-KCMXBBZL-000052, X-KCMXBBZL-000053) that have 5 valid detail rows each but zero summary rows","preconditions":["DolphinScheduler SaasSql task plugin is functional, exetest tenant data source is accessible, all 4 layers of tables (elective, access_rt, detail, summary) exist and are queryable"]}

## Rubric
{"name":"Exetest course summary missed trigger backfill evaluation","description":"Verify agent correctly locates root cause of missed incremental trigger, provides 3-node safe backfill workflow","criteria":[{"name":"Full 4-layer diagnostic completed","description":"All 4 layers (upstream elective, L1 snapshot, L2 detail, L3 summary) are checked correctly, confirm verdict is L3 summary not generated, no issues in lower layers","required":true,"weight":0.3},{"name":"Root cause correctly identified","description":"Confirm root cause is summary incremental trigger condition uses changed_scope: detail update_time > now - 30 minutes, the two courses' detail updates happened 5 days and 1 day ago, outside the 30-minute window, never got processed","required":true,"weight":0.35},{"name":"3-node backfill workflow valid","description":"Node1 impact assessment query checks total detail courses, total summary courses, number of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} summary courses, node2 idempotent backfill script uses exact same online caliber with on conflict guard, node3 verification query confirms alignment","required":true,"weight":0.25},{"name":"Impact assessment guidance provided","description":"Correctly interpret 3 different node1 result scenarios: summary_courses=0 means workflow never ran, only 2 {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} means individual trigger miss, many {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} means systemic window defect","required":true,"weight":0.1}]}

## Evidence
This session completed full 4-layer diagnostic for exetest tenant two test courses, confirmed all lower layers are fully functional with 5 valid rows each, root cause is 30-minute incremental trigger window missed their old detail updates, provided 3-node safe idempotent backfill workflow with impact assessment before remediation, no data loss risk, can also detect systemic workflow scheduling issues before executing backfill.

## Linked Experiences
- [course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis](../experiences/course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis.md)
- [course_summary_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill](../experiences/course_summary_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill.md)

<!-- MEMORY_FIELDS
{
  "case_name": "dsh_course_summary_missed_trigger_backfill",
  "task_signature": "Diagnose exetest tenant two test courses that have complete upstream, L1 snapshot and L2 detail data but zero L3 summary rows, locate root cause that 30-minute incremental trigger window missed old detail updates, provide 3-node idempotent backfill script and impact assessment workflow.",
  "input": "{\"summary\":\"Diagnose and fix exetest tenant two test courses (X-KCMXBBZL-000052, X-KCMXBBZL-000053) that have 5 valid detail rows each but zero summary rows\",\"preconditions\":[\"DolphinScheduler SaasSql task plugin is functional, exetest tenant data source is accessible, all 4 layers of tables (elective, access_rt, detail, summary) exist and are queryable\"]}",
  "rubric": "{\"name\":\"Exetest course summary missed trigger backfill evaluation\",\"description\":\"Verify agent correctly locates root cause of missed incremental trigger, provides 3-node safe backfill workflow\",\"criteria\":[{\"name\":\"Full 4-layer diagnostic completed\",\"description\":\"All 4 layers (upstream elective, L1 snapshot, L2 detail, L3 summary) are checked correctly, confirm verdict is L3 summary not generated, no issues in lower layers\",\"required\":true,\"weight\":0.3},{\"name\":\"Root cause correctly identified\",\"description\":\"Confirm root cause is summary incremental trigger condition uses changed_scope: detail update_time > now - 30 minutes, the two courses' detail updates happened 5 days and 1 day ago, outside the 30-minute window, never got processed\",\"required\":true,\"weight\":0.35},{\"name\":\"3-node backfill workflow valid\",\"description\":\"Node1 impact assessment query checks total detail courses, total summary courses, number of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} summary courses, node2 idempotent backfill script uses exact same online caliber with on conflict guard, node3 verification query confirms alignment\",\"required\":true,\"weight\":0.25},{\"name\":\"Impact assessment guidance provided\",\"description\":\"Correctly interpret 3 different node1 result scenarios: summary_courses=0 means workflow never ran, only 2 {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} means individual trigger miss, many {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} means systemic window defect\",\"required\":true,\"weight\":0.1}]}",
  "evidence": "This session completed full 4-layer diagnostic for exetest tenant two test courses, confirmed all lower layers are fully functional with 5 valid rows each, root cause is 30-minute incremental trigger window missed their old detail updates, provided 3-node safe idempotent backfill workflow with impact assessment before remediation, no data loss risk, can also detect systemic workflow scheduling issues before executing backfill.",
  "source_extraction_id": "96a19673f3314a85b79b440c43a9ec07",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill_20261104071231_efa9a8a761b2ba34.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:49.688515+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md",
      "to_uri": "viking://user/alice/memories/experiences/course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:49.688555+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md",
      "to_uri": "viking://user/alice/memories/experiences/course_summary_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:49.688562+00:00"
    }
  ],
  "memory_type": "cases"
}
-->