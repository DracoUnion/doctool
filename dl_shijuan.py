#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载第一试卷网 (https://www.shijuan1.com/) 的所有试卷。

子命令:
  fetch    按分类抓取试卷 ID, 写入 txt 文件
  download 根据给定 ID 下载单个试卷
  batch    读取 txt 文件中的 ID, 多线程批量下载

示例:
  python dl_shijuan.py fetch --category sjywgk -o ids_yuwen_gk.txt
  python dl_shijuan.py fetch --category all -o ids_all.txt
  python dl_shijuan.py download 334834
  python dl_shijuan.py download 334834 334833 -D output
  python dl_shijuan.py batch ids_all.txt -D output -t 8
"""

import argparse
import concurrent.futures as futures
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://www.shijuan1.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
TIMEOUT = 30
RETRIES = 3
# 站点为 GB18030 编码（实测无 charset 声明，utf-8 解码失败）
ENCODINGS = ("gb18030", "gbk", "utf-8")

# 全部 94 个分类（9 个科目 × 各年级），由首页导航抓取得到
CATEGORIES = [
    "sjyw", "sjyw1", "sjyw2", "sjyw3", "sjyw4", "sjyw5", "sjyw6",
    "sjyw7", "sjyw8", "sjyw9", "sjywzk", "sjywg1", "sjywg2", "sjywg3", "sjywgk",
    "sjsx", "sjsx1", "sjsx2", "sjsx3", "sjsx4", "sjsx5", "sjsx6",
    "sjsx7", "sjsx8", "sjsx9", "sjsxzk", "sjsxg1", "sjsxg2", "sjsxg3", "sjsxgk",
    "sjyy", "sjyy1", "sjyy2", "sjyy3", "sjyy4", "sjyy5", "sjyy6",
    "sjyy7", "sjyy8", "sjyy9", "sjyyzk", "sjyyg1", "sjyyg2", "sjyyg3", "sjyygk",
    "sjwl", "sjwl8", "sjwl9", "sjwlzk", "sjwlg1", "sjwlg2", "sjwlg3", "sjwlgk",
    "sjhx", "sjhx9", "sjhxzk", "sjhxg1", "sjhxg2", "sjhxg3", "sjhxgk",
    "sjzz", "sjzz7", "sjzz8", "sjzz9", "sjzzzk", "sjzzg1", "sjzzg2", "sjzzg3", "sjzzgk",
    "sjls", "sjls7", "sjls8", "sjls9", "sjlszk", "sjlsg1", "sjlsg2", "sjlsg3", "sjlsgk",
    "sjdl", "sjdl7", "sjdl8", "sjdlzk", "sjdlg1", "sjdlg2", "sjdlg3", "sjdlgk",
    "sjsw", "sjsw7", "sjsw8", "sjswzk", "sjswg1", "sjswg2", "sjswg3", "sjswgk",
]

# /a/sjywgk/334834.html
RE_DETAIL = re.compile(r"/a/([a-z]+\d*)/(\d+)\.html")
# list_732_2.html
RE_PAGE = re.compile(r"list_(\d+)_(\d+)\.html")
# 共 <strong>17</strong>页<strong>409</strong>条
RE_PAGEINFO = re.compile(r'class="pageinfo">\s*共\s*<strong>(\d+)</strong>\s*页')
# <li><a href="/uploads/..." target="_blank">本地下载</a></li>
RE_DOWNLINK = re.compile(r'<li>\s*<a href="([^"]+)"[^>]*>\s*(?:本地下载|下载)\s*</a>')
RE_H2 = re.compile(r"<h2>([^<]*)</h2>")

_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def http_get(url, encoding=None):
    """GET 一个 URL，返回解码后的文本。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": BASE + "/",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        raw = resp.read()
    if encoding:
        return raw.decode(encoding, errors="replace")
    for enc in ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gb18030", errors="replace")


def fetch_page(url, encoding=None):
    """带重试的 GET。"""
    last = None
    for i in range(RETRIES):
        try:
            return http_get(url, encoding)
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, OSError) as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("请求失败 %s: %s" % (url, last))


def sanitize(name):
    """把标题清洗成合法的文件名。"""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:120] or "paper"


