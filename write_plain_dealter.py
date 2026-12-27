#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""write_plain_dealter.py

把给定 MD 目录里随机抽取的文章，调用 BookerMarkdownTool.openai.OpenAIClient
转换成“老实人报”风格的两性情感短篇小说，审核段落字数与总字数，
每十篇合并成一篇保存为一个 MD 文件。

用法示例：
    python write_plain_dealter.py D:\docs\gzh\articles -n 20 -o D:\docs\gzh\out -r 3
        --key sk-xxx --host https://api.example.com/v1 --model gpt-4o

LLM 配置优先从命令行读取，缺省分别从环境变量
OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_CHAT_MODEL 获取。
"""

import argparse
import os
import random
import re
import sys
from pathlib import Path
import traceback
import logging

try:
    from BookerMarkdownTool.openai import OpenAIClient, logger as oai_logger
except Exception as exc:  # noqa: BLE001
    sys.exit(f"[FATAL] 无法导入 BookerMarkdownTool.openai.OpenAIClient: {exc}")

AGENTS_PATH = Path(r"D:/docs/gzh/AGENTS.md")
EXAMPLE_PATH = Path(r"d:/docs/gzh/老实人报示例.md")

NORMAL_MAX = 80      # 普通段落最多 80 字
HINT_MAX = 300       # 提示块最多 300 字
TOTAL_MIN = 2000     # 全文最少 2000 字
TOTAL_MAX = 3000     # 全文最多 3000 字
CHUNK_SIZE = 10      # 每十篇合并成一篇
LAO_PREFIX = "老实人报："

# 按句号、问号、叹号后强制分段（保留标点）
SENT_SPLIT = re.compile(r"(?<=[。！？])")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_requirements() -> str:
    """从 AGENTS.md 提取“老实人报写作要求”一节作为写作要求。"""
    return '''
1.  老实人报的形式为短篇小说，2000-3000 字，内容为两性情感，目的是帮助广大男性同胞摆脱老实人，实现情感自由。
2.  小说正文需要忠实反应原文中的两性知识观点。剧情走向必须是男主或者女主运用了这些知识观点拿到了好的结果，取得成功。
3.  除此之外，可以合理演绎，但不要有违背这些知识观点的剧情。
4.  男主和女主需要起个有吸引力、动听的名字。
5.  正文中不要直接输出这些知识观点，也不要从人物的对白里输出，而是采用融入剧情的方式，由人物的动作行为来表现。
6.  知识观点需要以注释的形式来插入正文。具体来说，在体现该知识观点的剧情下方，以引用块的形式插入，并添加前缀“> 提示：”。不要都堆在最后面。

	示例：
	
	...
	她把地点定在公司楼下那家咖啡馆。陈屿提议过城东一家“挺有氛围”的日料店，离她十二公里。她回：“我下班晚，就近喝杯东西吧，你要是方便就过来。”他沉默了两秒，说好。

    > 提示：第一次见面的地点由谁定、谁迁就谁，会形成后续的默认设置。选自己方便的地点，不是控制对方，而是建立双方都能舒服进入的框架；对方愿不愿意走进这个框架，比他在框架里表现得多好更有信息量。
	
	...

7.  提示块不要超过 300 字，普通段落不要超过 80 字。长段落中间换行。
8.  起个吸引人有网感的标题，添加前缀“老实人报：”。
    '''.strip()


def extract_title(text: str, fallback: str) -> str:
    """取首行 # 标题，没有则用文件名。"""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def drop_title_line(text: str) -> str:
    """去掉开头的 # 标题行，返回剩余正文。"""
    lines = text.splitlines()
    if lines and lines[0].strip().startswith("# "):
        return "\n".join(lines[1:])
    return text


def split_paras(text: str):
    return re.split(r"\n\s*\n", text)


def para_kind_body(para: str):
    """返回 (种类, 正文)，种类为 'hint' 或 'normal'。"""
    p = para.strip()
    if p.startswith("> 提示："):
        return "hint", p[len("> 提示："):].strip()
    return "normal", p


