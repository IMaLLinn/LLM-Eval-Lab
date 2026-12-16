# LLM-Eval-Lab

面向企业模型选型与版本回归拦截场景的端到端大模型与 Agent 评测体系（模拟场景，非真实客户部署）。

项目覆盖**题库治理与防泄漏**、**规则 / 沙箱单测 / LLM-as-a-Judge 混合评分与校准**、**统计发布门**以及**多轮工具调用 Agent 轨迹评测**，所有结论均附带版本指纹、统计不确定性、真实费用估算与失败案例，严格区分已验证结果与待完成项。

## 核心结论速览

| 评测模块 | 样本与规模 | 关键真实结果 | 核心发现 / 状态 | 详细报告 |
| --- | --- | --- | --- | --- |
| **双模型基线与发布门** | v1.2 开发集 80 题 × 3 次 × 2 模型（480 逻辑试次） | DeepSeek Flash pass@1 **95.83%**（P95 5.768s）；Qwen Plus **80.00%**（P95 24.967s）；Majority@3 差 +15.00pp（精确 McNemar `p=0.001831`） | 按预设发布门（P95 ≤ 5s 等）**本轮暂无合格候选**；390/390 与 369/390 代码单测在 WSL Bubblewrap 沙箱完成 | [baseline_v1.md](reports/baseline_v1.md) |
| **Judge 校准与鲁棒性** | 30 条人工金标 + 30 条跨家族复评 + 146 次扰动压测 | Qwen Flash v0.3 vs 人工 **29/30**（内容 κ=0.9333，格式 κ=1.0）；双裁判一致 **29/30**；换序翻判 **0/6**；改写/反向质疑各翻转 **2/28** | 识别出 `cal-013` 格式混入内容分、`cal-021` 扰动误放等边界问题；待本人完成独立盲评与分歧仲裁 | [CALIBRATION.md](CALIBRATION.md) |
| **题库治理与污染审计** | 80 开发题 + 30 GSM8K 锚点（+ 20 私有留出题仅存本地） | 代码参考实现 **130/130** 通过、定向错解 **12/12** 被拒；开发×留出精确重复 **0**；30 锚点前缀续写 **0/30** 触及 75% 复核线 | 显式标记 14 道校准重叠题与 6 道锚点歧义题；SHA-256 清单支持字节级复现 | [DATASET_AUDIT.md](DATASET_AUDIT.md) |
| **Retail Agent 轨迹评测** | τ²-bench 1.0.1 Retail 10 题 × 3 次（30 次模拟） | 官方 DB 终态 **15/30** 满分；pass@1 **50%**、pass@3 **80%**、pass^3 **20%**；5/5 离线金丝雀通过；195/195 工具/Schema 校验 | 整理 15 条失败轨迹并完成 16 次重复调用删步重放（523 输出 Token）；单变量优化复测方案已预登记，尚未执行 | [agent_v1.md](reports/agent_v1.md) |

---

## 模块与工程设计

### 1. 题库分层、隔离与防污染（v1.2 / Rubric v0.3）

- **业务配比与标签**：100 道自建业务题按 50/30/20 分为技术支持、代码辅助、专业知识，分层切分为 [80 道公开开发集](data/dev.jsonl)（40 / 24 / 16，含 63 道 `regression` 与 17 道 `capability`）和 20 道仅留本地的私有留出集；另设 [30 道公开 GSM8K 锚点](data/anchors.jsonl) 单独统计，不计入主榜。
- **格式与内容解耦**：横切 JSON、字数、一句话等指令遵循约束，单独记录 `format_fail`，避免内容正确但格式不合规被计为整题合格。
- **指纹与防泄漏**：通过 [dataset_manifest.json](data/dataset_manifest.json) 锁定源题库与分卷的 LF SHA-256；同版本文件发生变更时分卷脚本拒绝重建；通过 [check_contamination.py](scripts/check_contamination.py) 检查精确/规范化重复、8/13-gram 重叠与锚点前缀续写。

### 2. 混合评分、发布门与统计检验

