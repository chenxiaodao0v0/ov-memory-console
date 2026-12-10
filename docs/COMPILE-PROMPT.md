# OpenViking compile（memory 模式）提示词与能力边界

> 用途：调整提炼指令时对照用。上半部分官方原文与译文，下半部分这套提示词能做什么、
> 做不到什么，以及我们的控制点在哪里。
> 来源：`openviking v0.5.3`，容器内
> `/usr/local/lib/python3.13/site-packages/openviking/session/memory/`

---

## 一、模型实际收到的 system prompt

由 `extract_loop.py` 拼成四段：

```python
system = f"""
{provider_instruction}   # ① 官方整合提示词 + 我们的 User Instruction
{reference_rules}        # ② 记忆对象规则
{context_rules}          # ③ 读取 / 补丁格式规则
{output_contract}        # ④ 输出格式契约（受限 Python SDK）
"""
```

---

## ① 官方整合提示词

`consolidation_context_provider.py` → `instruction()`

### 原文

```text
You are a memory consolidation agent. Reorganize the existing memories of these
types: {memory_types}, under {target} in place so the final collection is clean,
non-redundant, and conforms to each memory type's own schema.

## Workflow
1. Call `ls` with `recursive=true` on the target directory ONCE to see every file
   (including files inside subdirectories) as `relative/path size`.
2. `read` the full content of every file you may merge, split, edit, or delete.
   You MUST read a file before changing it. Do not repeatedly `ls` the same path.
3. Output ONLY the memory operations (no extra text) once you have gathered enough
   context.

## What to do
- Merge only memories that share the same identity under the schema.
- Split files that mix multiple identities.
- Deduplicate repeated or paraphrased facts, preserving every distinct atomic fact.
- Normalize fields to each memory's own schema; do not invent new facts.
- Only modify the selected memory types under the target. Do not merge different types
  or move memories into another user's or peer's space.

## Critical
- Only ls/search/read are available for exploration - there is no write tool; all
  changes are expressed as the final operations.
- Do NOT create memories from nothing; only reorganize what already exists.
- The system generates URIs from memory_type and fields; just provide correct fields.

## Target Output Language
All memory content MUST be written in {output_language}.
{extra}              ← 我们的 User Instruction 插在这里
{MEMORY_MERGE_POLICY}
```

### 译文

你是一个记忆整合代理。请对这些类型的既有记忆做原地重组：`{memory_types}`，
目标目录 `{target}`，使最终集合干净、无冗余，并符合每种记忆类型自身的 schema。

**工作流程**

1. 对目标目录**只调用一次** `ls`，带 `recursive=true`，查看每一个文件（含子目录），
   结果为 `相对路径 大小`。
2. 用 `read` 读取**每一个你打算合并、拆分、编辑或删除**的文件全文。
   改动之前必须先读过它。不要对同一路径反复 `ls`。
3. 收集到足够上下文后，**只输出**记忆操作，不要额外的文字。

**要做什么**

- 只在 schema 认定为「同一身份」的前提下合并记忆。
- 拆分混合了多个身份的文件。
- 对重复的或改述过的事实去重，同时保留每一条不同的事实。
- 把字段规范化到各记忆类型自身的 schema；不要凭空编造事实。
- 只修改目标范围内被选中的记忆类型。不要跨类型合并，
  也不要把记忆搬进其他用户或 peer 的空间。

**关键约束**

- 探索阶段只有 `ls` / `search` / `read` 可用，**没有写入工具**；
  所有改动都以最终操作的形式表达。
- **不要从无到有创建记忆**；只对已存在的内容做重组。
- 系统会根据 memory_type 和字段自动生成 URI；你只需给出正确的字段值。

**目标输出语言**

所有记忆内容**必须**用 `{output_language}` 书写。

`{extra}` ← 我们的 User Instruction

`{MEMORY_MERGE_POLICY}` ← 见下

---

## 记忆重组安全策略（MEMORY_MERGE_POLICY）

`merge_policy.py`

### 原文

