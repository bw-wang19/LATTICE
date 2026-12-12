# 合成阈值对照 · 科研记录

## 合成阈值对照 · `40eb55ea74ae`

2026-12-12T11:52:27+00:00 · completed

验证集选定阈值 0.8，相比基线 0.5，测试集误报减少 2 个，漏检增加 1 个，召回率从 100% 降至 75%。

### 证据

- validation 共 8 条，阳性和阴性各 4 条，两档召回率均为 75%，误报分别为 2 个和 0 个。
- test 共 8 条，阳性和阴性各 4 条，阈值 0.5 真阳性 4、误报 3、漏检 0，召回率 100%。
- test 阈值 0.8 真阳性 3、误报 1、漏检 1，召回率 75%。
- 独立计数与 JSON 格式校验通过，重复运行结果完全一致，原始数据 SHA-256 未变。

### 产物

- `outputs/40eb55ea74ae/evaluate.py`
- `outputs/40eb55ea74ae/metrics.json`
- `scores.csv`

### 复现

```sh
run_dir=$(mktemp -d) && python3 outputs/40eb55ea74ae/evaluate.py --output "$run_dir/metrics.json" && cmp outputs/40eb55ea74ae/metrics.json "$run_dir/metrics.json"
```
