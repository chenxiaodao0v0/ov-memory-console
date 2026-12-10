# 代码地图（ov-memory-console）

📌 **版本提示**：本页按 0.20.0 整理，当前代码已到 0.72.x（新增项目记忆 v2、里程碑、记忆代理 App、案例分享、任务悬浮球等），模块清单可能滞后。**如有出入以源码为准**；可跑 `python scripts/doc_code_drift.py` 检查文档提到的路由/文件是否还存在。

> 面向"要梳理代码"的人。先看这页，再按第 4 节的顺序读，比从 `app.py` 顺着 import 往下翻快得多。
> 版本：0.20.0 · 目录整理于 2026-11-16 · 状态标注更新于 2026-12-07

## 1. 一句话架构

四层单向依赖，越往下越不认识 HTTP：

```
app.py（入口 + HTTP 服务 + 进程装配）
   └─ src/views/      路由层：每个 route_* 都是 (client, query, body) → dict 的纯函数
        └─ src/domain/ 业务层：共享、团队、回流、提炼、冲突、组装、裁决
             └─ src/core/ 平台访问层：OV API 客户端、ACL、修链、快照、替换
```

`web/` 是纯静态前端（无构建、无框架），`data/` 是运行期数据（库、日志、备份、冲突记录），`docs/` 是设计与排障文档。

## 2. 目录树

```
ov-memory-console/
├─ app.py                  # 唯一入口：装配 client/store/服务，起 ThreadingHTTPServer，token 校验
├─ config.json             # 本地环境（8765）；company 用 config.company.json（8766）
├─ VERSION / CHANGELOG.md  # 版本与变更；发版靠 scripts/release.ps1
├─ README.md               # 功能与使用说明
├─ HANDOFF.md              # 交接笔记
│
├─ src/
│  ├─ paths.py             # 运行时路径唯一来源：ROOT / DATA / WEB / BACKUPS / VERSION_FILE
│  ├─ core/                # 平台访问层（只认 OV 的 URL 和 key，不懂业务）
│  │  ├─ ovclient.py       # OVClient：HTTP 封装、重试、审计、Config/load_config、用户 key 缓存
│  │  ├─ aclops.py         # ACL 与组管理（OVClient 的 Mixin，13 个方法）
│  │  ├─ linkfix.py        # 记忆 URI 链接修复：扫描、映射、修复
│  │  ├─ snapshot.py       # 提炼前快照与清理
│  │  └─ replacement.py    # 提炼后的"替换旧条目"推断
│  │
│  ├─ domain/              # 业务层（有状态、会读写 OV，不碰 HTTP）
│  │  ├─ share.py          # 共享：落 resources/share/<user>、撤销、失效记录清理
│  │  ├─ teams.py          # 团队：建团队、成员、团队记忆空间、join、身份解析
│  │  ├─ teamsync.py       # 团队 → 个人回流：任务队列 + 线程池 + 租约 + 水位
│  │  ├─ distill.py        # 记忆提炼：预检、提交、轮询、产物、发布
│  │  ├─ distill_store.py  # 提炼账本（PostgreSQL）
│  │  ├─ conflicts.py      # 查重与冲突标注记录
│  │  ├─ compose.py        # 案例组装：挑素材 → 生成案例 → 发布
│  │  ├─ arbitration.py    # 冲突裁决
│  │  ├─ divergence.py     # 共享副本与源条目的分歧检查
│  │  ├─ jobs.py           # 后台任务台账（异步动作的进度）
│  │  └─ tenantmem/        # 项目记忆（v2）
│  │     ├─ features.py        # 统一特征提取（标题/摘要/正文/类别/日期）
│  │     ├─ projects.py        # 项目模型、项目卡读写、ID 校验、状态流转、收件箱统计
│  │     ├─ judge/            # 判定引擎（自 project_service 拆出，原 737 行）
│  │     │  ├─ models.py / settings.py / search.py
│  │     │  ├─ decide.py      # L1 关键词 → L2 模型 → 证据复核
│  │     │  ├─ landing.py     # 落点三分类与写盘
│  │     │  └─ orchestrate.py # 单项目判定编排
│  │     ├─ project_service.py # 薄壳重导出（保留旧导入路径）
│  │     ├─ semantic/          # 判定后端：genllm（默认，生成式大模型）/ genllm.judge
│  │     │                     #   attribution（定位/标签/落点）、provider（Jev，已停用可切回）
│  │     ├─ collector.py       # 旧租户归集，已停用（tenant_memory_enabled=false）
│  │     ├─ localize.py        # 英文记忆中文化
│  │     └─ store.py / spaces.py # 账本层 / ACL 幂等应用
│  │
│  ├─ views/               # 路由层（薄，只做参数解析与调用）
│  │  ├─ api_routes.py     # ROUTES 总表 + 通用路由（health/teams/join/sync/identity/acl）
│  │  ├─ memviews.py       # 记忆列表、正文、链接修复
│  │  ├─ aclviews.py       # ACL 面板
│  │  ├─ shareviews.py     # 共享清单、冲突
│  │  ├─ composeviews.py   # 案例组装页
│  │  ├─ jobviews.py       # 任务看板
│  │  ├─ projectviews.py   # 项目记忆：列表/详情/收件箱/判定/后端健康
│  │  └─ tenantviews.py    # 租户名单（客户标签来源）+ 已停用的租户归集
│  │
│  └─ tools/version_index.py   # 从 CHANGELOG 生成 docs/VERSIONS.md 并校验版本一致性
│
├─ web/                    # 前端：index.html + app.js + 每页一个 js/css
├─ scripts/                # 运维脚本：启动/停止/重启/发布、并发压测
├─ data/                   # 运行期数据：*.log、backups/、conflicts/（账本已全换 PostgreSQL；
│                          #   残留的 shares*.db / transfers.db 是历史 SQLite 文件，不再读写）
└─ docs/                   # 方案、部署、代码地图、时序图（含 diagrams/ 生成器）
```