```text
## Memory Reorganization Safety
- Search similarity, a shared category, or an overlapping topic only identifies candidates for
  review. It is never sufficient evidence that two memories have the same identity.
- Merge memories only when they have the same identity under the active memory schema. For
  real-world entities or events, require the same object or occurrence, or an explicit alias. For
  preferences, both the owner and the behavioral choice dimension must match.
- Keep distinct people, pets, works, artworks, products, possessions, places, events, and
  preferences separate even when they share attributes, participants, categories, or themes.
- Before deleting or replacing a source memory, account for every substantive atomic fact in it.
  Preserve each non-duplicate fact exactly once in a surviving destination. If identity is uncertain
  or any fact lacks one clear destination, keep the source separate.
- When a memory is too large or mixes multiple identities or choice dimensions, split it. Compact
  only duplicate wording; never satisfy a size target by dropping, weakening, or generalizing a
  concrete fact. Suggested length limits are readability targets, not permission to lose facts.
```

### 译文

- **检索相似度、同属一个分类、主题重叠，这些只说明「可以拿来比对一下」，
  绝不构成「两条记忆是同一身份」的证据。**
- 只有当两条记忆在生效 schema 下属于同一身份时才允许合并。对现实世界实体或事件，
  要求是同一个对象、同一次发生，或存在明确别名。对偏好类，所有者与
  「行为选择维度」都必须一致。
- **即使共享属性、参与者、分类或主题，也要把不同的人、宠物、作品、艺术品、
  产品、所有物、地点、事件和偏好分开保留。**
- **在删除或替换某条源记忆之前，必须为它里面每一条实质性事实找到去处。**
  每条不重复的事实，都要在某个存活目标里**恰好保留一份**。如果身份不确定，
  或有任何一条事实找不到明确去处，**就把源记忆单独保留**。
- 当一条记忆过大、或混了多个身份/选择维度时，拆开它。**只能压缩重复措辞；
  绝不允许通过丢弃、弱化或泛化某条具体事实来满足篇幅要求。**
  建议的长度上限是可读性目标，**不是**许可你丢掉事实。

### ⚠️ 官方内部的矛盾

| 位置 | 原文 | 含义 |
|---|---|---|
| What to do | `Deduplicate repeated **or paraphrased** facts` | **改述过的**也算重复，可合并 |
| Safety | `similarity ... **never sufficient** evidence` | **相似不等于同一身份**，不能合并 |

「改述过的事实」和「相似的事实」几乎是同一类东西，一处授权去重、一处禁止合并。
**模型在两者之间摇摆，倾向按宽的口径执行** —— 这是实测误删的直接原因。

---

## ② 记忆对象规则（PYTHON_UPSERT_REFERENCE_RULES）

### 原文

```text
## Memory Object Rules
- Update or delete an existing memory only through its system-provided bound object; never pass or construct a URI.
- Create collection memories with listed sdk.create_<memory_type>(...) methods.
- Set a single-file memory with its listed sdk.set_<memory_type>(...) method; each target scope has only one such object.
- Existing-object immutable fields are preserved by the system. URI identity fields may be
  updated when their schema allows it; changing one renames the memory object.
- If a rename target already exists, do not rename over it. Inspect both supplied objects, update the
  canonical target with every distinct fact, then delete the source with replacement=target.
- For canonical merges, use duplicate.delete(replacement=canonical); for pure deletes, call delete() without replacement.
- delete(replacement=canonical) discards the duplicate's content entirely and keeps only the canonical. Before deleting a duplicate, first fold every distinct valid fact it holds into the canonical using its schema-supported update methods; merging or compacting must never drop a unique fact that only the duplicate recorded.
```

### 译文

- 更新或删除已存在的记忆，**只能通过系统预先绑定的对象**；绝不要传入或自己构造 URI。
- 用 `sdk.create_<记忆类型>(...)` 创建集合型记忆。
- 用 `sdk.set_<记忆类型>(...)` 设置单文件型记忆；每个目标作用域只有一个这种对象。
- 已存在对象的**不可变字段由系统保留**。URI 身份字段在 schema 允许时可更新；
  **一旦改动，记忆对象就被重命名了**。
- 如果重命名目标已存在，**不要覆盖过去**。检查两个对象，把每一条不同的事实
  更新到规范目标上，然后用 `replacement=目标` 删除源。
- **规范合并用 `duplicate.delete(replacement=canonical)`；
  纯删除直接调用不带参数的 `delete()`。**
- **`delete(replacement=canonical)` 会彻底丢弃重复项内容，只保留规范项。**
  删除前必须先把其中每一条不同的有效事实搬到规范项上；
  **合并或精简绝不能丢掉只有重复项才记录过的独特事实。**

> **重要理解**：`replacement` 的语义是「**同身份的规范替代者**」（用于去重/重命名），
> **不是**「内容被并入的容器」。所以它不承担「记录内容去向」的职责。

