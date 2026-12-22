# -*- coding: utf-8 -*-
"""dl-libgen.py — randombook.org 搜索 + libgen.gl 下载（requests 版）。

子命令：

    python dl-libgen.py single <id> [--host libgen.gl] [-r 10]   # 单文件下载
    python dl-libgen.py batch list.jsonl [-t 8] [--host libgen.gl]
    python dl-libgen.py fetch kw out.jsonl [-st 1] [-ed 5] [-c libgen]  # 抓取搜索列表
    python dl-libgen.py dedup list.jsonl [-s 0.8] [-w N]       # 按标题去重（rapidfuzz，-w 并行核心数，-1=全部）
    python dl-libgen.py dedup-files list.jsonl <dir> [-s 0.8]    # 按目录内书籍文件去重

分工：randombook.org 负责搜索 / 元数据 / 解析 md5；libgen.gl 的 ads.php -> get.php
经典流程负责真正把文件字节取回来（requests 能连通、支持断点续传）。文件命名用
`{title}.{ext}`（title / ext 来自 randombook 的 by-id）。

关于 id 字段：randombook.org 以数字 book id 为键（不是 32 位 md5），所以 JSONL 里
原来存 md5 的 `hash` 字段改成了 `id`。旧 md5-JSONL 没法直接喂给它，需先 `fetch` 重新
生成。`dedup` / `dedup-files` 只按标题 / id 处理，与具体键值无关。

randombook.org 的 API（同一 origin，JSON）：
    搜索   GET https://randombook.org/api/search/by-params?query=<q>&collection=<c>&from=<offset>
           -> {"result":{"books":[{"id","title","author[]","year","language",
                                   "fileExtension","fileSize"},...],"total":N}}
    元数据 GET https://randombook.org/api/search/by-id?id=<id>  -> {"result":{...book...}}
    链接   GET https://randombook.org/api/download/links-by-id?id=<id>
           -> {"result":{"links":["https://<镜像>?l=<256位token>",...]}}

下载流程（single / batch）：
    1. by-id 拿 {title, fileExtension}；
    2. links-by-id 拿 `?l=` 令牌，跟 annas-archive 的重定向解析出 32 位 md5；
    3. GET {host}/ads.php?md5=<md5>，从页面取 get.php?md5=&key= 下载链接；
    4. 断点续传下载该链接到 {title}.{ext}；任一步失败写 .skip。

下载默认关闭 TLS 证书校验（部分镜像证书过期）。
"""
import argparse
import copy
import json
import os
import re
import shutil
import sys
import time
import traceback
import unicodedata

import requests
import tqdm
from concurrent.futures import ThreadPoolExecutor
try:
    from rapidfuzz import fuzz as rf_fuzz, process as rf_process
    _HAVE_RF = True
except ImportError:
    rf_fuzz = rf_process = None
    _HAVE_RF = False
from urllib.parse import quote_plus

import urllib3
from BookerDownloadTool.util import to_kebab, fname_escape

# ────────────────────────── 站点 / 镜像配置 ──────────────────────────

HOST = 'randombook.org'
API = f'https://{HOST}'
COLLECTION = 'libgen'          # 搜索集合，可用 -c/--collection 覆盖

# 下载走经典 libgen 镜像的 ads.php -> get.php 流程（requests 能拿到文件字节），
# 默认 libgen.gl，可用 --host 覆盖。randombook.org 只负责搜索 + 解析 md5。
DL_HOST = 'libgen.gl'

dft_hdr = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0',
    'Referer': f'https://{HOST}',
    'Accept': 'application/json',
}

_sess = requests.Session()
_sess.headers.update(dft_hdr)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def req_get_json(url: str, retry: int = 15, label: str = '',
                 timeout: int = 45) -> dict:
    """用 requests 抓 JSON 接口，带重试。

    randombook.org 偶发回广告/反爬的 HTML 壳而不是 JSON，这里把“响应不是合法 JSON”
    也当作可重试错误，退避重试直到拿到 JSON。
    """
    last = None
    for i in range(retry):
        try:
            r = _sess.get(url, timeout=timeout)
            r.raise_for_status()
            txt = r.text.lstrip()
            if txt[:1] in ('{', '[') or 'json' in (r.headers.get('Content-Type') or '').lower():
                return r.json()
            last = IOError(f'非 JSON 响应：{label}')
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last = e
        print(f'req_get_json retry #{i + 1} {label}: {last}')
        time.sleep(min(2 * (i + 1), 10))
    raise IOError(f'API 抓取失败（{label}）：{url}') from last


