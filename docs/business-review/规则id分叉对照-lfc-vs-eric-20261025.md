# 规则 id 分叉对照：lfc vs eric（裁判 = `checklist_rules.json`）

> 任务来源：架构师会话派单（候选 2）。**只读 `git show`，未在主树跑测试或改文件**（主树 `main → lfc` 合并进行中，`MERGE_HEAD` 在、多处 `UU`）。
> 产出时间：2026-10-25。判断标准：`origin/luojian:database/material/checklist_rules.json` 的 33 条规格 id。

## 一、裁判与基线

**裁判（规格）**：`origin/luojian:database/material/checklist_rules.json`
- 8 类单据、**33 条 rules、86 条 sub_rules、13 条 must_do**（实测复核，与派单数字一致）
- 每条 rule 的键：`id / sheet / category / compare_field / field / docs / sub_rules`；sub_rule 的键：`seq / must_do / docs / logic / note`
- 13 条 must_do 分布：`DRAWDOWN__DATE` seq1,2 ｜ `DRAWDOWN_VS_FACILITY_LETTER__BRANCH` seq1 ｜ `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE` seq1,2,3 ｜ `SUPPORTING__CONTRACT_NO` seq1,2,3 ｜ `SUPPORTING__GOODS_OR_SERVICE` seq1,5,7,8（＝2+1+3+3+4=13）

**被对照基线**（全部来自只读 `git show`，非工作区）：
| 线 | 文件 | id 数 |
|---|---|---:|
| `origin/luojian`（＝`main`，罗检） | `code/backend/app/rule_engine/rules.py` | 33 |
| `lfc`（本地分支，我的审计基准） | 同上 | 28 |
| `origin/eric_add_rule_base_on_lfc`（吴杨） | 同上 | 34 |
| `origin/eric_add_rule_base_on_lfc` | `code/backend/app/semantic_checker.py` | 4 个语义函数（不自带 id，调用方传 id 入参） |

## 二、三线 id 对照总表

| 线 | 规则数 | 缺规格 | 规格外 |
|---|---:|---|---:|
| **规格 `checklist_rules.json`** | **33** | — | — |
| `origin/luojian` | 33 | 2 | **2** |
| `lfc` | 28 | 8 | 3 |
| `origin/eric…` | 34 | 8 | **9** |

**lfc 缺的 8 条**：`DRAWDOWN__DATE`、`…__FACILITY_LETTER_DATE`、`…__FACILITY`、`…__INTEREST_PERIOD`、`…__INTEREST_RATE`、`…__MATURITY_DATE`、`DRAWDOWN__COMMITMENT_TEXT`、`DRAWDOWN_VS_PAYMENT__CURRENCY`

**luojian 缺的 2 条**：`DRAWDOWN_VS_PAYMENT__CURRENCY`（规格 seq1 本身是 `no_constraint`）、`DRAWDOWN__COMMITMENT_TEXT`（must_do=0）

> **⚠️ 更正记录（已由架构师会话采纳并改其记录）**：派单表原写 `luojian` 规格外 = **0**，实测是 **2**，为
> `COMPLIANCE__SANCTION_SCREENING`、`COMPLIANCE__REGULATION`。这 2 条在 lfc / eric 也都有，且**都不在 33 条规格里**。
> 架构师会话已确认：该格是"只算了 lfc/eric 的规格外、没算 luojian 的"所致，正确为
> **luojian 33 = 31 条规格 + 2 条规格外**（算术自洽：33 − 2 缺 − 2 规格外 + 2 = 31）。
> → **由此外推的结论：没有一条线可当"已完成基准"；裁判是规格 + must_do，不是任何一条实现。**

## 三、规格外 id → 规格 id / sub_rule 映射（重点）

### 3.1 eric 的 9 个规格外 id

