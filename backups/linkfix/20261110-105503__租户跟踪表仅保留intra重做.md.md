# 租户跟踪表仅保留intra重做

## Task Signature
用户要求租户开通跟踪表仅保留intra生产环境数据，全部移除预发环境数据，校准统计口径生成符合生产实况的跟踪表

## Input
{"summary":"用户要求自定义报表数据源租户开通跟踪表仅保留intra生产数据，完全移除预发环境数据，按真实生产情况重做","preconditions":["已完成两套DS环境租户白名单全量导出","已掌握所有增量工作流的tenantList数据"]}

## Rubric
{"name":"intra版租户跟踪表生成评估标准","description":"验证生成的跟踪表完全剔除所有非生产租户，统计口径符合要求，数据全部来自intra实测","criteria":[{"name":"非生产数据完全移除","description":"pre/dev/test3等非生产租户全部从租户清单中剔除，无残留预发数据","required":true,"weight":0.3},{"name":"生产数据准确完整","description":"租户清单包含全部55个真实生产租户，开通明细共108条已开通组合，数据全部来自intra实测","required":true,"weight":0.4},{"name":"判定口径清晰可追溯","description":"统计口径明确写入使用说明，已开通判定、进度分档规则清晰无歧义","required":true,"weight":0.3}]}

## Evidence
本次会话响应用户仅保留intra数据的要求，完全移除预发环境数据，按intra实测数据重做租户开通跟踪表，得到55个真实生产租户、108条已开通组合，课程学习汇总表开通率29.1%，修正了jfcchaina拼写错误的脏数据，剩余少量无DS数据源的字段留空待用户人工补充。

## Linked Experiences
- [自定义报表租户跟踪表生成](../experiences/自定义报表租户跟踪表生成.md)

# 租户跟踪表仅保留intra重做

## Task Signature
用户要求租户开通跟踪表仅保留intra生产环境数据，全部移除预发环境数据，校准统计口径生成符合生产实况的跟踪表

## Input
{"summary":"用户要求自定义报表数据源租户开通跟踪表仅保留intra生产数据，完全移除预发环境数据，按真实生产情况重做","preconditions":["已完成两套DS环境租户白名单全量导出","已掌握所有增量工作流的tenantList数据"]}

## Rubric
{"name":"intra版租户跟踪表生成评估标准","description":"验证生成的跟踪表完全剔除所有非生产租户，统计口径符合要求，数据全部来自intra实测","criteria":[{"name":"非生产数据完全移除","description":"pre/dev/test3等非生产租户全部从租户清单中剔除，无残留预发数据","required":true,"weight":0.3},{"name":"生产数据准确完整","description":"租户清单包含全部55个真实生产租户，开通明细共108条已开通组合，数据全部来自intra实测","required":true,"weight":0.4},{"name":"判定口径清晰可追溯","description":"统计口径明确写入使用说明，已开通判定、进度分档规则清晰无歧义","required":true,"weight":0.3}]}

## Evidence
本次会话响应用户仅保留intra数据的要求，完全移除预发环境数据，按intra实测数据重做租户开通跟踪表，得到55个真实生产租户、108条已开通组合，课程学习汇总表开通率29.1%，修正了jfcchaina拼写错误的脏数据，剩余少量无DS数据源的字段留空待用户人工补充。

## Linked Experiences
- [自定义报表租户跟踪表生成](自定义报表租户跟踪表核心生成.md)



<!-- MEMORY_FIELDS
{
  "case_name": "租户跟踪表仅保留intra重做",
  "task_signature": "用户要求租户开通跟踪表仅保留intra生产环境数据，全部移除预发环境数据，校准统计口径生成符合生产实况的跟踪表",
  "input": "{\"summary\":\"用户要求自定义报表数据源租户开通跟踪表仅保留intra生产数据，完全移除预发环境数据，按真实生产情况重做\",\"preconditions\":[\"已完成两套DS环境租户白名单全量导出\",\"已掌握所有增量工作流的tenantList数据\"]}",
  "rubric": "{\"name\":\"intra版租户跟踪表生成评估标准\",\"description\":\"验证生成的跟踪表完全剔除所有非生产租户，统计口径符合要求，数据全部来自intra实测\",\"criteria\":[{\"name\":\"非生产数据完全移除\",\"description\":\"pre/dev/test3等非生产租户全部从租户清单中剔除，无残留预发数据\",\"required\":true,\"weight\":0.3},{\"name\":\"生产数据准确完整\",\"description\":\"租户清单包含全部55个真实生产租户，开通明细共108条已开通组合，数据全部来自intra实测\",\"required\":true,\"weight\":0.4},{\"name\":\"判定口径清晰可追溯\",\"description\":\"统计口径明确写入使用说明，已开通判定、进度分档规则清晰无歧义\",\"required\":true,\"weight\":0.3}]}",
  "evidence": "本次会话响应用户仅保留intra数据的要求，完全移除预发环境数据，按intra实测数据重做租户开通跟踪表，得到55个真实生产租户、108条已开通组合，课程学习汇总表开通率29.1%，修正了jfcchaina拼写错误的脏数据，剩余少量无DS数据源的字段留空待用户人工补充。",
  "source_extraction_id": "af32f926e7d547deb0e1df994cef2d77",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/租户跟踪表仅保留intra重做.md",
      "to_uri": "viking://user/alice/memories/trajectories/intra数据生成租户开通跟踪表_20261103104140_2406740f22354aaf.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T10:49:22.482734+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/租户跟踪表仅保留intra重做.md",
      "to_uri": "viking://user/alice/memories/experiences/自定义报表租户跟踪表生成.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T10:49:22.482806+00:00"
    }
  ],
  "memory_type": "cases"
}
-->