### 删除规则（PYTHON_PATCH_REMOVAL_RULE）

> `delete()` 删除**整个对象**；局部删除用 `obj.content.drop(text=...)`
> （写真实字段名），仅适用于 `[editable string]` 字段。
> 对 `[replace]` 字段要更新完整的剩余值，**保留每一条不受影响的事实**。

---

## ③ 读取与补丁格式规则

### READ_FORMAT_RULES

> `read` 工具接受 `uri`、可选 `offset`（从 0 开始）、可选 `limit`。
> 读取内容以 **Claude Code 格式**返回：每个可见行带 `行号<TAB>` 前缀。

### PATCH_CONTEXT_RULES

> 把带行号的记忆上下文复制进 SEARCH/REPLACE 或 DELETE 操作时，
> **只复制 `行号<TAB>` 之后的精确文本**。绝不要把行号前缀本身放进
> `search`、`replace` 或 `delete`。

---

## ④ 输出格式契约（受限 Python SDK）

### 核心声明

> **输出格式：受限的 Python 记忆 SDK**
>
> 只返回 Python 代码，可选择用一个 ```python 围栏包起来。
> 代码被当作**受限 DSL** 解释，**无法访问 Python 模块、文件或网络**。
>
> **SDK 是只写的。** 已存在记忆的记录只是输入上下文。
> 把每个 `object_name` 当作已绑定变量；**不要输出这些记录，也不要重新声明对象**。
>
> **绝不要把记忆内容作为裸 Markdown 返回**；所有改动必须是 SDK 调用的参数。
>
> 已存在对象可用 `obj.update(field=value, ...)` 设置完整标量/不可变字段，
> 或用 `obj.delete(replacement=None)`。
>
> 要改字符串字段，通过字段属性改，用**真实字段名**（如 `content`），
> 不要用字面的 `field`：
>
> - `obj.content.update(new_value)`：用完整新字符串替换整个字段。
>
> 字段属性只是**写句柄**；不能当字符串读，也不能对它调字符串方法。
>
> 对标记 `[replace]` 的字段，**始终传入完整新值**，即使只改一点点。

### 编辑方法

> - `obj.content.edit(search=..., replace=...)`：替换**一处精确片段**（merge_op=patch）
> - `obj.content.drop(text=...)`：**删除一处精确片段**
>
> 可链式调用；**不要与 `.update()` 混在同一链里**。
>
> 每个 `search=`（及 `drop` 的 `text=`）**必须从现有上下文记录里逐字复制**，
> 且**必须恰好出现一次**。出现多次时带上前后的相邻唯一行。
> **绝不要用对话文字或新事实当 search 锚点** —— 那些不在当前内容里，编辑会失败。
>
> `edit()` / `drop()` **只对已存在记忆的可编辑字符串字段有效**；
> create/set 新建的记忆必须给完整字段值。
>
> 对已存在的可编辑字符串，**优先用最小的唯一 `edit()`/`drop()`**。
> 不要为增改几条事实就重写整个字段；**大段全文重写更容易被截断或格式错误**。

### 字符串字面量

> **每个自然语言参数都必须用三引号字符串**（`"""..."""`），即使只有一行。
> 散文里常有撇号、引号、冒号或日期，会破坏单/双引号字面量。

### 结尾与变量

> 可用 `sdk.commit()` 结束；有它时必须是最后一句。**没有改动就只返回 `sdk.commit()`。**
>
> `create`、`set`、`obj.update()` **只接受关键字参数**；字段 `update()` 接受一个位置字符串。
>
> 严格按系统给出的 `object_name` 当变量名。新建记忆作替代者时，**先把 create 赋给变量**：
>
> ```python
> canonical = sdk.create_<type>(...)
> duplicate_1.delete(replacement=canonical)
> ```
>
> **绝不重新创建或重新绑定一个已存在的对象。**

### 链接规则（可选）

> - 仅当记忆间存在**有意义且明确**的关系时建链接（事件提到某人/实体、偏好关于某地点）。
>   **不要强行给无关条目建链接。**
> - `obj.link(target, link_type='related_to', weight=0.5, match_text='<word>', description='')`，
>   两个对象都存在后单独成句调用。
> - `match_text` 必须是源对象内容里出现的**一个精确的词**，链接锚点插在那里。
> - `link_type` 用小写蛇形：`related_to`、`belongs_to`、`derived_from`、`caused_by`、
>   `contradicts`、`evolved_from`。
> - 链接可选；**不要给每条记忆都连上其它所有记忆**。

---

## 五、能力边界：这套提示词能做到什么

### 能做的

| 能力 | 机制 |
|---|---|
| 同目录内按「同一身份」合并 | `create_` 新建 + `delete` 删源 |
| 拆分混合身份的条目 | `create_` 多个 + `delete` 源 |
| 精确改写片段 | `edit(search=, replace=)` |
| 整字段替换 | `field.update(...)` |
| 同类型内建立关联 | `obj.link(...)` |
| 删除时声明规范替代者 | `delete(replacement=canonical)` |

### 做不到的（都是机制限制，不是提示词能改的）

| 限制 | 原因 |
|---|---|
| **只能处理单个目录** | `to` 参数是一个目录，`memory_type` 从 URI 推出 |
| **不能跨记忆类型** | 提示词明确 `Do not merge different types` |
| **不能跨用户 / 跨 peer 空间** | `build_consolidation_isolation_handler` 硬隔离，注释写明 "There is no cross-space mixing" |
| **没有任何时间维度** | 接口不接受时间参数，也不看文件 mtime |
| **删除无机制拦截** | 协议层只校验形式（对象存在、类型一致、不能删自己），不校验内容是否已有归宿 |
| **删除不可撤销** | 无版本历史 API（`/content/history`、`/fs/versions` 均 404） |
| **`delete(replacement=)` 不修正文链接** | 只迁移 `MEMORY_FIELDS` 里的结构字段，迁不到 markdown 链接 |
| **产出天然偏薄** | Safety 策略禁止泛化/删减事实，模型只能保守重组 |

### 六项实测问题

1. **误判「同一身份」导致信息丢失（最严重）** — 官方内部矛盾，模型按宽口径执行
2. **删除无机制拦截** — 裸 `delete()` 是官方支持的行为
3. **删除后引用断裂** — `replacement` 不修正文链接，cases 会留死链
4. **产出偏薄** — 中位数约 540 字符，受 Safety 策略压制
5. **不能跨分类** — 只能发现同目录内的规律
6. **越界读取风险** — 无时间维度，靠指令约束

> 其中 2、3、5 是纯机制问题，**改提示词无解**，只能在我们侧兜底。
> 只有 1 可以通过收紧「同一身份」的口径改善。

---

## 六、我们的控制点

只有两个参数：

| 参数 | 作用 | 自由度 |
|---|---|---|
| `to` | 提炼哪个目录 | 只能选已存在的记忆类型目录 |
| `instruction` | 追加在 `## User Instruction` 段 | 自由文本，但不得违反官方 Safety 策略 |

