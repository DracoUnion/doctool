# -*- coding: utf-8 -*-
"""
start_task.py

根据 action 参数启动或关闭一组后台任务（start_task.ps1 的等效 Python 版本）。

每个任务用唯一标记 --pwshtask=<名称> 标识，通过 WMI 查询进程命令行即可判断是否已运行。

用法:
    python start_task.py [on|off]
    不传参数或传 "on"：启动尚未运行的后台任务
    其它值：停止所有后台任务
"""

import base64
import json
import re
import subprocess
import sys

# 命令行标识前缀（用于识别后台进程）
MARKER_PREFIX = "--pwshtask"

# 任务定义：名称 -> 命令（字符串）
TASKS = {
    "gdmisc": r'pwsh C:\Users\Administrator\pdf-ocr-trans-gdcc.ps1',
    # "transformers": r'code-tool.exe -D -TN   book D:\src\code2doc\transformers\ -th 32  -pl 50',
    "pytorch": r'code-tool.exe -D -TN   book D:\src\code2doc\pytorch\ -th 32  -pl 50',
    # "AutoGPT": r'code-tool.exe -D -TN   book D:\src\code2doc\AutoGPT\ -th 32  -pl 50',
    "DB-GPT": r'code-tool.exe -D -TN   book D:\src\code2doc\DB-GPT\ -th 32  -pl 50',
    "loopx": r'code-tool.exe -D -TN   book D:\src\code2doc\loopx\ -th 32  -pl 50',
    # "0voice__interview_internal_reference": r'code-tool.exe -D -TN   book e:\py10000\0voice__interview_internal_reference -th 32  -pl 50',
    # "0x4m4__hexstrike-ai": r'code-tool.exe -D -TN   book e:\py10000\0x4m4__hexstrike-ai -th 32  -pl 50',
    # "0xAX__linux-insides": r'code-tool.exe -D -TN   book e:\py10000\0xAX__linux-insides -th 32  -pl 50',
    # "1Panel-dev__MaxKB": r'code-tool.exe -D -TN   book e:\py10000\1Panel-dev__MaxKB -th 32  -pl 50',
    # "2025Emma__vibe-coding-cn": r'code-tool.exe -D -TN   book e:\py10000\2025Emma__vibe-coding-cn -th 32  -pl 50',
    # "2noise__ChatTTS": r'code-tool.exe -D -TN   book e:\py10000\2noise__ChatTTS -th 32  -pl 50',
    # "3b1b__manim": r'code-tool.exe -D -TN   book e:\py10000\3b1b__manim -th 32  -pl 50',
    # "3b1b__videos": r'code-tool.exe -D -TN   book e:\py10000\3b1b__videos -th 32  -pl 50',
    # "521xueweihan__GitHub520": r'code-tool.exe -D -TN   book e:\py10000\521xueweihan__GitHub520 -th 32  -pl 50',
    # "521xueweihan__HelloGitHub": r'code-tool.exe -D -TN   book e:\py10000\521xueweihan__HelloGitHub -th 32  -pl 50',
    # "567-labs__instructor": r'code-tool.exe -D -TN   book e:\py10000\567-labs__instructor -th 32  -pl 50',
    # "666ghj__BettaFish": r'code-tool.exe -D -TN   book e:\py10000\666ghj__BettaFish -th 32  -pl 50',
    # "666ghj__MiroFish": r'code-tool.exe -D -TN   book e:\py10000\666ghj__MiroFish -th 32  -pl 50',
    # "9001__copyparty": r'code-tool.exe -D -TN   book e:\py10000\9001__copyparty -th 32  -pl 50',
    # "abetlen__llama-cpp-python": r'code-tool.exe -D -TN   book e:\py10000\abetlen__llama-cpp-python -th 32  -pl 50',
    # "abi__screenshot-to-code": r'code-tool.exe -D -TN   book e:\py10000\abi__screenshot-to-code -th 32  -pl 50',
    # "aboul3la__Sublist3r": r'code-tool.exe -D -TN   book e:\py10000\aboul3la__Sublist3r -th 32  -pl 50',
    # "abus-aikorea__voice-pro": r'code-tool.exe -D -TN   book e:\py10000\abus-aikorea__voice-pro -th 32  -pl 50',
    # "ACE-Music__ACE-Step-1.5": r'code-tool.exe -D -TN   book e:\py10000\ACE-Music__ACE-Step-1.5 -th 32  -pl 50',
    # "acheong08__ChatGPT": r'code-tool.exe -D -TN   book e:\py10000\acheong08__ChatGPT -th 32  -pl 50',
    # "Acly__krita-ai-diffusion": r'code-tool.exe -D -TN   book e:\py10000\Acly__krita-ai-diffusion -th 32  -pl 50',
    # "ActivityWatch__activitywatch": r'code-tool.exe -D -TN   book e:\py10000\ActivityWatch__activitywatch -th 32  -pl 50',
    # "aden-hive__hive": r'code-tool.exe -D -TN   book e:\py10000\aden-hive__hive -th 32  -pl 50',
    # "adobe-fonts__source-han-sans": r'code-tool.exe -D -TN   book e:\py10000\adobe-fonts__source-han-sans -th 32  -pl 50',
    # "ageitgey__face_recognition": r'code-tool.exe -D -TN   book e:\py10000\ageitgey__face_recognition -th 32  -pl 50',
    # "agent0ai__agent-zero": r'code-tool.exe -D -TN   book e:\py10000\agent0ai__agent-zero -th 32  -pl 50',
    # "Agents365-ai__drawio-skill": r'code-tool.exe -D -TN   book e:\py10000\Agents365-ai__drawio-skill -th 32  -pl 50',
    # "agentscope-ai__agentscope": r'code-tool.exe -D -TN   book e:\py10000\agentscope-ai__agentscope -th 32  -pl 50',
    # "agentscope-ai__QwenPaw": r'code-tool.exe -D -TN   book e:\py10000\agentscope-ai__QwenPaw -th 32  -pl 50',
    # "agentskills__agentskills": r'code-tool.exe -D -TN   book e:\py10000\agentskills__agentskills -th 32  -pl 50',
    # "agno-agi__agno": r'code-tool.exe -D -TN   book e:\py10000\agno-agi__agno -th 32  -pl 50',
    # "AgriciDaniel__claude-ads": r'code-tool.exe -D -TN   book e:\py10000\AgriciDaniel__claude-ads -th 32  -pl 50',
    # "AgriciDaniel__claude-obsidian": r'code-tool.exe -D -TN   book e:\py10000\AgriciDaniel__claude-obsidian -th 32  -pl 50',
    # "AgriciDaniel__claude-seo": r'code-tool.exe -D -TN   book e:\py10000\AgriciDaniel__claude-seo -th 32  -pl 50',
    # "ahujasid__mcp-for-blender": r'code-tool.exe -D -TN   book e:\py10000\ahujasid__mcp-for-blender -th 32  -pl 50',
    # "ai-job-search-dev__ai-job-search": r'code-tool.exe -D -TN   book e:\py10000\ai-job-search-dev__ai-job-search -th 32  -pl 50',
    # "Aider-AI__aider": r'code-tool.exe -D -TN   book e:\py10000\Aider-AI__aider -th 32  -pl 50',
    # "AIGC-Audio__AudioGPT": r'code-tool.exe -D -TN   book e:\py10000\AIGC-Audio__AudioGPT -th 32  -pl 50',
    # "aiming-lab__AutoResearchClaw": r'code-tool.exe -D -TN   book e:\py10000\aiming-lab__AutoResearchClaw -th 32  -pl 50',
    # "aio-libs__aiohttp": r'code-tool.exe -D -TN   book e:\py10000\aio-libs__aiohttp -th 32  -pl 50',
    # "airbytehq__airbyte": r'code-tool.exe -D -TN   book e:\py10000\airbytehq__airbyte -th 32  -pl 50',
    # "akfamily__akshare": r'code-tool.exe -D -TN   book e:\py10000\akfamily__akshare -th 32  -pl 50',
    # "albumentations-team__albumentations": r'code-tool.exe -D -TN   book e:\py10000\albumentations-team__albumentations -th 32  -pl 50',
    # "alchaincyf__nuwa-skill": r'code-tool.exe -D -TN   book e:\py10000\alchaincyf__nuwa-skill -th 32  -pl 50',
    # "aleju__imgaug": r'code-tool.exe -D -TN   book e:\py10000\aleju__imgaug -th 32  -pl 50',
    # "AlessandroZ__LaZagne": r'code-tool.exe -D -TN   book e:\py10000\AlessandroZ__LaZagne -th 32  -pl 50',
    # "alexjc__neural-enhance": r'code-tool.exe -D -TN   book e:\py10000\alexjc__neural-enhance -th 32  -pl 50',
    # "alexta69__metube": r'code-tool.exe -D -TN   book e:\py10000\alexta69__metube -th 32  -pl 50',
    # "Alibaba-NLP__DeepResearch": r'code-tool.exe -D -TN   book e:\py10000\Alibaba-NLP__DeepResearch -th 32  -pl 50',
    # "alicevision__Meshroom": r'code-tool.exe -D -TN   book e:\py10000\alicevision__Meshroom -th 32  -pl 50',
    # "alievk__avatarify-python": r'code-tool.exe -D -TN   book e:\py10000\alievk__avatarify-python -th 32  -pl 50',
    # "alirezarezvani__claude-skills": r'code-tool.exe -D -TN   book e:\py10000\alirezarezvani__claude-skills -th 32  -pl 50',
    # "Alishahryar1__free-claude-code": r'code-tool.exe -D -TN   book e:\py10000\Alishahryar1__free-claude-code -th 32  -pl 50',
    # "allenai__allennlp": r'code-tool.exe -D -TN   book e:\py10000\allenai__allennlp -th 32  -pl 50',
    # "allenai__olmocr": r'code-tool.exe -D -TN   book e:\py10000\allenai__olmocr -th 32  -pl 50',
    # "amueller__word_cloud": r'code-tool.exe -D -TN   book e:\py10000\amueller__word_cloud -th 32  -pl 50',
    # "anbeime__skill": r'code-tool.exe -D -TN   book e:\py10000\anbeime__skill -th 32  -pl 50',
    # "anderspitman__awesome-tunneling": r'code-tool.exe -D -TN   book e:\py10000\anderspitman__awesome-tunneling -th 32  -pl 50',
    # "andkret__Cookbook": r'code-tool.exe -D -TN   book e:\py10000\andkret__Cookbook -th 32  -pl 50',
    # "andrewyng__aisuite": r'code-tool.exe -D -TN   book e:\py10000\andrewyng__aisuite -th 32  -pl 50',
    # "Anionex__banana-slides": r'code-tool.exe -D -TN   book e:\py10000\Anionex__banana-slides -th 32  -pl 50',
    # "Anjok07__ultimatevocalremovergui": r'code-tool.exe -D -TN   book e:\py10000\Anjok07__ultimatevocalremovergui -th 32  -pl 50',
    # "ansible__ansible": r'code-tool.exe -D -TN   book e:\py10000\ansible__ansible -th 32  -pl 50',
    # "ansible__awx": r'code-tool.exe -D -TN   book e:\py10000\ansible__awx -th 32  -pl 50',
    # "anthropics__claude-for-legal": r'code-tool.exe -D -TN   book e:\py10000\anthropics__claude-for-legal -th 32  -pl 50',
    # "anthropics__claude-plugins-official": r'code-tool.exe -D -TN   book e:\py10000\anthropics__claude-plugins-official -th 32  -pl 50',
    # "anthropics__claude-quickstarts": r'code-tool.exe -D -TN   book e:\py10000\anthropics__claude-quickstarts -th 32  -pl 50',
    # "anthropics__financial-services": r'code-tool.exe -D -TN   book e:\py10000\anthropics__financial-services -th 32  -pl 50',
    # "anthropics__knowledge-work-plugins": r'code-tool.exe -D -TN   book e:\py10000\anthropics__knowledge-work-plugins -th 32  -pl 50',
    # "anthropics__skills": r'code-tool.exe -D -TN   book e:\py10000\anthropics__skills -th 32  -pl 50',
    # "antoniaci__blackbird": r'code-tool.exe -D -TN   book e:\py10000\antoniaci__blackbird -th 32  -pl 50',
    # "AntonOsika__gpt-engineer": r'code-tool.exe -D -TN   book e:\py10000\AntonOsika__gpt-engineer -th 32  -pl 50',
    # "apache__airflow": r'code-tool.exe -D -TN   book e:\py10000\apache__airflow -th 32  -pl 50',
    # "apache__superset": r'code-tool.exe -D -TN   book e:\py10000\apache__superset -th 32  -pl 50',
    # "apache__tvm": r'code-tool.exe -D -TN   book e:\py10000\apache__tvm -th 32  -pl 50',
    # "apachecn__ailearning": r'code-tool.exe -D -TN   book e:\py10000\apachecn__ailearning -th 32  -pl 50',
    # "apple-aiml-research__ml-stable-diffusion": r'code-tool.exe -D -TN   book e:\py10000\apple-aiml-research__ml-stable-diffusion -th 32  -pl 50',
    # "apprenticeharper__DeDRM_tools": r'code-tool.exe -D -TN   book e:\py10000\apprenticeharper__DeDRM_tools -th 32  -pl 50',
    # "arc53__DocsGPT": r'code-tool.exe -D -TN   book e:\py10000\arc53__DocsGPT -th 32  -pl 50',
    # "ArchiveBox__ArchiveBox": r'code-tool.exe -D -TN   book e:\py10000\ArchiveBox__ArchiveBox -th 32  -pl 50',
    # "Arindam200__awesome-ai-apps": r'code-tool.exe -D -TN   book e:\py10000\Arindam200__awesome-ai-apps -th 32  -pl 50',
    # "aristocratos__bpytop": r'code-tool.exe -D -TN   book e:\py10000\aristocratos__bpytop -th 32  -pl 50',
    # "Arize-ai__phoenix": r'code-tool.exe -D -TN   book e:\py10000\Arize-ai__phoenix -th 32  -pl 50',
    # "arxiv-ai-agent": r'code-tool.exe -D -TN   book e:\py10000\arxiv-ai-agent -th 32  -pl 50',
    # "Asabeneh__30-Days-Of-Python": r'code-tool.exe -D -TN   book e:\py10000\Asabeneh__30-Days-Of-Python -th 32  -pl 50',
    # "asgeirtj__system_prompts_leaks": r'code-tool.exe -D -TN   book e:\py10000\asgeirtj__system_prompts_leaks -th 32  -pl 50',
    # "ashishpatel26__500-AI-Agents-Projects": r'code-tool.exe -D -TN   book e:\py10000\ashishpatel26__500-AI-Agents-Projects -th 32  -pl 50',
    # "assafelovic__gpt-researcher": r'code-tool.exe -D -TN   book e:\py10000\assafelovic__gpt-researcher -th 32  -pl 50',
    # "astral-sh__ty": r'code-tool.exe -D -TN   book e:\py10000\astral-sh__ty -th 32  -pl 50',
    # "AstrBotDevs__AstrBot": r'code-tool.exe -D -TN   book e:\py10000\AstrBotDevs__AstrBot -th 32  -pl 50',
    # "asweigart__pyautogui": r'code-tool.exe -D -TN   book e:\py10000\asweigart__pyautogui -th 32  -pl 50',
    # "asxez__DockerDesktop-CN": r'code-tool.exe -D -TN   book e:\py10000\asxez__DockerDesktop-CN -th 32  -pl 50',
    # "AsyncFuncAI__deepwiki-open": r'code-tool.exe -D -TN   book e:\py10000\AsyncFuncAI__deepwiki-open -th 32  -pl 50',
    # "Atarity__deploy-your-own-saas": r'code-tool.exe -D -TN   book e:\py10000\Atarity__deploy-your-own-saas -th 32  -pl 50',
    # "ATH-MaaS__Pixelle-Video": r'code-tool.exe -D -TN   book e:\py10000\ATH-MaaS__Pixelle-Video -th 32  -pl 50',
    # "AtsushiSakai__PythonRobotics": r'code-tool.exe -D -TN   book e:\py10000\AtsushiSakai__PythonRobotics -th 32  -pl 50',
    # "autogluon__autogluon": r'code-tool.exe -D -TN   book e:\py10000\autogluon__autogluon -th 32  -pl 50',
    # "AUTOMATIC1111__stable-diffusion-webui": r'code-tool.exe -D -TN   book e:\py10000\AUTOMATIC1111__stable-diffusion-webui -th 32  -pl 50',
    # "Avaiga__taipy": r'code-tool.exe -D -TN   book e:\py10000\Avaiga__taipy -th 32  -pl 50',
    # "avgupta456__github-trends": r'code-tool.exe -D -TN   book e:\py10000\avgupta456__github-trends -th 32  -pl 50',

    # "arxiv2601": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202601\ --threads 32',
    # "arxiv2602": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202602\ --threads 32',
    # "arxiv2603": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202603\ --threads 32',
    # "arxiv2604": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202604\ --threads 32',
    # "arxiv2605": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202605\ --threads 32',
    # "arxiv2606": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202606\ --threads 32',
    # "arxiv2607": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202607\ --threads 32',
    # "arxiv2608": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202608\ --threads 32',
    # "arxiv2609": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202609\ --threads 32',
    # "arxiv2610": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202610\ --threads 32',
    # "arxiv2611": r'paper-tool.exe -D -TN -mt 300_000 textbook D:\docs\arxiv-ai-agent\202611\ --threads 32',

}


