# 117 场景五一致性校验原理与性能

日期：2026-12-09。基于集成容器（backend 8310 / frontend 8081）实测。

## 一、场景五一致性校验是怎么做的

**不是 NLI 模型做主判定。** 主链路是确定性的“声明—观测”核验：

```text
QA(question, answer, evidence, image)
  → 时序门（睡岗/通话时长等 → NIE）
  → answer 门（answer=2 或非 0/1 → NIE）
  → 声明分解（decompose_claim）
  → 图内接地（按 image 找 visual chunks：人员/PPE/姿态/cigarette/calling/obstacle）
  → per-fact 规则/通道校验（PPE 佩戴、姿态、主题存在性、计数、标识符…）
  → 聚合（任一 refute → refute；全 support → support；否则 NIE）
```

对应代码：`backend/scenarios/kg_supervision/claim_verify.py`。

**NLI 的角色**：`nli_residual.py` 是可选“复核候选”通道。仅对适合的歧义类 NIE 调用，输出 `candidate_verdict`，**不覆盖规则层最终结论**；常规请求命中磁盘缓存 `nli_cache.json`。集成容器的轻量镜像未装 torch，NLI 端点不可用/直接报错，主链路不受影响。

因此：
- 场景五主判定 = 规则 + 视觉观测通道；
- NLI = 场景一 CascadeVerify 的残差通道，场景五仅作为可选意见。

## 二、耗时（性能）实测

环境：`docker compose` 集成容器，SQLite，fast 档（无 NLI），RTX 4060 宿主。

### 2.1 单条核验 `/api/kg_supervision/verify_qa`

112 条逐条请求：

| 指标 | 数值 |
|---|---:|
| 样本数 | 112 |
| 均值 | **7.5 ms** |
| P50 | **2.0 ms** |
| P95 | **24.4 ms** |
| 最大 | 125 ms |
| 112 条总耗时 | 0.85 s |

首条请求包含缓存/模块预热，最大 125ms；稳定后中位数 2ms。

### 2.2 批量校验 `/api/kg_supervision/analyze`（前端“开始校验”）

| 指标 | 数值 |
|---|---:|
| 记录数 | 112 |
| 总耗时 | **37.3 ms** |
| 单条均摊 | **0.3 ms** |

说明：`analyze` 跑 17 项规则检测（语法/语义/逻辑 + 声明核验），比单条 claim 核验更全，但仍是毫秒级。

### 2.3 可选 NLI 候选（未启用）

宿主 GPU，模型 `Erlangshen-Roberta-330M-NLI`：

| 场景 | 耗时 |
|---|---:|
| 冷启动（加载模型 + 首条推理） | **9.55 s** |
| 热推理（第 2 条） | 55 ms |
| 热推理（第 3 条） | 15 ms |

结论：NLI 一旦启用，冷启动 ~10s、热推理几十毫秒；当前场景五主链路不依赖它。

## 三、镜像体积

当前集成环境：

| 镜像 | 大小 |
|---|---:|
| `srs-scene1-scene5-backend:latest`（场景一+场景五共用后端） | **452 MB** |
| `nginx:1.27-alpine`（前端） | **74.5 MB** |
| **合计** | **526.5 MB** |

说明：
- 模型（BGE/NLI/NER，约 63GB）与数据（QA/Chunk/图片）通过 volume 挂载，**不计入镜像**。
- 可选 GPU 算法镜像 `srs-verify:1.0` 未构建；需要时 `--profile gpu` 单独构建。
- 场景一生产档（DM8 + `consist`）未构建，使用原 `docker-compose.yml`。

## 四、当前启动状态

```text
srs-kg-backend    Up (healthy)   8310 -> 8300
srs-kg-frontend   Up             8081 -> 80
```

- 前端：`http://127.0.0.1:8081/index.html`（admin / nankai-srs-2026）
- 后端：`http://127.0.0.1:8310/api/health`

启动命令：

```bash
cd deploy/nkuDataProject
docker compose -f docker-compose.integrated.yml up -d --build
```

如需默认端口（8300/8080），先停掉本机占用进程，或改 `BACKEND_PORT` / `FRONTEND_PORT`。

## 五、复现

```bash
python tools/kg_bench_verify.py --base http://127.0.0.1:8310
```

产物：`temp/scene5_latency.json`。
