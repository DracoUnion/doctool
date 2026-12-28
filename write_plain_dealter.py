#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""write_plain_dealter.py

把 MD 目录里的文章转换成“老实人报”风格的两性情感短篇小说，并把单篇合并成合集。

子命令：
    gen    根据给定目录的 MD 文件随机抽取若干篇，调用 LLM 生成单篇老实人报
           （含审核：普通段落≤80字、提示块≤300字、总字数2000-3000字），
           保存到给定输出目录。支持多线程（-j/--jobs）。
    merge  将给定目录中的老实人报按给定数量一组合并成合集，输出到给定输出目录。

LLM 配置优先从命令行读取，缺省分别从环境变量
OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_CHAT_MODEL 获取。

用法示例：
    python write_plain_dealter.py gen D:\\docs\\gzh\\articles -n 20 -o D:\\docs\\gzh\\out -j 4
    python write_plain_dealter.py merge D:\\docs\\gzh\\out -o D:\\docs\\gzh\\merged --group-size 10
"""

import argparse
import os
import random
import re
import sys
import threading
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

try:
    from BookerMarkdownTool.openai import OpenAIClient as OpenAiClient, logger as oai_logger
except Exception as exc:  # noqa: BLE001
    sys.exit(f"[FATAL] 无法导入 BookerMarkdownTool.openai.OpenAIClient: {exc}")

NORMAL_MAX = 80      # 普通段落最多 80 字
HINT_MAX = 300       # 提示块最多 300 字
TOTAL_MIN = 2000     # 全文最少 2000 字
TOTAL_MAX = 3000     # 全文最多 3000 字
LAO_PREFIX = "老实人报："

# 按句号、问号、叹号后强制分段（保留标点）
SENT_SPLIT = re.compile(r"(?<=[。！？])")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ── 写作要求（内联自 AGENTS.md 之“老实人报写作要求”）──
REQUIREMENTS = """1.  老实人报的形式为短篇小说，2000-3000 字，内容为两性情感，目的是帮助广大男性同胞摆脱老实人，实现情感自由。
2.  小说正文需要忠实反应原文中的两性知识观点。剧情走向必须是男主或者女主运用了这些知识观点拿到了好的结果，取得成功。
3.  除此之外，可以合理演绎，但不要有违背这些知识观点的剧情。
4.  男主和女主需要起个有吸引力、动听的名字。
5.  正文中不要直接输出这些知识观点，也不要从人物的对白里输出，而是采用融入剧情的方式，由人物的动作行为来表现。
6.  知识观点需要以注释的形式来插入正文。具体来说，在体现该知识观点的剧情下方，以引用块的形式插入，并添加前缀“> 提示：”。不要都堆在最后面。
7.  提示块不要超过 300 字，普通段落不要超过 80 字。长段落中间换行。
8.  起个吸引人有网感的标题，添加前缀“老实人报：”。"""

# ── 参考示例（内联自 老实人报示例.md）──
EXAMPLE = """# 暗恋算法：我在他面前“刷”了99次脸，他主动了

温以宁把咖啡杯放在沈砚工位旁边的矮柜上时，手没有抖。

这是她连续第十九天在上午十点零七分出现在他视线半径两米之内。沈砚在敲代码，头没抬。温以宁也没看他，拧开自己的保温杯喝了一口，转身走了。全程不超过十二秒，像一杯恰好送到手边的温水，不烫，不凉，喝完就走。

她回到自己工位，打开一个加密的 Excel 文件，在“第19次”那一栏打了一个勾。

“你每天去那边接水，那边的饮水机是镶金了吗？”邻座的同事探过头来。

温以宁面不改色：“那边的水温度刚好。”

同事狐疑地看了一眼她手里冒着热气的杯子。温以宁没有解释。她总不能说，她在做一个实验，实验对象是沈砚，实验方法是每天在他面前出现十二秒，实验周期暂定一个月。

