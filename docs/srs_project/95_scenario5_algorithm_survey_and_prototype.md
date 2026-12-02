# 95. 场景五全算法面调研与雏形梳理

> v0.1 全方面调研+雏形 | 2026-11-30 | 触发: "场景五全方面调研一下可以用的算法部分内容 梳理雏形"
> 前置: 93(召回范式与算法设计) 94(进度模板) 82(姿态动作模型调研) 92(图像相似度调研) 88/89/90/91(声明分解/NLI/抽取/聚合)
> 状态: 调研+雏形文档; 已实现部分均有测试覆盖(58个), 本地可用部分待接入

---

## 0. 一句话定位

场景五的算法雏形 = **五层管线**: 感知层(视觉切片) → 文本层(QA解析) → 关联召回层(方向A) → 校验层(方向B级联) → 评测报告层; 每层"已实现为基线, 本地模型为增量, 文献方法为备选", 本文给出全地图与选型优先级。

---

## 1. 雏形总览: 五层算法管线

```
┌─────────────────────────────────────────────────────────────────┐
│  原始图片(40张/可扩) + QA对(44条/可扩)                              │
└────────────┬────────────────────────────────────┬────────────────┘
             ▼                                    ▼
┌─────────────────────────┐      ┌─────────────────────────────────┐
│ L0 感知层: 视觉切片提取   │      │ L1 文本层: QA/声明解析            │
│ ·人员检测(YOLO11s)✓     │      │ ·实体NER(词法词典)✓              │
│ ·PPE检测(hardhat)✓      │      │ ·约束解析(τ/σ/α/κ/时序)✓         │
│ ·姿态代理(pose→prone)✓  │      │ ·声明分解(→原子声明)✓             │
│ ·质量门(模糊/曝光)✓      │      │ ·增量: claim_segmenter / LLM分解 │
│ ·增量: 开放词表/OCR/时序 │      └────────────────┬────────────────┘
└────────────┬────────────┘                       │
             ▼                                    ▼
┌─────────────────────────────────────────────────────────────────┐
│ L2 关联召回层(方向A): "question↔image↔图内切片"                    │
│ ·规则约束召回(类型/空间/属性过滤排序)✓                             │
│ ·k-hop图谱激活(跨QA聚合浏览)✓                                    │
│ ·增量: BGE稠密召回 / CLIP跨模态 / reranker重排                    │
└────────────────────────────┬────────────────────────────────────┘
                             ▼ (接地切片 = 检测对象)
┌─────────────────────────────────────────────────────────────────┐
│ L3 校验层(方向B): 级联(CascadeVerify范式)                          │
│ ·L1规则: per-fact声明↔观测比对✓(claim_verify)                    │
│ ·L2残差: NLI视觉蕴含回退✓(Erlangshen, NIE 29→14)                 │
│ ·L3聚合: assertion-aware聚合(91号设计, 待接入)                     │
│ ·增量: 场景1蒸馏NLI学生域适配 / mDeBERTa / LLM判官                 │
└────────────────────────────┬────────────────────────────────────┘
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│ L4 评测报告层: 三态混淆矩阵✓ · 证据链报告✓ · 58测试基线✓           │
│ ·缺口: 人工标注gold / 召回命中率评测                              │
└─────────────────────────────────────────────────────────────────┘
```

图例: ✓=已实现且有测试 ○=本地模型可用待接入 △=文献备选需引入

---

## 2. 各层算法地图

### 2.1 L0 感知层（视觉切片提取）

| 算法能力 | 状态 | 实现/模型 | 说明 |
|---|---|---|---|
| 人员检测 | ✓ | `scenario5/models/yolo11s.pt` (18.4MB) | COCO class 0, conf≥0.25, 已产278人员框 |
| PPE安全帽检测 | ✓ | `scenario5/models/best.pt` (5.9MB) | Hardhat/NO-Hardhat类, 已产121装备框 |
| 姿态估计+代理 | ✓ | `scenario5/models/yolo11n-pose.pt` + pose_proxy | 关键点→prone/head_down/躯干角度静态线索 |
| 图像质量门 | ✓ | quality_gate.py | 拉普拉斯方差/曝光比(过暗过曝→NIE候选) |
| **开放词表检测** | ○ | `scenario5/models/florence-2-base-ft` (441MB) | ★**P0增量**: 填补口罩/防静电服/香烟/手机的检测通道——当前17条missing_observation NIE的直接解 |
| OCR文字提取 | ○ | Florence-2 `<OCR>` | 时间戳/设备号/区域牌(通道占用场景) |
| 图像相似度/近重复 | ○ | `scenario5/models/sscd_disc_mixup.torchscript.pt` (94MB) | 92号调研; 同源图聚类/证据去重 |
| 动作/时序识别 | ○ | `scenario5/models/videomae-base-finetuned-kinetics` | 视频扩展时用; 单帧睡岗保持NIE(时序不可证是设计决定, 82号结论) |
| 备选(△) | △ | Grounding DINO / OWL-ViT / RTMPose | 开放词表SOTA/更强姿态; 引入成本高于Florence-2 |

