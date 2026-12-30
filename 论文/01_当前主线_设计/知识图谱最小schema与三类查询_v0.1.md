# 知识图谱最小 schema 与三类查询（v0.1）

日期：2026-12-30  
状态：新主线最小实现草案，用户已确认方向。  
位置：`论文/01_当前主线_设计/知识图谱最小schema与三类查询_v0.1.md`  
配套文档：[新主线一页纸_v0.1](<E:/Industrial O&M/论文/01_当前主线_设计/新主线一页纸_v0.1.md>)

## 1. 目的与范围

本文件定义新主线知识图谱的**最小可用 schema**和**三类必须先跑通的查询**。目标不是一次性设计完整工业巡检知识图谱，而是先让现有 12 点位记录、P01/P04/R04 三例和既有更正回放能在同一套节点、边和来源字段下被查询、回查和复核。

v0.1 的边界：

- 只覆盖已在项目中存在记录或判据卡支撑的对象；
- 所有节点和边必须带 `source_ref` 与 `version`；
- 不把模型生成的自由文本直接当作图谱事实，模型输出必须先经结构化抽取或程序校验；
- 不把 12 点位依赖图称为完整领域知识图谱；
- 不调用 API，不修改既有冻结结果和人工参考。

## 2. 设计原则

1. **查询优先**：只保留三类查询实际需要的节点和关系，不先堆大而全的本体。
2. **来源可回查**：每个节点、每条边都能回到原文件、原帧或判据卡中的具体位置。
3. **版本不可覆盖**：更正产生新版本和 Correction 节点，不覆盖旧主张、旧核验和旧交接。
4. **未知不等于错误**：无法确认的关联记为 `uncertain` 或 `unknown`，不补成确定事实。
5. **人机边界**：人工参考、作者事后诊断和最终答案不进入模型输入；图谱只保存任务允许的证据、判据和过程记录。
6. **能程序判定就不交给模型猜**：Q1–Q3 先实现为确定性查询函数，再把查询结果交给角色使用。

## 3. 节点类型（最小集合）

| 节点类型 | 中文名 | 最小字段 | 说明 | 主要来源 |
| --- | --- | --- | --- | --- |
| `Point` | 点位 | `point_id`, `source_ref`, `version` | 一次巡检任务的点位或资料包 | 12 点位交接记录、点位清单 |
| `Frame` | 帧/图像 | `frame_id`, `point_id`, `modality`, `frame_index`, `uri`, `source_ref`, `version` | 可见光或红外的原始帧；不把裁片当成新帧 | 图像清单、视频首帧解码记录 |
| `Object` | 对象/区域 | `object_id`, `frame_id`, `category`, `bbox`, `source_ref`, `version` | 图中可见对象、区域或标注框 | 原图对象标注、局部区域记录 |
| `Observation` | 观察/证据 | `observation_id`, `point_id`, `content`, `modality`, `uncertainty`, `source_ref`, `version` | 从帧或记录中得到的一条可核对观察 | 人工核对过的观察记录、历史草稿观察 |
| `Clause` | 判据/条款 | `clause_id`, `version`, `text`, `applicable_scope`, `source_ref` | 用于筛查或复核的判据卡、规则或公开条款 | 两块筛查判据卡、冻结的评分口径 |
| `Claim` | 主张/判断 | `claim_id`, `point_id`, `field`, `value`, `status`, `source_ref`, `version` | 待复核或已复核的判断字段 | 历史草稿、冻结参考、复核记录 |
| `Verification` | 核验结果 | `verification_id`, `claim_id`, `result`, `checklist`, `limitations`, `source_ref`, `version` | 对某项主张或某组证据的核验结论 | 程序核验、人工复核、盲评记录 |
| `Handoff` | 交接/建议 | `handoff_id`, `point_id`, `scope`, `claim_refs`, `evidence_refs`, `unresolved_items`, `boundary`, `source_ref`, `version` | 可进入后续条款核对的复核交接包 | 五维交接单、复核交接记录 |
| `Correction` | 更正事件 | `correction_id`, `target_ref`, `before`, `after`, `reason`, `evidence_refs`, `source_ref`, `version` | 记录一次真实修订、更正或回滚 | 7 份退回草稿修订、P01/P04/R04 更正记录 |

### 状态枚举建议

不在 schema 中混用模糊词；先固定最小枚举：

| 字段 | 允许值（最小） | 说明 |
| --- | --- | --- |
| `Observation.uncertainty` | `confirmed` / `uncertain` / `unknown` | 不确定不等于错误 |
| `Claim.status` | `supported` / `uncertain` / `unsupported` | 可由判据和核验更新 |
| `Verification.result` | `pass` / `fail` / `partial` / `unresolved` | 未评分为 `null`，不写成 `fail` |
| `Handoff` 是否可推进 | `ready_for_clause_review` / `insufficient_evidence` | 不是合规或维修结论 |