实验的理论依据，是她三周前在一个百科页面上翻到的。那天她本来在查一个别的东西，鼠标滚着滚着，看到一行字，停住了。她盯着那行字看了很久，然后把整个词条从头到尾读了一遍，又顺藤摸瓜点开了词条里引用的两篇元分析。读到半夜，她合上电脑，给自己倒了一杯水，做了一个决定。

> 提示：单纯曝光效应（mere exposure effect）指重复接触某一刺激会提升人对该刺激的好感度。Bornstein（1989）与 Montoya 等（2017）的元分析均确认，曝光频率的增加能够显著提高好感评分。

温以宁暗恋沈砚，已经七个月了。

七个月，足够她把他的作息摸得比自己银行卡余额还清楚：他周三下午会去楼下的便利店买一瓶无糖乌龙茶，周五中午固定在靠窗的第三张桌子吃饭，加班到九点以后会去茶水间泡一杯挂耳。温以宁的工位离他隔了三个组，直线距离不到二十米，但七个月里他们说过的话加起来不超过十句。最完整的一句是“麻烦让一下”，沈砚说的，她让了，然后他走了。

她不是没想过直接一点。但温以宁这个人，做任何事之前都习惯先看数据。她评估了一下自己直接出击的胜率：以她对沈砚的观察，这个男人对“突然的热情”大概率会后退半步，礼貌，疏离，然后把你归类为“需要保持距离的人”。她不想被归进那个文件夹。

所以她选了另一条路。一条看起来更笨、更慢、但数据上更可靠的路。

前三天，沈砚毫无反应。温以宁出现在他旁边的时候，他的视线连屏幕都没离开过。第五天，她弯腰放杯子的时候，他偏了一下头，看了一眼她的杯子，又转回去了。第八天，她刚把杯子放下，他忽然说了一句：“这个矮柜是你买的？”

温以宁心跳快了半拍，面上稳如老狗：“不是，我借用的。”

“哦。”他点点头，“我看你天天用。”

“天天用”三个字，在温以宁的 Excel 里被标成了亮黄色。她的实验记录里多了一行：第8天，对象首次主动发起非必要对话，确认注意到“重复出现”这一行为本身。

第十三天，沈砚在她放下杯子之后，顺手把自己桌上的一包纸巾往她那边推了两厘米。没说话。温以宁拿了，说了谢谢。他“嗯”了一声，继续敲代码。那天晚上她在日记里写：曝光效应起效了。但她也提醒自己，不能高兴太早。她读过那篇元分析的另一部分。

> 提示：单纯曝光效应并不总是线性的。部分研究提示，过度曝光可能导致好感度回落，呈现倒U形曲线。不过元分析证据显示，“倒U形”假设的支持力度弱于“曝光提高好感”这一主效应。

温以宁不确定沈砚的阈值在哪里。所以她给自己划了一条线：每天出现不超过两次，每次不超过二十秒，绝不在他专注的时候制造噪音，绝不在他身边徘徊不走。她把这个策略叫作“低剂量持续给药”。

但计划在第21天差点崩盘。

那天她照常去放杯子，沈砚忽然抬起头，看了她一眼，表情说不上好，也说不上坏，只是眉头微微收着。“温以宁，”他说，“你是不是每天这个点都来？”

温以宁脑子里的警报响了三声。她面上没动：“怎么了？”

“没什么，”他顿了一下，“就是觉得……挺准时的。”

他说完就低头了，耳朵尖有一点点红。温以宁拿着杯子走回工位，一路上脚步很稳，坐下来之后才发现自己手心全是汗。她打开 Excel，在“第21天”后面打了一个问号，然后新建了一列，标题写：阈值警告。她决定第二天停一天，隔一天再去。

第二十三天她没去。第二十四天也没去。第二十五天，上午十点零七分，她端着杯子走过那个矮柜，没有停。沈砚的视线从屏幕上抬起来，跟着她走了两三秒，然后他站起来，走到饮水机旁边，等她接完水，说：“你前两天没来。”

