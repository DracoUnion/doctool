# -*- coding: utf-8 -*-
"""抓取 星球(风向标) 全部帖子，保存为 markdown。

- 列表: GET https://api.zsxq.com/v2/hashtags/<tagId>/topics?count=20&end_time=<...>
  风向标 tagId = 15555541155522
- 没有详情接口，标题/正文全部从列表里取 (topic_id / title / talk.text / create_time)
- 翻页: 用当前页最后一个帖子的 create_time 作为下一次请求的 end_time
- 输出: <yyyymm>/<topicId>_<yyyymmdd>_<HHMMSS>.md  (按 create_time 的年月分组)
"""

import os
import re
import time
import datetime
import sys

import requests
import browser_cookie3
from pyturndown import TurndownService

BASE = "https://api.zsxq.com"
TAG_ID_FENGXIANGBAO = "15555541155522"  # 风向标
PAGE_SIZE = 20
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fengxiangbiao")

_turndown = TurndownService()


def make_session():
    cj = browser_cookie3.firefox(domain_name="zsxq.com")
    s = requests.Session()
    s.cookies.update(cj)
    s.headers.update({
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0 Safari/537.36"),
        "Referer": "https://wx.zsxq.com/",
        "Accept": "application/json",
    })
    return s


def parse_create_time(s):
    """'2026-12-02T09:17:20.361+0800' -> datetime。"""
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f%z")


def iter_pages(session, end_time=None):
    """逐页产出风向标帖子的 topics（一页产出一批），边拉边存。"""
    page = 0
    empty_retries = 0
    while True:
        page += 1
        params = {"count": PAGE_SIZE}
        if end_time:
            params["end_time"] = end_time
        for attempt in range(5):
            try:
                r = session.get(
                    f"{BASE}/v2/hashtags/{TAG_ID_FENGXIANGBAO}/topics",
                    params=params, timeout=30,
                )
                r.raise_for_status()
                j = r.json()
                break
            except Exception as e:
                print(f"  list page {page} attempt {attempt+1} failed: {e}; retrying...")
                time.sleep(2)
        else:
            raise RuntimeError(f"list page {page} 重试 5 次仍失败")

        topics = ((j.get("resp_data") or {}).get("topics")) or []
        # 非首页若返回空，可能是瞬时抖动，重试几次再判定结束
        if not topics and page > 1 and empty_retries < 10:
            empty_retries += 1
            page -= 1
            print(f"  page {page+1} 返回空，重试 {empty_retries}/10 ...")
            time.sleep(2)
            continue
        empty_retries = 0
        print(f"list page {page}: got {len(topics)}")
        yield topics

        if len(topics) < PAGE_SIZE:
            break
        # 记录本页最后一个帖子的 create_time 作为下一页 end_time
        end_time = topics[-1].get("create_time")
        if not end_time:
            break
        time.sleep(0.3)


def looks_like_html(s):
    return bool(re.search(r"<\s*([a-zA-Z][a-zA-Z0-9]*)([^>]*)(>|/>)", s or ""))


def content_to_md(content):
    """content 是 HTML 就转 MD，否则原样返回。"""
    if not content:
        return ""
    if looks_like_html(content):
        return _turndown.turndown(content).strip()
    return content.strip()


def make_title(topic):
    title = (topic.get("title") or "").strip()
    if title:
        return title
    content = (topic.get("talk") or {}).get("text") or ""
    plain = re.sub(r"<[^>]+>", "", content).strip()
    plain = re.sub(r"\s+", " ", plain)
    return plain[:50]


def build_markdown(topic):
    title = make_title(topic)
    lines = [f"# {title}", ""]

    talk = topic.get("talk") or {}
    author = (talk.get("owner") or {}).get("name") or ""
    ct = topic.get("create_time")
    if ct:
        dt = parse_create_time(ct)
        meta = []
        if author:
            meta.append(f"- 作者: {author}")
        meta.append(f"- 时间: {dt.strftime('%Y-%m-%d %H:%M:%S')}")
        meta.append(f"- 主题ID: {topic.get('topic_id')}")
        lines.extend(meta)
        lines.append("")

    body = content_to_md(talk.get("text") or "")
    if body:
        lines.extend([body, ""])

    text = "\n".join(lines).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text + "\n"


def save_topic(topic, seen):
    """保存单条帖子，返回 'saved' / 'skip' / 'dup'。"""
    tid = topic.get("topic_id")
    if not tid or tid in seen:
        return "dup"
    seen.add(tid)

    dt = parse_create_time(topic.get("create_time"))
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

    md = build_markdown(topic)
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"  已保存: {ym}/{fname}")
    return "saved"

def mk_endtime(yyyymmdd):
    yyyy = yyyymmdd[:4]
    mm = yyyymmdd[4:6]
    dd = yyyymmdd[6:8]
    return f'{yyyy}-{mm}-{dd}T00:00:00.000+0800'

def main():
    print("==> 读取 Firefox Cookie (zsxq.com)...")
    session = make_session()
    print("==> 逐页抓取风向标帖子并即时保存...")

    end_time = None if len(sys.argv) <= 1 else mk_endtime(sys.argv[1])
    seen = set()
    saved = skipped = dup = 0
    for topics in iter_pages(session, end_time):
        for topic in topics:
            r = save_topic(topic, seen)
            if r == "saved":
                saved += 1
            elif r == "skip":
                skipped += 1
            else:
                dup += 1
        time.sleep(0.2)

    print(f"\n==> 完成: 新存 {saved}, 跳过 {skipped}, 重复 {dup}")


if __name__ == "__main__":
    main()