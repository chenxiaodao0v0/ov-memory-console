# 交接说明（前端美化专用）

> 上一个会话完成了功能与架构重构，**视觉美化还没做**（当时模型无法读图，只用 DOM 度量验证）。
> 接手方请先截图看现状，再动手。

## 一、怎么跑起来

```powershell
# 本地（端口 8765）
$env:OV_LOCAL_ROOT_KEY = "<本地 root key，向项目负责人索取>"
.\scripts\start.local.ps1

# 公司（端口 8766）
$env:OV_COMPANY_ROOT_KEY = "<公司 root key>"
.\start.company.ps1

# 密钥一律走环境变量，不要写进任何文件
```

- 控制台：http://127.0.0.1:8765/
- OpenViking：http://localhost:1933（account=demo，Docker 容器名 `openviking`）
- 首页需 **Ctrl+F5** 刷新才生效（静态文件无构建步骤）

## 二、截图看现状

```powershell
$chrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"
Start-Process $chrome -ArgumentList @(
  "--headless=new","--remote-debugging-port=9335",
  "--user-data-dir=$env:TEMP\ov-cdp","--no-first-run","--disable-gpu",
  "--window-size=1440,900","about:blank"
)
```

然后用 CDP 的 `Page.captureScreenshot` 存 PNG。要点：

1. 先 `Page.navigate` 到 `http://127.0.0.1:8765/`，等 5~6 秒
2. 入口是**空间选择器**，先截一张
3. 点 `[data-space="all"]` 进全员共享区，再截工作台
4. 依次点 5 个 Tab（`[data-tab="memory|shares|teams|acl|resync"]`），各截一张

Python 侧可用 `websocket-client`（已装）。

## 三、当前前端结构

当前已经完成 MemoryHub 式深度重构：GlobalHeader + TabBar + 整页内容区。

```
web/
├── index.html  120 行   入口空间选择器 + 顶栏 + Tab 栏 + 页面宿主 + 底栏
├── app.css     555 行   设计令牌 + 应用外壳
├── memory.css  195 行   记忆库三栏工作台
├── pages.css   455 行   各页面面板、列表、表单样式
├── app.js      352 行   核心状态、API、Tab 路由、记忆库数据逻辑
├── memory.js    15 行   记忆库页面注册
├── spaces.js   142 行   入口空间选择器 + 顶栏空间切换
├── teams.js    276 行   团队页
├── shares.js   265 行   共享清单页
├── acl.js      327 行   简化权限预设 + 高级折叠
└── resync.js   106 行   对账页
```

Tab 路由：`memory` / `shares` / `teams` / `acl` / `resync`。
各页面模块写 `PAGES.xxx = renderXxxPage`，由 `app.js` 的 `switchTab()` 调度。

关键设计：
- 顶栏 48px、Tab 栏 36px，对齐 MemoryHub
- ACL 默认展示人话预设，高级区才显示 ACL 模式和规则
- 空间选择器保留为入口，进入后顶栏 pill 可以再次切换

## 四、设计令牌（已定，勿随意新增）

```css
/* 字号 + 行高，成对使用 */
--fs-xs: 11px/--lh-xs: 16px    --fs-sm: 12px/--lh-sm: 18px
--fs-md: 13px/--lh-md: 20px    --fs-base: 14px/--lh-base: 22px
--fs-lg: 16px/--lh-lg: 24px    --fs-xl: 20px/--lh-xl: 28px
/* 圆角 */
--r-sm: 4px  --r-md: 6px  --r-lg: 10px
/* 动效 */
--ease: cubic-bezier(0.25, 0.8, 0.5, 1)
/* 品牌 */
--brand: #2b6cf6   --brand-hover: #1f5ae0   --brand-light: #eaf1ff
```

已实现的细节规范：

- 滚动条 6px 半透明
- 按钮 `:active` 缩放 0.97
- 输入框聚焦 3px 品牌色光晕
- 列表行分隔线两端渐隐（`linear-gradient`）
- 选中行左侧 3px 品牌色竖条
- `prefers-reduced-motion` 降级

## 五、设计基准

参考 MemoryHub 控制台源码（本地已克隆）：

```
D:\chenjiashuai\A-TeamAi\refs\tencentdb-agent-memory\MemoryPanel\web\src\
├── index.css                          全局令牌与交互基线
└── layouts\
    ├── GlobalHeader\style.css         顶栏 48px
    ├── GlobalHeader\team-switcher.css 团队切换 pill
    └── TabBar\style.css               Tab 栏 36px
```

它用腾讯 Tea Design 的 CSS 变量（`--tea-color-*`）。我们没有引入 Tea 库，是**照它的视觉语言自建令牌**。

## 六、待美化的重点（建议顺序）

1. **空间选择器**（入口第一印象）—— 现在是大标题 + 卡片网格，主卡跨两列
2. **记忆库三栏** —— 左 208px / 中 336px / 右自适应，需检查密度与呼吸感
3. **五个 Tab 页的头图区** —— `page-head` 目前很朴素
4. **空态与加载态** —— 多数只有一行灰字，可加图标/骨架屏
5. **对比度核查** —— 次要文字 `--text-3: #8b949e` 在白底约 3.9:1，接近但不满足 AA，需复核

## 七、硬约束

| 项 | 要求 |
|---|---|
| 单文件行数 | ≤ 700（当前最大 555） |
| 编码 | UTF-8 无 BOM |
| 缩进 | 4 空格 |
| 破折号 | 界面文案禁用 `—` 与 `–`（用逗号/冒号/连字符） |
| 禁止 | 背景渐变、卡片套卡片、纯黑投影、AI 紫 |
| 数据 | **不要动** OpenViking 里的真实记忆与共享副本 |

## 八、数据现状（勿动）

```
全员共享区  20 条
test 团队    8 条
test2 团队  16 条
孤儿          0
```

共享副本物理位置：`viking://resources/share/<user>/`、`viking://resources/team-memory/<slug>/<user>/`

## 九、后端提醒

- `src/core/ovclient.py` **580 行**，再改先评估拆分（ACL 已在 `aclops.py`）
- `src/domain/share.py` 607 行、`src/domain/distill.py` 571 行，其余均 < 500 行
- ACL 改动会自动异步 reindex（约 1 分钟生效）
- 共享清单接口会自动补登记未同步副本（`autofix` 字段回报结果）

## 十、已完成的功能验证基线

接手后改完美化，建议回归这几条：

```powershell
# 接口自检
curl.exe -s http://127.0.0.1:8765/api/health
curl.exe -s "http://127.0.0.1:8765/api/shares?include_revoked=0"
curl.exe -s http://127.0.0.1:8765/api/acl/boards
curl.exe -s http://127.0.0.1:8765/api/share/orphans
```

浏览器侧要点：5 个 Tab 都能渲染且无 `.notice.err`，左栏人数随空间切换（全员 20 / 团队按成员数）。
