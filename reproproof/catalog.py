"""Optional bibliographic metadata discovery through the public Crossref API."""
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path


def clean(value):
    return " ".join(str(value).split())


def normalize(data):
    if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
        raise ValueError("Crossref 响应缺少 message。")
    items = data["message"].get("items")
    if not isinstance(items, list):
        raise ValueError("Crossref 响应缺少条目列表。")
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        doi = clean(item.get("DOI", "")).lower()
        titles = item.get("title") or []
        if not re.fullmatch(r"10\.[0-9]{4,9}/\S+", doi) or not isinstance(titles, list) or not titles:
            continue
        if not str(titles[0]).strip() or any(entry["doi"] == doi for entry in result):
            continue
        dates = (item.get("published") or {}).get("date-parts") or [[]]
        result.append({"title": clean(titles[0]), "doi": doi, "year": dates[0][0] if dates[0] else None,
                       "url": "https://doi.org/" + urllib.parse.quote(doi, safe="/:()")})
    return result


def search(query: str, limit: int) -> list:
    if not query.strip() or len(query) > 600 or not (1 <= limit <= 20):
        raise ValueError("请提供 1–600 字符的查询词，结果条数范围为 1–20。")
    params = urllib.parse.urlencode({"query.bibliographic":query, "rows":limit, "select":"DOI,title,published"})
    req = urllib.request.Request("https://api.crossref.org/works?" + params,
        headers={"Accept":"application/json", "User-Agent":"ReproProof-local-starter/0.1"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = resp.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("书目信息超出读取上限。")
    return normalize(json.loads(data))


def bibliography(query: str, records: list) -> str:
    lines = ["# Crossref 题录检索", "", "查询：" + clean(query),
             "材料类型：出版元数据；每条记录是候选文献线索。科研结论需要核对全文或数据。", ""]
    for entry in records:
        lines.append(f"{entry['title']} | {entry['year'] or '年份未知'} | DOI {entry['doi']} | {entry['url']}")
    if not records:
        lines.append("没有返回可识别的题录。")
    return "\n".join(lines) + "\n"