def audit(text: str):
    """审核全文，返回问题描述列表，空列表表示通过。"""
    problems = []
    for para in split_paras(text):
        kind, body = para_kind_body(para)
        if not body:
            continue
        limit = HINT_MAX if kind == "hint" else NORMAL_MAX
        if len(body) > limit:
            problems.append(
                f"{kind}段落超长({len(body)}字，限{limit}字)：{body[:40]}…"
            )
    total = len(text)
    if total < TOTAL_MIN:
        problems.append(f"总字数不足({total}字，需{TOTAL_MIN}-{TOTAL_MAX}字)")
    elif total > TOTAL_MAX:
        problems.append(f"总字数超标({total}字，需{TOTAL_MIN}-{TOTAL_MAX}字)")
    return problems


def fix_long_paras(text: str) -> str:
    """把超长段落强行按句号/问号/叹号拆成多个短段落。"""
    out = []
    for para in split_paras(text):
        kind, body = para_kind_body(para)
        if not body:
            out.append("")
            continue
        limit = HINT_MAX if kind == "hint" else NORMAL_MAX
        prefix = "> 提示：" if kind == "hint" else ""
        if len(body) <= limit:
            out.append(prefix + body if prefix else body)
            continue
        parts = [x for x in SENT_SPLIT.split(body) if x.strip()]
        if not parts:
            parts = [body]
        out.extend(prefix + part for part in parts)
    return "\n\n".join(out)


def build_convert_prompt(title: str, content: str, requirements: str, example: str) -> str:
    return f"""你是一位擅长写网络情感小说的写手。请把下面这篇文章改写成“老实人报”风格的两性情感短篇小说。

【写作要求】
{requirements}

【参考示例】
{example}

【原文标题】
{title}

【原文正文】
{content}

请直接输出小说全文，必须包含标题（前缀“{LAO_PREFIX}”）、正文和以引用块“> 提示：”形式插入正文中的知识点注释，不要输出任何其他说明。
"""


def build_rewrite_prompt(problems, title: str, content: str,
                         requirements: str, example: str) -> str:
    return f"""你是一位擅长写网络情感小说的写手。请把下面这篇文章改写成“老实人报”风格的两性情感短篇小说。

【写作要求】
{requirements}

【参考示例】
{example}

【原文标题】
{title}

【原文正文】
{content}

【上一版本存在的问题，必须修正】
{chr(10).join(" - " + p for p in problems)}

请直接输出重写后的小说全文，必须包含标题（前缀“{LAO_PREFIX}”）、正文和以引用块“> 提示：”形式插入正文中的知识点注释，不要输出任何其他说明。
"""


def convert_one(path, client, model, requirements, example, max_rounds,
                temp, max_tokens):
    """转换单篇，边生成边审核，不通过则本地拆段或让LLM重写。"""
    text = read_text(path)
    title = extract_title(text, path.stem)
    content = drop_title_line(text).strip()
    if not content:
        print(f"[SKIP] {path}: 正文为空")
        return None

    prompt = build_convert_prompt(title, content, requirements, example)
    story = client.call_llm(prompt, model, temp=temp, max_tokens=max_tokens)

    for _ in range(max_rounds):
        problems = audit(story)
        if not problems:
            break
        # 先按要求强行拆超长段落
        story = fix_long_paras(story)
        problems = audit(story)
        if not problems:
            break
        # 总字数仍不达标，交给LLM重写
        prompt = build_rewrite_prompt(problems, title, content, requirements, example)
        story = client.call_llm(prompt, model, temp=temp, max_tokens=max_tokens)

    remaining = audit(story)
    if remaining:
        print(f"[WARN] {path.name}: 审核未完全通过，已保留最后一版：{remaining[0]}")
    return title, story