## 4. 关系类型（最小集合）

关系方向统一写成 `主体 --关系--> 客体`。

| 关系 | 主体 → 客体 | 用途 | 边属性 |
| --- | --- | --- | --- |
| `OBSERVED_IN` | `Observation` → `Frame` | 观察来自哪一帧、哪个位置 | `source_ref`, `version`, `location` |
| `ABOUT` | `Observation` / `Claim` → `Object` / `Point` | 观察或主张是关于哪个对象/点位 | `source_ref`, `version` |
| `APPLIES_TO` | `Clause` → `Point` / `Claim` / `Task` | 哪条判据适用于该对象或主张 | `source_ref`, `version`, `scope` |
| `SUPPORTS` | `Observation` / `Claim` / `Verification` → `Claim` / `Clause` | 证据支持某主张或满足某判据条件 | `source_ref`, `version`, `strength` |
| `CONTRADICTS` | `Observation` / `Claim` / `Verification` → `Claim` / `Clause` | 证据与主张或判据条件冲突 | `source_ref`, `version`, `reason` |
| `CHECKS` | `Verification` → `Claim` / `Clause` | 核验检查了哪项主张或判据 | `source_ref`, `version`, `result` |
| `USES` | `Verification` / `Handoff` → `Observation` / `Clause` / `Frame` | 核验或交接使用了哪些证据和判据 | `source_ref`, `version` |
| `BASED_ON` | `Claim` / `Handoff` → `Observation` / `Clause` / `Verification` | 主张或交接的依据来源 | `source_ref`, `version` |
| `REVISES` | `Correction` → `Claim` / `Verification` / `Handoff` | 更正修订了哪个旧版本 | `source_ref`, `version`, `before`, `after` |
| `DEPENDS_ON` | `Verification` / `Handoff` → `Claim` / `Verification` / `Handoff` | 下游输出依赖哪个上游记录（用于 Q3） | `source_ref`, `version`, `rule_ref` |

### 建议的 ID 约定

- `P01`、`P04`、`R04` 等沿用现有点位编号；
- 新节点使用可读前缀：`F-`（Frame）、`OBJ-`（Object）、`OBS-`（Observation）、`CL-`（Clause）、`CLM-`（Claim）、`VER-`（Verification）、`HO-`（Handoff）、`COR-`（Correction）；
- 版本使用 `v1`、`v2` 或日期后缀；旧版本保留，不做原地覆盖。

## 5. 三类查询

### Q1 判据适用（Clause Applicability）

**问题**：当前点位/对象/主张适用哪些判据？还缺哪些证据才能判断？

**输入**：`point_id` 或 `claim_id`，必要时带对象或字段范围。

**查询路径**：

```text
Point / Claim
  ← APPLIES_TO -- Clause
  ← CHECKS / SUPPORTS / CONTRADICTS -- Observation、Verification
  ← OBSERVED_IN -- Frame
```

**输出**：

- 适用判据列表：`clause_id`、`version`、`applicable_scope`、`source_ref`；
- 每个判据条件的状态：已满足 / 条件冲突 / 证据不足 / 需人工确认；
- 缺失证据清单：对应哪个 `Frame` 或哪条 `Observation`；
- 每条结论的 `source_ref` 与 `version`。

**通过标准**：

- 能区分“判据适用但证据不足”和“判据不适用”；
- 每条条件都能回到判据原文和至少一条证据记录；
- 不能把模型自由生成的解释当作判据原文。

### Q2 依据回查（Evidence Traceback）

**问题**：这个主张、核验结果或交接包为什么成立？依据在哪张图、哪条观察、哪条判据？

**输入**：`claim_id`、`verification_id` 或 `handoff_id`。

**查询路径**：

```text
Handoff / Claim / Verification
  ← BASED_ON / USES --> Observation / Clause / Verification
  ← OBSERVED_IN --> Frame
  ← ABOUT --> Object / Point
```

**输出**：

- 证据链：从最终主张回到观察、帧、位置和来源；
- 支持与冲突关系：每条 `SUPPORTS` / `CONTRADICTS` 的来源和理由；
- 未决项：缺失证据、矛盾或待人工确认事项；
- 若找不到来源，返回 `unresolved` / `unknown`，不编造引用。

**通过标准**：

- 对 P01/P04/R04 的历史回放，证据链与实际记录一致；
- 每个交接结论至少有一个可回查的 `source_ref`；
- 能指出“哪条证据不支持该主张”或“该主张缺少证据”，而不是只列一堆引用。