温以宁差点把杯子里的热水泼出来。“……嗯，忙。”

“哦。”他站在那儿，好像还想说什么，最后只说了一句，“那明天来吗？”

温以宁看着他。沈砚被她看得偏了一下头，补了一句：“我的意思是，这边的饮水机确实温度不错。”

温以宁没忍住笑了一下。沈砚看见她笑，自己也笑了一下，很浅，但确实笑了。那天她回到工位，在 Excel 里写了一行字：第25天，实验对象主动询问“明天来吗”。好感度确认上升。实验进入第二阶段。

第二阶段她调整了策略。光“出现”已经不够了，曝光效应的前提是“被注意到”，而沈砚已经注意到她了。接下来她需要让“出现”带上一点积极的联结。她的方法很克制：每次去放杯子，如果沈砚在看她，她就点一下头；如果沈砚在忙，她就放完就走，绝不打扰。偶尔在他加班的时候，她会把一包独立包装的饼干放在那个矮柜上，不看他，也不说“给你的”，放下就走。第三十二天，沈砚在她放下饼干之后，拆开吃了。第三十五天，他主动问她：“你吃不吃？”递过来一盒草莓。温以宁拿了一颗。他说：“甜的。”

温以宁把草莓梗拍下来存进相册。她觉得自己像个采集标本的人，每一个微小的证据都被她收进文件夹里，等待某一天汇总成结论。但沈砚显然不打算让她等到“某一天”。

第三十九天，公司团建，一群人去了郊区的一个民宿。晚上有人起哄玩桌游，温以宁坐在角落，沈砚被拉去当裁判。游戏进行到一半，有人问沈砚：“沈哥，你理想型是什么样的？”

沈砚拿着题卡，想了两秒，说：“没什么特别的。看着顺眼就行。”

“太敷衍了吧！”

他笑了一下，说：“真的。我这个人慢热，得天天见，见着见着就顺眼了。”

温以宁坐在两米外的沙发上，端着一杯柠檬水，耳朵根烧得厉害。她低着头假装看手机，屏幕上是她的 Excel，光标停在“第39天”那一格。她没有打勾。她盯着屏幕看了很久，最后打了一行备注：对象在公开场合描述的理想型特征，与曝光效应高度吻合。巧合吗？然后她锁了屏，抬起头，正好对上沈砚的目光。他很快移开了。

团建结束那天晚上，沈砚走到她旁边，问她要了微信。加上之后，他发来的第一条消息是：“你明天还来放杯子吗？”

温以宁盯着这句话看了半天，回了一个字：“来。”

第二天上午十点零七分，温以宁端着杯子走到矮柜旁边，沈砚已经在那儿了。他靠在柜子边上，手里拿着一瓶水，好像等了有一会儿。温以宁把杯子放下，他开口了：“我有个问题想问你。”

“你说。”

“你一开始天天来这边，是不是故意的？”

温以宁的心跳猛地跳了一拍，但她没有慌。她抬起头看他，很坦然地说：“是。”

沈砚的表情变了一下。温以宁抢在他开口之前说：“但我可以解释。”

“你说。”

“我看了个东西，”她说，“说重复出现会让人更容易有好感。我想试试有没有用。但我也知道不能过度，所以后来我隔了一天没来。那天你问我‘明天来吗’，我就知道有用。”

沈砚沉默了几秒。然后他低下头，笑了一声。那个笑有点无奈，又有点别的什么。“你知道我是什么时候开始注意你的吗？”

温以宁摇头。

“你第八天来放杯子的时候，”他说，“我心想，这个人怎么天天来，还每次都不说话。后来你突然不来了，我那个位置坐得特别不踏实。我跟自己说，她可能是忙。但你忙不忙，你天天从我前面走过，我看得出来。”

他停了一下。“所以你说你故意的，”他看着她，“那我告诉你，你成功了。”

温以宁张了张嘴，没发出声音。她准备了三十九天的 Excel，准备了数据、记录、阈值、阶段总结，但没有准备这一句。

