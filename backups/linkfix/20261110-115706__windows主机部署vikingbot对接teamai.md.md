## Situation
- 用户需要让Bot在Windows环境下直接访问本机已安装的TeamAI CLI和TeamAI Git仓库，避免将Windows CLI硬塞进Linux容器的复杂配置
- 前置条件：Windows主机已安装Python3.12版本，已有可用的TeamAI CLI和本地TeamAI Git仓库；Docker中运行的openviking Server在本地指定端口健康可访问；已有合法的用户级openviking用户密钥，可通过环境变量注入
## Approach
- 优先尝试从官方PyPI安装VikingBot，遇到网络超时时切换为国内PyPI镜像源延长超时时间安装
- 验证VikingBot安装成功后，修改现有ov.conf配置文件，添加bot.ov_server连接配置指向本地运行的Server，开启cron工具
- 配置UTF-8控制台环境，执行vikingbot status验证配置加载正常
- 启动VikingBot Gateway，验证端口监听和上游健康检查通过
- 将Bot数据目录固定到用户目录下的.openviking/data/bot路径，避免数据丢失
- 通过CronService接口写入持久化定时任务，分别配置每日指定时间处理个人Experience生成TeamAI learning、同步TeamAI团队资产到共享Resource
- 重启Gateway验证定时任务加载成功，执行teamai status验证CLI可正常调用
- 调用Bot的OpenAPI接口携带合法身份凭证，执行只读验证任务确认Bot可正常执行TeamAI命令
## Reflect
- 禁止尝试将Windows上的PowerShell脚本直接映射到Linux Docker容器中执行，避免出现路径转换、凭证不兼容等大量问题
- 禁止在GBK编码的Windows控制台直接运行vikingbot status，避免图标字符输出异常导致命令报错
- 禁止直接从默认PyPI源短超时安装依赖，国内网络环境容易出现下载超时失败
- 禁止修改Docker容器内的openviking Server配置和数据，所有Bot侧改动仅在Windows主机执行
- 禁止使用root级API密钥作为Bot的用户级密钥
- 禁止将凭证写入任务内容或普通配置文件，所有凭证仅通过环境变量传递
- 本流程仅适用于Windows主机已有TeamAI CLI，希望Bot直接复用本机环境而不改动Docker容器内服务的部署场景，不适用于Linux主机直接部署VikingBot的场景

<!-- MEMORY_FIELDS
{
  "experience_name": "Windows主机部署VikingBot对接TeamAI",
  "status": "draft",
  "version": 6,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "to_uri": "viking://user/alice/memories/trajectories/windows主机部署vikingbot对接teamai_20261102032517_3626d4f3680df8c1.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T05:12:10.481206+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "to_uri": "viking://user/alice/memories/trajectories/vikingbot studio不可见排查_20261102062309_1077483581b2539f.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T06:42:37.110780+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "to_uri": "viking://user/alice/memories/trajectories/容器内启用vikingbot服务_20261102064939_86f67381ad440071.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T08:48:20.871918+00:00"
    }
  ],
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/cases/windows主机部署vikingbot对接teamai.md",
      "to_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T05:12:11.613345+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/排查vikingbot studio不可见503故障.md",
      "to_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T06:42:39.531258+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/团队经验资产清洗流程设计.md",
      "to_uri": "viking://user/alice/memories/experiences/windows主机部署vikingbot对接teamai.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-02T08:48:22.055964+00:00"
    }
  ],
  "memory_type": "experiences"
}
-->