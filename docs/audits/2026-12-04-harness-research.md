**Scope.** Pages were fetched 2026-12-04. Some hosts are off your allowlist but first-party: learn.chatgpt.com (developers.openai.com/codex now 308s there), openai.com/index, openai.github.io, anthropic.com/research and aistudio.google.com (ai.google.dev redirects there). openrouter.ai and api-docs.deepseek.com were allowed. The Anthropic memory tool is not covered.

**Source key.**
- CC = code.claude.com/docs/en/: [SA] sub-agents, [TM] agent-teams, [XS] cross-session-messaging, [TR] tools-reference, [HK] hooks, [IM] interactive-mode, [PC] prompt-caching, [CW] context-window, [MC] model-config, [CP] checkpointing, [SS] sessions, [PM] permission-modes, [SB] sandboxing
- platform.claude.com/docs/en/build-with-claude/: [CE] context-editing, [CMP] compaction, [TH] thinking
- [ATU] anthropic.com/engineering/advanced-tool-use
- learn.chatgpt.com/docs/: [CXC] developer-commands, [CXS] agent-approvals-security, [CXA] agent-configuration/subagents
- [LOOP] openai.com/index/unrolling-the-codex-agent-loop/
- [SDK] openai.github.io/openai-agents-python/
- [OAI] developers.openai.com/api/docs/guides/ (reasoning, compaction, function-calling, tools-tool-search)

## 1. Sub-agents and teams
- **Isolation and what returns.** The parent gets only the subagent's final result, never its intermediate calls [TR].
  - A fresh subagent sees its system prompt, the task message, CLAUDE.md, a git status and preloaded skills. It gets no parent history.
  - A *fork* inherits the parent's history, prompt, tools and model, so its first request hits the parent's cache. It also returns only its final result. [SA]
- **Background runs and notifications.** Subagents run in the background by default. Results arrive "as a completion notification in a later turn."
  - Their permission prompts surface in the main session and name the agent. Esc denies that single call without stopping the agent. [SA]
- **Messaging a running agent.**
  - The parent uses `SendMessage` with the agent's ID or name. A subagent treats its launcher's messages as "mid-task course corrections", but never as user approval.
  - Messaging a finished agent resumes it with full history and a warm cache. Agents the user stopped refuse messages.
  - Named agents get a sibling-roster reminder. [SA]
- **Delivery timing.** For in-session subagents this is not stated.
  - For cross-session messages it is "between tool calls during an active turn", and an idle recipient starts a new turn.
  - Peer messages can't approve permissions or run slash commands. They are throttled: 50 queued, deduplicated, rate-limited per sender. [XS]
- **Limits and safeguards.**
  - Nesting depth 3; at least 20 concurrent subagents.
  - `maxTurns` returns partial output that can be resumed.
  - Each subagent auto-compacts on its own.
  - Final reports are scanned (imitated system tags escaped) before the parent reads them. [SA]
- **Agent teams.**
  - Each agent has a JSON-file mailbox, "delivered automatically".
  - On going idle, a teammate notifies the lead with its final answer; on an API error it sends the error.
  - A shared task list tracks dependencies. Esc on a teammate's transcript interrupts its turn.
  - The auto-mode classifier screens `SendMessage` and treats relayed approvals as untrusted. [TM]
- **Codex.** Agents can spawn, send, resume, wait and close (exact tool names not given). Children inherit the parent's sandbox and approvals. [CXA]

## 2. Hooks [HK]
- **Events (34).** PreToolUse, PermissionRequest, PostToolUse(/Failure), PostToolBatch, UserPromptSubmit, Stop, SubagentStart/Stop, Pre/PostCompact, SessionStart(`compact`), TeammateIdle, TaskCompleted.
- **Hook types.** command, http, mcp_tool, prompt (a single model call), agent.
- **Controls.**
  - PreToolUse can return allow/deny/ask/defer plus `updatedInput`.
  - Exit 2 blocks the action and sends stderr to the model; on Stop it forces continuation.
  - `additionalContext` arrives as a system reminder.
  - An `asyncRewake` hook runs in the background and wakes the model.
- **Uses.** Invariants, formatters, and evidence gates on Stop. https://code.claude.com/docs/en/best-practices

## 3. Context management
- **Auto-compaction.** CC compacts at the model's context limit. Native-1M models default to `auto`=400K, which fires at about 367K. The window can be set per subagent. [MC]
- **What survives compaction.** CC re-injects:
  - CLAUDE.md, memory, skill descriptions, a fresh git status and the plan file.
  - The 5 most recently modified files (over 5k tokens, a path reference only).
  - Skill bodies, up to 5k each and 25k total.
  - Notes on still-running background tasks. [CW]
