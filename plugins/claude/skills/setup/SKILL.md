---
name: setup
description: 主动助理（foreman）的安装、升级、改设置和排查。首次使用时安装；用户说「升级」「更新」「有没有新版」「现在是什么版本」，指的是主动助理或 foreman 时使用；想改简报的时间、内容、节奏、免打扰、暂停或恢复、信息源、偏好、忽略哪类事、代码仓库时使用；简报没来、卡片不动、报错时也用它。
argument-hint: "[想改什么，或遇到什么问题]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), Read, AskUserQuestion
---

对方可能不是技术人员：先用一句话说清要做什么、为什么，再动手；一次不要问太多；不说配置项的英文名。

`FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`，用 Bash 工具运行（不用 PowerShell），写完整路径、一次只跑一条，不要赋给变量或和别的命令拼在一起，否则会多弹授权。说明文件在 `${CLAUDE_PLUGIN_ROOT}/plugins/claude/skills/setup/` 下，用到哪个读哪个。

用户的话：$ARGUMENTS

按情况走一条：

1. **要升级、更新，或问版本** → 读 upgrade.md。只说了「升级」两个字、对话里又在谈别的软件或项目时，先问一句是不是要升级主动助理。
2. **遇到问题**（简报没来、卡片不动、报错、要体检）→ 读 doctor.md。
3. **说清了要改什么** → 读 change.md，从「保存」一节开始，不用先看现状、不用采访。
4. **其他情况** → 运行 `FM overview`：
   - 报错说还没有建看板，或者输出 NEED_PYTHON → 没装好，读 install.md。
   - 正常输出 → 已经装好，读 change.md，从「采访」一节开始。

用户指名要重做某个安装步骤（授权、看板、通知机器人）时，读 install.md 里对应的一节。
