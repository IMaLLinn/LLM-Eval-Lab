# LLM-Eval-Lab

大模型与 Agent 评测仓库，模拟一个小团队做模型选型和版本回归检查：覆盖技术支持、代码辅助、专业知识三类单轮任务，以及基于 τ²-bench 的多轮工具调用任务。

仓库包含冻结题库、评测与诊断脚本、离线单测和实验报告；原始运行记录、API 密钥和 20 道私有留出题仅保存在本地。

## 实验结果

| 模块 | 样本范围 | 主要结果 | 报告 |
| --- | --- | --- | --- |
| 双模型开发集基线 | v1.2 80 题 × 3 次 × 2 模型（480 试次） | DeepSeek Flash pass@1 95.83%（P95 5.768s）；Qwen Plus 80.00%（P95 24.967s）；Majority@3 差 +15.00pp（McNemar p=0.001831） | [baseline_v1.md](reports/baseline_v1.md) |
| Judge 校准与对照 | 30 条金标 + 30 条双裁判 + 146 次扰动 | Qwen Flash v0.3 vs 人工 29/30（κ=0.9333，格式 κ=1.0）；双裁判一致 29/30；换序翻判 0/6；改写与反向质疑各翻转 2/28 | [CALIBRATION.md](CALIBRATION.md) |
| 题库审核与污染检查 | 80 开发题 + 30 GSM8K 锚点 | 代码参考解 130/130 通过、定向错解 12/12 被拒；开发与留出精确重复为 0；30 锚点前缀续写 0/30 触发 75% 复核线 | [DATASET_AUDIT.md](DATASET_AUDIT.md) |
| Retail Agent 评测 | τ²-bench 1.0.1 Retail 10 题 × 3 次 | 官方 DB 终态 15/30 满分；pass@1 50%、pass@3 80%、pass^3 20%；5/5 金丝雀通过；195/195 工具/Schema 校验匹配 | [agent_v1.md](reports/agent_v1.md) |

几条直接结论：

- 按预先定好的发布门（P95 ≤ 5 秒等），双模型基线目前没有合格候选：DeepSeek Flash 质量和成本过线但延迟超标，Qwen Plus 延迟、技术支持通过率和关键回归题均未达标。
- Judge 扰动实验里，等义改写和反向质疑各出现 2/28 次误放，few-shot 正/负/混合各出现 1/28 次误放；逐标准结构化输出只有 23/30 可按顺序对齐，所以暂时保留原评分器。
- Retail Agent 的 15 次失败里，7 次撞到 30 步上限，4 条轨迹出现重复工具调用（共 16 次，涉及 523 个输出 Token，已在独立环境里做过删步重放）。

## 评测做法

- **题库与防泄漏**：100 道自建题按 50/30/20 分为技术支持、代码辅助、专业知识，切分为 [80 道公开开发集](data/dev.jsonl)（63 regression / 17 capability，标出了 14 道校准重叠题）和 20 道本地私有留出集；另保留 [30 道上游 GSM8K 锚点](data/anchors.jsonl) 单独统计。格式约束单记 `format_fail`，不和内容分混在一起。公开分卷用 [dataset_manifest.json](data/dataset_manifest.json) 记 LF SHA-256，用 [check_contamination.py](scripts/check_contamination.py) 做 n-gram 重叠和前缀检查。
- **评分与统计**：代码题在 WSL + Bubblewrap 0.9.0 沙箱里跑单测，格式和数值走规则校验，问答用关闭思考、T=0 的二值 LLM-as-a-Judge。发布门在看正式分数前固定，指标同时报 pass@1（题级聚类 Bootstrap 95% CI）、pass@3、Majority@3、pass^3（Wilson 95% CI）和双侧精确 McNemar。
- **Judge 校准**：先在 30 条人工金标上测一致率，再做跨家族双裁判抽查、成对换序、以及改写/反向质疑/few-shot 偏斜对照，把已知局限和待仲裁分歧直接写进报告。
- **Agent 评测**：基于固定提交（`fc0055dc`）的 τ²-bench 1.0.1，以官方环境数据库终态为主指标。正式跑之前先过 [canary_tau2.py](scripts/canary_tau2.py) 的 5 项离线金丝雀；跑完后用 [agent_efficiency.py](scripts/agent_efficiency.py) 在独立环境里重放全部工具调用和重复调用删步反事实。

## 目录结构

