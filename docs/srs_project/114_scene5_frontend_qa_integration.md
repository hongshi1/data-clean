# 114 场景5 确认集接入原型前端

日期：2026-12-09 | 状态：已接通并验证

## 一、目标

把 112 条用户确认的 GPT 标注 QA 接到原型前端的“一致性校验 / 校验总览”，并让后端单条核验与前端索引保持同源。

## 二、实现

| 环节 | 位置 | 说明 |
|---|---|---|
| 数据集导出 | `tools/kg_export_qa_to_frontend.py` | 112 条 → `data/kg_supervision/qa_dataset_verified_v1.jsonl`；图片复制到 `frontend/images/kg/v4_*`（88 张唯一图） |
| 后端切换 | `claim_verify.py` / `graph_api.py` | 新增 `KG_QA_DATASET` 环境变量；默认仍为原 44 条，测试不受影响 |
| 前端注入 | `tools/kg_inject_qa_frontend.py` | 将 112 条写入 `KG_DEMO.qa_pairs`，顺序与 jsonl 一致；新增 `at` 文本字段供列表展示，`a` 保留 JSON 供校验 |
| 缓存刷新 | `frontend/index.html` | `kg_supervision.js?v=em13` |

## 三、验证

在浏览器中登录原型（`admin`），进入“一致性校验 → 校验总览”：

- 标题显示 **全部安全场景（112 条问答对）**；
- 列表按**九场景轮换**（安全帽→倾倒→防静电服→口罩→睡岗→抽烟→接打电话→通道→定员），不会整屏同一场景；
- 每个场景配置 **5 套问法**轮换使用，例如安全帽：“图中人员是否都规范佩戴了安全帽？”、“画面里有没有人头部未戴安全帽？”等；
- 点击任一条目，详情弹窗左侧显示**对应图片**，右侧显示问题、答案、证据与时间戳；
- 点击“开始校验”后：已校验 **112**、发现问题 **14**、无法判定 **98**、语义矛盾 0、规范告警 14。

同时验证了“特征提取与上下文关联”页：以“安全帽”为中心实体召回 90 条、3 模态，节点显示 `v4_hard_hat_workers1020` 等新图；节点详情中的 bbox 截图经接口放大后为 **320×664**，且已对准人员（原合成范围会出现天空/背景偏移）。

### 视觉 Chunk 生成（88 张新图）

- 用 `yolo11x`（人员）+ `yolo11x-pose`（姿态）+ `best.pt`（安全帽）对 `frontend/images/kg` 全量 128 张图重算 Chunk。
- 结果：**1,467 个人员框、743 个装备框**，写入 `visual_chunks_real.json`（旧资产备份 `.bak_20261209`）。
- 再用 `mask`、`vest`、`smoke`、`phone`、`corridor` 任务模型补标注：**103 条口罩、517 条防护服**观测，以及每图的 `cigarette`、`calling`（手机-头部关联）、`obstacle` 字段（`tools/kg_enrich_chunks_ppe.py`）。
- 后端 `claim_verify` 新增主题核验分支：抽烟/通话/通道在观测到目标时给 support/refute，未检出时保持 NIE。
- 单条核验示例：`qa0`（安全帽）由 NIE 变为 **support**，接地到“人员#7（右下方，置信 89%）”。
- 前端重跑：发现问题 14→11、无法判定 98→96。

剩余“无法判定”的原因分三类：
1. **覆盖未证**：如口罩图 8 人中仅 5 人有口罩观测，全称声明按“覆盖未证”判 NIE（保守正确）。
2. **模型未检出**：抽烟/接打电话/通道占用已有观测字段，但当前模型在这些样本上未检出目标，核验按“未检出≠不存在”保持 NIE。
3. **投诉求解析**：防静电服问题“人员是否穿着防静电服？”仍未解析出客体，返回 `no_object_channel`，需要改投诉求解析器。

注：前端从 8080 静态服务加载时，会先请求相对路径 `/api/activate`（静态服务不支持 POST，返回 501），随后自动回退到 `127.0.0.1:8300`，功能不受影响；生产部署应通过反向代理消除该回退。

## 四、复现

```bash
python tools/kg_export_qa_to_frontend.py
python tools/kg_inject_qa_frontend.py
# 启动后端（示例）
set DEV_DB=sqlite
set KG_QA_DATASET=deploy\nkuDataProject\data\kg_supervision\qa_dataset_verified_v1.jsonl
python -X utf8 app.py
# 前端静态服务
python -m http.server 8080 --directory deploy/nkuDataProject/frontend
```

## 五、回归

用确认集重跑 10 类困难负样本注入，**10/10 全部被捕获**（术语、极性、时序、字段、任务名、定员格式、时间戳、越界、数量、跨样本）。

## 六、下一步

1. 为 88 张新图生成视觉 Chunk 观测，降低“无法判定”比例。
2. 把 `cross_check=disagree` 的 10 条接入前端“待复核”标记。
3. 将 `KG_QA_DATASET` 写入启动脚本，避免手工设置。