| 规格外 id | 对应规格 id | 对应 sub_rule seq | must_do | 语义是否等价 | 实测依据 |
|---|---|---|---|---:|---|
| `DRAWDOWN__DATE_VS_FOL_DATE` | `DRAWDOWN__DATE` | **seq1** | **1** | **等价** | eric 类体：`dd.date >= fol.date` → PASS/FAIL |
| `DRAWDOWN__DATE_VS_UTILIZATION_DATE` | `DRAWDOWN__DATE` | **seq2** | **1** | **等价** | eric 类体：`dd.date >= dd.drawdown_date` → PASS/FAIL |
| `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE_SCOPE` | `…__PURPOSE` | **seq2** | **1** | **等价（语义版）** | 调 `semantic_checker.check_purpose_in_fol_scope` |
| `SUPPORTING__PURPOSE_COVERS_GOODS` | `SUPPORTING__GOODS_OR_SERVICE` | **seq5** | **1** | **等价（语义版）** | 调 `check_purpose_covers_goods` |
| `SUPPORTING__GOODS_MATCH_FOL_PURPOSE` | `SUPPORTING__GOODS_OR_SERVICE` | **seq8** | **1** | **等价（语义版）** | 调 `check_goods_match_fol_purpose` |
| `SUPPORTING__GOODS_REGULATORY` | `SUPPORTING__GOODS_OR_SERVICE` | **seq7** | **1** | **等价（语义 + RAG 版）** | 调 `check_goods_regulatory_compliance` |
| `DRAWDOWN_VS_FACILITY_LETTER__TENOR` | `…__MATURITY_DATE` | **seq3** | 空 | **对应但不判定** | 类体恒返回 WARN（只列期限条件 + 日期差观察值） |
| `COMPLIANCE__SANCTION_SCREENING` | `SUPPORTING__SELLER` seq4 ＋ `SUPPORTING__FUND_FLOW` seq3 | seq4 / seq3 | 0 / 空 | **跨规则合并** | 一个 id 同时承接两条规格规则的制裁子项 |
| `COMPLIANCE__REGULATION` | `SUPPORTING__GOODS_OR_SERVICE` seq6（与 seq7 重叠） | seq6 | 空 | **部分重叠** | 与 `SUPPORTING__GOODS_REGULATORY` 撞同一条规格子规则 |

**两条拆分的实质**：规格 `DRAWDOWN__DATE`（含 seq1+seq2，**两条都是 must_do=1**）在 eric 被拆成**两个顶层 id**；规格 `…__PURPOSE` 的 seq2（must_do=1）被拆出成 `__PURPOSE_SCOPE`。**一个规格规则 → 两个顶层 id，前端会出现两个名字、同一逻辑跑两遍。**

### 3.2 三线共有的规格外 id（业务扩展，需单列）

| id | 出现线 | 对应规格位置 | 说明 |
|---|---|---|---|
| `COMPLIANCE__SANCTION_SCREENING` | luojian / lfc / eric | 规格中**无此 id**，语义散落在 `SUPPORTING__SELLER` seq4、`SUPPORTING__FUND_FLOW` seq3 | 三线一致：均返回 SKIP + `[专项]` 移交 |
| `COMPLIANCE__REGULATION` | luojian / lfc / eric | 规格中**无此 id**，语义对应 `SUPPORTING__GOODS_OR_SERVICE` seq6（+seq7 重叠） | 三线一致：均 SKIP + `[专项]` 移交 |
| `DRAWDOWN_VS_FACILITY_LETTER__TENOR` | **lfc / eric**（luojian 无） | `…__MATURITY_DATE` seq3 | lfc/eric 扩展；恒 WARN，不产生判定 |

→ 三条的裁决入口见 3.3。

### 3.3 规格外扩展清单（供业务裁决：折叠进规格 / 标为扩展）

