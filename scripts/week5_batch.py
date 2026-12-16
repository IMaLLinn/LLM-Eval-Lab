"""Frozen 2026-12-16 batch. Never resend an attempted request."""
import hashlib
import http.client
import json
import os
import socket
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from urllib.request import urlopen

from analyze import ROOT

RUNS = ROOT / "runs"
LOG = RUNS / "week5_raw.jsonl"
FILES = {
    "prefix_jobs.json": "66e1ee8b2f6df0919c312b92a6329e5551122af18f6625e25b1149f2f0dd963c",
    "stress_jobs.jsonl": "0d4a8664bf2857210448bdc9ef1d507b7bec0afb1b908782ad96e105e36f9c82",
    "criteria_jobs.jsonl": "5c0e8cbf9a743fbb624fccafa854d9d712a5ca5eb5533ee7af818544cadea68b",
}
HOST = "dashscope.aliyuncs.com"


def jobs():
    for name, digest in FILES.items():
        raw = (RUNS / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("请求快照改变")
        rows = json.loads(raw) if name.endswith(".json") else map(json.loads, raw.splitlines())
        for row in rows:
            group = row.get("group", name.split("_")[0])
            yield group + "/" + row["id"], row


def reserve(payload):
    # Units of 10^-8 CNY. UTF-8 bytes plus template allowance.
    size = len(json.dumps(payload["messages"], ensure_ascii=False).encode()) + 256
    return 15 * size + 150 * payload["max_tokens"]


def connection(ip):
    c = http.client.HTTPSConnection(HOST, timeout=60)
    c._create_connection = lambda addr, *args: socket.create_connection((ip, 443), *args)
    return c


def run():
    plan = dict(jobs())
    if len(plan) != 206 or sum(reserve(j["payload"]) for j in plan.values()) > 25000000:
        raise ValueError("请求数量或预算异常")
    history = [json.loads(line) for line in LOG.read_bytes().splitlines()] if LOG.exists() else []
    spent = {r["key"]: r["units"] for r in history}
    if not spent.keys() <= plan.keys():
        raise ValueError("批次不匹配")
    if len(spent) == len(plan):
        return
    key = (ROOT / "bailiankey.txt").read_text(encoding="utf-8-sig").strip()
    if not key or len(key.split()) != 1:
        raise ValueError("检查本地凭据")
    with urlopen("https://223.5.5.5/resolve?name=" + HOST + "&type=A", timeout=10) as res:
        ip = next(x["data"] for x in json.load(res)["Answer"] if x["type"] == 1)
    with closing(connection(ip)) as c:
        c.request("HEAD", "/")
        if c.getresponse().status != 404:
            raise RuntimeError("TLS preflight")
    with LOG.open("a", encoding="utf8") as f:
        def record(data):
            print(json.dumps(data, ensure_ascii=False), file=f, flush=True)
            os.fsync(f.fileno())

        for name, job in plan.items():
            if name in spent:
                continue
            payload = job["payload"]
            cap = reserve(payload)
            if sum(spent.values()) + cap > 25000000:
                break
            start = time.monotonic()
            spent[name] = cap
            record(dict(key=name, units=cap, at=datetime.now(timezone.utc).isoformat(), payload=payload))
            result = dict(key=name, units=cap)
            try:
                c = connection(ip)
                try:
                    c.request("POST", "/compatible-mode/v1/chat/completions",
                              json.dumps(payload, ensure_ascii=False).encode(),
                              {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
                    response = c.getresponse()
                    result["status"] = response.status
                    result["raw"] = response.read().decode("utf8", errors="replace").replace(key, "[REDACTED]")
                finally:
                    c.close()
                data = json.loads(result["raw"])
                if response.status == 200:
                    u = data["usage"]
                    result["units"] = 15*u["prompt_tokens"] + 150*u["completion_tokens"]
                    if data["model"] != payload["model"] or result["units"] > cap:
                        result["error"] = "unexpected_model_or_usage"
            except Exception as exc:
                result["error"] = type(exc).__name__
            result["seconds"] = time.monotonic() - start
            record(result)
            spent[name] = result["units"]
            print(len(spent), name, result.get("status"), result.get("error"), sum(spent.values())/1e8, flush=True)
            if result.get("error") or result.get("status") != 200:
                break
            time.sleep(max(0, 1.4-result["seconds"]))


if __name__ == "__main__" and sys.argv[1:] == ["--execute"]:
    run()