- **三种评分器分工**：规则校验（格式与数值提取）+ 代码沙箱单测（Ubuntu WSL + Bubblewrap 0.9.0 隔离执行）+ 二值 Checklist LLM-as-a-Judge（`temperature=0`、关闭思考、先给证据理由再判定）。
- **统计与发布门口径**：在读取正式结果前冻结质量、延迟（P95 ≤ 5s）、可用性（最终失败率 < 1%）与成本（平均 ≤ ¥0.02）硬门；同时报告 `pass@1`（题级聚类 Bootstrap 95% CI）、`pass@3`、`Majority@3`、`pass^3`（Wilson 95% CI）及配对双侧精确 McNemar 检验。
- **可追溯与预算保护**：脚本原生使用 Python 标准库，记录请求/返回模型名、采样参数、Rubric/评分器版本、重试与截断状态，并内置人民币预算预检与停止线。

### 3. Judge 校准与偏置诊断

- **多维度校验**：覆盖人工金标一致率（Cohen's κ）、1–5 分量表相关性（Spearman）、跨家族双裁判面板（Qwen Flash vs DeepSeek Flash）、成对位置互换消偏，以及等义改写、反向质疑、few-shot 标签偏斜（全正/全负/混合）和自然扩写 146 次对照实验。
- **诚实呈现局限**：报告明确区分“样本量不足以证明无偏置”“单裁判全正导致 κ=0”以及“逐标准结构化输出仅 23/30 可按顺序对齐”，未对原始评分器做无依据美化。

### 4. 多轮工具调用 Agent 评测（τ²-bench）

- **结果为主、步骤为辅**：基于固定提交的 τ²-bench 1.0.1（`fc0055dc`），以独立环境数据库终态作为官方主判定，另做工具名（TOOL）、参数模型（SCHEMA）、参考取值（VALUES）三项离线诊断，不因合法替代路径扣分。
- **评分器自检与失败归因**：正式评测前通过 [canary_tau2.py](scripts/canary_tau2.py) 离线验证 5 个金丝雀用例（原始轨迹、删除换货、未知工具、漏换一件、交换查询顺序），阻断网络后仍 5/5 符合预期；通过 [agent_efficiency.py](scripts/agent_efficiency.py) 在独立环境中重放全部 195 次工具调用与 16 次重复调用删步反事实。

---

## 仓库结构

```text
LLM-Eval-Lab/
├── data/
│   ├── questions.jsonl          # 公开源题库（110 条：80 dev + 30 anchors）
│   ├── dev.jsonl                # 冻结开发集 v1.2（80 题，已标注 regression/capability 与重叠）
│   ├── anchors.jsonl            # 固定上游版本的 GSM8K 锚点（30 题）
│   └── dataset_manifest.json    # 版本与 SHA-256 指纹清单（私有 20 题 holdout 不入库）
├── scripts/
│   ├── callmodel.py             # 多模型批量调用、重试、延迟与费用记录
│   ├── split_dataset.py         # 分卷构建、配额与指纹冻结校验
│   ├── graderesult.py           # 规则、沙箱代码单测与 LLM-as-a-Judge 评分
│   ├── analyze.py               # pass@1/pass@3/pass^3、CI、McNemar 与发布门汇总
│   ├── calibrate.py / bias.py   # Judge 校准、位置互换与长度/重复偏置诊断
│   ├── panel_judge.py           # 跨家族双裁判面板对齐与分歧统计
│   ├── stress_test.py           # 改写、反向质疑与 few-shot 偏斜压测
│   ├── check_contamination.py   # 题库 n-gram 重叠、前缀续写与三列波动复查
│   ├── parse_tau2.py            # τ²-bench 结果解析、校验与多批次合并
│   ├── canary_tau2.py           # τ²-bench 官方环境评分器 5 项离线金丝雀测试
│   ├── agent_efficiency.py      # 工具重放、TOOL/SCHEMA/VALUES 诊断与删步反事实
│   ├── retail_ab.py             # Agent 单变量优化复测（#7）预登记配置与对照入口
│   ├── review_tau2.py           # Agent 轨迹人工复核页面导出工具
│   ├── week5_batch.py / week5_results.py / week5_review.py
│   └── test_grade_contracts.py  # 23 项离线契约与回归单元测试
├── reports/
│   ├── baseline_v1.md           # v1.2 双模型基线、统计检验与发布门报告
│   └── agent_v1.md              # Retail Agent 评测、失败归因与单变量复测预案
├── CALIBRATION.md               # Judge 校准、双裁判面板与 146 次扰动压测记录
├── DATASET_AUDIT.md             # v1.2 题库审核、重叠检查与 30 锚点前缀实测
└── .python-version              # Python 3.12.10
```