**L0结论**: 基线齐全; 唯一实质缺口是**非安全帽PPE的检测通道**——本地Florence-2即可补(已有detect_objects接口, 实测MOT图上质量不稳定, 需按场景调prompt与阈值)。

### 2.2 L1 文本层（QA/声明解析）

| 算法能力 | 状态 | 实现/模型 | 说明 |
|---|---|---|---|
| 实体NER(词法) | ✓ | 前端KG_NER_DICT + 后端ENTITY_TYPES | 人员/安全帽/工位等词表 |
| 约束解析 | ✓ | `constraint_recall.parse_constraints` | τ实体/σ空间/α属性/κ计数/时序 → P1核心 |
| 声明分解 | ✓ | `claim_verify.decompose_claim` | →原子声明{主体/空间/客体/状态/否定} |
| QA对生成 | ✓ | 44条数据集(qa_dataset.jsonl) | easydataset/LLM流程见94号模板阶段2 |
| 声明分割(场景1迁移) | ○ | `models/segmenter/claim_segmenter_v1~v4e12` | 场景1训练的分割器; 中文SRS→声明切分, 可试QA答案文本 |
| LLM少样本分解 | ○ | `models/qwen2.5-1.5b-instruct` / `models/llm/qwen3-1.7b` | 复杂表述声明→结构化原子声明; 规则分解的兜底 |
| 通用NER | ○ | `models/ner/unified_ner_v1/v2` | 场景1训练; 实体类型体系需映射 |
| 备选(△) | △ | 依存句法(SPACY/spaCy zh) / TypedClaim(88号) | 约束解析的句法升级路径 |

**L1结论**: 规则层完整且可解释; 增量方向是**复杂表述的LLM分解兜底**(规则覆盖不了的声明)。

### 2.3 L2 关联召回层（方向A）

| 算法能力 | 状态 | 实现/模型 | 说明 |
|---|---|---|---|
| 规则约束召回 | ✓ | `constraint_recall.recall_chunks` | 类型/空间(x分位)/属性过滤+评分排序+可解释reasons; API已通 |
| 空间接地 | ✓ | bbox中心x/图宽分位(left<0.33/right>0.67) | "右侧人员"→具体人员框 |
| k-hop图谱激活 | ✓ | graph_api.activate + 前端图谱 | 跨QA/实体/切片宏观浏览(层3) |
| NER种子匹配 | ✓ | find_seeds(词法) + /api/recall-analysis | 查询→召回种子 |
| **稠密召回** | ○ | `models/embedding/bge-large-zh-v1.5` (1024维, GPU) | ★**P1增量**: 规则未命中时的语义兜底——问题文本↔切片描述(序列化观测)的向量召回; 场景1已有algorithms/bge_local.py基建 |
| 跨模态召回 | ○ | `models/clip/chinese-clip-vit-base-patch16` | 问题文本→图像区域相关性(CLIP图文对齐) |
| 召回重排 | ○ | `models/reranker/qwen3-reranker-0.6b` | 规则+稠密合并后的精排 |
| 备选(△) | △ | REC(RefCOCO系)/ Florence-2 grounding | 指代表达grounding的专用模型 |

**L2雏形**: 三级召回 = **规则约束(高精度可解释) → BGE稠密(语义兜底) → reranker(精排)**; 与93号"约束解析召回优先, dense为补充"的设计一致。

### 2.4 L3 校验层（方向B, 级联）