def _result(j):
    """接口返回外层是 {"result": ...}，剥出来。"""
    return j.get('result', j) if isinstance(j, dict) else j


def get_book(book_id: str, retry: int = 15):
    """GET /api/search/by-id?id= -> 单个 book dict。"""
    j = req_get_json(f'{API}/api/search/by-id?id={book_id}',
                     retry=retry, label=f'by-id:{book_id}')
    r = _result(j)
    return r.get('book') or r


def get_download_links(book_id: str, retry: int = 15):
    """GET /api/download/links-by-id?id= -> {"list":[域],"links":[令牌URL]}。"""
    j = req_get_json(f'{API}/api/download/links-by-id?id={book_id}',
                     retry=retry, label=f'links:{book_id}')
    return _result(j)


def _derive_md5(token_links):
    """跟一个会重定向到 /md5/<md5> 的令牌链接，把 32 位 md5 解析出来。

    优先试 annas-archive.* / libgen.la 这类会把 `?l=` 302 到 `/md5/<md5>` 的镜像；
    最终页即使是 403/404，重定向后的 URL 里也带着 md5，所以照样能取到。
    """
    def follow(url):
        try:
            r = _sess.get(url, allow_redirects=True, timeout=40, verify=False)
            m = re.search(r'md5/([0-9a-f]{32})', r.url)
            return m.group(1) if m else None
        except KeyboardInterrupt:
            raise
        except Exception as e:
            print(f'  解析 md5（{url.split("/")[2]}）: {e}')
            return None

    for prefer in ('annas-archive.gl', 'annas-archive.org', 'libgen.la'):
        for url in token_links:
            if url.split('/')[2] == prefer:
                md5 = follow(url)
                if md5:
                    return md5
    for url in token_links:
        md5 = follow(url)
        if md5:
            return md5
    return None


def req_get_html(url: str, retry: int = 10, label: str = '',
                 timeout: int = 60, need: str = None) -> str:
    """用 requests 抓取 HTML 页面，带重试。

    need 非空时要求返回的 HTML 里包含该子串（用于确认页面不是 DDoS/广告壳），
    不满足就当作可重试错误退避重试。
    """
    last = None
    for i in range(retry):
        try:
            r = _sess.get(url, timeout=timeout, verify=False)
            r.raise_for_status()
            html = r.text
            if need and need not in html:
                last = IOError(f'页面缺少 {need!r}：{label}')
            else:
                return html
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last = e
        print(f'req_get_html retry #{i + 1} {label}: {last}')
        time.sleep(min(2 * (i + 1), 15))
    raise IOError(f'抓取失败（{label}）：{url}') from last


def _fetch_get_link(html: str, host: str):
    """从 ads.php 页面解析出真正的文件下载链接 get.php?md5=…&key=…，返回绝对 URL。

    ads.php 里有一个 <a href="get.php?md5=…&key=…">GET</a>，key 是页面生成的取件码；
    页面没有该链接（比如镜像没有这个文件）时返回 None。
    """
    m = re.search(r'href="([^"]*get\.php\?[^"]*)"', html)
    if not m:
        return None
    get = m.group(1)
    if get.startswith('http'):
        return get
    if not get.startswith('/'):
        get = '/' + get
    return f'https://{host}{get}'


