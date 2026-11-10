## Situation
- Scenario: Troubleshoot issue where specific courses are {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} from the course learning summary table or course learning detail table in the standard 5-layer course learning data warehouse pipeline
- Trigger: User reports that specific courses are {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} from the aggregated summary table, no valid data returned for those courses
- Preconditions:
  1. You have the target tenant ID and the full list of course codes for the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} courses
  2. You have read access to mysql_user_electives_course, mysql_user_canuse_course, mysql_course, d_repo_user_course_access_rt, d_repo_usr_course_learn_info_wash, d_repo_course_learn_info_wash tables
## Approach
- Use the input course code list as the driving table, left join from the input course code list to all related tables, so it always returns one row per input course even if the course does not exist in the target tenant
- Calculate metrics across 5 layers for each course:
  1. Upstream layer: Count total open object rows, all-user type rows, person type rows, canuse rows, and last open object operation timestamp in mysql_user_electives_course and mysql_user_canuse_course
  2. Layer 0: Check if the course exists in mysql_course, is published (publish_status=1), and is a normal course (type=0)
  3. Layer 1: Count total rows, valid can_study rows, and last update timestamp in d_repo_user_course_access_rt (visible learnable snapshot) for the course
  4. Layer 2: Count total rows, valid can_study rows, and last update time in d_repo_usr_course_learn_info_wash (detail table)
  5. Layer 3: Count total rows, sum of valid can_study users, and last update time in d_repo_course_learn_info_wash (summary table)
- Add automatic verdict logic that directly outputs the exact layer where the data flow breaks, no manual calculation needed
- Validate the full SQL via sqlglot postgres parsing to confirm it is 100% read-only, no insert/update/delete operations, no syntax errors
- Run the validated query, the output directly shows the exact layer where the course is {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}, to guide next step remediation
## Reflect
- Never use inner join with mysql_course, which will drop rows for non-existing courses and hide the root cause that the course code does not exist in the target tenant
- Never skip the upstream open object check before checking downstream layers, to avoid misdiagnosing business configuration issues as ETL pipeline defects
- Never skip the layer 0 check that confirms course existence, publish status and type before checking downstream tables
- Never include any write operations in the location query, all operations must be read-only to avoid modifying production data
- Never skip the SQL read-only validation step before running the query on production
- Do not apply this diagnostic flow for scenarios where the course already has data in all 5 layers but the user count is mismatched, use other count validation procedures instead
- Do not apply this location flow for custom non-standard data pipelines that do not follow the 5-layer (upstream open object → metadata → access snapshot → detail → summary) structure

<!-- MEMORY_FIELDS
{
  "experience_name": "course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis",
  "status": "draft",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/experiences/course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill_20261104071231_efa9a8a761b2ba34.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:48.884335+00:00"
    }
  ],
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md",
      "to_uri": "viking://user/alice/memories/experiences/course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:49.688555+00:00"
    }
  ],
  "memory_type": "experiences"
}
-->