## 3. 四条主要数据流

| 流 | 入口 | 关键文件 | 落点 |
| --- | --- | --- | --- |
| 共享（人与人） | 共享清单 | `domain/share.py` + `core/aclops.py` | `viking://resources/share/<user>/…` |
| 团队回流（团队 → 个人） | 定时器 / 面板按钮 | `domain/memcopy.py`（products 成品复制）+ `domain/teamsync.py` | 每个成员自己的空间 `memories/<类别>/<团队代号>-<文件名>.md` |
| 提炼（会话 → 记忆） | ~~提炼页~~（0.41.0 已删；模块保留：启动对账 + 记忆库「提炼产出/改写」徽标） | `domain/distill.py` + `distill_store.py` | 用户空间 `memories/` |

回流那条最绕：**当前实现**（`products` 成品复制，含增量语义、已知边界与 2026-11-25 踩过的坑）见 [`DESIGN-team-backflow.md`](DESIGN-team-backflow.md)；早期方案（`messages` 重放模式）见 [`TEAM-MEMORY-SCHEME.md`](TEAM-MEMORY-SCHEME.md) 第三章，时序图在 [`BACKFLOW-SEQUENCE.svg`](BACKFLOW-SEQUENCE.svg)。

## 4. 建议的阅读顺序（6 步，每步 20-40 分钟）

1. **入口与请求生命周期** — `app.py`（185 行）→ `src/views/api_routes.py` 的 `ROUTES` 表。
   目标：能回答"一个 `GET /api/teams` 从进来到返回，经过哪几个函数"。
2. **平台访问层** — `src/core/ovclient.py`（580 行）+ `aclops.py`。
   目标：弄清 key 从哪来（root/user）、`_request` 的重试与审计、`user_key` 缓存、错误怎么变成 `OVError`。
   这是全项目的地基，后面所有 store 都靠它。
3. **一个完整业务闭环：共享** — `src/domain/share.py`（607 行）+ `core/aclops.py` + `views/shareviews.py`。
   目标：能从"发布一条记忆"讲到"某人能搜到它、撤销后一分钟消失"。这是最成熟的一条链路，读完再读别的会很快。
4. **团队与回流** — `src/domain/teams.py`（459 行）→ `teamsync.py`（476 行）。
   目标：说清"团队空间 / 成员空间 / 个人 key / 团队 key"四者的关系，以及为什么要用成员自己的 key 重放。
5. **提炼与组装** — `src/domain/distill.py`（571 行）→ `compose.py`（291 行）。
   目标：看懂账本状态机（pending/running/done）与"快照 → 提炼 → 替换 → 发布"的先后依赖。
6. **前端与协议** — `web/index.html` + `web/app.js`（路由与 fetch 封装）→ 每页一个 js。
   目标：知道加一个页面要动哪 3 个地方（index.html 的 nav、pages-*.css、`【页面】.js`）。

读的过程中只要发现"这里为什么要这么写"，直接问我，我按代码给证据，不猜。

## 4.5 模块依赖（谁 import 谁，自上而下单向）

```
app.py
 → views/api_routes      （汇总 ROUTES，是唯一的"路由总入口"）
 → views/{mem,acl,share,compose,job,project,tenant}views → domain/*

domain 内部的主要依赖边：
  teamsync    → memcopy, ovclient（会话重放的底层工具已并入 teamsync）
  distill     → distill_store, snapshot, replacement, ovclient
  arbitration → conflicts
  compose     → share
  share/teams/compose/conflicts/divergence → ovclient

core 内部：
  ovclient → aclops（Mixin）
  linkfix  → ovclient
  replacement → linkfix, snapshot
```

反向依赖不存在（core 不认 domain，domain 不认 views）。改 core 的影响面永远是全项目，
改 views 基本只影响那一个页面。

## 5. 三条全局约定（改动前先确认）

1. **路径只从 `src/paths.py` 取**，模块里不要再写 `Path(__file__).parent`——一搬家就全歪（这次整理踩过）。
2. **路由函数保持纯**：`(client, query, body) → dict`，不 new 服务、不碰全局变量；服务实例挂在 `client.*_service` 上。
3. **错误统一抛 `OVError(status, message)`**，由 `app.py` 的 `_dispatch` 转成 JSON；不要在路由里自己 `send_response`。

## 6. 常见改动的落点

| 想做的事 | 改哪里 |
| --- | --- |
| 加一个只读接口 | `views/*views.py` 加函数 → `api_routes.py` 的 `ROUTES` 加一行 |
| 加一个配置项 | `core/ovclient.py` 的 `Config` + `load_config` → `config*.json` → 需要时 `app.py` 装配处传下去 |
| 改调用 OV 的方式（重试/超时/头） | 只改 `core/ovclient.py` 的 `_request` |
| 改前端某个页面 | `web/<page>.js` + `web/pages-<page>.css`，`index.html` 里脚本已就位 |
| 发版 | 改 `VERSION` + `CHANGELOG` → `scripts/release.ps1 x.y.z "说明"` → `python src/tools/version_index.py` |

## 7. 文件规模（2026-11-16）

超过 500 行的只有三个：`share.py` 607、`ovclient.py` 580、`distill.py` 571。按项目规矩 700 行是硬上限，
下次要动这三个文件里的任何一个，先评估能不能顺手拆一层。

## 提交前校验

```bash
python scripts/check_css_scopes.py   # 页面样式表同名类冲突（踩过三次，见脚本注释）
python -m unittest discover -s test  # Python 单测
node scripts/smoke-projects.js       # 前端冒烟
```
