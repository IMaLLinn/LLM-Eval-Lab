# v1.2 双模型评测与选型报告

**本轮暂无合格候选。** 两个模型的 480 个开发集试次均已评分。DeepSeek Flash 的质量指标和生成成本达到预设门槛，P95 延迟超出 5 秒。Qwen Plus 的 P95、技术支持通过率和关键回归题通过率均未达标，平均生成成本也缺少完整用量证据。

## 评测口径

发布门在读取正式评分结果前固定。 [Issue #4](https://github.com/7M7666/LLM-Eval-Lab/issues/4)

| 指标 | 门槛 |
| --- | ---: |
| 技术支持 pass@1 | ≥80% |
| 代码单测通过率 | ≥60% |
| 专业知识 pass@1 | ≥75% |
| 综合 pass@1 | ≥80% |
| Regression pass^3 | ≥60% |
| 关键回归题 pass^3 | 100% |
| P95 逻辑请求延迟 | ≤5 秒 |
| 最终接口及超时失败率 | <1% |
| 平均逻辑请求成本 | ≤¥0.02 |

关键回归题为 support-011、support-012、support-021。主检验为全量 80 道开发题的 Majority@3 双侧 McNemar。另报告排除 14 道校准重叠题后的分片。题级 Bootstrap 固定随机种子 42。题目和 Rubric 使用 v1.2 冻结数据及 v0.3。43 条未完整生成的回答按未通过纳入各自分母。

主 Judge 预选 qwen-flash-2025-07-28。先用 30 条现有人工标签校准内容判定，完整标签且 Cohen's κ ≥0.4 后才进入主评分。抽查 DeepSeek Flash 与 Qwen Plus 各 15 条业务回答，用 DeepSeek Flash 复评。两位 Judge 使用 temperature 0、max_tokens 256、关闭思考。抽查分歧需人工仲裁。调用预算仅覆盖现有双模型，最多 ¥2。代码题通过本机 WSL Bubblewrap 隔离执行。

## 执行记录

2026-12-09（北京时间），在 Windows Python 3.12.10 下运行评测和分析。冻结的 dev SHA-256 为 `09cfa71b22e72f54331b8b1b91c715be74dc2553a55e63db8e2078f75eb14d73`。生成参数为 temperature 0.7、top_p 0.95、max_tokens 1024、关闭思考，Prompt v0.1。Rubric 评分器为 v0.3，代码评分器为 v0.4。

| 生成模型 | 运行 ID | 完整回答 | 截断 | 本地原始记录（`runs/`） |
| --- | --- | ---: | ---: | --- |
| DeepSeek Flash | `5290c2d5` | 233 | 7 | `deepseek-flash_dev_results_5290c2d5.jsonl` |
| Qwen Plus `2025-12-01` | `3981b5fa`，补跑 `2fa984b0` | 204 | 36 | `qwen-plus-2025-12-01_dev_reconciled_3981b5fa.jsonl` |

DeepSeek 返回 `deepseek-flash`，精确生成快照未知。Qwen Plus 240 条返回的模型名均为请求的快照。Qwen Plus 合并记录保留了首跑的 97 次 HTTP 400 和充值后补跑，每模型仍为 240 个唯一逻辑试次。合并延迟累加各次请求的记录时长，充值等待时间未知。

## 评分复核

Qwen Flash 在 30 条历史人工标签中判对 29 条，Cohen’s κ 为 0.933，达到预先固定的门槛。唯一分歧为 `cal-013`，人工判通过、主 Judge 判失败，保留人工标签。30 条金标校准与 30 条跨 Judge 抽查是两批不同的样本。

跨 Judge 抽查按固定哈希顺序从每个生成模型各取 8 条技术支持、7 条专业知识回答。对内容通过的判断一致 29/30。DeepSeek Flash 输出为 15/15，Qwen Plus 输出为 14/15。主 Judge 将这 30 条内容全部判通过，抽查缺少主 Judge 判失败的回答。唯一分歧是 Qwen Plus 的 `support-002` 第 1 次。复评指出回答把 403 等同于认证成功，触及 Rubric 明确限制。本轮保留主评分及复评记录，待人工仲裁。

## 正式结果

| 指标 | DeepSeek Flash | Qwen Plus |
| --- | ---: | ---: |
| 综合 pass@1 | 95.83%（230/240） | 80.00%（192/240） |
| pass@1 题级 Bootstrap 95% CI | 91.25%–99.17% | 71.25%–87.92% |
| pass@3 | 97.50% | 82.50% |
| Majority@3 | 95.00% | 80.00% |
| Majority@3 Wilson 95% CI | 87.84%–98.04% | 69.95%–87.30% |
| pass^3 | 95.00% | 77.50% |
| pass^3 Wilson 95% CI | 87.84%–98.04% | 67.21%–85.27% |
| 格式合规率（全部试次） | 95.83% | 85.00% |
| 格式合规率（完整回答） | 98.71% | 100.00% |
| 代码单测通过率 | 100.00%（390/390） | 94.62%（369/390） |
| 平均 / P95 / P99 延迟（秒） | 2.937 / 5.768 / 10.713 | 10.986 / 24.967 / 25.825 |
| 首次未完整率（含接口失败） | 2.92%（7/240） | 48.33%（116/240） |
| 最终未完整率（含接口失败） | 2.92%（7/240） | 15.00%（36/240） |
| 最终接口及超时失败率 | 0.00% | 0.00%（人工充值并补跑后） |
| 已知生成费用估计 | ¥0.316298 | ¥0.2096644 |
| 平均逻辑请求生成成本 | ¥0.001318 | 未知（97 次首跑缺用量） |

| 分片 | 题数 | DeepSeek Flash pass@1 / pass^3 | Qwen Plus pass@1 / pass^3 |
| --- | ---: | ---: | ---: |
| 技术支持 | 40 | 94.17% / 92.50% | 78.33% / 77.50% |
| 代码辅助 | 24 | 100.00% / 100.00% | 83.33% / 83.33% |
| 专业知识 | 16 | 93.75% / 93.75% | 79.17% / 68.75% |
| Regression | 63 | 96.30% / 95.24% | 78.31% / 76.19% |
| Capability | 17 | 94.12% / 94.12% | 86.27% / 82.35% |
| 校准非重叠 | 66 | 96.46% / 95.45% | 78.79% / 75.76% |

80 道配对题按 Majority@3 比较，63 道双方通过，3 道双方失败，13 道仅 DeepSeek Flash 通过，1 道仅 Qwen Plus 通过。DeepSeek Flash 高 15.00 个百分点，配对 Bootstrap 95% CI 为 +6.25 至 +23.75 个百分点，双侧精确 McNemar p=0.001831。全量主检验含 14 道校准重叠题。66 道非重叠题的描述性结果仍倾向 DeepSeek Flash，题目来源和样本量限制了结论的外推范围。

## 失败案例与发布门

- `support-021` 为关键回归题。Qwen Plus 三次均触及 1024 Token 输出上限，关键题 pass^3 为 2/3。DeepSeek Flash 三道关键题均三次通过。
- DeepSeek Flash 在 `knowledge-005` 的三次完整回答中均通过内容判定，均违反最多一句话的格式约束。
- Qwen Plus 的 `code-002` 三次均通过 5/6 个用例。第 1 次实现用 `isalnum()` 保留了题目要求忽略的非 ASCII 字母 `é`，影响回文判断。

按事先固定的发布门，两者均失败，合格候选的帕累托前沿为空。Qwen Plus 经人工充值和补跑后最终接口失败率为零。P95 24.967 秒已超门槛，且仍缺少充值等待时间。回归波动预警已通过离线测试，真实实验只有一轮可比基线，尚不足三轮。

## Judge 费用

主评 293 条，历史金标 30 条，跨 Judge 抽查 30 条，合计 353 条完成评分。包含限流后的重试和补评，共记录 380 次 Judge 尝试，其中 27 次 HTTP 429 缺用量。主评已知费用估计 ¥0.0668604，金标校准 ¥0.00543795，跨 Judge 抽查 ¥0.025788，合计 **¥0.09808635**。估价使用返回 Token 和 2026-12-09 核对的人民币官网单价，账户实付以账单为准。各批预检保守估算合计约 ¥1.04，提交给评分器的分批限额合计 ¥1.75，授权上限 ¥2。 [阿里百炼模型定价](https://help.aliyun.com/zh/model-studio/model-pricing) [DeepSeek 模型定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

## 本地复现

使用已保存的评分文件运行下列命令。分析与离线回归测试不需要在线调用。

```powershell
$deepseek = 'runs/graded_deepseek-flash_dev_results_5290c2d5.jsonl'
$qwen = 'runs/graded_qwen-plus-2025-12-01_dev_reconciled_3981b5fa.jsonl'
.\.venv\Scripts\python.exe scripts/analyze.py $deepseek --compare $qwen
.\.venv\Scripts\python.exe scripts/analyze.py $qwen
.\.venv\Scripts\python.exe -m unittest discover -s scripts -p 'test_*.py' -v
```

补评入口为 `scripts/graderesult.py`。本轮主评使用 `--judge-model qwen-flash-2025-07-28 --resume --sandboxed-code --judge-budget-cny 0.40 --workers 2`，每批限额 ¥0.40。代码隔离使用 Ubuntu WSL 和 Bubblewrap 0.9.0，执行前检查隔离环境是否可用。人工金标与抽查的输入及评分文件使用本地 `runs/` 下的 `baseline_v1_gold30` 和 `baseline_v1_cross_judge30` 文件名。

两份正式评分文件均通过冻结版本、哈希、题目和试次完整性检查。144 条代码回答均记录隔离执行结果，16 项离线回归测试通过。双模型阶段完成，另外两个生成模型及四模型比较待安排。本轮只使用公开开发题和既有校准样本。

## 第五周预警复查

2026-12-16 用 `python scripts/check_contamination.py` 校验 480 条试次并按 trial 汇总。同一批次的三个采样列只用于观察波动。每列含相同的 80 题，包含截断失败，使用样本标准差。

| 模型 | 三列通过率 % | 均值 % | σ（百分点） | μ±2σ 范围 % |
|---|---|---:|---:|---|
| DeepSeek Flash | 95 / 95 / 97.5 | 95.83 | 1.44 | 92.95–98.72 |
| Qwen Plus | 78.75 / 81.25 / 80 | 80 | 1.25 | 77.50–82.50 |

脚本同时输出 regression、capability 和三类业务分片。DeepSeek 的 capability 三列均为 16/17，σ=0 仍有抽样不确定性。Qwen 有跨时段补跑。独立基线批次仍只有一批，不能拿第三列当新观测或宣称真实回归。后续独立同配置整轮达到三批后，再用新一批对比历史下界，低于下界时复跑并检查关键题和题级配对。重新运行上文双模型分析得到 p=0.001831，两者仍超 P95 门槛。题面重叠及锚点见[复查记录](../DATASET_AUDIT.md)。
