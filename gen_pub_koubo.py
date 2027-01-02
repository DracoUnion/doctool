# -*- coding: utf-8 -*-
"""批量生成口播稿并发布视频。

流程：
1. 读取给定目录下的若干 MD 文件；
2. 调用 LLM（BookerMarkdownTool.openai.OpenAIClient）按 AGENTS.md 要求逐一转成口播稿，
   保存到输出目录，文件名为「{标题}.md」；
3. 调用 auto-video 生成视频，再调用 pub-tool 发布到 B 站和小红书（参考 gen.ps1）。

用法示例：
    python gen_pub_koubo.py ./素材目录 -n 5 -o ./口播稿 --model qwen-max
    python gen_pub_koubo.py ./素材目录 -n 5 -o ./口播稿 --no-publish   # 只生成口播稿不发布
"""

import argparse
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
import random

from BookerMarkdownTool.openai import OpenAIClient, logger as oai_logger

logger = logging.getLogger('gen_pub_koubo')


# 口播稿写作要求（摘自 AGENTS.md），作为 system prompt 使用
SYSTEM_PROMPT = """你是一个口播稿写手。请把用户给出的文章转写成口播稿，要求：

1. 开头添加主播介绍"大家好，我是飞龙，在这个视频中我将要给大家说一说 ..."
2. 结尾添加"大家有什么想法，欢迎在评论区留言或私信我，记得一键三连哟。"，除此之外不要出现任何营销信息。
3. 只包含能读出来的内容，不要有任何注释，包括语气和修改说明等。只保留能够读出来的内容。
4. 口播稿不要太短，要尽可能涵盖原文的内容。如果原文包含多篇文章，要分为多个小节，小节之间自然衔接。
5. 给口播稿起个吸引人的标题。

输出格式（严格遵守）：
第一行输出标题，且必须以"{prefix}"为前缀；
第二行为空行；
之后是口播稿正文。
除标题和正文外不要输出任何其他内容。"""


def sanitize_title(title: str) -> str:
    """去掉标题中的非法文件名字符并去掉 markdown 标记。"""
    title = re.sub(r'^[#\s]+', '', title.strip())
    title = re.sub(r'[\\/:*?"<>|\r\n]', '', title)
    return title.strip()


def parse_koubo(text: str, src_name: str, prefix: str):
    """从 LLM 输出中解析标题和正文，返回 (title, body)。"""
    lines = text.strip().splitlines()
    title = ''
    idx = 0
    # 第一行（或第一个非空行）如果是标题行则作为标题
    for i, line in enumerate(lines):
        if line.strip():
            m = re.match(r'^#{1,6}\s*(.+)$', line.strip())
            title = sanitize_title(m.group(1) if m else line.strip())
            idx = i + 1
            break
    body = '\n'.join(lines[idx:]).strip()
    if not title:
        title = sanitize_title(Path(src_name).stem)
    if not title.startswith(prefix):
        title = prefix + title
    return title, body


def gen_md_files(src_dir: Path, num: int):
    """读取给定目录下按文件名排序的前 num 个 MD 文件。"""
    files = sorted(
        (p for p in src_dir.iterdir() if p.suffix.lower() == '.md' and p.is_file()),
        key=lambda p: p.name,
    )
    if not files:
        raise SystemExit(f'目录 {src_dir} 下没有找到 MD 文件')
    random.shuffle(files)
    if num and num < len(files):
        files = files[:num]
    return files


def convert_one(client: OpenAIClient, model: str, src: Path, out_dir: Path, prefix: str, retry) -> Path:
    """把单个 MD 文件转成口播稿并保存到 out_dir，返回口播稿路径。"""
    text = src.read_text(encoding='utf-8')
    msgs = [
        {'role': 'system', 'content': SYSTEM_PROMPT.format(prefix=prefix)},
        {'role': 'user', 'content': f'请转写下面这篇文章：\n\n{text}'},
    ]
    logger.info('转写中: %s', src.name)
    ans = client.call_llm_retry(msgs, model, retry=retry)
    title, body = parse_koubo(ans, src.name, prefix)
    dst = out_dir / f'{title}.md'
    dst.write_text(body + '\n', encoding='utf-8')
    logger.info('已保存口播稿: %s', dst)
    return dst


