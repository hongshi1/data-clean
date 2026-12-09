# 116 代码改动整理与 PR 拆分建议

日期：2026-12-09。覆盖本轮场景一/场景五算法、前端、数据与 Docker 改动。远端 PR 列表暂时无法查询：本机没有 `gh` CLI，GitHub API 未认证请求被限流（403），`nkuDataProject` 仓库 API 返回 404（可能为私有库，需要登录）。

## 一、仓库与分支

| 仓库 | 远端 | 当前分支 |
|---|---|---|
| `data-clean`（主仓库） | `git@github.com:hongshi1/data-clean.git` | `cleanup-restructure` |
| `deploy/nkuDataProject`（子模块） | `https://github.com/hongshi1/nkuDataProject.git` | `main` |

建议：子模块 PR 先合，再更新主仓库的子模块指针，避免指针指向未合并提交。

## 二、已有分支/PR 现状（子模块）

远端已存在多个功能分支，属于已完成或在做的功能，**不要重复实现**：

| 远端分支 | 内容 | 与本轮关系 |
|---|---|---|
| `origin/feature/cst-parse-feature-extract` | 一致性校验结构化解析与特征提取改造 | 与本轮 PR-1 相邻，需对齐/rebase，避免重复 |
| `origin/feature/engine-maint-context-graph` | 场景四上下文关联与跨源选型 | 已实现，跳过 |
| `origin/feat/quality-defect-mock` | 场景三一致性结果接入 | 已实现，跳过 |
| `origin/scene2/rd-plan-integration` | 场景二一致性校验与上下文关联 | 已实现，跳过 |
| `origin/Scene3_ysj` | 场景三追溯与 QA 总览 | 已实现，跳过 |
| `origin/zwx-dev` | 场景四 Mock 校验服务 | 已实现，跳过 |

本地 `pr-2` 分支与 `main` 的差异是“221 行新增、17 万行删除”，疑似废弃/WIP 分支，不建议作为本轮 PR 基线。

建议：本轮 PR 以 `main` 为基线；PR-1 若与 `feature/cst-parse-feature-extract` 冲突，先 rebase 到该分支再提。

## 三、建议拆成 5 个 PR

### PR-1（主仓库）上下文关联与原子通道增强

**改了什么**
- 恢复表格双通道原子化（表头列 + 格内“标签：值”段），作用域按行头绑定。
- 作用域绑定来源可追溯（table_row / lexical / unbound），过滤序号与泛化词。
- 新增关系三分类：same_value / value_diff_compatible / contradictory。
- 参数表面扩展 15 项（内存、存储、显存、加载时间等）。

**文件**
- `algorithms/context_linking/atomizer.py`
- `srs_verify_package/srs_verify/context/atomizer.py`（同步）
- `tests/test_atomizer.py`
- `tools/build_atom_conflict_candidates.py`
- `tools/build_table_atoms.py`
- `knowledge/param_surface_ext_v1.json`（新增）
- `data/gjb_438c/atom_candidates_v1/*`（重生成产物，可按需入 LFS/制品库）

**验证**
```bash
python -m pytest tests/test_atomizer.py -q
python tools/build_atom_conflict_candidates.py
python tools/build_table_atoms.py
```

**结果**：文本原子 292→721，表格原子 672；14 对同设备取值不一致（doc02 响应时间、doc10 设备配置）。

### PR-2（主仓库）场景五 QA 合成与一致性校验工具链

**文件**
- `algorithms/consistency/scene5_qa_checks.py`（新增）
- `tests/test_scene5_qa_checks.py`（新增）
- `tools/kg_synthesize_scene5_qa.py`、`kg_synthesize_scene5_qa_vision.py`
- `tools/kg_check_scene5_qa.py`、`kg_mutate_scene5_qa.py`
- `tools/kg_crosscheck_scene5_qa.py`、`kg_finalize_scene5_qa.py`
- `tools/kg_export_qa_to_frontend.py`、`kg_inject_qa_frontend.py`
- `tools/kg_prepare_task_datasets.py`、`kg_train_task_models.py`
- `tools/kg_scene_dataset_summary.py`、`kg_download_shel5k.py`
- `tools/kg_build_corridor_negatives.py`、`kg_enrich_chunks_ppe.py`
- `scenario5/cv_stack/task_model_channel.py`、`phone_call_gate.py`
- `tests/test_task_model_channel.py`、`tests/test_phone_call_gate.py`
- `knowledge/scene5_qa_spec.json`

**验证**
```bash
python -m pytest tests/test_scene5_qa_checks.py tests/test_task_model_channel.py \
  tests/test_phone_call_gate.py -q
python tools/kg_mutate_scene5_qa.py --input <confirmed.jsonl> --out <neg.jsonl>
```

