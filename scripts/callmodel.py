import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from math import isfinite
from pathlib import Path
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

ROOT = Path(__file__).resolve().parent.parent
RUBRIC_VERSION = "v0.1"
PROMPT_VERSION = "v0.1"
PRICE_VERSION = "2026-12-09"
PROVIDERS = {
    "deepseek": {
        "url": "https://api.deepseek.com/chat/completions",
        "key_file": "deepseekkey.txt",
        "thinking": {"thinking": {"type": "disabled"}},
        "price_source": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
    },
    "bailian": {
        "url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "key_file": "bailiankey.txt",
        "thinking": {"enable_thinking": False},
        "price_source": "https://help.aliyun.com/zh/model-studio/model-pricing",
    },
}
MODELS = {
    "deepseek-flash": ("deepseek", {"offpeak": (0.02, 1, 4), "peak": (0.04, 2, 8)}),
    "deepseek-v4-pro": ("deepseek", {"offpeak": (0.15, 4.5, 13.5), "peak": (0.30, 9, 27)}),
    "qwen-plus": ("bailian", {"standard": (0.8, 0.8, 2)}),
    "qwen-plus-2025-12-01": ("bailian", {"standard": (0.8, 0.8, 2)}),
    "qwen-flash-2025-07-28": ("bailian", {"standard": (0.15, 0.15, 1.5)}),
}
RETRY_HTTP = {408, 429, 500, 502, 503, 504}


def price_period(provider, manual):
    if provider == "bailian":
        return "standard"
    if manual:
        return manual
    now = datetime.now(timezone.utc)
    return "peak" if now.weekday() < 5 and now.hour in (1, 2, 3, 6, 7, 8, 9) else "offpeak"


def estimate_cost(provider, usage, rates):
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    output = usage.get("completion_tokens")
    if type(prompt) is not int or type(output) is not int or prompt < 0 or output < 0:
        return None
    hit_rate, miss_rate, out_rate = rates
    hit = usage.get("prompt_cache_hit_tokens")
    if provider == "deepseek" and type(hit) is int and 0 <= hit <= prompt:
        input_cost = hit * hit_rate + (prompt - hit) * miss_rate
    else:
        input_cost = prompt * miss_rate
    if provider == "bailian" and prompt > 128_000:
        return None
    return round((input_cost + output * out_rate) / 1_000_000, 9)


