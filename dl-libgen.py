# -*- coding: utf-8 -*-
"""dl-lingen.py — libgen.gl 下载器（requests 版）。

由 dl-annas-cdp.py 改写而来：
  * 后端站点从 annas-archive 换成 libgen.gl；
  * 把驱动 Chrome 的 CDP（cdp_create_driver / CdpPage）全部换成 requests，
    不再需要拉起浏览器，也不再处理 DDoS-Guard 人机验证；
  * 子命令与原 annas 工具保持一致（single / batch / fetch / dedup / dedup-files）。

关于 hash 字段：libgen 的“md5”是一个 32 位十六进制文件 MD5，含义和 annas
的 hash 完全一致，所以旧的 JSONL（hash 字段）可以原样复用来下载 / 去重。

子命令：

    python dl-lingen.py single <md5> [--host libgen.gl] [-r 10]   # 单文件下载
    python dl-lingen.py batch list.jsonl [-t 8] [--host libgen.gl]
    python dl-lingen.py fetch kw out.jsonl [-st 1] [-ed 5]        # 抓取搜索列表
    python dl-lingen.py dedup list.jsonl [-s 0.8]                 # 去重
    python dl-lingen.py dedup-files list.jsonl <dir> [-s 0.8]    # 按目录内书籍文件去重

下载默认使用全局 DL_HOST（libgen.gl），可用 --host 覆盖。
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
from difflib import SequenceMatcher
from urllib.parse import quote_plus

from pyquery import PyQuery as pq
from BookerDownloadTool.util import to_kebab, fname_escape

HOST = 'libgen.gl'

# 下载镜像（全局变量，默认 libgen.gl）：先访问 ads.php?md5= 页面，
# 从中取出 GET(get.php?md5=&key=) 下载链接，再真正下载该链接。
# 可用 --host 覆盖此全局变量。注意 .xyz / .pw 是 Nuxt 单页应用，不走这套流程。
DL_HOST = 'libgen.gl'

dft_hdr = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0',
    'Referer': f'https://{HOST}',
}

_sess = requests.Session()
_sess.headers.update(dft_hdr)


def req_get_html(url: str, el_chk: str = None, retry: int = 10,
                 label: str = '', timeout: int = 60) -> str:
    """用 requests 抓取页面 HTML，带重试。

    el_chk 非空时，要求返回的 HTML 里能查到该 CSS 选择器（用 pyquery 校验），
    用于判断页面是否加载成功 / 是否为搜索结果页。
    """
    last = None
    for i in range(retry):
        try:
            r = _sess.get(url, timeout=timeout)
            r.raise_for_status()
            html = r.text
            if el_chk and not pq(html)(el_chk):
                raise IOError(f'页面缺少选择器 {el_chk!r}：{label}')
            return html
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last = e
            print(f'req_get_html retry #{i + 1} {label}: {e}')
            time.sleep(min(2 * (i + 1), 15))
    raise IOError(f'抓取失败（{label}）：{url}') from last


def _probe_filename(url: str, md5: str):
    """探测下载响应：返回 (fname, ok)。

    ok=False 表示该链接没有返回文件（返回 HTML 而不是文件）。
    fname 优先取 Content-Disposition 里的文件名，否则用 md5 兜底。
    """
    r = _sess.get(url, stream=True, timeout=(30, 60))
    r.raise_for_status()
    ct = (r.headers.get('Content-Type') or '').lower()
    cd = r.headers.get('Content-Disposition', '')
    r.close()
    if 'html' in ct:
        return None, False
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
    if m:
        return m.group(1).strip(), True
    return md5, True


def _fetch_get_link(html: str, host: str, retry: int = 3):
    """先访问 ads.php?md5= 页面，从中解析出 GET(get.php?md5=&key=) 下载链接。

    ads.php 页面里有一个 <a href="get.php?md5=...&key=..."><h2>GET</h2></a>，
    这个链接才是真正的文件下载入口（key 是页面里生成的取件码）。返回绝对 URL；
    页面里没有该链接（比如这个镜像没有这个文件）时返回 None。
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
        headers = dict(dft_hdr)
        if start > 0:
            headers['Range'] = f'bytes={start}-'
        try:
            r = _sess.get(link, headers=headers, stream=True, timeout=(60, 600))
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


