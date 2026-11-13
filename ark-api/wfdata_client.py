#!/usr/bin/env python3
"""万方数据开放平台（AI HUB）客户端 —— 已过真机验证。

【2026-11-13 真机实测确认的事实，与文档有出入处已标注】
  1. 认证 Header 必须是 `X-Ca-AppKey`，不是 README 里写的 `X-App-Key`。
     用错 Header 会报 AUTH_PAYMENT_FAILED（误导成"余额不足"），换成正确 Header 即通。
  2. 返回是 protobuf-JSON 风格：检索结果 `documents[]`，每条的实际字段在子对象里
     （如 doc["Periodical"]），不是平铺的 Title/Id。统计字段是驼峰 `numFound`，
     不是 API catalog 文档里的 `num_found`。
  3. `Abstract` 是**真中文**（不是 Europe PMC 那种英文翻译）。实测：
     「菜薹BrNAP克隆及其在采后叶片衰老中的功能分析」摘要原文为中文。
  4. `Abstract` 可能存在但为空数组（如 2006 年《健康之友》短文），必须判空。
  5. getDoc 的参数名是 `id`，不是 `doc_id`（文档 README 的示例写的是 doc_id）。
  6. `vectorSearch` 路径实测 404（ROUTE_NOT_FOUND），真实路径待确认，暂不使用。

【单价（AI HUB 我的订阅页 2026-11-13）】
  万方文献检索        ¥0.01/次   /openwanfang/getQuery
  万方文献检索-详情   ¥0.01/次   /openwanfang/getDoc
  全文向量搜索        ¥0.20/次   （是检索价的 20 倍，慎用）
  自然语言语法解析    ¥0.05/次

【字段读取注意】
  Title / PeriodicalTitle / Keyword 等是**数组**（中英双语），首元素为中文。
  Abstract 也可能是数组。读取请走 _first() 归一化。

用法：
  export WFDATA_APP_KEY="你的key"
  python3 wfdata_client.py --test
  python3 wfdata_client.py --query "衰老 AND 长寿" --rows 10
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

# 认证 Header —— 实测必须用这个（README 的 X-App-Key 会导致误报扣款失败）
AUTH_HEADER = "X-Ca-AppKey"

# 计费单价（元/次），用于成本核算
PRICE = {
    "getQuery": 0.01,
    "getDoc": 0.01,
    "vectorSearch": 0.20,
    "text2solr": 0.05,
}

# 文献库
COLLECTIONS = {
    "中文期刊": "OpenPeriodicalChi",
    "期刊论文": "OpenPeriodical",
    "英文期刊": "OpenPeriodicalEng",
    "学位论文": "OpenThesis",
    "会议论文": "OpenConference",
    "专利": "OpenPatent",
    "标准": "OpenStandard",
    "科技报告": "OpenNstr",
    "成果": "OpenCstad",
}
FULLTEXT_COLLECTIONS = {
    "期刊全文": "OpenPeriodicalFulltext",
    "学位全文": "OpenThesisFulltext",
    "会议全文": "OpenConferenceFulltext",
}

# protobuf 风格返回里，文献内容挂在同名子对象下
DOC_RESOURCE_KEYS = (
    "Periodical", "Thesis", "Conference", "Patent", "Standard",
    "Nstr", "Cstad", "Claw", "Magazine", "Meeting", "Video",
    "LocalChronicle", "LocalChronicleItem",
)


class WfdataError(RuntimeError):
    """万方接口调用失败（HTTP 或业务错误）。"""


def _first(value: Any) -> Any:
    """万方多数字段是数组（中英双语或多次出现），取首元素。空数组返回 ''。"""
    if isinstance(value, list):
        return value[0] if value else ""
    return value


def _doc_fields(doc: dict[str, Any]) -> dict[str, Any]:
    """把 protobuf 风格的文献包归一化成扁平字段字典。"""
    if doc.get("fields"):
        return dict(doc["fields"])
    for key in DOC_RESOURCE_KEYS:
        sub = doc.get(key)
        if isinstance(sub, dict) and sub:
            return sub
    return doc


def _post(path: str, payload: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    if not APP_KEY:
        raise WfdataError(
            "缺少 WFDATA_APP_KEY。获取：www.wfdata.com → 我的订阅 → "
            "「万方文献搜索」→ 管理 APP_KEY（格式：应用ID_随机串_校验码）"
        )
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}{path}", data=body,
        headers={"Content-Type": "application/json", AUTH_HEADER: APP_KEY},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            j = json.loads(raw)
        except json.JSONDecodeError:
            raise WfdataError(f"{path} HTTP {exc.code}: {raw[:200]}") from None
        code = j.get("code", "")
        msg = j.get("message", raw[:200])
        if code == "AUTH_PAYMENT_FAILED":
            raise WfdataError(
                f"{path} 授权/扣款失败：{msg}\n"
                f"  → 先确认 Header 是 {AUTH_HEADER}（不是 X-App-Key）；"
                f"若仍失败则需充值后在 api-detail 页重新订阅该接口"
            ) from None
        raise WfdataError(f"{path} {code or exc.code}: {msg}") from None
    except urllib.error.URLError as exc:
        raise WfdataError(f"{path} 网络错误: {exc.reason}") from None


def query(keyword: str, collections: list[str] | None = None, rows: int = 20,
          start: int = 0, year_from: int | None = None,
          returned_fields: list[str] | None = None,
          sort_cited: bool = False) -> dict[str, Any]:
    """文献检索原始响应（¥0.01/次）。

    keyword 是 PQ(Solr) 查询表达式，支持 AND/OR、字段限定、区间。
    例：'衰老 AND 长寿'、'Title:二甲双胍 AND PublishYear:[2020 TO *]'
    """
    cols = collections or ["OpenPeriodicalChi"]
    expr = keyword
    if year_from:
        expr = f"({expr}) AND PublishYear:[{year_from} TO *]"
    payload: dict[str, Any] = {
        "collections": cols,
        "query": expr,
        "start": start,
        "rows": rows,
    }
    if returned_fields:
        payload["returned_fields"] = returned_fields
    if sort_cited:
        payload["sort"] = {"sorts": [{"by": "CitedCount", "order": "DESC"}]}
    return _post("/openwanfang/getQuery", payload)


def search(keyword: str, collection: str = "OpenPeriodicalChi", rows: int = 20,
           year_from: int | None = None) -> list[dict[str, Any]]:
    """检索并归一化为扁平文献列表（含中文标题/摘要/期刊/年份）。"""
    res = query(keyword, collections=[collection], rows=rows, year_from=year_from)
    out: list[dict[str, Any]] = []
    for doc in (res.get("documents") or []):
        f = _doc_fields(doc)
        raw_title = f.get("Title")
        title_en = (raw_title[1] if isinstance(raw_title, list) and len(raw_title) > 1
                    else "")
        out.append({
            "id": _first(f.get("Id")),
            "title": _first(raw_title),
            "title_en": title_en,
            "abstract": _first(f.get("Abstract")),
            "journal": _first(f.get("PeriodicalTitle")),
            "year": _first(f.get("PublishYear")),
            "doi": _first(f.get("Doi")),
            "authors": f.get("Creator") or [],
            "keywords": f.get("Keyword") or [],
            "has_fulltext": bool(_first(f.get("HasFulltext"))),
            "resource_type": doc.get("resourceType", ""),
            "raw": f,
        })
    return out


def get_doc(collection: str, doc_id: str) -> dict[str, Any]:
    """按文献 ID 取详情（¥0.01/次）。参数名是 `id`，不是 `doc_id`。"""
    return _post("/openwanfang/getDoc", {"collection": collection, "id": doc_id})


def test_connection() -> bool:
    """连通性 + 认证 + 中文摘要可用性自检。"""
    if not APP_KEY:
        print("✗ 未配置 WFDATA_APP_KEY", file=sys.stderr)
        print("  获取：www.wfdata.com → 我的订阅 → 万方文献搜索 → 管理 APP_KEY",
              file=sys.stderr)
        print("  格式：应用ID_随机串_校验码", file=sys.stderr)
        return False
    print(f"Base URL: {BASE_URL}")
    print(f"App Key : {'*' * 8}{APP_KEY[-4:] if len(APP_KEY) > 4 else '(过短)'}")
    print(f"Auth    : Header {AUTH_HEADER}")
    try:
        items = search("衰老 AND 长寿", rows=3, year_from=2015)
    except WfdataError as exc:
        print(f"✗ 调用失败: {exc}", file=sys.stderr)
        return False
    print(f"✓ 认证通过，返回 {len(items)} 条")
    for it in items:
        ab = it["abstract"] if isinstance(it["abstract"], str) else json.dumps(
            it["abstract"], ensure_ascii=False)
        has_zh = any("\u4e00" <= c <= "\u9fff" for c in ab)
        print(f"  [{it['year']}] {str(it['title'])[:60]}")
        print(f"      期刊={it['journal']} 摘要{len(ab)}字 中文={'是' if has_zh else '否'}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="万方数据开放平台客户端")
    ap.add_argument("--test", action="store_true", help="连通性与认证自检")
    ap.add_argument("--query", help="PQ 检索式，如 '衰老 AND 长寿'")
    ap.add_argument("--collection", default="OpenPeriodicalChi", help="文献库")
    ap.add_argument("--rows", type=int, default=10, help="返回条数")
    ap.add_argument("--year-from", type=int, help="起始年份")
    ap.add_argument("--json", action="store_true", help="输出 JSON（不含 raw）")
    args = ap.parse_args()

    if args.test:
        return 0 if test_connection() else 1
    if args.query:
        try:
            items = search(args.query, args.collection, args.rows, args.year_from)
        except WfdataError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 1
        if args.json:
            for it in items:
                it.pop("raw", None)
            print(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            print(f"返回 {len(items)} 条")
            for it in items:
                print(f"- [{it['year']}] {it['title']} ｜{it['journal']}")
                if it["abstract"]:
                    print(f"    {str(it['abstract'])[:150]}")
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