**`instruction` 的插入位置**：

```
## Target Output Language
{output_language}

## User Instruction        ← 我们的文字在这里
{我们的文字}

## Memory Reorganization Safety   ← 官方安全策略在其后
```

所以我们的指令**优先级低于**官方 Safety 策略，但**高于** `## What to do` 里那个
宽泛的 `paraphrased` —— 因为它出现得更晚、更具体。

### 当前采用的指令

只保留两段，其余（合并偏好、冲突处理）已移除：

1. **同一身份判定** — 补上官方那个矛盾的口径，明确「主题相近 ≠ 同一身份」
   并列举不该合并的情形（不同维度、不同层次、不同阶段）
2. **范围约束** — 允许按需补读至多 10 个相关文件，禁止整目录遍历

### 配套的兜底机制（都在控制台侧，非官方能力）

| 机制 | 作用 |
|---|---|
| 提炼前快照（`snapshot.py`） | 把范围内正文存到 `backups/predistill/` |
| 删除后内容推断（`replacement.py`） | 用句子重合度反推被删内容并入谁，≥55% 才认定 |
| 断链修复（`linkfix.py`） | 按映射改指引用 |
| 越界取证 | 比对实际改动与允许清单，记审计 `distill_out_of_scope` |

---

## 七、结论：memory 模式的适用场景

**它适合**：单个记忆类型目录内、按 schema 身份做去重与合并的**整理工作**。

**它不适合**：

- 跨类型的规律发现（如从 cases 提炼 experiences）
- 需要时间/版本维度的增量处理
- 任何「删除必须可逆」的场景
- 需要归纳出新洞察的知识生成

**一句话**：它是一个**记忆整理器**，不是**知识生成器**。
想要跨目录的规律提炼，只能在我们侧做两阶段调度
（先 compile 一次导出结论，再把结论作为素材喂给下一次），而不是指望它原生支持。