def download_libgen(args):
    """下载单个文件（按 md5）。

    先访问 {host}/ads.php?md5= 页面拿到 GET(get.php) 链接，再下载该链接。
    host 取 --host，否则用全局 DL_HOST（默认 libgen.gl）。
    """
    md5 = args.hash
    host = getattr(args, 'host', None) or DL_HOST
    base_skip = re.sub(r'\.\w+$', '', fname_escape(md5)) + '.skip'

    try:
        url = f'https://{host}/ads.php?md5={md5}'
        html = req_get_html(url, label=f'ads:{md5}', retry=args.retry)
        getlink = _fetch_get_link(html, host)
        if not getlink:
            print(f'{host}: ads.php 未提供 GET 链接')
            open(base_skip, 'w', encoding='utf8').close()
            return
        # fname, ok = _probe_filename(getlink, md5)
        m = re.search(r'Title: (.+?)<br>', html)
        if not m:
            print(f'{host}: GET 链接未返回文件')
            open(base_skip, 'w', encoding='utf8').close()
            return
        fname = m.group(1)
        fname = fname_escape(fname)
        fname_bak = fname + '.bak'
        skip_fname = re.sub(r'\.\w+$', '', fname) + '.skip'
        if os.path.isfile(fname) or os.path.isfile(skip_fname):
            print(f'{fname} 已存在')
            return
        print(f'fname: {fname}（GET link via {host}）')
        download_resume(getlink, fname, fname_bak, args.retry)
    except KeyboardInterrupt:
        raise
    except Exception:
        print(f'{host} 下载失败：')
        traceback.print_exc()
        open(base_skip, 'w', encoding='utf8').close()


def tr_download_safe(args):
    try:
        download_libgen(args)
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
        args.hash = j['hash']
        h = pool.submit(tr_download_safe, args)
        hdls.append(h)
        if len(hdls) > args.threads:
            for h in hdls:
                h.result()
            hdls = []

    for h in hdls:
        h.result()


def libgen_fetch(args):
    # https://libgen.gl/index.php?columns[]=t&req=<query>&page=<n>
    host = args.host
    end = args.end if args.end is not None else args.start
    f = open(args.ofname, 'a', encoding='utf8')
    seen = set()
    for i in range(args.start, end + 1):
        url = (
            f'https://{host}/index.php'
            f'?columns%5B%5D=t&req={quote_plus(args.query)}&page={i}'
        )
        if args.sort:
            url += f'&order={args.sort}&ordermode=desc'
        print(url)
        html = req_get_html(url, 'table.table-striped', args.retry, f'search:{i}')
        rt = pq(html)
        rows = rt('table.table-striped tr')
        got_this_page = False
        for tr in rows:
            tr = pq(tr)
            tds = tr.find('td')
            if not tds:
                continue  # 表头行（<th>，无 <td>）
            m = re.search(r'md5=([0-9a-f]{32})', tr.html())
            if not m:
                continue
            md5 = m.group(1)
            if md5 in seen:
                continue
            seen.add(md5)
            got_this_page = True
            title_el = tr.find('td a[data-toggle]').eq(0)
            title = (title_el.text() or '').strip() or md5
            ext = tds.eq(7).text().strip().lower() if len(tds) > 7 else ''
            print(f'title: {title}, md5: {md5}, ext: {ext}')
            f.write(json.dumps({
                'title': title,
                'hash': md5,
                'ext': ext,
                'slug': to_kebab(title),
            }) + '\n')
            f.flush()
        if not got_this_page:
            break
    f.close()


