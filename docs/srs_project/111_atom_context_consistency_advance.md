# 111 上下文关联与一致性校验：原子化通道补齐与作用域可信化

日期：2026-12-08 | 状态：代码+数据已落地 | 位置：`algorithms/context_linking/atomizer.py`

## 一、问题

1. 文档 79 记录的表格原子化通道（`atomize_tables/atomize_cell`）在当前代码中**丢失**，`tools/build_table_atoms.py` 导入即失败，表格证据无法进入一致性校验。
2. 文本通道 `binding_status` 恒为 `unbound`，作用域线索不可追溯；且序号（②）、参数复合词（"显示"）、泛动词（"支持"）会被当作作用域，制造假阳性。
3. 参数词典仅 11 个参数（`knowledge/srs_kb.json`），硬件类参数（内存/存储/显存/加载时间等）全部漏检：11,377 条带数值 claim 只有 228 条被原子化（2.0%）。
4. 同作用域"冲突"只给出单一 decision，未区分**可同时满足的取值不一致**与**逻辑互斥矛盾**。

## 二、改动

| # | 改动 | 位置 |
|---|---|---|
| 1 | 恢复表格双通道原子化：通道1 表头列、通道2 格内"标签：值"段；作用域按行头结构化绑定 | `atomizer.py::atomize_tables / atomize_cell` |
| 2 | 作用域绑定状态可追溯：`table_row / lexical / unbound` | `atomizer.py::_scope_binding` |
| 3 | 作用域可信性过滤：编号符号与泛化词降为 unbound | `atomizer.py::_meaningful_scope` |
| 4 | 新增关系三分类 `relation`：`same_value / value_diff_compatible / contradictory`（另含 scope_diff/scope_unknown/unit_mismatch），`decision` 保持兼容 | `atomizer.py::compare_atoms / _feasible` |
| 5 | 参数表面扩展词表：+15 参数（内存/显存/存储/屏幕尺寸/重量/功耗/工作温度/待机/电池/加载时间/并发/MTBF/MTTR/传输距离/接口数量） | `knowledge/param_surface_ext_v1.json`（加载时合并） |
| 6 | 产物输出 relation 与绑定状态 | `tools/build_atom_conflict_candidates.py`、`tools/build_table_atoms.py` |

## 三、前后对比（同一语料 16 份 SRS，11,869 claims / 1,207 表）

| 指标 | 改动前 | 改动后 |
|---|---:|---:|
| 文本原子数 | 292 | **721** |
| 原子/百claim | 2.5 | **6.1** |
| 参数表面数 | 18（11 参数） | **50（26 参数）** |
| 表格原子数 | 281（通道已断） | **672（通道恢复）** |
| 同作用域候选（文本） | 12（含序号假阳性） | **8（全部可核验）** |
| 同作用域候选（表格） | — | **6** |
| 表源独有冲突键 | — | **51** |
| 关系分布（文本） | 无 | same_value 336 / value_diff_compatible 8 / scope_diff 1676 / scope_unknown 882 / unit_mismatch 767 |

## 四、强候选（14 对，两通道互证）

### doc02：用户响应时间

- 1.8.2 / 1.8.3：用户响应时间 **≥3 秒**
- 1.8.5.1.1 / 1.8.5.2：用户响应时间 **≥5 秒**
- 关系：`value_diff_compatible`（可同时满足，但同一需求出现两个口径，需统一）

### doc10：设备配置表（3.9.1 vs 3.10.1）

| 设备 | 参数 | 3.9.1 | 3.10.1 |
|---|---|---|---|
| 便携式计算机（国产化） | 主频 | ≥2.2Hz | ≥2.5Hz |
| 便携式计算机（国产化） | 存储 | ≥512GB | ≥500GB |
| 轻量化服务器 | 内存 | ≥16GB | ≥8GB |
| 便携式服务器 | 分辨率 | ≥1280 | ≥1600 |
| 便携式服务器 | 存储 | ≥500GB | ≥1TB |
| 便携式计算机 | 存储 | ≥500GB | ≥512GB |

表格通道与文本通道对 6 条 doc10 候选完全重叠，说明结论不依赖单一路径。

## 五、结论

1. **16 份真实 SRS 在当前参数范围内没有数值型逻辑矛盾**（`contradictory = 0`）：同一作用域的值差异全部可同时满足。
2. 真实存在的是**同一参数多处取值不一致**（doc02 响应时间、doc10 六处设备配置），属于"语义层一致性缺陷"，不是"逻辑不可满足"。
3. 这一区分直接影响报告口径：不能把"≥3s vs ≥5s"报成"矛盾/refute"，应报"取值不一致，建议统一"。

## 六、限制

1. 文本通道作用域仍是词法启发式；表格通道的行头绑定更可靠。
2. 原子覆盖率 6.1/百claim，仍有大量数值未被识别（编号、流程标签、非参数数值占多数）。
3. 单位族未覆盖瓦特/千克/摄氏度等，相关比较会落到 `unit_mismatch`。
4. 结论基于当前参数词典；扩展词表后需重新人工抽查。

## 七、复现

```bash
python tools/build_atom_conflict_candidates.py   # 文本通道
python tools/build_table_atoms.py                 # 表格通道
python -m pytest tests/test_atomizer.py -q
```

产物：`data/gjb_438c/atom_candidates_v1/{atoms,candidates,table_atoms,table_candidates}.jsonl` 与两份 summary。