| 算法能力 | 状态 | 实现/模型 | 说明 |
|---|---|---|---|
| per-fact结构化校验 | ✓ | `claim_verify.verify_qa` | 声明分解→接地→属性比对→三态+NIE原因; 44条基线: 12 refute/3 support/29 NIE |
| NLI残差层 | ✓ | `nli_residual.py` + Erlangshen-330M | 序列化观测premise→声明hypothesis; 27/3/14; 确认全部12条refute, NIE收窄29→14 |
| cross_modal API | ✓ | graph_api(已升级per-fact) | qa4新发现矛盾(v0漏检) |
| 前端证据链 | ✓ | 样本明细per-fact表格 | 声明→接地切片→观测→判定→原因 |
| **场景1蒸馏NLI学生** | ○ | `models/nli/` egt_finetuned / macbert-v13 / distilled系列 | ★**P1增量**: 场景1在SRS域训练的NLI学生——域适配候选(安全监管文本↔SRS文本差异需评测); 本地即用 |
| 多语言NLI | ○ | `models/nli/mDeBERTa-v3-base-xnli` | Erlangshen的替换/对比基线 |
| LLM判官 | ○ | qwen2.5-1.5b / d3_student系列 | 规则+NLI都NIE时的第三级; 或做聚合裁判 |
| 聚合器 | ○ | 91号assertion-aware设计 | N条per-fact→1条verdict的公式化聚合(含NIE一票否决语义); 待实现 |
| 备选(△) | △ | SNLI-VE范式微调 / 视觉事实核验文献 | 见88/89号调研 |

**L3雏形**: 四级级联 = **规则per-fact → Erlangshen NLI → (域适配NLI学生/LLM判官) → assertion-aware聚合**; 级联价值已有实证(L1的12 refute被L2零翻转确认)。

### 2.5 L4 评测报告层

| 能力 | 状态 | 说明 |
|---|---|---|
| 三态混淆矩阵 | ✓ | verdict分布冻结在测试(claim_verify/residual/verify_api) |
| 证据链可追溯 | ✓ | 前端per-fact表格+API facts字段 |
| 一致性对比(级联) | ✓ | agree/disagree交叉表(26/18) |
| 召回评测 | ✗ | 缺: 约束→切片命中率(需人工标注期望切片, 94号模板阶段4质检项) |
| 人工gold | ✗ | 缺: 44条QA的verdict人工标注(当前以answer字段弱监督) |

---

## 3. 算法选型建议（优先级）

| 优先级 | 增量 | 模型(本地) | 解决什么 | 预期收益 |
|---|---|---|---|---|
| **P0** | Florence-2开放词表检测 | florence-2-base-ft | 口罩/防静电服/香烟/手机的观测通道缺失 | 17条missing_observation NIE中约8-10条转为可判定; s3/s4场景PPE切片落地 |
| **P0** | 聚合器(91号落地) | 无需模型(公式) | per-fact→verdict的规范聚合+NIE一票否决语义 | 校验输出语义完整; 论文的聚合公式实现 |
| **P1** | BGE稠密召回兜底 | bge-large-zh-v1.5 | 规则未命中的语义召回(表述变体) | 召回鲁棒性; 场景1基建复用(algorithms/bge_local.py) |
| **P1** | 蒸馏NLI学生域适配评测 | models/nli/egt系列 | Erlangshen的安全监管域适配 | 对比实验素材(通用NLI vs 域适配NLI) |
| **P2** | CLIP跨模态召回 | chinese-clip-vit-base | 问题→区域相关性 | 召回的跨模态增强 |
| **P2** | reranker精排 | qwen3-reranker-0.6b | 多源召回合并排序 | 排序质量 |
| **P2** | OCR(通道占用) | Florence-2 OCR | 区域牌/警示牌文字观测 | s8通道占用场景的文本证据 |
| 暂缓 | videomae时序 | videomae-base | 单帧不可证是设计决定(82号); 视频数据引入后再上 | 睡岗类temporal NIE保持诚实输出 |

**不建议引入**: Grounding DINO/OWL-ViT(Florence-2够用且已在栈内), 端到端VLM(违背"可解释证据链"设计, 75号已论证)。

---

## 4. 完整雏形管线（数据流+模型位）

