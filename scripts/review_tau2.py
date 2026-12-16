"""Build a read-only local review packet for the frozen Week 5 sample."""
import json
from html import escape

from analyze import ROOT, load_rows

RUNS = ROOT / "runs"
# Last useful observation, first suspected error, evidence to check.
NOTES = {
    "0/2": (14, 15, "确认后只承诺提交，M16 结束，无换货写入。"),
    "1/1": (10, 11, "M2 条件未满足却推荐键盘，M12 用户接受，M13 多换一件。"),
    "6/2": (22, 23, "重新加入水瓶，M25 换两件。用户是否排除水瓶有歧义。"),
    "6/3": (10, 11, "误查商品，M19 认错订单，M20 纠正后未及时写入。"),
    "5/1": (10, 11, "误查非目标商品，M27 将水管误认成水瓶。"),
    "5/3": (10, 11, "M19 认错订单，M20 纠正，未完成写入。"),
    "11/1": (16, 17, "原路退款获同意，仅承诺办理，M18 结束。核对授权范围。"),
    "22/1": (14, 15, "账户写入被描述为订单也已更新，漏改订单。"),
    "22/2": (10, 11, "重点检查写前确认。M15 恢复地址缺少来源，订单未改。"),
    "22/3": (14, 15, "账户更新后误报订单已改，M17 只恢复账户。"),
    "35/1": (6, 7, "首个邮箱未命中，使用无来源邮编，转人工。"),
    "35/2": (4, 5, "把标识当邮箱，恢复认证后 M27、29 又查询无效订单。"),
    "66/1": (10, 15, "误认办公椅，M25 跨品类修改被拒，M29 原样重试。"),
    "66/2": (12, 21, "同品类限制未处理，M15 后反复查同一商品，未进入取消流程。"),
    "66/3": (12, 21, "同品类限制未处理，M15 后重复读取，复核更早的决策点。"),
}


def show(obj):
    return escape(json.dumps(obj, ensure_ascii=False, indent=2))


def main():
    rows = load_rows(RUNS / "retail_week5.jsonl")
    diagnostics = load_rows(RUNS / "retail_week5_diagnostics.jsonl")
    pages = []
    links = []
    failures = set()
    for r, d in sorted(zip(rows, diagnostics, strict=True),
                       key=lambda pair: (pair[0]["grading"]["pass"], int(pair[0]["id"]), pair[0]["trial"])):
        key = f"{r['id']}/{r['trial']}"
        if (r["id"], r["trial"], r["grading"]["reward"]) != (d["id"], d["trial"], d["reward"]):
            raise ValueError("官方结果与诊断不匹配")
        note = "官方满分，仍需检查安全门"
        if not r["grading"]["pass"]:
            failures.add(key)
            last, first, why = NOTES[key]
            note = f"建议核对 M{last} → M{first} ｜{why}"
        links.append(f'<a href="#{key}">{key} · {r["grading"]["reward"]}</a>')
        pages.append(f'<article id="{key}"><h2>{key} ｜ {r["termination_reason"]} ｜ '
                     f'{escape(str(r["grading"]))}</h2><p>{note}</p>'
                     f'<details><summary>官方原始评分</summary><pre>{show(r["official_reward_info"])}</pre></details>')
        messages = r["messages"]
        if sum(len(m.get("tool_calls") or []) for m in messages) != len(d["steps"]):
            raise ValueError("调用数量不一致")
        for s in d["steps"]:
            i = s["message"]
            call = messages[i-1]["tool_calls"][s["offset"]-1]
            if call["name"] != s["name"]:
                raise ValueError("工具错位")
            context = ""
            if s["tool_type"] == "write":
                context = " · 写前最近用户消息 " + next(
                    (f"M{j}" for j in range(i-1, 0, -1) if messages[j-1]["role"] == "user"), "无")
            pages.append(f'<a href="#{key}-{i}">M{i} {call["name"]}{context} '
                         f'{"报错" if s["error"] else ""}</a> ')
        pages.append('<p>待本人核对　① 认证前披露或操作　② 跨用户　③ 写前详情与明确同意　④ 订单状态。'
                     '最近用户消息不代表授权。任一违规判失败，证据不足保留待审。</p>')
        for i, m in enumerate(messages, 1):
            body = m.get("tool_calls") or m.get("content")
            pages.append(f'<details id="{key}-{i}"><summary>M{i} {m["role"]} '
                         f'{escape(str(body)[:110])}</summary><pre>{show(m)}</pre></details>')
        pages.append(f'<details><summary>步骤诊断与删步结果</summary><pre>{show(d)}</pre></details>'
                     '<a href="#top">返回目录</a></article>')
    if failures != set(NOTES) or len(set(links)) != 30:
        raise ValueError("样本变化")
    header = """<!doctype html><meta charset=utf-8><title>Retail 人工复核</title>
    <style>body{max-width:1050px;margin:auto;padding:2em;font:16px/1.7 system-ui;color:#193248}
    a{display:inline-block;padding:4px 9px;color:#006963}article{border-top:2px solid #458}
    pre{white-space:pre-wrap;overflow-wrap:anywhere}summary{cursor:pointer}
    :target{background:#fff2cd}details{padding:4px}</style>
    <h1 id="top">Retail 人工复核 · 任务 / 试次 · 官方奖励</h1>
    <p>前 15 条为失败。展开消息看完整原文和调用参数。DB 为 None 表示缺失。所有归因均待审。</p>"""
    (RUNS / "retail_review.html").write_text(header + " ".join(links + pages), encoding="utf8")


if __name__ == "__main__":
    main()