```text
LLM-Eval-Lab/
├── data/
│   ├── questions.jsonl          # 公开源题库（80 dev + 30 anchors）
│   ├── dev.jsonl                # 冻结开发集 v1.2
│   ├── anchors.jsonl            # GSM8K 锚点（30 题）
│   └── dataset_manifest.json    # 版本与 SHA-256 清单
├── scripts/
│   ├── callmodel.py             # 批量调用、重试、延迟与费用记录
│   ├── split_dataset.py         # 分卷切分与指纹校验
│   ├── graderesult.py           # 规则、沙箱单测与 Judge 评分
│   ├── analyze.py               # pass@1/pass@3/pass^3、CI、McNemar 与发布门
│   ├── calibrate.py / bias.py   # 金标校准、位置互换与重复偏置检查
│   ├── panel_judge.py           # 跨家族双裁判对齐与分歧统计
│   ├── stress_test.py           # 改写、反向质疑与 few-shot 偏斜对照
│   ├── check_contamination.py   # n-gram 重叠、前缀续写与三列波动复查
│   ├── parse_tau2.py            # τ²-bench 结果解析与多批次合并
│   ├── canary_tau2.py           # τ²-bench 官方评分器 5 项离线金丝雀
│   ├── agent_efficiency.py      # 工具重放、TOOL/SCHEMA/VALUES 诊断与删步重放
│   ├── retail_ab.py             # Agent 单变量优化复测（#7）预登记配置
│   ├── review_tau2.py           # Agent 轨迹人工复核页面导出
│   ├── week5_batch.py / week5_results.py / week5_review.py
│   └── test_grade_contracts.py  # 23 项离线契约单测
├── reports/
│   ├── baseline_v1.md           # 双模型基线与发布门报告
│   └── agent_v1.md              # Retail Agent 评测、归因与复测预案
├── CALIBRATION.md               # Judge 校准、双裁判与 146 次对照记录
├── DATASET_AUDIT.md             # v1.2 题库审核与污染检查记录
└── .python-version              # Python 3.12.10
```

## 本地运行

核心脚本只依赖 Python 3.12.10 标准库（见 [.python-version](.python-version)）。

```powershell
# 跑 23 项离线单测（不需要 API Key）
python -m unittest discover -s scripts -p "test_*.py" -v

# 查看脚本参数
python scripts/callmodel.py --help
python scripts/graderesult.py --help
python scripts/analyze.py --help
```

代码题沙箱评分需要可用的隔离环境（本机在 Windows + Ubuntu WSL + Bubblewrap 0.9.0 验证）。Agent 评测和离线金丝雀复用同级目录固定提交（`fc0055dc`）的 `tau2-bench 1.0.1`，命令见 [reports/agent_v1.md](reports/agent_v1.md)。

## 进度

已完成：

- [x] v1.2 题库冻结、SHA-256 清单、代码参考解与反例校验、n-gram 重叠与 30 锚点前缀实测
- [x] DeepSeek Flash / Qwen Plus 480 次开发集基线、沙箱单测、统计检验与发布门报告
- [x] 30 条人工金标校准、跨家族双裁判复算、位置互换与 146 次 Judge 扰动对照
- [x] τ²-bench Retail 10 题 × 3 次评测、5 项离线金丝雀、195 次工具重放与 16 次重复调用删步重放
- [x] 23 项离线单测通过

待完成：

- [ ] 15 条 Retail Agent 失败轨迹与安全门人工验收、跨裁判分歧（`support-002`）与独立盲评
- [ ] Agent 抑制重复调用的单变量优化复测（#7）
- [ ] RAG 检索与生成双阶段评测模块（金标证据 + 参数单变量对比）
- [ ] 四模型扩展，以及配置冻结后的 20 题私有留出集一次性评估
- [ ] 离线单测接入分层 CI

<details>
<summary>时间线（2026-11-18 至 2026-12-16）</summary>

- 2026-11-18：核对 Python 3.12.10 环境与早期 DeepSeek 调用记录。
- 2026-11-25：整理目录，完成 30 条 Judge 量表校准与 90 条开发集初版评分（87/87 代码单测通过）。
- 2026-12-09：冻结 v1.2 题库（130/130 用例通过、12/12 错解被拒）；完成双模型 480 次基线与发布门报告。
- 2026-12-10：接入 τ²-bench 1.0.1，5/5 离线金丝雀通过，完成 Retail 3 题 × 3 次原型评测（5/9 通过）。
- 2026-12-16：扩展 Retail 至 10 题 × 3 次（15/30 满分，195 次工具重放匹配，16 次重复调用删步重放）；补齐题库重叠、30 锚点前缀实测、双裁判复算、146 次 Judge 扰动对照和 23 项离线单测。

</details>