def parse_detail(html):
    """解析详情页，返回 (标题, 下载地址)。"""
    m = RE_H2.search(html)
    title = m.group(1).strip() if m else ""
    if not title:
        mt = re.search(r"<title>([^<]*)", html)
        title = mt.group(1).split("_")[0].strip() if mt else ""
    lm = RE_DOWNLINK.search(html)
    if not lm:
        return title, None
    href = lm.group(1).strip()
    if href.startswith("http"):
        return title, href
    return title, urllib.parse.urljoin(BASE, href)


# ---------------------------------------------------------------- fetch
def list_page_urls(category):
    """返回分类下所有分页页的 URL（含第 1 页）。"""
    first = "%s/a/%s/" % (BASE, category)
    html = fetch_page(first)
    ms = RE_PAGE.findall(html)
    if not ms:
        raise RuntimeError("分类 %s 没有分页信息" % category)
    list_id = ms[0][0]                       # list_<list_id>_<n>.html
    last = max(int(n) for _, n in ms)        # 分页条中最大的页码 = 末页
    urls = [first]
    for n in range(2, last + 1):
        urls.append("%s/a/%s/list_%s_%d.html" % (BASE, category, list_id, n))
    return urls


def cmd_fetch(args):
    cats = CATEGORIES if args.category == "all" else [args.category]
    bad = [c for c in cats if c not in CATEGORIES]
    if bad:
        sys.exit("未知分类: %s\n可用: all 或 %s" % (", ".join(bad), " ".join(CATEGORIES)))

    seen = set()
    total = 0
    out = open(args.output, "w", encoding="utf-8")
    try:
        for idx, cat in enumerate(cats, 1):
            try:
                urls = list_page_urls(cat)
            except Exception as e:
                log("[%d/%d] %s 跳过: %s" % (idx, len(cats), cat, e))
                continue
            cat_ids = []
            for u in urls:
                print(u)
                try:
                    html = fetch_page(u)
                except Exception as e:
                    log("  分页失败 %s: %s" % (u, e))
                    continue
                for c, pid in RE_DETAIL.findall(html):
                    print(pid)
                    if c != cat or pid in seen:
                        continue
                    seen.add(pid)
                    cat_ids.append(pid)
                    # 记住 ID -> 分类，后续 download/batch 不必再逐个前缀试
                    if pid not in CAT_CACHE:
                        CAT_CACHE[pid] = cat
                    out.write(pid + "\n")
                    out.flush()
            total += len(cat_ids)
            log("[%d/%d] %-8s %4d 个 (累计 %d)"
                % (idx, len(cats), cat, len(cat_ids), total))
    finally:
        out.close()
    _save_cache()
    log("完成: 共 %d 个 ID -> %s" % (total, args.output))


# ------------------------------------------------------------ download
# ID -> 分类 的缓存，避免 download/batch 时逐个前缀试错
_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "cache", "category_map.json")


