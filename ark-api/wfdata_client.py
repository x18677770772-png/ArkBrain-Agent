#!/usr/bin/env python3
"""万方数据开放平台（AI HUB）接入客户端。

认证：Header `X-App-Key`
Base URL：https://api.wfdata.com （实测 401 需要 key；文档写 http，但 https 可达）

接口与单价（AI HUB 截图 2026-11-13 核实）：
  /openwanfang/getQuery          万方文献检索          ¥0.01/次
  /openwanfang/vectorSearch      全文向量搜索          ¥0.20/次
  /openwanfang/getDoc            万方文献检索-详情     ¥0.01/次
  （自然语言搜索语法解析 ¥0.05/次，接口路径待确认）

用法：
  export WFDATA_APP_KEY="你的key"
  python3 wfdata_client.py --test
  python3 wfdata_client.py --query "衰老" --rows 10
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

BASE_URL = os.environ.get("WFDATA_BASE_URL", "https://api.wfdata.com").rstrip("/")
APP_KEY = os.environ.get("WFDATA_APP_KEY", "")

# 计费单价（元/次），用于成本核算。来源：AI HUB「我的订阅」页面 2026-11-13
PRICE = {
    "getQuery": 0.01,
    "vectorSearch": 0.20,
    "getDoc": 0.01,
    "nlParse": 0.05,
}

# 文献库（中文期刊优先，长寿医学语料补充用）
COLLECTIONS = {
    "中文期刊": "OpenPeriodicalChi",
    "期刊论文": "OpenPeriodical",
    "英文期刊": "OpenPeriodicalEng",
    "学位论文": "OpenThesis",
    "会议论文": "OpenConference",
    "专利": "OpenPatent",
    "标准": "OpenStandard",
    "科技报告": "OpenNstr",
}
FULLTEXT_COLLECTIONS = {
    "期刊全文": "OpenPeriodicalFulltext",
    "学位全文": "OpenThesisFulltext",
    "会议全文": "OpenConferenceFulltext",
}


class WfdataError(RuntimeError):
    """万方接口调用失败（HTTP 或业务错误）。"""


def _post(path: str, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    if not APP_KEY:
        raise WfdataError(
            "缺少 WFDATA_APP_KEY。获取方式：登录 www.wfdata.com → Skills → "
            "「万方文献搜索」详情页订阅 → 我的订阅 中管理 APP_KEY"
        )
    url = f"{BASE_URL}{path}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", "X-App-Key": APP_KEY},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        raise WfdataError(f"{path} HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise WfdataError(f"{path} 网络错误: {exc.reason}") from None


def query(keyword: str, collections: list[str] | None = None, rows: int = 20,
          start: int = 0, year_from: int | None = None,
          returned_fields: list[str] | None = None) -> dict[str, Any]:
    """关键词检索。计费 ¥0.01/次。"""
    cols = collections or ["OpenPeriodicalChi"]
    expr = f"({keyword})"
    if year_from:
        expr += f" AND PublishYear:[{year_from} TO *]"
    payload: dict[str, Any] = {
        "collections": cols,
        "query": expr,
        "start": start,
        "rows": rows,
        "returned_fields": returned_fields or ["Title", "Id", "PublishYear", "Abstract"],
        "sort": {"sorts": [{"by": "score", "order": "DESC"},
                           {"by": "PublishYear", "order": "DESC"}]},
    }
    return _post("/openwanfang/getQuery", payload)


def vector_search(query_text: str, collection: str = "OpenPeriodicalFulltext",
                  rows: int = 10, **kwargs: Any) -> dict[str, Any]:
    """全文向量语义检索。计费 ¥0.20/次（注意这是检索单价的 20 倍）。"""
    payload = {"collection": collection, "query_text": query_text,
               "rows": rows, **kwargs}
    return _post("/openwanfang/vectorSearch", payload)


def get_doc(collection: str, doc_id: str) -> dict[str, Any]:
    """按文献 ID 取详情。计费 ¥0.01/次。"""
    payload = {"collection": collection, "doc_id": doc_id}
    return _post("/openwanfang/getDoc", payload)


def test_connection() -> bool:
    """连通性 + 认证自检：拉 1 条中医/长寿相关中文期刊文献。"""
    if not APP_KEY:
        print("✗ 未配置 WFDATA_APP_KEY", file=sys.stderr)
        print("  获取：www.wfdata.com → Skills → 万方文献搜索 → 我的订阅 → 管理 APP_KEY",
              file=sys.stderr)
        return False
    print(f"Base URL: {BASE_URL}")
    print(f"App Key: {'*' * 8}{APP_KEY[-4:] if len(APP_KEY) > 4 else '(过短)'}")
    try:
        res = query("衰老 AND 长寿", collections=["OpenPeriodicalChi"],
                    rows=3, year_from=2020)
    except WfdataError as exc:
        print(f"✗ 调用失败: {exc}", file=sys.stderr)
        return False
    n = res.get("num_found", 0)
    docs = res.get("documents") or []
    print(f"✓ 认证通过，命中 {n} 条，返回 {len(docs)} 条")
    for d in docs[:3]:
        title = d.get("Title") or d.get("title") or "(无标题)"
        year = d.get("PublishYear") or d.get("publishYear") or "?"
        print(f"  [{year}] {str(title)[:70]}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="万方数据开放平台客户端")
    ap.add_argument("--test", action="store_true", help="连通性与认证自检")
    ap.add_argument("--query", help="关键词检索")
    ap.add_argument("--collection", default="OpenPeriodicalChi", help="文献库")
    ap.add_argument("--rows", type=int, default=10, help="返回条数")
    ap.add_argument("--year-from", type=int, help="起始年份")
    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
    args = ap.parse_args()

    if args.test:
        return 0 if test_connection() else 1
    if args.query:
        try:
            res = query(args.query, collections=[args.collection],
                        rows=args.rows, year_from=args.year_from)
        except WfdataError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"命中 {res.get('num_found', 0)} 条")
            for d in (res.get("documents") or []):
                print(f"- {d.get('Title') or d.get('title')} "
                      f"({d.get('PublishYear') or d.get('publishYear')})")
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