def download_resume(link, fname, fname_bak, retry=10, chunk_size=256 * 1024):
    """断点续传 + 出错重试地用 requests 下载 link 到 fname。

    每次尝试都先读取 fname_bak 已有的字节数，带 Range 头从断点接着下；
    服务端不支持 Range（返回 200 而非 206）则从头覆盖。下载过程中遇到
    HTTP/网络异常时重试，最多 retry 次，已写入的部分在下次尝试中续传。
    """
    attempt = 0
    while True:
        attempt += 1
        start = os.path.getsize(fname_bak) if os.path.isfile(fname_bak) else 0
        host = link.split('/')[2] if link.startswith('http') else 'libgen.gl'
        headers = {'User-Agent': dft_hdr['User-Agent'], 'Referer': f'https://{host}'}
        if start > 0:
            headers['Range'] = f'bytes={start}-'
        try:
            r = _sess.get(link, headers=headers, stream=True,
                          timeout=(60, 600), verify=False)
            r.raise_for_status()
            # 206=部分内容（续传）；200=服务端忽略 Range，需从头重下
            mode = 'ab' if r.status_code == 206 else 'wb'
            total = start + int(r.headers.get('Content-Length', 0))
            num_chunks = (total + chunk_size - 1) // chunk_size
            with open(fname_bak, mode) as f:
                for data in tqdm.tqdm(
                    r.iter_content(chunk_size),
                    total=num_chunks,
                    initial=start // chunk_size,
                ):
                    f.write(data)
                    f.flush()
            if start >= total:
                raise IOError(f'下载未完成（{start}/{total}）')
            os.rename(fname_bak, fname)
            return
        except KeyboardInterrupt:
            raise
        except Exception:
            print(f'下载出错，重试 {attempt}/{retry}：{link}')
            traceback.print_exc()
            if attempt == retry:
                raise


def download_randombook(args):
    """按 randombook.org book id 下载单文件。

    流程：
      1. by-id 拿标题 / 扩展名（文件命名用 {title}.{ext}）；
      2. links-by-id 拿 `?l=` 令牌 -> 跟 annas 重定向解析出 md5；
      3. 访问 {host}/ads.php?md5=<md5>，取出 get.php?md5=&key= 下载链接；
      4. 断点续传下载该链接到 {title}.{ext}。
    任一步失败（解析不出 md5 / 无 GET 链接 / 下载异常）则写 .skip。
    """
    bid = str(args.id)
    host = getattr(args, 'host', None) or DL_HOST
    base_skip = re.sub(r'\.\w+$', '', fname_escape(bid)) + '.skip'

    try:
        book = get_book(bid, retry=args.retry)
        title = book.get('title') or bid
        ext = (book.get('fileExtension') or '').lower()
        fname = fname_escape(title) + ('.' + ext if ext else '')
        fname_bak = fname + '.bak'
        skip_fname = re.sub(r'\.\w+$', '', fname) + '.skip'
        if os.path.isfile(fname) or os.path.isfile(skip_fname):
            print(f'{fname} 已存在')
            return

        # id -> md5
        links = get_download_links(bid, retry=args.retry).get('links') or []
        md5 = _derive_md5(links)
        if not md5:
            print(f'{host}: 未能从 id={bid} 解析出 md5')
            open(base_skip, 'w', encoding='utf8').close()
            return
        print(f'title: {fname}, id: {bid}, md5: {md5}（经 {host} 下载）')

        # md5 -> get.php 下载链接
        ads = req_get_html(f'https://{host}/ads.php?md5={md5}',
                           retry=args.retry, label=f'ads:{md5}')
        getlink = _fetch_get_link(ads, host)
        if not getlink:
            print(f'{host}: ads.php 未提供 GET 链接')
            open(base_skip, 'w', encoding='utf8').close()
            return

        download_resume(getlink, fname, fname_bak, args.retry)
        print(f'完成：{fname}')
    except KeyboardInterrupt:
        raise
    except Exception:
        print(f'{host} 下载失败：')
        traceback.print_exc()
        open(base_skip, 'w', encoding='utf8').close()


def tr_download_safe(args):
    try:
        download_randombook(args)
    except KeyboardInterrupt:
        raise
    except Exception:
        traceback.print_exc()


def libgen_batch(args):
    if not args.flist.endswith('.jsonl'):
        print('请提供 JSONL 文件')
        return

    pool = ThreadPoolExecutor(args.threads)
    hdls = []
    lines = open(args.flist, encoding='utf8').read().split('\n')
    lines = [l for l in lines if l.strip()]
    for l in lines[args.start:]:
        j = json.loads(l)
        args = copy.deepcopy(args)
        args.id = j['id']
        h = pool.submit(tr_download_safe, args)
        hdls.append(h)
        if len(hdls) > args.threads:
            for h in hdls:
                h.result()
            hdls = []

    for h in hdls:
        h.result()