**口径**：规则/视觉两路合成，11 类校验 + 跨样本；10 类困难负样本 10/10 捕获。

### PR-3（子模块）场景五前端与后端接入

**文件**
- `backend/app.py`（`KG_FRONTEND_DIR`、裁剪放大）
- `backend/scenarios/kg_supervision/claim_verify.py`（`KG_VISUAL_CHUNKS`、主题核验分支、防静电上装映射）
- `backend/scenarios/kg_supervision/graph_api.py`（`KG_QA_DATASET`）
- `frontend/index.html`（缓存版本）
- `frontend/js/consist/kg_supervision.js`（QA 列表、详情布局、结论摘要）
- `frontend/js/consist/srs.js`（详情布局：问题/答案/结论 + 折叠技术细节）
- `data/kg_supervision/qa_dataset_verified_v1.jsonl`（112 条）
- `data/kg_supervision/visual_chunks_real.json`（128 图 Chunk）
- `frontend/images/kg/v4_*`（88 张，建议 LFS）

**验证**
```bash
# 容器内
curl http://127.0.0.1:8300/api/health
curl -X POST http://127.0.0.1:8300/api/kg_supervision/verify_qa \
  -H "Content-Type: application/json" -d '{"qa_id":0}'
```
预期 `qa0` 为 `support`；前端场景五 112 条、场景一 103 条。

### PR-4（子模块）Docker Compose 集成

**文件**
- `docker-compose.integrated.yml`（新增；backend + frontend + 可选 GPU algo）
- `backend/Dockerfile.integrated`（新增）
- `backend/.dockerignore`（新增）
- `.env.integrated.example`（新增）
- `docs/srs_project/115_docker_integrated_scene1_scene5.md`

**验证**
```bash
docker compose -f docker-compose.integrated.yml up -d --build
docker compose -f docker-compose.integrated.yml ps   # backend healthy
```

### PR-5（主仓库 + 子模块）场景一 QA 扩充

**改了什么**：把官方 91 条 frozen QA（doc04）与 142 条 crossdoc QA（doc05/06/07/08/10）导入原型 `qa_pairs`，场景一从 12 条扩到 **245 条**，覆盖 doc01/02/04/05/06/07/08/10。

**文件**
- `tools/srs_import_qa_pairs.py`（新增，主仓库）
- `deploy/nkuDataProject/backend/srs_dev.db`（数据变更；该文件可能被 .gitignore 忽略，PR 中以工具+说明为准）

**验证**
```bash
docker compose stop backend
python tools/srs_import_qa_pairs.py --limit 91          # doc04
python tools/srs_import_qa_pairs.py --crossdoc --limit 30  # doc05/06/07/08/10
docker compose start backend
curl http://127.0.0.1:8300/api/qa   # total=245
```

## 四、不建议纳入代码 PR

| 内容 | 原因 |
|---|---|
| `data/agent_checks/chk-*`（89 个未跟踪目录） | 测试/审计临时产物 |
| `data/kg_supervision/*.bak*`、`visual_chunks_real.yolo11s.bak.json` | 本地备份 |
| `scenario5/models/*.pt`、`scenario5/data/*`（1721 张图） | 大资产，建议制品库/LFS 单独管理 |
| `models/` 下模型 | 运行时挂载，不入库 |
| `backend/scenarios/kg_supervision/{detectors,engine,nli_residual}.py`、`nli_cache.json` | 本轮未改，属既有改动，单独确认后再提 |

## 五、已实现、无需重复做的功能

从近期提交看，以下已经完成，新 PR 不要重复实现：

- SRS 统一核验封装 / CLI / 模型清单（M170）
- NLI 级联与结构通道（M170）
- NER 词典兜底与实体着色（M166）
- 场景三排版、NER 自动触发、说明式解释（M166）
- 场景五原有 23 条核验规则、claim/evidence 管线

本轮只做增量：原子通道、QA 合成/校验工具、Chunk 与主题通道、前端详情、Docker、场景一 QA 扩充。

## 六、远端 PR 查询建议

本机无 `gh`，且未认证 API 被限流。需要时：

```bash
# 安装并登录后
gh auth login
gh pr list --repo hongshi1/data-clean
gh pr list --repo hongshi1/nkuDataProject
```

若 `nkuDataProject` 为私有库，必须先登录对应账号；否则 API 会返回 404。

已确认的远端分支见第二节；其中 `feature/cst-parse-feature-extract` 与“特征提取”最接近，提 PR 前先看它是否已覆盖相关改动。
