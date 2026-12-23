---
name: sessions
description: 列出主动助理（foreman）已经产生的卡片会话，查看 plan 和产物，或人工接管其中一张。用户说「看看卡片会话」「接管那张卡」「后台现在在做什么」时使用。
user-invocable: false
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), Read, AskUserQuestion
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`，用 Bash 工具运行（不用 PowerShell），写完整路径、一次只跑一条，不要赋给变量或和别的命令拼在一起，否则会多弹授权。用户给的关键词：$ARGUMENTS

1. 运行 `FM cards --json`。没有结果就说明还没有卡片交给过 agent，结束。
2. 用一张简短的表列给用户：标题、泳道、现在的状态（后台运行中 / 人工接管中 / 进度）、最近活动。有关键词就只列匹配的。
3. 让用户选一张（AskUserQuestion，一次最多 4 个选项，优先放「等我处理」里的；只有一张匹配时直接用它），再问要做什么：
   - **接管**：`FM take <id>`。它会把卡片标成「人工接管中」，后台从此不碰它，并在当前所在的环境打开会话（Rex、iTerm、Ghostty 开新标签，其他终端用系统「终端」，Windows 用 Windows Terminal，桌面端直接跳过去）；返回的 `打开在` 就是位置，告诉用户。
     - 提示后台正在处理时，问用户是等它结束，还是停下来接管；选停下来再加 `--stop`（已做的部分留在会话里）。
     - 返回里 `已打开` 是 false 时，把 `手动打开` 的内容原样给用户。
     - 第一次在这个目录打开时，Claude 会问「是否信任此文件夹」，要用户自己选「是」才会进入会话，先告诉他。
     - 接管成功后提醒一句：做完用 /foreman:handback 交还；点错了运行 `FM cancel <id>` 恢复原状。
   - **只看 plan 和产物**：读 `目录` 下的 plan_v*.md（最新一版）和 产物.html，概括给用户，并给出文件绝对路径。不改任何东西。

不要替用户决定接管哪张，也不要在这里直接修改卡片目录里的文件。

用户看不到这个命令：需要他再来一次时，告诉他直接说想做什么，不要让他输入斜杠命令。
