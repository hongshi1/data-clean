# 115 场景一 + 场景五 Docker Compose 集成部署

日期：2026-12-09 | 文件：`deploy/nkuDataProject/docker-compose.integrated.yml`

## 一、目标

用一个 compose 同时管理：

- **场景一**：SRS 一致性校验（Flask 路由 + SQLite 演示库 + 可选 BGE/NLI 模型）
- **场景五**：科研生产现场智能监管（同一 Flask 应用内的 kg_supervision 路由 + QA 数据集 + 视觉 Chunk + 图片）
- **前端**：nginx 托管 `frontend/`，`/api` 反代到后端
- **可选 GPU 算法服务**：`--profile gpu` 启动 `srs_verify` 独立容器

## 二、服务与挂载

| 服务 | 镜像/构建 | 端口 | 作用 |
|---|---|---|---|
| `backend` | `backend/Dockerfile.integrated`（python:3.12-slim + Flask/SQLAlchemy/Pillow） | 8300 | 同时注册场景一与场景五路由；SQLite 档 |
| `frontend` | `nginx:1.27-alpine` | 8080 | 静态页面 + `/api` 反代 |
| `algo`（可选） | `srs_verify_package` | 8400 | 场景一 GPU 算法服务 |

只读挂载：

| 宿主 | 容器 | 用途 |
|---|---|---|
| `deploy/nkuDataProject/data` | `/app/data` | 场景五 `qa_dataset_verified_v1.jsonl`、`visual_chunks_real.json` |
| `deploy/nkuDataProject/frontend` | `/app/frontend` | 场景五裁剪接口读取 `images/kg`；nginx 同目录托管 |
| `deploy/nkuDataProject/models` | `/models` | 场景一 BGE/NLI（缺失时词法/fast 降级） |
| `deploy/nkuDataProject/backend/srs_dev.db` | `/app/backend/srs_dev.db` | 场景一演示库（可读写挂载） |

## 三、启动

```bash
cd deploy/nkuDataProject
cp .env.integrated.example .env.integrated   # 可选：改端口/模型路径
docker compose -f docker-compose.integrated.yml --env-file .env.integrated up -d --build
```

默认端口：前端 `8080`、后端 `8300`；可用 `BACKEND_PORT` / `FRONTEND_PORT` 覆盖。

## 四、与原有场景一 compose 的关系

- `docker-compose.yml`：场景一生产档（DM8 + `consist` + 可选 GPU `algo`），保留不变。
- `docker-compose.integrated.yml`：场景一 + 场景五的开发/演示档，SQLite 自包含，不依赖 DM8。
- 场景五数据与 Chunk 通过 `KG_QA_DATASET` / `KG_VISUAL_CHUNKS` 环境变量注入，路径可在 `.env.integrated` 覆盖。

## 五、验证（本机实测）

```bash
docker compose -f docker-compose.integrated.yml ps
```

| 容器 | 状态 | 端口 |
|---|---|---|
| `srs-kg-backend` | Up (healthy) | 8310→8300 |
| `srs-kg-frontend` | Up | 8081→80 |

接口与页面：

- `GET /api/health` → `{"ok":true,"data":{"alive":true,"db":"sqlite"}}`
- `POST /api/kg_supervision/verify_qa {"qa_id":0}` → `verdict=support`，接地“人员#7（横纬89%处）”
- 前端 `http://127.0.0.1:8081/index.html` → 200；场景一“数据接入”页正常加载
- 场景五“校验总览” → 112 条；“开始校验”后：已校验 112、发现问题 11、无法判定 96

说明：本机 8300/8080 已被开发进程占用，测试使用 `BACKEND_PORT=8310 FRONTEND_PORT=8081`；默认值仍为 8300/8080。

## 六、注意

1. 模型与数据**不进镜像**，全部只读挂载；镜像可跨机器复用。
2. 场景五运行时不需要 YOLO 权重（Chunk 已离线生成）；重算 Chunk 用 `tools/kg_build_real_chunks.py`。
3. 场景一需要 NLI/BGE 时，使用带 `WITH_MODELS=1` 的镜像或 `algo` GPU 档；本集成档默认 fast/词法降级。
4. 容器内按 `data_clean/deploy/nkuDataProject/backend` 层级放置代码，满足 `activate_compat/lex_analysis/nli_residual` 的 `parents[3..5]` 路径假设。
5. 场景一生产档（DM8）仍使用原 `docker-compose.yml`；本文件是场景一+场景五的开发/演示档。
