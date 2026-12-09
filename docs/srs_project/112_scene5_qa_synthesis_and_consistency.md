# 112 场景5 QA 合成与一致性校验通道

日期：2026-12-08 | 状态：可运行 | 代码：`tools/kg_synthesize_scene5_qa.py`、`algorithms/consistency/scene5_qa_checks.py`

## 一、输入与规范

合作方材料包 `场景5(1).rar` 已导入 `scenario5/data/partner_20261208/`（2 份指导文档 + 4 张现场图）。规范提取为 `knowledge/scene5_qa_spec.json`：九场景、三态口径、四标准字段、通用 8 条与分场景校验条目。

## 二、QA 合成

`tools/kg_synthesize_scene5_qa.py`：

- 答案来自 `scenario5/cv_stack/task_model_channel.py` 的真实检测；
- 证据不足一律 answer=2，不猜测；
- 时间戳 EXIF 优先，缺失时用 Florence-2 OCR 读取画面烧录时间；
- 输出严格四字段 `{task, answer, evidence, timestamp}`，另附 `meta` 记录检测溯源（不进入标准输出）。

首轮：112 条（7 任务数据集各 12 张 + 合作方 4 张），answer 分布 0:14 / 1:52 / 2:46。

## 三、一致性校验

`algorithms/consistency/scene5_qa_checks.py`（纯函数）：

- G1 任务枚举 / G2 字段集合 / G3 三态 / G4 证据完整性
- G5 时间戳 / G6 术语 / G7 时序表述 / G8 指令边界
- G9 结论-证据极性 + 分场景证据要素
- G10 结论-检测记录一致（溯源）
- G11 数量指标一致
- X1 同图同任务跨样本一致

首轮 112 条共 1,120 项检查，0 失败；10 类困难负样本 10/10 全部捕获。

## 四、产物

- `scenario5/data/scene5_qa_v1/qa_synth_v1.jsonl`
- `scenario5/data/scene5_qa_v1/negatives_v1.jsonl`
- `scenario5/data/scene5_qa_v1/findings_v1.jsonl`
- `scenario5/data/scene5_qa_v1/summary_v1.json`
- 测试：`tests/test_scene5_qa_checks.py`（9 项）

## 五、限制

防静电服无专用模型（输出 2）；通道占用为街道障碍物代理，存在域差；答案用于流程验证，不替代人工金标准。详见 `横向/场景5_QA合成与一致性校验_运行报告.md`。