def request_model(request, provider, args, prices):
    attempts = []
    answer = usage = finish = response_model = provider_request_id = None
    status = "failed"
    for number in range(1, args.max_attempts + 1):
        started = perf_counter()
        period = price_period(provider, args.price_period)
        retry = False
        error = None
        timeout = False
        try:
            with urlopen(request, timeout=30) as response:
                result = json.load(response)
            choice = result["choices"][0]
            answer = choice["message"].get("content")
            usage = result.get("usage")
            finish = choice.get("finish_reason")
            response_model = result.get("model")
            provider_request_id = result.get("id")
            if finish != "stop":
                status, error = "incomplete", f"finish_reason:{finish}"
            elif not isinstance(answer, str) or not answer.strip():
                status, error = "incomplete", "empty_answer"
            else:
                status = "success"
        except HTTPError as exc:
            error = f"http_{exc.code}"
            timeout = exc.code in (408, 504)
            retry = exc.code in RETRY_HTTP
            exc.close()
        except (URLError, TimeoutError, ConnectionError) as exc:
            timeout = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
            error = "timeout" if timeout else "network_error"
            retry = True
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            error = "invalid_response"

        cost = estimate_cost(provider, usage, prices[period])
        attempts.append({
            "attempt": number, "status": status, "error": error, "timeout": timeout,
            "latency_ms": round((perf_counter() - started) * 1000, 1),
            "price_period": period, "cost": cost,
        })
        if not retry or number == args.max_attempts:
            break
        sleep(2 ** number)
    return answer, usage, finish, response_model, provider_request_id, attempts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, choices=MODELS)
    parser.add_argument("--split", default="dev", choices=["dev"])
    parser.add_argument("--price-period", choices=["peak", "offpeak"], help="DeepSeek 估价时段，省略时按请求时间决定")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0, help="只试跑前 N 道题，0 表示全量")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-attempts", type=int, default=3, choices=(1, 2, 3))
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--top-p", type=float, default=0.95)
    parser.add_argument("--budget-cny", type=float, required=True, help="请求前按最大尝试次数和输出上限检查估算费用")
    args = parser.parse_args()
    if args.limit < 0 or not 1 <= args.workers <= 8 or args.repeat < 1 or not 1 <= args.max_tokens <= 8192:
        parser.error("limit、workers、repeat 或 max-tokens 超出允许范围")
    if not 0 <= args.temperature <= 2 or not 0 < args.top_p <= 1:
        parser.error("temperature 必须在 [0, 2]，top-p 必须在 (0, 1]")
    if not isfinite(args.budget_cny) or args.budget_cny <= 0:
        parser.error("budget-cny 必须是有限正数")

    manifest = json.loads((ROOT / "data" / "dataset_manifest.json").read_text(encoding="utf-8"))
    dataset = (ROOT / "data" / "dev.jsonl").read_bytes()
    if hashlib.sha256(dataset).hexdigest() != manifest["files"]["dev"]["sha256"]:
        parser.error("dev.jsonl 指纹与清单不符，请先重建分卷")
    questions = [json.loads(line) for line in dataset.splitlines() if line.strip()]
    if len(questions) != 80 or any(row["split"] != "dev" for row in questions):
        parser.error("基线输入必须为 80 道 dev 题")
    if (args.limit == 0 or args.limit >= len(questions)) and any(
        row["review_status"] != "reviewed" for row in questions
    ):
        parser.error("全量运行须先人工审核全部 dev 题")
    questions = questions[:args.limit] if args.limit else questions

    provider, prices = MODELS[args.model]
    config = PROVIDERS[provider]
    # 按无缓存最高单价、保守输入估量、输出上限及所有尝试预检。
    input_limit = sum(len(row["prompt"].encode("utf-8")) + 256 for row in questions)
    input_rate = max(rates[1] for rates in prices.values())
    out_rate = max(rates[2] for rates in prices.values())
    expected_max = (input_limit * input_rate + len(questions) * args.max_tokens * out_rate)
    expected_max *= args.repeat * args.max_attempts / 1_000_000
    if expected_max > args.budget_cny:
        parser.error(f"按保守口径预估 ¥{expected_max:.6f}，超过本次预算 ¥{args.budget_cny:.6f}")

    try:
        key = (ROOT / config["key_file"]).read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        parser.error(f"找不到 {config['key_file']}")
    if not key or any(char.isspace() for char in key):
        parser.error(f"{config['key_file']} 应仅包含一个 API Key")

    runtime = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = uuid.uuid4().hex[:8]
    tasks = [(row, trial) for row in questions for trial in range(1, args.repeat + 1)]
    print(f"{args.model}：{len(tasks)} 条逻辑请求，最多 {len(tasks) * args.max_attempts} 次尝试，保守估价 ¥{expected_max:.6f}")

    def run_one(task):
        row, trial = task
        payload = {
            "model": args.model,
            "messages": [{"role": "user", "content": row["prompt"]}],
            "temperature": args.temperature, "top_p": args.top_p, "max_tokens": args.max_tokens,
            **config["thinking"],
        }
        request = Request(config["url"], data=json.dumps(payload).encode("utf-8"), headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        }, method="POST")
        start = perf_counter()
        answer, usage, finish, model, request_id, attempts = request_model(request, provider, args, prices)
        last = attempts[-1]
        return {
            **row, "model": args.model, "runtime": runtime, "run_id": run_id,
            "latency": round(perf_counter() - start, 3), "answer": answer, "status": last["status"],
            "error": last["error"], "usage": usage, "cost": last["cost"], "finish_reason": finish,
            "temperature": args.temperature, "max_tokens": args.max_tokens, "thinking": "disabled",
            "price_period": last["price_period"], "currency": "CNY", "trial": trial,
            "rubric_version": manifest.get("rubric_version", RUBRIC_VERSION),
            "provider": provider, "response_model": model,
            "provider_request_id": request_id, "top_p": args.top_p,
            "prompt_version": PROMPT_VERSION, "dataset_version": manifest["dataset_version"],
            "dataset_sha256": manifest["files"]["dev"]["sha256"],
            "price_version": PRICE_VERSION, "price_source": config["price_source"],
            "retry_count": len(attempts) - 1, "timeout": last["timeout"], "attempts": attempts,
        }

    result_dir = ROOT / "runs"
    result_dir.mkdir(exist_ok=True)
    output = result_dir / f"{args.model}_dev_results_{run_id}.jsonl"
    statuses = []
    with output.open("x", encoding="utf-8", newline="\n") as file:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for row in pool.map(run_one, tasks):
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                file.flush()
                statuses.append(row["status"])
                print(f"{row['id']} / {row['trial']}：{row['status']} {row['error'] or ''}")
    print(f"结果：{output}，成功 {statuses.count('success')}/{len(statuses)}")
    return 0 if all(status == "success" for status in statuses) else 1


if __name__ == "__main__":
    raise SystemExit(main())