def run_pwsh(script):
    """用 powershell 执行一段脚本，优先 pwsh，失败则回退 powershell.exe。"""
    last_error = None
    for candidate in ("pwsh", "powershell.exe"):
        try:
            return subprocess.run(
                [candidate, "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError as exc:
            last_error = exc
    raise last_error


def get_task_processes(name):
    """返回匹配任务标记的进程列表：[(pid, commandline), ...]"""
    pattern = re.compile(re.escape(MARKER_PREFIX) + "=" + re.escape(name) + r"\s")

    script = (
        "Get-CimInstance Win32_Process "
        "| Where-Object { $_.Name -eq 'pwsh.exe' -or $_.Name -eq 'powershell.exe' } "
        "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )

    try:
        result = run_pwsh(script)
    except FileNotFoundError:
        return []

    output = result.stdout.strip()
    if not output:
        return []

    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        return []

    if isinstance(data, dict):
        data = [data]

    matches = []
    for item in data or []:
        cmdline = item.get("CommandLine") or ""
        pid = item.get("ProcessId")
        if pattern.search(cmdline):
            matches.append((pid, cmdline))
    return matches


def test_task_running(name):
    return bool(get_task_processes(name))


def start_task(name, command):
    # 1) 把原始命令编码为 Base64（UTF-16LE），避免引号转义问题
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")

    # 2) 生成真正执行的脚本：先解码再 Invoke-Expression
    inner_script = (
        "$__cmd=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('"
        + encoded
        + "')); Invoke-Expression $__cmd"
    )

    # 3) 第一行放入标识注释，供后续检测使用
    script_text = "# " + MARKER_PREFIX + "=" + name + "\n" + inner_script

    # 4) 转义脚本中的双引号（Base64 方案下通常无引号，保底处理）
    escaped = script_text.replace('"', '\\"')

    # 5) 构造 -Command 参数并后台启动（无窗口，等价于 -WindowStyle Hidden）
    try:
        subprocess.Popen(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command", escaped],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", escaped],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def stop_task(name):
    procs = get_task_processes(name)
    if not procs:
        return False

    for pid, _ in procs:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            continue
        script = "Stop-Process -Id " + str(pid) + " -Force -ErrorAction SilentlyContinue"
        try:
            run_pwsh(script)
        except Exception:
            pass
    return True


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    action = sys.argv[1] if len(sys.argv) > 1 else "on"

    if action == "on":
        for name, command in TASKS.items():
            if test_task_running(name):
                print("[跳过] " + name + " 已在后台运行")
            else:
                print("[启动] " + name)
                start_task(name, command)
        print("全部检查完成。")
    else:
        for name in TASKS:
            if stop_task(name):
                print("[停止] " + name)
            else:
                print("[跳过] " + name + " 未在运行")
        print("全部停止完成。")


if __name__ == "__main__":
    main()