- **Compaction reuses the cache.** The summary request is the cached prefix plus an appended instruction. Rewind truncates back to a cached prefix. "Summarize from/up to here" compacts only part of the conversation. [PC][CP]
- **Output caps.**
  - Bash: about 30k characters inline, otherwise a file path plus a 2k preview. Failures get a 10k head-and-tail excerpt.
  - Read: 25k tokens per call.
  - Glob: 100 results plus a truncation flag. [TR]
- **Deferred tools.**
  - CC: MCP tool search is on by default. The tool list is frozen at the first request, so an MCP server connecting later doesn't bust the cache. [PC]
  - Anthropic API: tool tokens fell from 77k to 8.7k. Use it from 10+ tools and keep the 3–5 most-used loaded. [ATU]
  - OpenAI: `tool_search` with `defer_loading`. [OAI]
- **Server-side context management.**
  - Context editing clears old tool results (trigger 100k, keep the last 3). [CE]
  - Compaction can be on demand (`compact-2026-09-04`, block placed first, recent turns kept verbatim, can run in the background) or at a threshold (runs inside the request and drops everything before the block). [CMP]
  - OpenAI: `/responses/compact` returns an opaque encrypted item, and Codex uses it. [OAI][LOOP]
- **Caching discipline.**
  - Order the prompt as system+tools, then project context, then conversation. Append every mid-session change (modes, skills, file notices) as a message.
  - Switching model or effort busts the cache. Images are dropped in batches.
  - Forks share the parent's cache, and same-prefix fan-outs stagger their starts by up to 5s. [PC]
  - Codex resends its full input rather than using `previous_response_id`. It appends config changes as messages and keeps MCP tool order stable. [LOOP]

## 4. Steering and interrupts
- **CC.** Pressing Enter mid-turn queues the message.
  - It is delivered "as soon as those tool calls finish, within the same turn". Slash commands wait for the turn to end.
  - Ctrl+Enter sends immediately: it backgrounds waits that can be backgrounded, otherwise it interrupts.
  - Esc stops the current response or tool and keeps the work done, then sends the queue.
  - `/btw` asks a side question without interrupting. [IM]
- **Codex.** Enter injects a "steer" into the running turn, and Tab queues for the next turn. Esc interrupts and submits any pending steer. A double Esc edits the previous message and forks. [CXC] "After next tool call" timing is [unverified].

## 5. Parallel calls, background work, plans
- **Background Bash.** `run_in_background` starts a command in the background, and a command that times out moves there automatically, with its task ID and output file. Unattended runs cap it at 30 minutes. A `PostToolBatch` hook fires per parallel batch. [TR][HK]
- **Monitor.** Streams each stdout or WebSocket line to the model mid-turn, for 5 minutes by default (30 max). [TR]
- **Todo tools.** Off by default on newer models, since "the tools' definitions and reminders take up context." [TR]
- **Codex.** A PTY `exec_command` with `write_stdin` polling, and `parallel_tool_calls`. Whether `update_plan` still ships is [unverified].
- **OpenAI.** `allowed_tools` narrows the callable tools without busting the cache. [OAI]

## 6. Permissions and sandboxing
- **CC modes.** Manual, acceptEdits, plan, auto, dontAsk, bypass.
  - The auto-mode classifier sees user messages and tool calls only.
  - It pauses after 3 consecutive or 20 total blocks. [PM]
  - Error rates: 0.4% false positives, 17% false negatives. https://www.anthropic.com/research/claude-code-auto-mode
- **CC sandbox.** Writes are confined to the working directory and temp. Network goes through a proxy with an allowlist that starts empty. Sandboxed commands are auto-allowed. The runtime is `@anthropic-ai/sandbox-runtime`. [SB]
  - Permission prompts fell 84%. https://www.anthropic.com/engineering/claude-code-sandboxing
- **Codex.** Sandbox modes are read-only, workspace-write and danger-full-access. Approvals are on-request, never or granular. Network is off by default, and `.git`/`.codex` are read-only. [CXS]

## 7. Checkpoints, resume, fork
- **Checkpoints.** Each prompt checkpoints files changed by the edit tools. Bash-only changes and subagent edits are mostly not tracked. [CP]
- **Resume.** Restores history from the last summary, plus the model and permission mode. Background tasks come back only as "didn't finish" notes. `/branch` or `--fork-session` copies the session. [SS]
- **Codex.** `codex resume` and `codex fork`. [CXC]