沈砚把水瓶换了一只手拿着，另一只手伸过来，很自然地把她放在矮柜上的杯子往她那边推了推。“明天还来吗？”他问。

“来。”温以宁说。

“那以后别放饼干了，”他说，“直接叫我。”

温以宁后来在那个百科页面的浏览器标签页旁边加了一个新标签，标题只有一个字：成。

> 提示：曝光效应的作用并不要求被注意的刺激具有明确的情感意义。重复的、中性的接触本身就可以提升好感，而一旦好感建立，后续的积极互动会进一步巩固这一效果。"""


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

请直接输出小说全文，Markdown 格式，必须包含标题（前缀“# {LAO_PREFIX}”）、正文和以引用块“> 提示：”形式插入正文中的知识点注释，不要输出任何其他说明。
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

请直接输出重写后的小说全文，Markdown 格式，必须包含标题（前缀“# {LAO_PREFIX}”）、正文和以引用块“> 提示：”形式插入正文中的知识点注释，不要输出任何其他说明。
"""


def convert_one(path, client: OpenAiClient, model, requirements, example, max_rounds,
                temp, max_tokens, retry):
    """转换单篇，边生成边审核，不通过则本地拆段或让LLM重写。

    返回 (title, story) 或 None。
    """
    text = read_text(path)
    title = extract_title(text, path.stem)
    content = drop_title_line(text).strip()
    if not content:
        return None, "正文为空"

    prompt = build_convert_prompt(title, content, requirements, example)
    story = client.call_llm_retry(prompt, model, temp=temp, max_tokens=max_tokens, retry=retry)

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
    note = remaining[0] if remaining else None
    if note:
        print(f"{path.name}: {note}")
    title = extract_title(story, path.stem)
    content = drop_title_line(story).strip()
    return title, content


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


# ── gen 子命令 ──────────────────────────────────────────

def run_gen(args):
    """gen：随机抽取MD→调用LLM转换并审核→保存单篇老实人报到输出目录（多线程）。"""
    if not args.key or not args.host or not args.model:
        sys.exit(
            "[FATAL] 缺少 LLM 配置，请通过 --key/--host/--model 或环境变量 "
            "OPENAI_API_KEY/OPENAI_BASE_URL/OPENAI_CHAT_MODEL 提供"
        )

    client = OpenAiClient(
        api_key=args.key, 
        base_url=args.host,
        stream=True,
        no_think=True,
    )
    requirements = REQUIREMENTS
    example = EXAMPLE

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

    def _tr(path):
        return convert_one(path, client, args.model, requirements, example,
                                 args.max_review, args.temp, args.max_tokens,
                                 args.retry)

    done = 0
    lock = threading.Lock()
    total = len(picked)
    with ThreadPoolExecutor(max_workers=args.threads) as ex:
        futures = {ex.submit(_tr, p): p for p in picked}
        for fut in as_completed(futures):
            title, content = fut.result()
            with lock:
                done += 1
                fname = safe_name(title) + ".md"
                fpath = out_dir / fname
                art = f'# {title}\n\n{content}'
                fpath.write_text(art, encoding="utf-8")
                print(f"[{done}/{total}] 保存: {fpath}")

    print(f"\ngen 完成：共 {total} 篇，输出到 {out_dir}")


# ── merge 子命令 ────────────────────────────────────────

def merge_stories(stories):
    """把一组故事合并成一篇，遵照《老实人报合并要求》。

    stories: list[(title, body)]
    返回 (merged_title, merged_text)
    """
    merged_title = LAO_PREFIX + strip_lao_prefix(stories[0][0])
    lines = [f"# {merged_title}"]
    # lines.append("> 以下是若干篇“老实人报”风格情感短篇的合集，每节内容均照原文保留，不做改动，供连续阅读。")
    # lines.append("")
    for i, (title, body) in enumerate(stories, 1):
        lines.append("---")
        lines.append(f"## {cn_index(i)}、{strip_lao_prefix(title)}")
        lines.append("")
        # 每节照搬原文章内容；各节自带的 # 标题行已由节标题“{序号}、{标题}”承担，这里去掉
        lines.append(drop_title_line(body).strip())
        lines.append("")
    return merged_title, "\n".join(lines)