---

## 环境与离线复现

核心脚本仅依赖 **Python 3.12.10 标准库**（见 [.python-version](.python-version)），不上传本机 `.venv`、原始 `runs/` 产物或 API 密钥。

```powershell
# 1. 运行 23 项离线契约与回归单测（无需 API Key / 零费用）
python -m unittest discover -s scripts -p "test_*.py" -v

# 2. 查看主脚本参数说明
python scripts/callmodel.py --help
python scripts/graderesult.py --help
python scripts/analyze.py --help
```

- **代码题沙箱评分**：需要可用隔离环境（本项目在 Windows + Ubuntu WSL + Bubblewrap 0.9.0 下验证）。
- **Agent 评测与离线金丝雀**：复用同级目录固定提交（`fc0055dc`）的 `tau2-bench 1.0.1` 环境，详细复现命令见 [reports/agent_v1.md](reports/agent_v1.md)。

---

## 当前状态与后续计划

### 已完成并验证

- [x] v1.2 题库冻结、SHA-256 清单、代码参考解与反例校验、n-gram 重叠与 30 锚点前缀续写实测
- [x] 双模型（DeepSeek Flash / Qwen Plus）480 次开发集基线、沙箱单测、统计检验与发布门报告
- [x] 30 条人工金标校准、跨家族双裁判复算、位置互换与 146 次 Judge 鲁棒性对照
- [x] τ²-bench Retail 10 题 × 3 次正式评测、5 项离线金丝雀、195 次工具重放与 16 次重复调用删步重放
- [x] 23 项离线契约与回归单元测试通过

### 进行中与待完成

- [ ] **人工复核与仲裁**：完成 15 条 Retail Agent 失败轨迹与安全门人工验收、跨裁判分歧（`support-002`）与独立盲评
- [ ] **Agent 改前改后单变量复测（#7）**：在预登记配置下运行抑制重复调用的 B 组对照，验证是否带来真实改善
- [ ] **RAG 双阶段评测模块**：构建带原始证据金标的检索与生成评测（Recall@k / Hit@k / Faithfulness / 拒答）及参数单变量对比
- [ ] **四模型扩展与最终留出评估**：按预算补齐候选模型对比，并在配置冻结后对本地 20 题私有 Holdout 执行一次性评估与选型报告
- [ ] **分层 CI 回归**：将纯代码离线单测接入自动化回归，付费在线评测保持手动触发与预算上限

---

<details>
<summary>里程碑日志（2026-11-18 至 2026-12-16）</summary>

- **2026-11-18**：核对 Python 3.12.10 项目环境与早期 DeepSeek 调用记录。
- **2026-11-25**：整理脚本与数据目录；完成 30 条 Judge 量表校准与 90 条开发集初版评分（87/87 代码单测通过）。
- **2026-12-09**：冻结 v1.2 题库（80 开发题 + 30 锚点 + 20 私有留出题，130/130 用例通过、12/12 错解被拒）；完成双模型 480 次生成、沙箱评分与发布门报告（[baseline_v1.md](reports/baseline_v1.md)）。
- **2026-12-10**：接入 τ²-bench 1.0.1，通过 5/5 离线金丝雀测试；完成 Retail 3 题 × 3 次原型评测（5/9 通过）。
- **2026-12-16**：扩展 Retail 至 10 题 × 3 次（15/30 满分，195 次工具重放匹配，16 次重复调用删步重放）；完成题库重叠与 30 锚点前缀实测、双裁判复算、146 次 Judge 扰动对照及 23 项离线单测（[agent_v1.md](reports/agent_v1.md)、[CALIBRATION.md](CALIBRATION.md)、[DATASET_AUDIT.md](DATASET_AUDIT.md)）。

</details>