def libgen_fetch(args):
    # GET https://randombook.org/api/search/by-params?query=<q>&collection=<c>&from=<offset>
    # 每页约 100 条；`from` 是结果偏移量。-st/-ed 解释为“第几页”（页号 1-based）。
    collection = args.collection
    page = 100
    end = args.end if args.end is not None else args.start
    f = open(args.ofname, 'a', encoding='utf8')
    seen = set()
    for pno in range(args.start, end + 1):
        url = (
            f'{API}/api/search/by-params'
            f'?query={quote_plus(args.query)}&collection={collection}'
            f'&from={(pno - 1) * page}'
        )
        print(url)
        j = req_get_json(url, args.retry, f'search:{pno}')
        books = _result(j).get('books') or []
        got_this_page = False
        for b in books:
            bid = str(b.get('id'))
            if not bid or bid in seen:
                continue
            seen.add(bid)
            got_this_page = True
            title = b.get('title') or bid
            ext = (b.get('fileExtension') or '').lower()
            print(f'title: {title}, id: {bid}, ext: {ext}')
            f.write(json.dumps({
                'id': bid,
                'title': title,
                'ext': ext,
                'slug': to_kebab(title),
                'year': b.get('year'),
                'author': b.get('author'),
            }, ensure_ascii=False) + '\n')
            f.flush()
        if not got_this_page:
            break
    f.close()


# ─────────── dedup：rapidfuzz 模糊去重（可多核并行，workers=-1 用满核心）───────────

_RF_STATE = {}   # 每个 worker 进程内的共享状态，由 multiprocessing.Pool initializer 注入


def _rf_norm(s: str) -> str:
    """归一化：取第一个冒号（英文 : / 中文 ：）前作为比较用的标题。"""
    return s.split(':')[0].split('：')[0]


def _rf_worker_init(titles, cutoff, k):
    _RF_STATE.update(titles=titles, cutoff=cutoff, k=k)


def _rf_worker_work(chunk):
    """对一个下标块，算出每个条目在"整份标题列表"里相似（score>=cutoff）的邻居下标。"""
    titles = _RF_STATE['titles']
    cutoff = _RF_STATE['cutoff']
    k = _RF_STATE['k']
    out = {}
    for i in chunk:
        res = rf_process.extract(titles[i], titles, limit=k, scorer=rf_fuzz.WRatio,
                                 score_cutoff=cutoff, processor=_rf_norm)
        out[i] = [m[2] for m in res]   # m[2] = 该邻居在 titles 中的下标
    return out