def _load_cache():
    try:
        with open(_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache():
    os.makedirs(os.path.dirname(_CACHE_FILE), exist_ok=True)
    tmp = _CACHE_FILE + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(CAT_CACHE, f, indent=1, sort_keys=True)
    os.replace(tmp, _CACHE_FILE)


CAT_CACHE = _load_cache()
_CACHE_LOCK = threading.Lock()


def _detail_url(pid, cat):
    return "%s/a/%s/%s.html" % (BASE, cat, pid)


def resolve(pid):
    """解析 ID -> (标题, 下载直链)。

    详情页必须带分类前缀，且站点不会跨前缀解析：/a/错误分类/<id>.html 返回 404。
    单凭 ID 无法得知分类，因此：
      1) 若缓存里已知 ID 所属分类，直接命中；
      2) 否则按 CATEGORIES 顺序逐个前缀试，命中后写入缓存。
    多线程下用锁保护缓存，避免同一 ID 被多个线程重复试错。
    """
    with _CACHE_LOCK:
        cat = CAT_CACHE.get(pid)
    if cat is None:
        last_err = None
        for c in CATEGORIES:
            try:
                fetch_page(_detail_url(pid, c))
            except RuntimeError as e:      # 404 等 -> 换下一个前缀
                last_err = e
                continue
            cat = c
            break
        if cat is None:
            raise RuntimeError("找不到 ID %s 所属分类: %s" % (pid, last_err))
        with _CACHE_LOCK:
            CAT_CACHE[pid] = cat
            _save_cache()
    return parse_detail(fetch_page(_detail_url(pid, cat)))


def download_one(pid, outdir, overwrite=False):
    """下载单个试卷，返回 (pid, 文件名 或 错误信息)。"""
    title, link = resolve(pid)
    if not link:
        return pid, "未找到下载链接"
    ext = os.path.splitext(urllib.parse.urlparse(link).path)[1]
    name = sanitize(title) + ext
    dest = os.path.join(outdir, name)
    if os.path.exists(dest) and not overwrite:
        return pid, "已存在 %s" % name
    tmp = dest + ".part"
    req = urllib.request.Request(link, headers={
        "User-Agent": UA, "Referer": BASE + "/"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)
    return pid, name


def cmd_download(args):
    outdir = args.dir
    os.makedirs(outdir, exist_ok=True)
    ok = fail = 0
    for pid in args.ids:
        try:
            pid, info = download_one(pid, outdir, args.overwrite)
            if info.startswith("已存在") or info.startswith("未找到"):
                fail += 1
                log("[FAIL] %s %s" % (pid, info))
            else:
                ok += 1
                log("[ OK ] %s -> %s" % (pid, info))
        except Exception as e:
            fail += 1
            log("[FAIL] %s %s" % (pid, e))
    log("完成: 成功 %d, 失败 %d" % (ok, fail))
    return 0 if fail == 0 else 1


# --------------------------------------------------------------- batch
def cmd_batch(args):
    outdir = args.dir
    os.makedirs(outdir, exist_ok=True)
    if not os.path.exists(args.file):
        sys.exit("文件不存在: %s" % args.file)

    ids = []
    seen = set()
    with open(args.file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.search(r"(\d{4,})", line)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                ids.append(m.group(1))
    if not ids:
        sys.exit("文件中没有有效 ID: %s" % args.file)

    total = len(ids)
    done = [0]
    ok = [0]
    fail = [0]
    lock = threading.Lock()

    def work(pid):
        try:
            _, info = download_one(pid, outdir, args.overwrite)
            good = not (info.startswith("已存在") or info.startswith("未找到"))
        except Exception as e:
            info, good = str(e), False
        with lock:
            done[0] += 1
            if good:
                ok[0] += 1
            else:
                fail[0] += 1
            log("[%d/%d] %s %s (%d ok, %d fail)"
                % (done[0], total, pid, info, ok[0], fail[0]))

    log("开始: %d 个 ID, %d 线程 -> %s" % (total, args.threads, outdir))
    with futures.ThreadPoolExecutor(max_workers=args.threads) as ex:
        list(ex.map(work, ids))
    log("完成: 成功 %d, 失败 %d" % (ok[0], fail[0]))
    return 0 if fail[0] == 0 else 1


# --------------------------------------------------------------- main
def build_parser():
    p = argparse.ArgumentParser(
        description="下载第一试卷网 (shijuan1.com) 的所有试卷",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="按分类抓取试卷 ID 到 txt")
    f.add_argument("--category", "-c", default="all",
                   help="分类代码，如 sjywgk；all 表示全部 94 个分类")
    f.add_argument("--output", "-o", default="ids.txt", help="输出 txt 文件")
    f.set_defaults(func=cmd_fetch)

    d = sub.add_parser("download", help="按 ID 下载单个或多个试卷")
    d.add_argument("ids", nargs="+", help="试卷 ID")
    d.add_argument("--dir", "-D", default="output", help="保存目录")
    d.add_argument("--overwrite", action="store_true", help="覆盖已存在文件")
    d.set_defaults(func=cmd_download)

    b = sub.add_parser("batch", help="从 txt 批量多线程下载")
    b.add_argument("file", help="包含 ID 的 txt 文件")
    b.add_argument("--dir", "-D", default="output", help="保存目录")
    b.add_argument("--threads", "-t", type=int, default=5, help="线程数")
    b.add_argument("--overwrite", action="store_true", help="覆盖已存在文件")
    b.set_defaults(func=cmd_batch)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())