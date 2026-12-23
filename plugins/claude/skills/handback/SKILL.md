---
name: handback
description: 把人工接管的主动助理（foreman）卡片交还给后台继续。用户在接管的会话里说「做完了交还」「让后台接着做」时使用。
argument-hint: "[补充说明]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), AskUserQuestion
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`，用 Bash 工具运行（不用 PowerShell），写完整路径、一次只跑一条，不要赋给变量或和别的命令拼在一起，否则会多弹授权。用户的补充说明：$ARGUMENTS

1. 当前会话 ID 是 `${CLAUDE_SESSION_ID}`。运行 `FM cards --json`，找 `会话` 等于它的那张卡。
   找不到就列出 `接管中` 为 true 的卡片让用户选；一张都没有就告诉用户没有接管中的卡片，结束。
2. 用 AskUserQuestion 问怎么交还（用户已经说清楚就不用问）：
   - 已完成（done）：后台不再改动，只整理产物并交付到看板
   - 按我改的继续（continue）：后台接着你改过的内容执行到交付
   - 重新出 plan（replan）：按最新情况重写方案，再交给你审核
3. 运行 `FM handback <方式> <卡片id> --note "<补充说明>"`，没有补充说明就不带 --note。
4. 告诉用户：后台会在几分钟内接手，它从这个会话分出一个新会话继续，所以这个窗口可以不关；但交还之后在这里再说的话，后台看不到。