def run(cmd: str, cwd: Path):
    """执行 shell 命令，失败时抛异常。"""
    logger.info('执行: %s (cwd=%s)', cmd, cwd)
    ret = subprocess.run(cmd, shell=True, cwd=str(cwd))
    if ret.returncode != 0:
        raise RuntimeError(f'命令失败(退出码 {ret.returncode}): {cmd}')


def make_video_and_publish(md_path: Path, work_dir: Path, publish: bool):
    """调用 auto-video 生成视频，再调用 pub-tool 发布（参考 gen.ps1）。"""
    name = md_path.stem  # 标题（不含 .md）
    video = f'{name}.mp4'
    marker = work_dir / f'{name}.pub'

    if marker.exists():
        logger.info('已发布过，跳过: %s', name)
        return

    if not (work_dir / video).exists():
        run(f'auto-video gen "{md_path}" -pb', work_dir)
    else:
        logger.info('视频已存在，跳过生成: %s', video)

    if publish:
        run(f'pub-tool bili-video "{video}"', work_dir)
        run(f'pub-tool xhs-vid "{video}"', work_dir)
        run(f'pub-tool zhihu-video "{video}"', work_dir)
        run(f'pub-tool douyin "{video}"', work_dir)
        marker.touch()
        logger.info('已标记发布: %s', marker.name)
    else:
        logger.info('跳过发布(--no-publish): %s', video)


def main():
    oai_logger.setLevel(logging.DEBUG)
    parser = argparse.ArgumentParser(description='批量生成口播稿并发布视频(B站/小红书)')
    parser.add_argument('src_dir', help='素材 MD 文件所在目录')
    parser.add_argument('-n', '--num', type=int, default=0,
                        help='读取的 MD 文件数量(0 表示全部)')
    parser.add_argument('-o', '--out-dir', default='.', help='口播稿输出目录')
    parser.add_argument('-pf', '--prefix', default='龙哥 AI 学院', help='口播稿前缀')
    parser.add_argument('-r', '--retry', type=int, default=1_000_000, help='重试次数')
    parser.add_argument('-m', '--model', default=os.environ.get('OPENAI_CHAT_MODEL', 'gpt-3.5-turbo'),
                        help='LLM 模型名(默认取环境变量 OPENAI_CHAT_MODEL)')
    parser.add_argument('-k', '--key', default=os.environ.get('OPENAI_API_KEY'),
                        help='OpenAI API Key(默认取环境变量 OPENAI_API_KEY)')
    parser.add_argument('-H', '--host', default=os.environ.get('OPENAI_BASE_URL'),
                        help='API 地址(默认取环境变量 OPENAI_BASE_URL)')
    parser.add_argument('-w', '--work-dir', default=None,
                        help='视频生成/发布的工作目录(默认与输出目录相同)')
    parser.add_argument('--no-publish', action='store_true', help='只生成视频，不发布')
    parser.add_argument('-v', '--verbose', action='store_true', help='输出调试日志')
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
    )

    if not args.prefix.endswith('：'):
        args.prefix += '：'
    src_dir = Path(args.src_dir).resolve()
    out_dir = Path(args.out_dir).resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    if not src_dir.is_dir():
        raise SystemExit(f'目录不存在: {src_dir}')

    files = gen_md_files(src_dir, args.num)
    logger.info('共找到 %d 个 MD 文件', len(files))

    client = OpenAIClient(
        api_key=args.key, 
        base_url=args.host, 
        stream=True,
        no_think=True,
    )

    failed = []
    for src in files:
        title_hint = Path(src).stem
        try:
            md_path = convert_one(client, args.model, src, out_dir, args.prefix, args.retry)
            make_video_and_publish(md_path, work_dir, publish=not args.no_publish)
        except KeyboardInterrupt:
            raise
        except Exception as ex:
            logger.error('处理 %s 失败: %s', title_hint, ex)
            failed.append(title_hint)

    if failed:
        logger.error('以下文件处理失败: %s', ', '.join(failed))
        sys.exit(1)
    logger.info('全部完成')


if __name__ == '__main__':
    main()