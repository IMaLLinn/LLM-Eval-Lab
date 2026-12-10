# Retail Agent 小样本评测报告

2026-12-10 完成 Retail 任务 `0`、`1`、`6` 各 3 次正式评测。9 次中 5 次获得满分，**pass@1 为 55.56%，pass@3 为 100.00%，pass^3 为 0.00%**。三道题均至少通过一次，也均出现过失败。

## 评测配置

| 参数 | 本轮设置 |
| --- | --- |
| 框架 | τ²-bench 1.0.1，提交 `fc0055dc4e0a316c3f83133267fbd6faaa770992` |
| 运行环境 | Windows 11，Python 3.12.10，LiteLLM 1.81.11 |
| 场景 | Retail，文本半双工，`base` 划分 |
| Agent 与用户模拟器 | 均请求 `dashscope/qwen-flash-2025-07-28`，temperature 0 |
| 调度 | 每题 3 次、单并发、全局 seed 42、每次最多 30 步、超时参数 180 秒、任务级重试 0 |
| 通过规则 | τ²-bench 官方奖励等于 `1.0` |

任务分别考查缺货时的换货替代、按条件缩小换货范围、用户修改需求后的处理。三题都列有 `DB` 和 `NL_ASSERTION` 奖励项，实际自然语言断言列表为空，本轮无额外 Judge 调用。Retail 环境从同一初始数据库为各次运行构建独立状态。同一轮的三道题采用同一个试次 seed，三轮依次为 `670487`、`116739`、`26225`。策略和提示模板随框架提交固定。返回记录标注同一请求快照，服务端内部构建版本未知。 [任务集](https://github.com/sierra-research/tau2-bench/blob/fc0055dc4e0a316c3f83133267fbd6faaa770992/data/tau2/domains/retail/tasks.json) [Retail 策略](https://github.com/sierra-research/tau2-bench/blob/fc0055dc4e0a316c3f83133267fbd6faaa770992/data/tau2/domains/retail/policy.md) [环境初始化](https://github.com/sierra-research/tau2-bench/blob/fc0055dc4e0a316c3f83133267fbd6faaa770992/src/tau2/domains/retail/environment.py)

正式运行前，Retail 任务 `0` 的原始轨迹、删除换货、未知工具、只换一件、交换两次商品查询五种金丝雀用例已离线重放。官方数据库分数依次为 `1、0、0、0、1`，与预期一致。见[金丝雀脚本](../scripts/canary_tau2.py)。

## 正式结果

| 任务 | 试次 1 | 试次 2 | 试次 3 | 通过数 |
| --- | ---: | ---: | ---: | ---: |
| `0` 缺货替代后换两件 | 1 | 0 | 1 | 2/3 |
| `1` 条件不满足时只换温控器 | 0 | 1 | 1 | 2/3 |
| `6` 确认时缩小换货范围 | 1 | 0 | 0 | 1/3 |

`pass@1` 取三道题各自通过率的均值。本轮每题试次数相同，因此等于 `5/9`。`pass@3` 统计三次内至少通过一次的题目，占 `3/3`。`pass^3` 统计三次全部通过的题目，占 `0/3`。整次模拟耗时平均 39.466 秒，中位数 39.573 秒，最长 51.003 秒。共记录 56 次工具调用，工具返回标记为错误的次数为 0。8 次以 `user_stop` 结束，1 次以 `max_steps` 结束。三道固定任务仅用于工程验证，结果外推范围限于本轮样本。

## 失败轨迹

| 任务与试次 | 轨迹证据 | 官方结果 |
| --- | --- | --- |
| `0` 第 2 次 | Agent 找到键盘和温控器替代款。用户确认后，Agent 回复将提交换货，随后用户结束对话。该轨迹只有 4 次查询调用。 | 无换货写入，数据库分数 `0`。 |
| `1` 第 1 次 | 用户首次明确要求缺少指定键盘时只换温控器。Agent 推荐无背光键盘并把它纳入换货方案。模拟用户随后确认方案，工具成功换了两件。 | 参考操作只换温控器，数据库分数 `0`。 |
| `6` 第 2 次 | 用户先要求换台灯，Agent 在总结中重新加入水瓶，模拟用户随后笼统确认。工具的 `item_ids` 和 `new_item_ids` 都包含两件商品。 | 参考操作只换台灯，数据库分数 `0`。 |
| `6` 第 3 次 | Agent 起初查询了错误订单中的商品。用户纠正后，Agent 找到了正确的订单和商品，用户明确只换台灯。到第 30 步仍未调用换货工具。 | `max_steps` 提前终止，官方奖励 `0`，数据库子分缺失。 |

任务 `1` 第 1 次和任务 `6` 第 2 次均出现了用户模拟器接受扩大方案的情况。官方评分仍按冻结题目的目标终态判断。工具执行成功只说明操作能够完成，实际写入范围依然可能与题目不符。

## 用量与费用

| 角色 | 有用量的响应 | 输入 Token | 输出 Token | 框架费用估算 USD |
| --- | ---: | ---: | ---: | ---: |
| Agent | 89 | 631,945 | 7,634 | 0.03465085 |
| 用户模拟器 | 41 | 34,490 | 2,136 | 0.00257890 |
| 合计 | 130 | 666,435 | 9,770 | **0.03722975** |

USD 数值来自 τ²-bench 的 Agent 与用户费用字段，和本次使用的 LiteLLM 本地价表一致。百炼北京单次输入均落在 128K 以内，按 2026-12-10 核对的输入 ¥0.15、输出 ¥1.50 每百万 Token 复算，估计 **¥0.11462025**。本轮在返回用量处监控人民币估算，未触发授权的 ¥1 停止线。人民币估算与框架美元估算采用各自价表，实际账单金额待核对。 [百炼 Qwen Flash 快照定价](https://help.aliyun.com/zh/model-studio/qwen-flash)

## 本地复现

正式运行复用 τ²-bench 虚拟环境和官方 CLI，通过进程的 `DASHSCOPE_API_KEY` 提供百炼凭据。执行参数如下，本轮另在模型响应处临时累计百炼用量以监控费用。复跑时服务端采样与执行时间可能变化。

```powershell
# 在 tau2-bench 目录执行。此命令会调用付费模型。
python -m uv run --offline --no-sync tau2 run `
  --domain retail --agent-llm dashscope/qwen-flash-2025-07-28 `
  --user-llm dashscope/qwen-flash-2025-07-28 --task-ids 0 1 6 `
  --num-trials 3 --max-steps 30 --max-concurrency 1 --max-retries 0 `
  --timeout 180 --seed 42 --save-to retail_baseline_v1
```

使用已保存的结果离线转换和统计。原始结果含 9 个互不重复的任务与试次组合，输出保留原始消息、官方评分明细和运行元数据。

```powershell
# 在 LLM-Eval-Lab 目录执行
python scripts/parse_tau2.py `
  ../tau2-bench/data/simulations/retail_baseline_v1/results.json `
  runs/retail_baseline_v1.jsonl
python -c "from scripts.analyze import load_rows, pass_metrics; print(pass_metrics(load_rows('runs/retail_baseline_v1.jsonl')))"
```

| 本地文件 | SHA-256 |
| --- | --- |
| `tau2-bench/data/simulations/retail_baseline_v1/results.json` | `ae55391b8d8e7d4ce7292ab1ddd5d7eae81b5b69dfdeb34a50fc73c9aa6ef4ab` |
| `LLM-Eval-Lab/runs/retail_baseline_v1.jsonl` | `4ad5dcb5a1a10cf6765ea0993efc3c9bea8effbab55607a97e930e548459848c` |
| `tau2-bench/data/tau2/domains/retail/tasks.json` | `f44563d8f36362e2dc58282bb02cfb85010d22f27d9439808758d3e9b2bc16d2` |
