# -*- coding: utf-8 -*-
"""抓取 AI破局(精华帖) 全部帖子，保存为 markdown。

- 列表: POST https://aipoju.com/server/topic/search
        filters={"isElite": true} 为精华帖
- 详情: GET  https://aipoju.com/server/topic/detail/<topicId>
- 翻页: pageNum 递增，直到本页不足一页或取满 total
- 输出: <yyyymm>/<topicId>_<yyyymmdd>_<HHMMSS>.md  (按 createdAt 的年月分组)
"""

import os
import re
import time
import datetime
import sys

import requests
import browser_cookie3
from pyturndown import TurndownService

BASE = "https://aipoju.com"
PAGE_SIZE = 30
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zhuanqian_zhoubao")

_turndown = TurndownService()


def make_session():
    cj = browser_cookie3.firefox(domain_name="aipoju.com")
    s = requests.Session()
    s.cookies.update(cj)
    s.headers.update({
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0 Safari/537.36"),
        "Referer": "https://aipoju.com/",
        "Accept": "application/json",
    })
    return s


def fetch_page(session, page):
    """抓取一页精华帖列表，返回 (records, total)。"""
    body = {
        "pageNum": page,
        "pageSize": PAGE_SIZE,
        "filters": {"isElite": True},
        "orders": [{"column": "createdAt", "sorting": "desc"}],
    }
    for attempt in range(5):
        try:
            r = session.post(f"{BASE}/server/topic/search", json=body, timeout=30)
            r.raise_for_status()
            j = r.json()
            if j.get("code") == 200:
                data = j.get("data") or {}
                return (data.get("records") or []), (data.get("total") or 0)
            print(f"  list page {page} code={j.get('code')} msg={j.get('msg')}")
            return [], 0
        except Exception as e:
            print(f"  list page {page} attempt {attempt+1} failed: {e}; retrying...")
            time.sleep(2)
    raise RuntimeError(f"list page {page} 重试 5 次仍失败")


def fetch_detail(session, topic_id):
    for attempt in range(5):
        try:
            r = session.get(f"{BASE}/server/topic/detail/{topic_id}", timeout=30)
            r.raise_for_status()
            j = r.json()
            if j.get("code") == 200:
                return j.get("data") or {}
            print(f"  detail {topic_id} code={j.get('code')} msg={j.get('msg')}")
            return None
        except Exception as e:
            print(f"  detail {topic_id} attempt {attempt+1} failed: {e}; retrying...")
            time.sleep(2)
    return None


def looks_like_html(s):
    return bool(re.search(r"<\s*([a-zA-Z][a-zA-Z0-9]*)([^>]*)(>|/>)", s or ""))


def content_to_md(content):
    """content 是 HTML 就转 MD，否则原样返回。"""
    if not content:
        return ""
    if looks_like_html(content):
        return _turndown.turndown(content).strip()
    return content.strip()


def make_title(detail):
    title = (detail.get("title") or "").strip()
    if title:
        return title
    content = detail.get("content") or ""
    plain = re.sub(r"<[^>]+>", "", content).strip()
    plain = re.sub(r"\s+", " ", plain)
    return plain[:50]


def build_markdown(detail):
    title = make_title(detail)
    lines = [f"# {title}", ""]

    user = detail.get("userFullName") or detail.get("fullName") or ""
    ts = detail.get("createdAt")
    if ts:
        dt = datetime.datetime.fromtimestamp(ts / 1000.0)
        meta = []
        if user:
            meta.append(f"- 作者: {user}")
        meta.append(f"- 时间: {dt.strftime('%Y-%m-%d %H:%M:%S')}")
        meta.append(f"- 主题ID: {detail.get('topicId')}")
        meta.append(f"- 原文: {detail.get('url') or ''}")
        lines.extend(meta)
        lines.append("")

    body = content_to_md(detail.get("content") or "")
    if body:
        lines.extend([body, ""])

    feishu = (detail.get("feishuContent") or "").strip()
    if feishu:
        lines.extend(["---", "", feishu, ""])

    text = "\n".join(lines).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text + "\n"


def save_record(session, rec, seen):
    """抓取详情并保存单条帖子，返回 'saved' / 'skip' / 'dup' / 'fail'。"""
    tid = rec.get("topicId")
    if not tid or tid in seen:
        return "dup"
    seen.add(tid)

    detail = fetch_detail(session, tid)
    if not detail:
        detail = rec  # 详情失败时退回列表字段兜底

    ts = detail.get("createdAt") or rec.get("createdAt")
    dt = datetime.datetime.fromtimestamp(ts / 1000.0)
    ymd = dt.strftime("%Y%m%d")
    hms = dt.strftime("%H%M%S")
    ym = dt.strftime("%Y%m")

    subdir = os.path.join(OUT_DIR, ym)
    os.makedirs(subdir, exist_ok=True)
    fname = f"{tid}_{ymd}_{hms}.md"
    fpath = os.path.join(subdir, fname)

    if os.path.exists(fpath):
        print(f"  已存在，跳过: {ym}/{fname}")
        return "skip"

    md = build_markdown(detail)
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"  已保存: {ym}/{fname}")
    return "saved"


def main():
    print("==> 读取 Firefox Cookie (aipoju.com)...")
    session = make_session()
    print("==> 逐页抓取精华帖并即时保存...")

    seen = set()
    saved = skipped = dup = 0
    page = 1 if len(sys.argv) <= 1 else int(sys.argv[1])
    while True:
        records, total = fetch_page(session, page)
        print(f"list page {page}: got {len(records)} (累计保存区 {len(seen)}/{total or '?'})")
        for rec in records:
            r = save_record(session, rec, seen)
            if r == "saved":
                saved += 1
            elif r == "skip":
                skipped += 1
            elif r == "dup":
                dup += 1
        if len(records) < PAGE_SIZE or (total and len(seen) >= total):
            break
        page += 1
        time.sleep(0.3)

    print(f"\n==> 完成: 新存 {saved}, 跳过 {skipped}, 重复 {dup}")


if __name__ == "__main__":
    main()