### Q3 更正影响（Correction Impact）

**问题**：一条观察或判断被更正后，哪些下游记录需要更新？哪些不需要更新？旧版本如何保留？

**输入**：`correction_id` 或变更的 `observation_id` / `claim_id`。

**查询路径**：

```text
Correction / revised Observation / revised Claim
  -- REVISES --> Claim / Verification / Handoff
  -- DEPENDS_ON --> 下游 Verification / Handoff
  -- USES / BASED_ON --> 受影响的 Observation / Clause
```

**输出**：

- 受影响记录集合：`claim_id`、`verification_id`、`handoff_id`（含点位和字段范围）；
- 每条记录的修订前后值、引用来源和理由；
- 不应更新的记录（边界）及原因；
- 旧版本保留指针和新版本号；
- 若影响范围无法确定，输出 `unresolved` 与需要人工确认的清单。

**通过标准**：

- 与已有全量重算/人工核对的影响范围逐项一致；
- 不把无关记录写进去（控制多写），也不漏掉已登记下游（控制漏写）；
- 对 P01/P04 防护区段修订、R04 归属观察修订，查询范围与实际回放变化范围一致；
- 3 条更正组合的 6 种处理顺序终态一致；重复提交不额外写入。

## 6. 与旧资产的对应关系

| 现有资产 | 在新 schema 中的位置 | 用途 |
| --- | --- | --- |
| [巡检预实验_12点位核验交接.json](<E:/Industrial O&M/数据/实验来源/巡检预实验_12点位核验交接.json>) | `Point`、`Observation`、`Claim`、`Verification`、`Handoff` | 建 12 点位基础依赖图 |
| [更正影响图谱两类任务核查.json](<E:/Industrial O&M/实验/预实验/巡检盲审试填/更正影响图谱两类任务核查.json>) | Q3 及 `DEPENDS_ON` 边 | P01/P04 防护线 + R04 归属线三例查询核对 |
| [三条更正批量回放核查.json](<E:/Industrial O&M/实验/预实验/巡检盲审试填/三条更正批量回放核查.json>) | `Correction`、`REVISES`、`DEPENDS_ON` | 检验顺序重排与重复提交 |
| [真实草稿更新回放.json](<E:/Industrial O&M/实验/预实验/巡检盲审试填/真实草稿更新回放.json>) | `Claim`、`Correction`、`Verification` | 7 份草稿、9 个字段修订的局部/全量一致性 |
| [巡检更正影响图谱.py](<E:/Industrial O&M/代码/巡检更正影响图谱.py>) | 依赖图构建与 Q3 原型 | 作为 v0.1 查询实现基础，不覆盖旧脚本 |
| [巡检更正交接对照.py](<E:/Industrial O&M/代码/巡检更正交接对照.py>) | 程序交接单、`Handoff` | 已有程序基线与对照 |
| [巡检真实草稿更新回放.py](<E:/Industrial O&M/代码/巡检真实草稿更新回放.py>) | `Correction` 回放 | 局部 vs 全量重算 |
| 五维交接评分口径（更新范围、状态变化、出处与理由、待核实项、处置边界） | `Handoff` 的验收字段 | 用于 Q2/Q3 输出检查与后续盲评 |

## 7. v0.1 离线原型验收清单

- [ ] 能读取 12 点位记录并生成 `Point`、`Frame`、`Observation`、`Claim`、`Verification`、`Handoff` 节点；
- [ ] P01、P04、R04 的 Q1/Q2/Q3 查询均可运行；
- [ ] 每个节点和边都有 `source_ref` 与 `version`；
- [ ] Q3 对 P01/P04/R04 的输出与历史回放影响范围一致；
- [ ] 不存在来源的证据返回 `unresolved`，不生成虚假引用；
- [ ] 0 次 API 调用；
- [ ] 输出一份离线核查报告，记录通过项、未通过项与原始文件路径；
- [ ] 不修改任何冻结文件、原始回答、参考或旧脚本。

完成上述验收后，才进入“最小 KG-MAS 闭环”设计；在此之前不启动模型调用，也不把 v0.1 原型称为框架有效。

## 8. v0.1 不解决的问题

- 不做完整领域本体和跨设备通用 schema；
- 不做自动从自由文本抽取全部图谱关系；
- 不证明知识图谱一定带来更好结果；这要由 KG-on 对 KG-off 平表的对照回答；
- 不处理跨点位、多下游建议的大规模传播（当前无此类真实记录）；
- 不把旧 60/120 点结果或旧 C2 失败写成新框架的证据。