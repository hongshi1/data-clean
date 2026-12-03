# 107 场景一（SRS 一致性校验）落地实施文档

> 汇总场景一从数据到前端的全链路工程实施：视图/模块/API/算法依赖/
> 部署/演进里程碑。面向接手开发者与验收演示。
> 最后更新: 2026-12-03 (M167), 主仓库 14c3e549 / deploy 2df86aa 系列。

## 1. 功能定位与用户视图

场景一 = 软件需求规格数据（16 份真实 GJB 438C SRS）的一致性校验,
平台内两个视图:

| 视图 | 路由 | 功能 |
|------|------|------|
| 特征提取与上下文关联 | `consist/graph` (场景一) | 查询→NER特征提取→k-hop召回图谱(五模态) |
| 校验总览 | `consist/main` (场景一) | QA对列表→全规则校验→逐条目归属→详情弹窗(claim分解+解释链) |

## 2. 前端实现 (`frontend/js/consist/`)

### srs.js (主文件, ~3400 行)
- **左树/场景路由**: `cstGraphLeftTree()`(共用标准树), `cstScenePick()`
- **召回图谱视图**: `viewCstGraph()` → `buildGraphCanvas()`(中央图谱)
  + `mmQuery()`(查询→`/api/activate`召回) + `mmOfflineQuery()`(离线兜底)
- **校验总览**: `viewCstMain()` → QA列表(勾选) + `cstStartCheck()`
  (→`/api/check/{doc}` 异步任务轮询)
- **QA详情弹窗** `mQaCheck(idx)`: 状态/配对数据源/发现统计 +
  **Claim分解与核验表**(M166: 答案拆原子声明+通道/属性/取值/核验说明
  五列) + 算法解释叙事 `mQaNarrative()`(说明式: 逐claim核验结果优先)
  + 发现表(规则/分类/描述/章节) + 发现解释链(现象→根因→影响→建议,
  `mQaExplainedFindings()` 折叠展开) + 数据源级发现(不摊派标注)

### ner_panel.js (QA对特征提取面板, 五场景共用)
- `mmNerLookup(v, force)`: 输入防抖300ms→`/api/lex/analyze`(scene参数)
  →词典版即时兜底→神经版替换; `force`跳过同文本短路(初始化触发)
- `srsNerInner(q)`/`srsLexInner(q, lex)`: 渲染(神经实体/词典兜底/
  jieba词性三形态统一); `NER_ENT_COLOR` 21类语义类型配色
- iframe安全: `_LEX`(主页面DB/iframe `window.__lexState`), `_lexScene()`
  (S.cstScene + `window.__lexScene` override)

### 关键交互
- 查询框 `#mmQ`(graph视图)/无(总览) → NER面板 `#nerPanel` 原地刷新
- 校验流程: 点「开始校验」→ 后台任务 → 完成后列表/弹窗数据刷新

## 3. 后端实现 (`backend/`)

### 校验链路 `services/checks.py`
```
start() → _run_bg(后台线程, 文档锁串行)
  → _run_scene_check(): elements加载 + catalog(规则配置树flatten)
    → scene_svc.get_profile('srs').run_checks()   ← 算法模块入口
    → findings_cap截断 + r['ev_texts'](claim核验用)
    → check_explain.explain_finding()×N(四段中文解释)
    → check_explain.analyze_report()(报告级分析)
  → _aggregate_qa(): findings按section锚点归属到QA条目(诚实归属,
    无匹配→doc_issues明确标注) + claim分解附核验说明:
      decompose_claims(question, answer) → claims[{kind,text,attr,
      value,span,verify_note}] (verify_note=逐claim对照ev_texts
      检索: "N项出现/M项未出现"式说明)
  → _persist() 落库(source_checks)
```

### 词法分析 `services/lex_analysis.py`
- `/api/lex/analyze` (app.py): `neural_analyze(text, scene)` 优先,
  失败回退 `analyze_query()`(jieba+域词典)
- 神经模型: `models/ner/unified_ner_v7`(RoBERTa-base, 47标签,
  启动daemon预热线程, 常驻CUDA); 神经无实体→词典兜底
  (`_DICT_TYPE_MAP` 词典词→21类语义类型)
- 场景路由: `_NER_SCENE_MODEL`(预留)/`_NER_DEFAULT_MODEL`

### 解释生成 `services/check_explain.py`
- `explain_finding()`: 规则模板→四段中文(现象/根因/影响/建议+证据)
- `analyze_report()`: 规则分布/章节热点/严重度/建议/术语分布

## 4. 算法依赖 (主仓库 `algorithms/consistency/`)

| 模块 | 作用 |
|------|------|
| `qa_consistency_module` | L0锚点+L1规则+L2裁决集成(verdict三分类) |
| `answer_claims_v2` | Claim分解(五通道: 数值/标识符/枚举/引用/语义) |
| `eval_lib` | test-46/violations-17评测(silver标签) |
| 蒸馏学生 D3 v8 | `models/llm/d3_student_v8`(可选学生通道, refute 9/17) |

## 5. API 清单

| 端点 | 方法 | 作用 |
|------|------|------|
| `/api/lex/analyze` | POST | {text, scene}→tokens+entities(engine=neural/jieba) |
| `/api/check/{doc}` | POST | 启动文档校验(后台任务) |
| `/api/check/status/{id}` | GET | 任务轮询(items/samples/claims/explanations/report_analysis) |
| `/api/activate` | POST | 查询→k-hop召回图谱 |

## 6. 部署与运行

```
8080  静态前端  python tools/dev_static_server.py (no-cache)
8300  Flask后端 DEV_DB=sqlite RD_PLAN_DB_URL=... python -X utf8 app.py
       (启动即预热NER模型; DEV sqlite: backend/srs_dev.db + rd_plan.sqlite)
数据源 elements表(srs_dev.db) ← 16份SRS解析入库
```

## 7. 演进里程碑 (deploy commit 史)

| commit | 里程碑 |
|--------|--------|
| c35a69e | 诚实per-pair归属(修复整源摊派) |
| 7f40237 | 真实POS分析替代硬编码词典 |
| 9cde1b2 | 可解释性: 四段中文解释+报告分析 |
| b0d450a | 统一五场景神经NER上线(v2) |
| 6f029f4 | 五场景面板全量接入(iframe安全/泛化) |
| 2df86aa | claim分解卡片+说明式解释+NER自动触发 |
| bbdf3af | 词典兜底实体语义类型着色(五场景对齐) |

主仓库: 106号(最终性能+可解释输出规范) + M167(v8训练结果)。

## 8. 当前指标 (test-46诚实集 + violations-17)

- 集成主链路: macro-F1 0.8047, refute 4/4(零漏报), 混淆矩阵矛盾列全对
- violations-17: 集成16/17; 蒸馏学生v8 9/17(P=0.69, span忠实9/9)
- Claim分解: claim识别F1 0.79(d3train600)
- NER: 五场景统一(21类实体, 词级span, 神经0.1s/条)