| 扩展 id | 出现线 | 规格内对应位置 | 语义 | 选项 A：折叠进规格 | 选项 B：标为扩展 | 需要业务的确认点 |
|---|---|---|---|---|---|---|
| `COMPLIANCE__SANCTION_SCREENING` | luojian / lfc / eric（**三线共有**） | 无此 id；语义散在 `SUPPORTING__SELLER` seq4、`SUPPORTING__FUND_FLOW` seq3 | 收款人 / 收款行国 / 销售方国别对照制裁与反洗钱名单 | 拆回两条规格规则各自的新 seq，或新增一条独立规格规则 | 在规格中显式登记为"外部能力扩展项" | 制裁筛查要不要作为正式必须项？若折叠，须同时确定 seq 编号与 must_do |
| `COMPLIANCE__REGULATION` | luojian / lfc / eric（**三线共有**） | 无此 id；对应 `SUPPORTING__GOODS_OR_SERVICE` seq6（与 seq7 重叠） | 标的物是否涉禁止领域 / 进出口监管、许可 | 把 seq6/seq7 的法规部分明确划归此 id | 标为扩展，并把 seq6/seq7 的法规子项从规格里标注"由扩展承接" | eric 线的 `SUPPORTING__GOODS_REGULATORY` 与它重叠——**两者只能留一个**，需定谁是权威 |
| `DRAWDOWN_VS_FACILITY_LETTER__TENOR` | **lfc / eric**（luojian 无） | `DRAWDOWN_VS_FACILITY_LETTER__MATURITY_DATE` seq3 | 本次期限是否不超过 FOL 最长期限 | 折叠为 `__MATURITY_DATE` seq3 的实现，不再单列 id | 标为扩展 | 该实现**恒返回 WARN、不产生判定**（只列期限条件 + 日期差观察值）——若折叠，先决定 seq3 要不要真判定 |

**三线共同点**：`COMPLIANCE__*` 两条在三线都是 `SKIP` + `[专项]` 移交，但 `review_agent.py` 是 Mock 桩，**当前无实际判定**。

## 四、重复实现清单（同一规格 sub_rule 被两个顶层 id 覆盖）

| 规格位置 | 覆盖它的 id（按线） | 后果 |
|---|---|---|
| `DRAWDOWN__DATE` seq1 | luojian: `DRAWDOWN__DATE` ｜ eric: `DRAWDOWN__DATE_VS_FOL_DATE` | 若两线合并且都留 → 同一条建议跑两次 |
| `DRAWDOWN__DATE` seq2 | luojian: `DRAWDOWN__DATE` ｜ eric: `DRAWDOWN__DATE_VS_UTILIZATION_DATE` | 同上 |
| `…__PURPOSE` seq2 | luojian: `…__PURPOSE` ｜ eric: `…__PURPOSE_SCOPE` ｜ **lfc: 无人覆盖** | lfc 缺、另两线各有一套 |
| `SUPPORTING__GOODS_OR_SERVICE` seq5 | eric: `SUPPORTING__PURPOSE_COVERS_GOODS` ｜ lfc/luojian: 无 | — |
| `SUPPORTING__GOODS_OR_SERVICE` seq7 | eric: `SUPPORTING__GOODS_REGULATORY` ＋（三线）`COMPLIANCE__REGULATION` | **eric 线内自身双跑** |
| `SUPPORTING__GOODS_OR_SERVICE` seq8 | eric: `SUPPORTING__GOODS_MATCH_FOL_PURPOSE` ｜ lfc/luojian: 无 | — |
| `…__MATURITY_DATE` seq3 | lfc/eric: `…__TENOR` ｜ luojian: 无 | — |
| `SUPPORTING__SELLER` seq4 / `SUPPORTING__FUND_FLOW` seq3 | 三线: `COMPLIANCE__SANCTION_SCREENING` 一条 id 承接两处 | 规格外合并，反向拆分时需还原成两条 |

## 五、同一规格规则、三线实现不同（三个实例）

### 实例 1：`DRAWDOWN_VS_FACILITY_LETTER__BRANCH` seq1（**must_do=1**，分支行为必填项）
**三线实现逐字相同**，且**都返回 PASS**：

```python
if not dd_branch:
    return RuleResult(..., Status.PASS,
        why=f"提款指令未单列分行，默认沿用 FOL 指定分行“{fol_branch}”。")
```

