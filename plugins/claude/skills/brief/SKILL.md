---
name: brief
description: 立即生成一份主动助理（foreman）简报，默认只预览。用户说「现在出一份简报」「看看简报效果」「补跑今天的简报」时使用。
user-invocable: false
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), AskUserQuestion
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`，用 Bash 工具运行（不用 PowerShell），写完整路径、一次只跑一条，不要赋给变量或和别的命令拼在一起，否则会多弹授权。用户的要求：$ARGUMENTS

- 默认：运行 `FM brief`，把结果原样给用户看。它会真的采集和提炼，但不写看板、不推送，也不影响明天的取数范围。要几分钟，用较长的超时或放后台。
- 设了多份简报、用户说的是其中一份：加上名字，如 `FM brief 收尾`。
- 只想看排版：`FM brief --sample`，用内置的虚构内容，立刻出结果。
- 明确说要推送或补跑：`FM brief --push`，会往看板写新建议并发通知。用户没有明说时先问一句。
- 指定从什么时候算起：加 `--since 2026-01-15T00:00`。

用户看不到这个命令：需要他再来一次时，告诉他直接说想做什么，不要让他输入斜杠命令。
