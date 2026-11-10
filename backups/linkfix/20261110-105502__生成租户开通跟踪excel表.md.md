# 生成租户开通跟踪Excel表

## Task Signature
用户要求制作自定义报表数据源租户开通情况跟踪表，实现单入口维护全表自动统计，方便顾问快速查阅开通状态

## Input
{"summary":"用户需要整理自定义报表数据源清洗各组户开通情况的跟踪表格，方便维护某报表已开通租户的情况供顾问查看","preconditions":["已有原始报表清单数据","要求避免多表数据不一致，支持自动统计"]}

## Rubric
{"name":"租户跟踪表输出评估标准","description":"验证生成的Excel跟踪表结构符合要求，所有统计逻辑自动计算，经过真实Excel引擎验证可用","criteria":[{"name":"结构设计合规","description":"5个表页分工明确，仅开通明细为唯一录入入口，其余表页自动生成内容","required":true,"weight":0.4},{"name":"统计逻辑正确","description":"已开通租户数、开通率、开通矩阵标记全部自动同步，不会出现多套数据打架","required":true,"weight":0.3},{"name":"验证完整有效","description":"所有公式经过真实Excel引擎实算验证，异常输入有明确错误提示","required":true,"weight":0.3}]}

## Evidence
本次会话完成32张报表字段补齐，通过PowerShell驱动Excel全量校验公式，清理残留自动化进程，最终生成符合要求的跟踪表，支持最多50个租户自动扩展。

## Linked Experiences
- [自定义报表租户跟踪表生成](../experiences/自定义报表租户跟踪表生成.md)

# 生成租户开通跟踪Excel表

## Task Signature
用户要求制作自定义报表数据源租户开通情况跟踪表，实现单入口维护全表自动统计，方便顾问快速查阅开通状态

## Input
{"summary":"用户需要整理自定义报表数据源清洗各组户开通情况的跟踪表格，方便维护某报表已开通租户的情况供顾问查看","preconditions":["已有原始报表清单数据","要求避免多表数据不一致，支持自动统计"]}

## Rubric
{"name":"租户跟踪表输出评估标准","description":"验证生成的Excel跟踪表结构符合要求，所有统计逻辑自动计算，经过真实Excel引擎验证可用","criteria":[{"name":"结构设计合规","description":"5个表页分工明确，仅开通明细为唯一录入入口，其余表页自动生成内容","required":true,"weight":0.4},{"name":"统计逻辑正确","description":"已开通租户数、开通率、开通矩阵标记全部自动同步，不会出现多套数据打架","required":true,"weight":0.3},{"name":"验证完整有效","description":"所有公式经过真实Excel引擎实算验证，异常输入有明确错误提示","required":true,"weight":0.3}]}

## Evidence
本次会话完成32张报表字段补齐，通过PowerShell驱动Excel全量校验公式，清理残留自动化进程，最终生成符合要求的跟踪表，支持最多50个租户自动扩展。

## Linked Experiences
- [自定义报表租户跟踪表生成](自定义报表租户跟踪表核心生成.md)



<!-- MEMORY_FIELDS
{
  "case_name": "生成租户开通跟踪Excel表",
  "task_signature": "用户要求制作自定义报表数据源租户开通情况跟踪表，实现单入口维护全表自动统计，方便顾问快速查阅开通状态",
  "input": "{\"summary\":\"用户需要整理自定义报表数据源清洗各组户开通情况的跟踪表格，方便维护某报表已开通租户的情况供顾问查看\",\"preconditions\":[\"已有原始报表清单数据\",\"要求避免多表数据不一致，支持自动统计\"]}",
  "rubric": "{\"name\":\"租户跟踪表输出评估标准\",\"description\":\"验证生成的Excel跟踪表结构符合要求，所有统计逻辑自动计算，经过真实Excel引擎验证可用\",\"criteria\":[{\"name\":\"结构设计合规\",\"description\":\"5个表页分工明确，仅开通明细为唯一录入入口，其余表页自动生成内容\",\"required\":true,\"weight\":0.4},{\"name\":\"统计逻辑正确\",\"description\":\"已开通租户数、开通率、开通矩阵标记全部自动同步，不会出现多套数据打架\",\"required\":true,\"weight\":0.3},{\"name\":\"验证完整有效\",\"description\":\"所有公式经过真实Excel引擎实算验证，异常输入有明确错误提示\",\"required\":true,\"weight\":0.3}]}",
  "evidence": "本次会话完成32张报表字段补齐，通过PowerShell驱动Excel全量校验公式，清理残留自动化进程，最终生成符合要求的跟踪表，支持最多50个租户自动扩展。",
  "source_extraction_id": "dd1186bba8c94448a732460d877e708d",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/生成租户开通跟踪excel表.md",
      "to_uri": "viking://user/alice/memories/trajectories/自定义报表租户开通跟踪表生成_20261102033540_b51210eb95a4779d.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T03:48:13.830860+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/生成租户开通跟踪excel表.md",
      "to_uri": "viking://user/alice/memories/experiences/自定义报表租户跟踪表生成.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T03:48:13.831135+00:00"
    }
  ],
  "memory_type": "cases"
}
-->