def run_merge(args):
    """merge：把给定目录中的老实人报按给定数量一组合并，输出到给定输出目录。"""
    src = Path(args.md_dir)
    if not src.is_dir():
        sys.exit(f"[FATAL] MD目录不存在: {src}")
    files = sorted(p for p in src.glob("老实人报：*.md") if p.is_file())
    if not files:
        sys.exit(f"[FATAL] 目录下没有老实人报MD文件: {src}")
    random.shuffle(files)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    groups = []
    for start in range(0, len(files), args.group_size):
        groups.append(files[start:start + args.group_size])

    saved = []
    for gi, group in enumerate(groups, 1):
        stories = []
        for path in group:
            text = read_text(path)
            title = extract_title(text, path.stem)
            body = drop_title_line(text).strip()
            stories.append((title, body))
        merged_title, merged_text = merge_stories(stories)
        fname = safe_name(merged_title) + ".md"
        fpath = out_dir / fname
        fpath.write_text(merged_text, encoding="utf-8")
        saved.append(fpath)
        print(f"[{gi}/{len(groups)}] 合并 {len(group)} 篇 -> {fpath}")

    print(f"\nmerge 完成：{len(files)} 篇，合并为 {len(saved)} 个文件，输出到 {out_dir}")


# ── 主入口 ──────────────────────────────────────────────

def main():
    oai_logger.setLevel(logging.DEBUG)
    ap = argparse.ArgumentParser(description="MD文章转“老实人报”情感故事（gen）并合并（merge）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # gen
    p_gen = sub.add_parser("gen", help="根据MD目录随机抽取并生成单篇老实人报（多线程）")
    p_gen.add_argument("md_dir", nargs="?", default=".", help="MD源目录，默认当前目录")
    p_gen.add_argument("-n", "--count", type=int, default=None,
                       help="随机读取的MD文件数量，默认全部读取")
    p_gen.add_argument("-o", "--out", default=".", help="输出目录，默认当前目录")
    p_gen.add_argument("-mr", "--max-review", type=int, default=3,
                       help="审核最大次数，默认3")
    p_gen.add_argument("-t", "--threads", type=int, default=32,
                       help="并发线程数，默认32")
    p_gen.add_argument("-k", "--key", default=os.environ.get("OPENAI_API_KEY"),
                       help="LLM KEY，默认环境变量 OPENAI_API_KEY")
    p_gen.add_argument("-u", "--host", default=os.environ.get("OPENAI_BASE_URL"),
                       help="LLM地址，默认环境变量 OPENAI_BASE_URL")
    p_gen.add_argument("-m", "--model", default=os.environ.get("OPENAI_CHAT_MODEL"),
                       help="模型名称，默认环境变量 OPENAI_CHAT_MODEL")
    p_gen.add_argument("--temp", type=float, default=0.95, help="采样温度，默认0.95")
    p_gen.add_argument("-mt", "--max-tokens", type=int, default=35000,
                       help="单次生成最大token数，默认35000")
    p_gen.add_argument("-r", "--retry", type=int, default=1_000_000, help="重试次数")
    p_gen.set_defaults(func=run_gen)

    # merge
    p_merge = sub.add_parser("merge", help="将给定目录中的老实人报按数量一组合并成合集")
    p_merge.add_argument("md_dir", nargs="?", default=".", help="老实人报MD目录，默认当前目录")
    p_merge.add_argument("-o", "--out", default=".", help="输出目录，默认当前目录")
    p_merge.add_argument("-g", "--group-size", type=int, default=10,
                         help="每组篇数，默认10")
    p_merge.set_defaults(func=run_merge)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
