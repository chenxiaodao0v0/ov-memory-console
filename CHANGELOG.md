# 变更记录

版本规则：`主版本.次版本.修订号`，写在 `VERSION` 文件里；界面底栏显示 `v<版本> · <commit>`。

- **主版本**：不兼容的接口/数据模型变更（例如 `shared_assets` 表结构破坏性调整）
- **次版本**：新增功能
- **修订号**：缺陷修复、文案与样式微调

---

## 0.2.0 — 2026-11-09

### 新增

- **身份切换（登录）**：入口选择身份，区分管理员与普通成员；不做鉴权，仅切换使用视角
  - 管理员：全部导航（记忆库 / 共享清单 / 团队 / 权限 / 对账）
  - 普通成员：只能看自己的记忆与共享，只能进自己所在的团队
  - 身份存 localStorage，顶栏头像可随时切换
- **版本管理**：`VERSION` 文件 + `GET /api/health` 返回版本与 commit，界面底栏展示
- **环境自检** `GET /api/preflight`：换新环境后先跑一次，检查账号、管理员、ACL 开关、目录、组
- **目录准备** `POST /api/acl/prepare`：一键创建 `team-memory` 与 `share` 并设全员只读
- **公司环境适配**：独立配置 `config.company.json`（端口 8766、独立登记库与审计日志），与本地完全隔离
- **侧边栏导航**：取代顶部 Tab 栏，对齐 MemoryHub 的 Sider 形态，带图标与团队数量徽标
- **登录页与身份徽章**样式（`login.css`）

### 修复

- **共享写入被 ACL 挡住**：`share` 根收紧为全员只读后，普通成员对自己的目录也无写权限。
  改为每个成员目录单独授权（本人 write + 全员 read + admin manage），并缓存已就绪目录
- **团队成员列表未过滤**：重构时误删 `enterTeam()`，`teamState.detail` 恒为空，左栏列出全部账号成员
- **公司环境建团队 405**：v0.5.3 的加成员接口是 `PUT /groups/{gid}/members` + `{"user_ids":[...]}`，
  与 v0.5.2 的子路径形式不同，现两种都兼容
- **新目录设 ACL 报 `no context record`**：提高索引等待重试到 8 次 × 2 秒
- **跨网络偶发 TLS 握手超时**：网络类错误纳入重试；409（pathlock）改用短固定间隔，批量共享快 5 倍
- **ACL 板块读取失败**：目录不存在时不再报错，显示「待创建」并给创建入口
- **权限页术语晦涩**：改为「可见性预设 + 高级折叠」，主视图不出现 `restricted` / `group:` 等术语
- **建团队重复 principal**：admin 兼成员时不再产生 `user:X=write` 与 `user:X=manage` 两条
- **孤儿副本**：打开共享清单时自动扫描磁盘并补登记，无需手动点

### 结构调整

- `ovclient.py` 711 行 → 拆出 `aclops.py`（ACL 与组管理，13 个方法）
- 前端 `index.html` 667 行 → 拆成 `app.css` / `memory.css` / `pages.css` / `login.css` + 9 个 js 模块
- 所有文件 ≤ 700 行

### 已知限制

- OpenViking 内置 `compile --skill memory`（记忆整合）**只能作用于 `viking://user/<id>/memories/**`**，
  不能用于 `viking://resources/**`，所以团队级提炼需要另做
- `POST /api/v1/compile` 的非 memory 模式依赖 `git_diff_paths`，实测必失败；公司环境更是 `NOT_CONFIGURED`
- 撤销共享后搜索索引约 40–60 秒才清理（服务端语义队列异步）

---

## 0.1.0 — 2026-11-06

首个可用版本：记忆浏览、共享/撤销、共享清单、对账、团队空间（group + ACL 隔离）、孤儿副本补登记。

- 三种身份分工：root key 管账号、用户 key 读自己记忆、admin key 写共享区与设 ACL
- 共享落点 `resources/share/<user>/`，团队落点 `resources/team-memory/<team>/<member>/`
- 团队隔离模型：团队目录组员只读、成员子目录本人可写
- ACL 改动后自动异步 reindex，检索层权限与直读对齐
