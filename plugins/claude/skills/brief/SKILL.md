---
name: brief
description: 立即生成一份主动助理（foreman）简报，默认只预览。用户说「现在出一份简报」「看看简报效果」「补跑今天的简报」时使用。
argument-hint: "[预览|推送]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), AskUserQuestion
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`。用户的要求：$ARGUMENTS

- 默认：运行 `FM brief`，把结果原样给用户看。它会真的采集和提炼，但不写看板、不推送，也不影响明天的取数范围。要几分钟，用较长的超时或放后台。
- 只想看排版：`FM brief --sample`，用内置的虚构内容，立刻出结果。
- 明确说要推送或补跑：`FM brief --push`，会往看板写新建议并发通知。用户没有明说时先问一句。
- 指定从什么时候算起：加 `--since 2026-01-15T00:00`。