```
输入: question + evidence image
  │
  ├─[L1] parse_constraints(q) ──────────→ {τ,σ,α,κ,temporal}
  │                                        │
  ├─[L0] 视觉切片(离线预计算, visual_chunks_real.json)          ◄── Florence-2增量: mask/esd/香烟通道
  │      persons[+pose] + ppes[+state] + (质量门)
  │                                        │
  ├─[L2] recall_chunks(q, images) ───────→ 排序切片+reasons ──→ ◄── BGE稠密兜底(P1)
  │      规则约束过滤排序                    │
  │                                        ▼ 接地切片=检测对象
  ├─[L3] decompose_claim(答案声明) → 原子声明
  │        ground_claims(原子×切片) → per-fact比对 ──→ facts[{claim,grounded,observation,verdict,reason}]
  │              │ NIE/未覆盖声明
  │              ▼
  │        nli_residual(序列化观测×声明) → L2三态 ──→ ◄── 蒸馏NLI学生对比(P1)
  │              │
  │              ▼
  │        aggregate(facts, 三层级结论) → verdict+confidence ──→ ◄── 91号聚合器(P0)
  │
  └─[L4] 报告: 证据链(前端per-fact表) + 混淆矩阵 + 级联一致性交叉表
```

**关键闭环**: L2的输出(接地切片) = L3的输入(evidence)——两方向通过"接地切片"解耦(93号设计原则), L0离线预计算保证在线低延迟。

---

## 5. 与现有代码映射

| 雏形组件 | 代码位置 | 测试 |
|---|---|---|
| L0切片生成 | `tools/kg_build_real_chunks.py` → visual_chunks_real.json | 快照内嵌 |
| L0感知管线 | `scenario5/cv_stack/helmet_pipeline.py`(L1-L5) | cv_stack自测 |
| L1约束解析 | `deploy/.../constraint_recall.py::parse_constraints` | test_constraint_recall(16) |
| L1声明分解 | `deploy/.../claim_verify.py::decompose_claim` | test_claim_verify(11) |
| L2规则召回 | `constraint_recall.py::recall_chunks` + API | 同上 |
| L2图谱k-hop | `graph_api.py::handle_activate` | test_kg_graph_api(10) |
| L3 per-fact | `claim_verify.py::verify_qa` + API | test_verify_api(5) |
| L3 NLI残差 | `nli_residual.py` + nli_cache.json | test_residual_nli(10) |
| L3 cross_modal | `graph_api.py`(已升级per-fact) | 同kg_graph |
| L4前端证据链 | `kg_supervision.js`(样本明细per-fact表) | node --check |
| BGE基建(可复用) | `algorithms/bge_local.py`(场景1) | 场景1测试 |

---

## 6. 贡献边界定位（成熟模型 vs 我们的算法）

**模型库（YOLO/Florence-2/BGE/Erlangshen/CLIP）本身是成熟方案——这是设计选择而非弱点**: 感知与NLI基座不claim novelty，论文的贡献声明落在算法层与管线层（类比：FEVER不发明BERT，SNLI-VE不发明ResNet）。

| 层 | 成熟组件（论文中作"给定基座"） | **我们的贡献（claim novelty）** |
|---|---|---|
| L0感知 | YOLO11s / best.pt / Florence-2 | 切片组织方式（观测序列化协议→NLI premise） |
| L1文本 | Qwen（兜底时） | **约束解析算法**（τ/σ/α/κ/时序→结构化查询）；**声明分解规则**（→原子声明schema） |
| L2召回 | BGE（兜底时） | **约束式切片召回**（空间分位接地+可解释reasons，非全库dense检索——范式差异） |
| L3校验 | Erlangshen / 蒸馏NLI | **分解-接地-校验管线**；**三态NIE原因学**（temporal/missing/ambiguous显式语义）；**级联架构与实证**（规则→NLI残差，12 refute零翻转确认） |
| L4聚合 | — | **assertion-aware聚合公式**（91号，含NIE一票否决） |

**对比实验的公平性由此保证**: 我们的方法 = 同样成熟组件 + 算法层；baseline = 同样组件 + 朴素组合（端到端VLM/整图NLI）——差异全部归因于算法层。用成熟组件还有可复现、审稿人无法质疑组件质量的额外收益。

## 7. 结论

1. **雏形已闭环可跑**: L0-L4全部有可运行实现+58测试基线, 三态判定与证据链端到端贯通(浏览器可演示)。
2. **本地模型库是最大增量来源**: Florence-2(开放词表缺口)、BGE(稠密兜底)、场景1蒸馏NLI学生(域适配)全部本地即用, 无需外部依赖。
3. **两个P0**: Florence-2补非安全帽PPE通道(消最大NIE簇) + 91号聚合器落地(输出语义完整)——完成后雏形从"demo级"到"算法完整级"。
4. **设计决定保持不变**: 单帧时序NIE诚实输出(82号)、端到端VLM不引入(75号)、约束召回优先于稠密(93号)。