def cn_index(n: int) -> str:
    """中文序号：1->一，11->十一，20->二十。"""
    nums = "零一二三四五六七八九十"
    if 1 <= n <= 10:
        return nums[n]
    if n < 20:
        return "十" + (nums[n - 10] if n > 10 else "")
    if n < 100:
        return nums[n // 10] + "十" + (nums[n % 10] if n % 10 else "")
    return str(n)


def strip_lao_prefix(title: str) -> str:
    return title[len(LAO_PREFIX):].strip() if title.startswith(LAO_PREFIX) else title.strip()


def safe_name(name: str) -> str:
    """把标题转成安全的文件名（去掉尾部 .md，替换非法字符）。"""
    name = name.strip().removesuffix(".md")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(" .")
    for reserved in ("CON", "PRN", "AUX", "NUL", "COM1", "LPT1"):
        if name.upper() == reserved:
            name = "_" + name
    return name or "合集"


def merge_stories(stories):
    """把最多10篇故事合并成一篇，遵照《老实人报合并要求》。

    stories: list[(title, body)]
    返回 (merged_title, merged_text)
    """
    merged_title = LAO_PREFIX + strip_lao_prefix(stories[0][0])
    lines = [f"# {merged_title}", ""]
    lines.append("> 以下是若干篇“老实人报”风格情感短篇的合集，每节内容均照原文保留，不做改动，供连续阅读。")
    lines.append("")
    for i, (title, body) in enumerate(stories, 1):
        lines.append("---")
        lines.append(f"{cn_index(i)}、{strip_lao_prefix(title)}")
        lines.append("")
        # 每节照搬原文章内容；各节自带的 # 标题行已由节标题“{序号}、{标题}”承担，这里去掉
        lines.append(drop_title_line(body).strip())
        lines.append("")
    return merged_title, "\n".join(lines)


def main():
    oai_logger.setLevel(logging.DEBUG)
    ap = argparse.ArgumentParser(description="MD文章转“老实人报”情感故事并按十篇合并保存")
    ap.add_argument("md_dir", nargs="?", default=".", help="MD源目录，默认当前目录")
    ap.add_argument("-n", "--count", type=int, default=None,
                    help="随机读取的MD文件数量，默认全部读取")
    ap.add_argument("-o", "--out", default=".", help="输出目录，默认当前目录")
    ap.add_argument("-r", "--max-review", type=int, default=3,
                    help="审核最大次数，默认3")
    ap.add_argument("--key", default=os.environ.get("OPENAI_API_KEY"),
                    help="LLM KEY，默认环境变量 OPENAI_API_KEY")
    ap.add_argument("--host", default=os.environ.get("OPENAI_BASE_URL"),
                    help="LLM地址，默认环境变量 OPENAI_BASE_URL")
    ap.add_argument("--model", default=os.environ.get("OPENAI_CHAT_MODEL"),
                    help="模型名称，默认环境变量 OPENAI_CHAT_MODEL")
    ap.add_argument("--temp", type=float, default=0.7, help="采样温度，默认0.7")
    ap.add_argument("--max-tokens", type=int, default=4096,
                    help="单次生成最大token数，默认4096")
    args = ap.parse_args()

    if not args.key or not args.host or not args.model:
        sys.exit(
            "[FATAL] 缺少 LLM 配置，请通过 --key/--host/--model 或环境变量 "
            "OPENAI_API_KEY/OPENAI_BASE_URL/OPENAI_CHAT_MODEL 提供"
        )

    client = OpenAIClient(
        api_key=args.key, 
        base_url=args.host,
        no_think=True,
        stream=True,
    )
    requirements = load_requirements()
    example = read_text(EXAMPLE_PATH)

    src = Path(args.md_dir)
    if not src.is_dir():
        sys.exit(f"[FATAL] MD目录不存在: {src}")
    files = sorted(p for p in src.glob("*.md") if p.is_file())
    if not files:
        sys.exit(f"[FATAL] 目录下没有MD文件: {src}")

    k = args.count if args.count else len(files)
    k = max(1, min(k, len(files)))
    picked = random.sample(files, k)
    picked.sort()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    stories = []
    for idx, path in enumerate(picked, 1):
        print(f"[{idx}/{k}] 转换: {path.name}")
        try:
            result = convert_one(path, client, args.model, requirements, example,
                                 args.max_review, args.temp, args.max_tokens)
        except Exception as exc:  # noqa: BLE001
            print(f"[ERR] {path.name}")
            traceback.print_exc(exc)
            continue
        if result:
            stories.append(result)
            print(f"      OK: {result[0]}")

    if not stories:
        sys.exit("[FATAL] 没有成功转换任何文章")

    saved = []
    for start in range(0, len(stories), CHUNK_SIZE):
        chunk = stories[start:start + CHUNK_SIZE]
        merged_title, merged_text = merge_stories(chunk)
        fpath = out_dir / (safe_name(merged_title) + ".md")
        fpath.write_text(merged_text, encoding="utf-8")
        saved.append(fpath)
        print(f"[SAVE] {fpath} ({len(chunk)}篇, {len(merged_text)}字)")

    print(f"\n完成：转换 {len(stories)} 篇，合并保存 {len(saved)} 个文件到 {out_dir}")


if __name__ == "__main__":
    main()