def _rf_neighbors(titles, cutoff, workers):
    """并行计算每个条目"相似邻居下标集"。

    workers == -1 用满全部核心；== 1 走单进程（不建池，省开销）。
    用 multiprocessing.Pool：initializer 把 titles/cutoff 一次性注入各 worker，
    再按核心数切片、pool.map 保序，避免把大列表反复 pickle 传输。
    """
    n = len(titles)
    k = n
    if n <= 1:
        return {}
    if workers == 1:
        return {i: [m[2] for m in rf_process.extract(
            titles[i], titles, limit=k, scorer=rf_fuzz.WRatio,
            score_cutoff=cutoff, processor=_rf_norm)] for i in range(n)}

    import multiprocessing as mp
    nproc = mp.cpu_count() if workers == -1 else max(1, workers)
    nproc = min(nproc, n)
    chunks = [list(range(a, b))
              for a, b in ((i * n // nproc, min(n, (i + 1) * n // nproc))
                           for i in range(nproc))
              if a < b]
    ctx = mp.get_context('spawn')
    with ctx.Pool(processes=len(chunks), initializer=_rf_worker_init,
                  initargs=(titles, cutoff, k)) as pool:
        merged = {}
        for part in pool.map(_rf_worker_work, chunks):
            merged.update(part)
    return merged


def annas_dedup(args):
    """按标题模糊去重：某条与"更早已保留条目"相似（WRatio >= 阈值）则丢弃，保留先出现者。

    相似度改用 rapidfuzz（C 实现，远快于旧版 Python 的 SequenceMatcher.ratio），
    并把 O(n²) 的比对摊到多核（-w/--workers，-1=全部核心）。语义与旧版一致，
    只是 scorer 换成 rapidfuzz.WRatio。覆盖写回原 JSONL。
    """
    if not args.flist.endswith('.jsonl'):
        print('请提供 JSONL 文件')
        return
    if not _HAVE_RF:
        print('缺少依赖：请先安装 rapidfuzz（pip install rapidfuzz）')
        return

    li = [l for l in open(args.flist, encoding='utf8').read().split('\n') if l.strip()]
    items = [json.loads(l) for l in li]
    n = len(items)
    if n <= 1:
        print('done...（仅 1 条，无需去重）')
        return

    titles = [it.get('title', '') for it in items]
    cutoff = args.sim * 100.0
    neighbors = _rf_neighbors(titles, cutoff, args.workers)

    # 顺序 keep-first：与"已保留的更早条目"相似才丢（neighbors 含自身与后序，
    # 但此时它们都还没进 kept_set，所以实际只对更早的已保留者生效）。
    kept_set, drop = set(), set()
    for i in range(n):
        if any(j in kept_set for j in neighbors[i]):
            drop.add(i)
        else:
            kept_set.add(i)

    kept_items = [items[i] for i in range(n) if i not in drop]
    open(args.flist, 'w', encoding='utf8').write(
        '\n'.join(json.dumps(it, ensure_ascii=False) for it in kept_items))
    print(f'done...（{n} -> {len(kept_items)}，丢弃 {len(drop)}，'
          f'阈值 {args.sim}，scorer=WRatio，workers={args.workers}）')


# ─────────────────── dedup-files：按目录内书籍文件对 JSONL 去重 ───────────────────

DEDUP_NOISE = {"packt", "publishing", "edition"} | {str(y) for y in range(1900, 2099)}
DEDUP_YEAR_RE = re.compile(r"^(19|20)\d{2}$")
DEDUP_TOK_RE = re.compile(r"[a-z0-9Ѐ-ӿĀ-ſ]+")  # 拉丁/西里尔/扩展拉丁


def _dedup_normalize(s: str) -> str:
    """归一化文件名/标题：NFKC、截取首个冒号前、统一连接符与引号。"""
    s = unicodedata.normalize("NFKC", s)
    for i, ch in enumerate(s):
        if ch in ":：" and i > 0:
            s = s[:i]
            break
    s = s.replace("-", " ").replace("’", "'")
    return s.strip(" .!?!-:：")


def _dedup_tokens(s: str):
    """抽取有意义的词元（剔除噪声词与年份），返回集合。"""
    return {
        t for t in DEDUP_TOK_RE.findall(_dedup_normalize(s).lower())
        if t not in DEDUP_NOISE and not DEDUP_YEAR_RE.match(t)
    }


def _dedup_jaccard(a, b) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _list_book_files(dirpath: str):
    """目录下 *.pdf / *.epub / *.skip 文件（不含 .jsonl）。"""
    out = []
    for fn in os.listdir(dirpath):
        low = fn.lower()
        if low.endswith((".pdf", ".epub", ".skip")) and not low.endswith(".jsonl"):
            out.append(fn)
    return sorted(out)


def dedup_files(args):
    """移除 JSONL 中，标题与目录内书籍文件名模糊匹配（Jaccard >= 阈值）的条目。

    按归一化词元集计算 Jaccard 相似度，取每个条目对全部文件的最高分，>= 阈值即
    判重并移除（用 `id` 作为条目唯一键）。覆盖写回原 JSONL（先备份 .bak）。
    """
    flist, dirpath, threshold = args.flist, args.dir, args.sim
    if not os.path.isfile(flist):
        print(f'JSONL 文件不存在：{flist}')
        return
    if not os.path.isdir(dirpath):
        print(f'目录不存在：{dirpath}')
        return

    bases = {fn: _dedup_tokens(os.path.splitext(fn)[0]) for fn in _list_book_files(dirpath)}
    if not bases:
        print(f'目录内未找到 *.pdf / *.epub / *.skip 文件：{dirpath}')
        return

    lines = [l for l in open(flist, encoding='utf8').read().split('\n') if l.strip()]
    entries = [json.loads(l) for l in lines]

    removed, removed_ids = [], set()
    for e in entries:
        tt = _dedup_tokens(e.get('title', ''))
        best_j, best_fn = 0.0, None
        for fn, ft in bases.items():
            j = _dedup_jaccard(tt, ft)
            if j > best_j:
                best_j, best_fn = j, fn
        if best_j >= threshold:
            removed_ids.add(e['id'])
            removed.append((e.get('title', ''), best_fn, best_j))

    kept = [json.dumps(e, ensure_ascii=False) for e in entries
            if e['id'] not in removed_ids]
    shutil.copy(flist, flist + '.bak')
    open(flist, 'w', encoding='utf8').write('\n'.join(kept))

    print(f'目录 {dirpath}：{len(bases)} 个书籍文件')
    print(f'JSONL {flist}：{len(entries)} -> {len(kept)} 条'
          f'（移除 {len(removed)}，阈值 {threshold:.0%}，备份 {flist}.bak）')
    for t, fn, j in removed:
        print(f'  移除 {j:.2f}  {t!r}  ~  {fn}')


# ─────────────────────────── CLI ───────────────────────────

def reg_subparser(subparsers):
    single_parser = subparsers.add_parser("single", help="下载文件")
    single_parser.add_argument("id", help="randombook.org 的数字 book id")
    single_parser.add_argument("--host", default=DL_HOST,
                               help="下载镜像（默认 libgen.gl，走 ads.php->get.php）")
    single_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    single_parser.set_defaults(func=download_randombook)

    batch_parser = subparsers.add_parser("batch", help="批量下载")
    batch_parser.add_argument("flist", help="JSONL 列表文件（含 id 字段）")
    batch_parser.add_argument("-t", "--threads", type=int, default=4, help="线程数")
    batch_parser.add_argument("-st", "--start", type=int, default=0, help="起始行")
    batch_parser.add_argument("--host", default=DL_HOST,
                              help="下载镜像（默认 libgen.gl，走 ads.php->get.php）")
    batch_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    batch_parser.set_defaults(func=libgen_batch)

    fetch_parser = subparsers.add_parser("fetch", help="抓取搜索列表")
    fetch_parser.add_argument("query", help="查询关键词")
    fetch_parser.add_argument("ofname", help="输出文件名")
    fetch_parser.add_argument("-st", "--start", type=int, default=1, help="起始页")
    fetch_parser.add_argument("-ed", "--end", type=int, default=None,
                              help="结束页码（默认等于 start，即只抓一页，约 100 条）")
    fetch_parser.add_argument("-c", "--collection", default=COLLECTION,
                              help="搜索集合（默认 libgen）")
    fetch_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    fetch_parser.set_defaults(func=libgen_fetch)

    dedup_parser = subparsers.add_parser("dedup", help="按标题去重")
    dedup_parser.add_argument("flist", help="JSONL 列表文件")
    dedup_parser.add_argument("-s", "--sim", type=float, default=0.8, help="相似度")
    dedup_parser.add_argument("-w", "--workers", type=int, default=-1,
                              help="并行进程数（-1=全部核心，默认；1=单进程不建池）")
    dedup_parser.set_defaults(func=annas_dedup)

    dedup_files_parser = subparsers.add_parser("dedup-files", help="按目录内书籍文件去重 JSONL")
    dedup_files_parser.add_argument("flist", help="JSONL 列表文件（含 id 字段）")
    dedup_files_parser.add_argument("dir", help="书籍文件目录")
    dedup_files_parser.add_argument("-s", "--sim", type=float, default=0.8,
                                    help="相似度阈值（默认 80%）")
    dedup_files_parser.set_defaults(func=dedup_files)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(prog='dl-libgen',
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.set_defaults(func=lambda x: parser.print_help())
    subparsers = parser.add_subparsers()
    reg_subparser(subparsers)
    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