## 8. OpenAI Agents SDK and Responses API
- **Handoffs vs agents-as-tools.** A handoff passes the full history (trim it with `input_filter`). An agent used as a tool sees only its arguments. [SDK]
- **Guardrails.** Input guardrails run in parallel by default, so tokens are spent before a trip. Output guardrails check only the final agent, and tool guardrails exist too. Tracing captures spans. A compaction session is built in. [SDK]
- **Responses API.**
  - `previous_response_id` still bills all prior input.
  - With `store=false`, reasoning comes back as `encrypted_content`. Replay every output item in order.
  - Strict schemas, `apply_patch` and `shell` tools are available. [OAI]

## 9. Anthropic guidance
- **Building effective agents.** Use simple patterns first, and design tools so they're hard to misuse. https://www.anthropic.com/engineering/building-effective-agents
- **Context engineering.** Retrieve just in time, compact, keep notes files, and have subagents return about 1–2k tokens. https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- **Writing tools.** Namespace tools, offer concise vs detailed formats, paginate and truncate, and write errors that steer. https://www.anthropic.com/engineering/writing-tools-for-agents
- **Multi-agent research.** +90% at about 15x the tokens. Briefs state objective, format, tools and boundaries; outputs go to storage. A poor fit for coding. https://www.anthropic.com/engineering/multi-agent-research-system
- **Long-running agents.** A progress file and a JSON feature list; one feature per session, then test and commit. https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents

## 10. Now-standard features
- **Tool calling.** Programmatic tool calling cut tokens 37%, and tool-use examples raised accuracy from 72% to 90%. [ATU]
- **MCP as code.** Exposing MCP tools as code cut 150k tokens to 2k. https://www.anthropic.com/engineering/code-execution-with-mcp
- **Skills.** Progressive disclosure.
- **Think tool.** Superseded by extended thinking. https://www.anthropic.com/engineering/claude-think-tool
- **Adaptive thinking.** Interleaves between tool calls automatically. [TH]

## 11. Reasoning replay across a tool loop
**(a) OpenRouter** — https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
- **Types.** `reasoning.summary`{summary}, `reasoning.encrypted`{data}, `reasoning.text`{text, signature?}. All carry `id` and `index`.
- **Rule.** "Pass the full reasoning_details block." "The entire sequence of consecutive reasoning blocks must match the outputs generated by the model… you cannot rearrange or modify the sequence."
  - Plain `reasoning`/`reasoning_content` works for models that return raw strings.
  - On the Responses endpoint, keep `content`, `summary`, `signature` and `encrypted_content` unchanged and in order.
- **Keeping only `reasoning.encrypted` breaks that rule.** OpenRouter doesn't state the consequence. Per provider:
  - **Anthropic** [TH]:
    - The signature is "an encrypted copy of the full reasoning".
    - Within a tool turn, blocks must go back "complete and unmodified". You can't "rearrange, edit, or partially drop" them, `redacted_thinking` included, and doing so returns a **400**.
    - Opus 4.5+ and Sonnet 4.6+ keep prior turns' thinking.
    - [unverified] Signed thinking likely maps to `reasoning.text`+`signature`, so keeping only the encrypted blocks would lose it.
  - **OpenAI.** Continuity lives in `encrypted_content`, which OpenRouter requests automatically. Whether encrypted-only is enough is [unverified]. [OAI] says to replay every item.
  - **Gemini.**
    - Length-stop continuation is a `reasoning.encrypted` item with id `gemini-continuation`, sent back "unchanged". On the Messages endpoint these "look like other redacted_thinking blocks, such as thought signatures". https://openrouter.ai/docs/cookbook/evaluate-and-optimize/model-migrations/gemini-4
    - Google (Interactions API, stateless) says: "You MUST always resend all `thought` blocks exactly as they were received." https://aistudio.google.com/docs/thinking
    - [unverified] A 400 on a missing Gemini-3 function-call signature, the `format` values, and any same-provider replay restriction.

**(b) DeepSeek** — https://api-docs.deepseek.com/guides/thinking_mode (examples use `deepseek-flash` and `deepseek-v4-pro`)
- **This contradicts "dropped across turns" when `tools` is present.** "If the request carries the tools parameter: the reasoning_content of all previous turns should be passed back to the API and will be concatenated into the context."
- It "must be fully passed back… in all subsequent requests — even for turns where the model did not perform a tool call." "If your code does not correctly pass back reasoning_content, the API will return a 400 error."
- Without `tools`, it's optional and "will be ignored".