def annas_dedup(args):
    if not args.flist.endswith('.jsonl'):
        print('请提供 JSONL 文件')
        return
    li = open(args.flist, encoding='utf8').read().split('\n')
    li = [l for l in li if l.strip()]
    li = [json.loads(it) for it in li]

    norm = lambda s: s.split(':')[0].split('：')[0]
    calc_sim = lambda s1, s2: SequenceMatcher(None, s1, s2).ratio()
    kept_name = []
    kept = []
    for it in li:
        name = norm(it['title'])
        print(name)
        if any(calc_sim(name, k) >= args.sim for k in kept_name):
            continue
        kept_name.append(name)
        kept.append(it)

    li = [json.dumps(it, ensure_ascii=False) for it in kept]
    open(args.flist, 'w', encoding='utf8').write('\n'.join(li))
    print('done...')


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
    判重并移除。覆盖写回原 JSONL（先备份 .bak）。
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

    removed, removed_hashes = [], set()
    for e in entries:
        tt = _dedup_tokens(e.get('title', ''))
        best_j, best_fn = 0.0, None
        for fn, ft in bases.items():
            j = _dedup_jaccard(tt, ft)
            if j > best_j:
                best_j, best_fn = j, fn
        if best_j >= threshold:
            removed_hashes.add(e['hash'])
            removed.append((e.get('title', ''), best_fn, best_j))

    kept = [json.dumps(e, ensure_ascii=False) for e in entries
            if e['hash'] not in removed_hashes]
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
    single_parser.add_argument("hash", help="文件 MD5（libgen 的 32 位十六进制 md5）")
    single_parser.add_argument("--host", default=None,
                               help="下载镜像（默认 libgen.gl，即全局 DL_HOST）")
    single_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    single_parser.set_defaults(func=download_libgen)

    batch_parser = subparsers.add_parser("batch", help="批量下载")
    batch_parser.add_argument("flist", help="JSONL 列表文件")
    batch_parser.add_argument("-t", "--threads", type=int, default=4, help="线程数")
    batch_parser.add_argument("-st", "--start", type=int, default=0, help="起始")
    batch_parser.add_argument("--host", default=None,
                              help="下载镜像（默认 libgen.gl，即全局 DL_HOST）")
    batch_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    batch_parser.set_defaults(func=libgen_batch)

    fetch_parser = subparsers.add_parser("fetch", help="抓取搜索列表")
    fetch_parser.add_argument("query", help="查询关键词")
    fetch_parser.add_argument("ofname", help="输出文件名")
    fetch_parser.add_argument("-st", "--start", type=int, default=1, help="起始页")
    fetch_parser.add_argument("-ed", "--end", type=int, default=None,
                              help="结束页码（默认等于 start，即只抓一页）")
    fetch_parser.add_argument("--host", default=HOST, help="搜索站点（默认 libgen.gl）")
    fetch_parser.add_argument("-sr", "--sort", default=None,
                              help="排序字段（如 title / year / size），不填则按默认")
    fetch_parser.add_argument("-r", "--retry", type=int, default=10, help="重试")
    fetch_parser.set_defaults(func=libgen_fetch)

    dedup_parser = subparsers.add_parser("dedup", help="去重文件")
    dedup_parser.add_argument("flist", help="JSONL 列表文件")
    dedup_parser.add_argument("-s", "--sim", type=float, default=0.8, help="相似度")
    dedup_parser.set_defaults(func=annas_dedup)

    dedup_files_parser = subparsers.add_parser("dedup-files", help="按目录内书籍文件去重 JSONL")
    dedup_files_parser.add_argument("flist", help="JSONL 列表文件")
    dedup_files_parser.add_argument("dir", help="书籍文件目录")
    dedup_files_parser.add_argument("-s", "--sim", type=float, default=0.8,
                                    help="相似度阈值（默认 80%）")
    dedup_files_parser.set_defaults(func=dedup_files)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(prog='dl-lingen',
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.set_defaults(func=lambda x: parser.print_help())
    subparsers = parser.add_subparsers()
    reg_subparser(subparsers)
    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