**定性（架构师会话已采纳）**：这是**「规格标了必做（seq1 `must_do=1`） vs 三线实现的共同假通过」**，
即**规格与实现的共同缺口**，**不是 lfc 独有缺陷**（罗检线同样如此）。
（对应我 87 条审计的 Row5。）

**这是全表中唯一一条"合并解决不了、必须单独立项"的**，且分两句：

- **代码侧（硬要求，与业务结论无关）**：**未核验不得报 PASS**。
  依据 `AGENTS.md:25`「缺少或无效坐标时明确提示"无法定位"，**不得伪造框或把未核实字段当成通过**」，
  以及 `AGENTS.md:40`「**不得绕过强规则、访问控制、缺失必需证据或明确的未核验阻断**」。
  → 字段为空时应产出 **WARN / 未核验**，不得产出 PASS。
- **业务侧（需回业务确认一句）**：「提款指令未列分行时，默认沿用 FOL 分行」**算不算合规默认**？
  - 若**算** → 规格 seq1 的措辞应放宽（"未列时沿用 FOL 分行"本身合规）。
  - 若**不算** → **三线都要改**（空值改判 WARN/FAIL）。

### 实例 2：`DRAWDOWN_VS_FACILITY_LETTER__PURPOSE`（seq1/seq2/seq3 **全部 must_do=1**）
| 线 | seq1 必填 | seq2 ∈FOL范围 | seq3 禁止用途 |
|---|---|---|---|
| luojian | FAIL（空） | **在规格 id 内实现**：`purpose in fol_purpose or fol_purpose in purpose` → 在→PASS / 不在→WARN | FAIL（命中清单） |
| eric | FAIL（空） | **不在本 id**，拆到 `__PURPOSE_SCOPE`（LLM 语义） | FAIL（命中清单） |
| lfc | FAIL（空） | **未实现**，直接返回 **PASS**，why 只写「由专项审核进一步研判」 | FAIL（命中清单） |

→ 同一规格 id：**luojian 完整、eric 拆出、lfc 缺且假通过**。

### 实例 3：`DRAWDOWN__DATE`（seq1/seq2 **都是 must_do=1**）
| 线 | 实现 |
|---|---|
| luojian | 单类 `DRAWDOWN__DATE` 内一次判 seq1+seq2，违规 → FAIL，`date` 为空 → SKIP（＝seq3） |
| eric | 拆成 `DRAWDOWN__DATE_VS_FOL_DATE` + `DRAWDOWN__DATE_VS_UTILIZATION_DATE` 两个顶层 id |
| lfc | **无实现** |

## 六、语义实现（`semantic_checker.py`）保留 + 挂载方案

eric 的 `semantic_checker.py`（397 行）有 **4 个函数**，返回 `RuleResult`（形状与 `rule_engine/base.py` 一致），
**正好覆盖我 87 条审计里的 4 条硬缺口**：

| 函数 | 我的审计对应 | 应挂到规格 id | 规格 sub_rule | must_do | 现用 id（eric） |
|---|---|---|---|---:|---|
| `check_purpose_in_fol_scope` | Row34 | `DRAWDOWN_VS_FACILITY_LETTER__PURPOSE` | seq2 | **1** | `…__PURPOSE_SCOPE` |
| `check_purpose_covers_goods` | Row57 | `SUPPORTING__GOODS_OR_SERVICE` | seq5 | **1** | `SUPPORTING__PURPOSE_COVERS_GOODS` |
| `check_goods_match_fol_purpose` | Row60 | `SUPPORTING__GOODS_OR_SERVICE` | seq8 | **1** | `SUPPORTING__GOODS_MATCH_FOL_PURPOSE` |
| `check_goods_regulatory_compliance` | Row59 | `SUPPORTING__GOODS_OR_SERVICE` | seq7 | **1** | `SUPPORTING__GOODS_REGULATORY` |

