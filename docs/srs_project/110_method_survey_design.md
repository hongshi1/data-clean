# 110 方法层面调研设计：剩余失败模式的攻坚路线（M170）

> 基于 v4 流水线（refute 9/17）的 8 条未检出失败，按方法需求分型，
> 映射 2024-2026 最新文献，设计三个攻坚 track 与实验矩阵。
> 检索时间: 2026-12-06。

## 1. 失败模式分型（8/17 → 三个方法需求）

| 失败条目 | 现象 | 方法需求 |
|----------|------|---------|
| VIO-06/07/08 | 跨表枚举（"正文提到4/8、表3仅4行"、近义词"修改vs更新"）| **计数/枚举核验**：表格行计数 + 集合比对 |
| VIO-13/16 | 异常模板错位、功能声明缺失（1.2 声称 3.2 无对应）| **文档级结构完整性**：跨章节存在性/覆盖检查 |
| VIO-09/14 | 错别字（平版/平板）、归属错位 | 已有 v8 细粒度增强路径（字符级 diff/主体对调）|

## 2. 文献映射（三 Track）

### Track 1：计数/枚举核验（VIO-06/07/08）

| 文献 | 核心机制 | 对我们的映射 |
|------|---------|-------------|
| **TabVer** (TACL 2024; 71.4@FEVEROUS few-shot) | natural logic + **ArithExps**：COUNT/SUM/DIFF/COMP 函数执行表格→数值，集合论比较 claim span | "正文提到4/8"→ 对正文证据执行 COUNT(功能提及) 与 claim 的 4 比对；**函数执行确定性可审计**——与我们的 typed 通道哲学同源 |
| Logical Inference for Counting (ACL SRW 2022) | 广义量词(exactly/at least/more than)模型检查；InfoTabS 数值对比 robust 率 31% vs 神经 3% | 阈值词族(不低于/不超过)的量词形式化——PARAM 类 claim 的完备处理 |
| **Evergreen** (Snowflake/Brown) | 语义聚合 claim 类型学: 存在/全称/**基数**/比例/序数/嵌套 | 枚举 claim 的形式化分类框架——"缺失A/B/C"=基数 claim ∃=k, "全部提到"=全称 ∀ |
| Numeracy NLI benchmark (NAACL 2025) | 49 模型数值能力评测: LLM 数值对比/归一化弱于算术 | 我们双头 NLI 的 quantity claim 弱的理论解释+量化预期 |

### Track 2：文档级结构完整性（VIO-13/16/17）

| 文献 | 核心机制 | 映射 |
|------|---------|------|
| FDSpotter/DiscInfer (ACL Findings 2025) | 结构化 discourse 表示 + 原子事实/篇章关系 | "1.2声称3.2无对应"= 跨章节声明-实现链接检查——discourse 关系图显式建模 |
| Discourse-Driven (NAACL 2025) | 长文篇章分解 + 话语特征聚合 NLI 分数 | E 阶段聚合器的篇章感知升级 |
| CDCL-NLI (EMNLP 2025) | RST 图融合 + **EDU 级归因**（可解释抽取） | 结构类 finding 的 EDU 归因输出（我们的 evidence_ref 对应物）|

### Track 3：多证据聚合与 NLI 分工（全线）

| 文献 | 核心机制 | 映射 |
|------|---------|------|
| **CLATTER** (arXiv 2025.06) | 三步: 分解→归因+判定→聚合; **completeness/attribution/aggregation 三中间指标** | **与我们 v4 流水线同构**（方案设计的理论验证）；三指标直接引入我们的 E 评测 |
| Hybrid NLI+LLM (arXiv 2026.11) | 保守融合(双同意才判)**负结果**: 融合降 4-5.4 mF1; 分歧时 **LLM 正确率 76-78%** | 反对 NLI/规则硬融合; 支持双头 NLI 与 Typed 保持**分离对照**——分歧样本转人工复核(方案§8.3 source_conflict 一致) |
| Dual-View Evidence (IEEE SMC 2025) | 局部+全局双视图图网络融合表/文 | C 阶段 reranker 的图融合升级路径 |
| Table-Text Alignment (EMNLP Findings 2025) | cell-level rationales 标注: 对齐信息**提升判定**且 LLM 判对但 rationale 不忠实 | evidence_ref 到表格行列级的细化(我们 elements 元数据已备) |

## 3. 方法设计（三 Track 落地方案）

### Track 1：ArithExp 计数通道（新增 L1b 通道）

```
claim"正文提到了N/M个功能"
  → COUNT 函数: 对正文证据块执行功能提及计数(成员级claim逐条检索)
  → 集合比对: claim值N vs 执行值K (Evergreen基数 claim ∃=N)
  → 判定: N≠K → refute(PARAM-05/TERM-03)
  → 输出: {count_executed: K, claim_value: N, evidence: 逐块计数明细}
```
实现: 纯程序化（成员级 claim 已有 B 阶段产出; 计数=每成员在正文块的
布尔检索聚合）。**确定性、零训练**——typed 通道的自然延伸。

### Track 2：文档结构索引 + 声明-实现链接

```
elements 全量索引(章节树+功能清单+模板字段)
  → 声明实体抽取(1.2节的功能声称)
  → 实现侧检索(3.x节/表N的存在性)
  → 链接完整性检查: 声明有实现? 实现有声明? 合格性方法表覆盖?
  → VIO-16/13/17 = 链接缺失/错位/覆盖缺口
```
实现: elements 元数据(section/kind)已有——**结构校验非 NLI**
(方案§5.3 "全局文档事实"边界; 逻辑检查非语义判断)。

### Track 3：CLATTER 式中间评测（E 阶段升级）

分解完整性(claim 覆盖 answer 语义) / 归因正确性(evidence_ref 可核) /
聚合逻辑性(QA verdict = per-claim 逻辑函数)——三指标逐 claim 审计,
替代单一 endpoint F1。

## 4. 实验设计（对照矩阵）

| 实验 | 目的 | 方案 |
|------|------|------|
| E3-A | ArithExp 计数通道增益 | v4 + L1b(计数) vs v4, 看 VIO-06/07/08 |
| E3-B | 结构索引增益 | v4 + 结构检查 vs v4, 看 VIO-13/16/17 |
| E3-C | 中间指标基线 | CLATTER 三指标在 violations-17 的全流水线审计 |
| E3-D | NLI/规则分歧分析 | 双头 vs Typed 的分歧样本分布 + 人工复核(LLM 76-78% 正确率的本地验证) |

## 5. 与现有资产的衔接

- 成员级 claim（B 阶段 member_claims）= CLATTER decomposition ✓
- reranker 配对（C 阶段）= attribution 的检索侧 ✓
- evidence_ref 五字段 = cell-level rationale 对应物（待细化到行列）
- 40 类类别头 = Evergreen claim 类型学的子集映射（基数类→PARAM/TERM-03）

## 6. 风险与诚实边界

- 计数通道的"成员在正文的提及判定"仍依赖检索近似（同义/近义提及
  需语义判——VIO-07 缓存修改vs更新恰好卡在此——需要 NER 21类实体
  的同义归一作为预处理）
- 结构索引对 16 份文档需逐份构建（elements 结构因文档而异）
- Track 1/2 是确定性规则——按方案精神可作为独立基线先跑，
  与双头 NLI 分离报告（不硬融合）