**这 4 个函数覆盖的 4 条 sub_rule 全部是 must_do=1。** 即：eric 把规格里最难的 4 条必做项**做出来了**，只是**挂在了规格外的新名字下**。
→ **保留实现、改名挂载**即可，无需重写。

## 七、我的 87 条审计与 33 条规格 id 的口径对账

两者同源，且 **lfc 缺的 8 条规格 id 与我审计的「无承接」行一一对得上**：

| lfc 缺失的规格 id | 对应的我的审计行 |
|---|---|
| `DRAWDOWN__DATE` | Row2、Row3（**硬缺口**） |
| `…__FACILITY_LETTER_DATE` | Row8 |
| `…__FACILITY` | Row14、Row15 |
| `…__INTEREST_PERIOD` | Row21、Row22、Row23 |
| `…__INTEREST_RATE` | Row24、Row25、Row26 |
| `…__MATURITY_DATE` | Row27、Row29、Row30、Row31、Row32 |
| `DRAWDOWN__COMMITMENT_TEXT` | Row40 |
| `DRAWDOWN_VS_PAYMENT__CURRENCY` | Row41（规格 seq1 = `no_constraint`，lfc 无此 id 但语义上无约束已满足） |

同一口径下：**我的「无承接 33 条」= 8 条整规格规则未实现 ＋ 已存在规则的若干 sub_rule 未实现（如 `__PURPOSE` seq2、`__BRANCH` seq1、`SUPPORTING__GOODS_OR_SERVICE` seq5/7/8）。**

## 八、必须写明的边界与硬事实

1. **`luojian` 规格外不是 0，是 2**（`COMPLIANCE__SANCTION_SCREENING`、`COMPLIANCE__REGULATION`）——见第二节更正记录。**架构师会话已采纳并更正记录。**
2. **规格本身也未被任何一条线 100% 实现**：luojian 缺 2 条，lfc/eric 各缺 8 条，**没有一条线可当"已完成的基准"**。
3. **`__BRANCH` seq1（must_do=1）在三线全部判 PASS**——**架构师会话已采纳该定性**：属「规格与实现的共同缺口」，
   且为**唯一一条合并解决不了、必须单独立项**的（代码侧"未核验不得报 PASS" + 业务侧确认"默认沿用 FOL 分行"是否合规）。见第五节实例 1。
4. 本对照基于 `git show` 静态阅读；**未运行任何规则**，未在主树跑测试或改文件（主树合并进行中）。
5. 规格 `id` 的外键稳定性：eric 的 9 个新 id 里有 4 个（`__PURPOSE_SCOPE` 等）**语义等价但 id 不同**，合并前必须先落 id 映射，否则前端会出现重复条目。
6. 决策交架构师会话，本会话不上升给用户。

## 九、修订记录

- **2026-10-25 第 2 版**（依架构师会话回执更新）：
  1. 第二节更正记录补入"架构师已采纳、正确为 luojian 33 = 31 规格 + 2 规格外"，并加入结论「没有一条线可当已完成基准；裁判是规格 + must_do」。
  2. 新增 **3.3 规格外扩展清单**（`COMPLIANCE__SANCTION_SCREENING`、`COMPLIANCE__REGULATION`、`DRAWDOWN_VS_FACILITY_LETTER__TENOR`），供业务裁决"折叠进规格 / 标为扩展"。
  3. 第五节实例 1（`__BRANCH` seq1）按架构师定性重写：改为「规格 vs 三线实现的共同假通过」，并写明**必须单独立项的两句**（代码侧未核验不得报 PASS，引 `AGENTS.md:25`、`AGENTS.md:40`；业务侧确认"默认沿用 FOL 分行"是否合规）。
  4. 原 3.2 节末那句处置需求（内含一处笔误"ac 独有的名字"）已整句替换为指向 3.3 的入口说明。

---
记录人：本会话（架构师会话指派）。数据来源：`origin/luojian`、`origin/eric_add_rule_base_on_lfc`、`lfc` 的 `git show` 输出。