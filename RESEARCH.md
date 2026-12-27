<!-- AI-maintained, append-only -->

## R1 — tokensaver: Claude Code plugin with fused Search/Edit/Sql tools. ~15,000 tool roundtrips saved in 5 weeks of daily use — reject

**Artifact:** tokensaver: Claude Code plugin with fused Search/Edit/Sql tools. ~15,000 tool roundtrips saved in 5 weeks of daily use — https://www.reddit.com/r/coolgithubprojects/comments/1xyomi7/tokensaver_claude_code_plugin_with_fused/
**Question:** does it enhance claude-usage-systray?
**What it does:** [inference] Reject: source evidence is only the word 'Reddit'; no README, license, stack or maintenance signal. Claude-usage-systray is a usage telemetry tray app, not a tool-surface optimizer, so the claimed roundtrip savings don't map to an identified gap.
**Evidence:** stored snapshot SHA-256 eb0050f72303bcdbbdc071e2a3bf810c903be8d05cdf09f7c3106f2b6f9878bf; runtime capability [unmeasured].
**Verdict:** reject
**Justification:** [inference] No verifiable gap. The candidate claims a Claude Code plugin fusing Search/Edit/Sql tools to reduce tool roundtrips, but the fetched artifact contains no technical content. The resolved project claude-usage-systray covers Claude Code usage visibility (telemetry/systray display), not tool-call fusion; a plugin altering the tool surface would belong closer to 40_mcp-gateway, and overlap there is unconfirmed. Registry matches (claude_code_to_gist, claude_to_markdown, install, wa-bridge) are term-only 'claude' hits and do not indicate a need. Adopt gate parked on missing evidence; stack fit is unknown and likely outside the listed stack. Cost of evaluating an unverified third-party plugin that rewrites core tools outweighs an unsubstantiated gap. Re-evaluate only if a repository README with license and maintenance signal is retrieved.
**Cost if adopted:** n/a
**Revisit-if:** —
**Ref:** gap:110 rev:55c69704a4264705b6b52fbd3ed5a5cf
source: gap 110
drafted-by: gap loop (claude-opus-5-5, from untrusted evidence)

## R2 — Anthropic studies "Agentic coding and persistent returns to expertise" (2026-06) + "How employment is changing at Anthropic" (2026-10) — adopt (metric definitions only)

**Artifact:** Two Anthropic research reports — https://www.anthropic.com/research/claude-code-expertise (paper + 27-page appendix with classifier prompts) and https://www.anthropic.com/research/employment-at-anthropic (20-page report). Local copies: ~/Downloads/anthropic-studies-81Jg17dQz1A/ [verified: ls pdf/ -> 4 PDFs + .txt extracts].
**Question:** do their metric definitions improve the runway counter (engine/stats.py runway_hours, stoppage_detection) and the CodeBurn efficiency dashboard (engine/codeburn.py)?
**What it does:** The expertise study classifies ~398k interactive Claude Code sessions (Oct 2025–Apr 2026) with Sonnet 4.6 at temp 0.2 over a 25k-char truncated transcript, joined with telemetry (human prompts, tool calls, output tokens, lines added). The employment report measures agent runtime, idle share and reading load from session telemetry inside Anthropic.
**Evidence:**
- Definitions read from the appendix text [verified: sed appendix lines 735-757]: verified success = outcome classifier "Succeeded" AND success-signal >= 4 (a hard signal: matching commit, passing tests, command output matching the goal, explicit user confirmation); hits trouble = failure-signal >= 3; abandoned = troubled AND Failed AND 0 lines of code added. Sample excludes headless (claude -p) sessions, SDK usage and third-party IDE integrations (appendix lines 9-14).
- Employment-report definitions [verified: sed report lines 173-176, 313-319, 337]: agent working time = runtime incl. inference and tool use, excluding any wait > 30 min, interactive employee-directed sessions with subagents pooled; human hours = headcount x 40 h/week; idle = wall clock minus active time; reading load = output tokens x 0.75 words/token / 250 wpm. "8,500 standing instructions" has no stated unit.
- Classifier validation: 78–98% agreement with a stronger reference model on categorical labels, 53–68% exact on ordinal scales; authors advise relative comparisons only (appendix lines 818-831). Task-value pricer log R² 0.38, used ordinally only.
- Scratch replication on this machine's transcripts, 2026-09-24..2026-11-23, with the study definitions [verified: benchmark_study.py -> "agent interactive+sub=538h ratio=1.57 ... idle share interactive = 85.6% ... reading load: all output tokens 317 h/wk; visible text only 13.0 h/wk"]; 672 interactive vs 3,259 automated sessions; per human prompt median 11 tool calls, 433 visible words, ~6,000 output-token words.
- Gap found in CodeBurn: _scan_sessions filters only isSidechain (codeburn.py:891) and never reads turnOrigin/entrypoint, so one-shot rate and cost-per-activity mix operator turns with eval-runner/nightshift/DoR sessions. In the 60-day sample, filtering on entrypoint alone counted 2,129 "interactive" sessions vs 672 with turnOrigin == "human" [verified: benchmark.py runs bench.json vs bench2.json].
- No outcome/expertise classification was run on local transcripts [unmeasured].
**Verdict:** adopt
**Justification:** Adopt the definitions, not code: they give the dashboard published, comparable denominators (30-min wait cap, 40 h human week, 0.75 x 250 reading rate, verified-success/abandoned rules) and expose the origin-mixing gap above. The deterministic telemetry measures fit token-frugality; the LLM classifiers stay optional and sampled because the authors themselves only trust them for relative comparisons.
**Cost if adopted:** no new dependencies; engine changes in codeburn.py/stats.py plus dashboard panels. Optional sampled classifier would add per-run model cost [unmeasured].
**Revisit-if:** Anthropic publishes a revised appendix or a follow-up with different definitions; or the turnOrigin field disappears from Claude Code JSONL.
**Ref:** BACKLOG US-CUS-ORIGIN-01, US-CUS-AGENTTIME-01, US-CUS-OUTCOME-01 (pending)

## R3 — Show HN: Cheapskate – Track and cut Claude Code token re-read burn — reject

**Artifact:** Show HN: Cheapskate – Track and cut Claude Code token re-read burn — https://news.ycombinator.com/item?id=50852855
**Question:** does it enhance claude-usage-systray?
**What it does:** [inference] Cheapskate pairs agent frugality rules with a Node meter that attributes Claude Code context re-send cost to files and tools. Existing session tooling covers most of it, and the evidence is one 13% run on a small task.
**Evidence:** stored snapshot SHA-256 8a697863a367d53a88432458c87dbe576c23925ee2de08bbc72c16f894cbd5f0; runtime capability [unmeasured].
**Verdict:** reject
**Justification:** [inference] Transcript-level cost attribution is a partial gap. migrate_sessions already aggregates per-message token counts from Claude Code session JSONL into the token budget database. session_shape_audit already classifies tool calls (discovery, impl, verify, ceremony) per session. Neither one attributes re-sent context (tokens × turns resident) to specific Read/Bash calls or files, and neither flags waste patterns such as re-reads, whole-file reads or narration turns. Adopting this would add a Node CLI and plugin outside the stack, rules that overlap existing agent guidance, and an upsell-bearing third-party repo. The only benefit evidence is a single run with a 13% saving. A similar plugin, tokensaver, was rejected earlier. The attribution method (tokens × turns in context, per-file) is the reusable idea. It could be added natively to session_shape_audit later if long-session data shows re-send waste dominating.
**Cost if adopted:** n/a
**Revisit-if:** —
**Ref:** gap:170 rev:c894f23c72e24b418c853bda6fef370a
source: gap 170
drafted-by: gap loop (claude-opus-5-5, from untrusted evidence)

## R4 — Show HN: agentenv – Switch between Claude and Codex accounts per project — adopt

**Artifact:** Show HN: agentenv – Switch between Claude and Codex accounts per project — https://news.ycombinator.com/item?id=50905283
**Question:** does it enhance claude-usage-systray?
**What it does:** [inference] agentenv pins Claude Code/Codex config dirs per folder via POSIX shims and leaves ~/.claude untouched. It adds account switching beside the systray's usage display. Adopt a time-boxed trial and check whether systray reads usage from profile dirs. README claims are unverified.
**Evidence:** stored snapshot SHA-256 a870395542b931ca7a6449094e3acd87aa0d3d041e356a62ddf8cc5329e7c83a; runtime capability [unmeasured].
**Verdict:** adopt
**Justification:** [inference] claude-usage-systray covers usage display only and has no per-folder or per-shell account switching path. project_cc_switch_eval_queued is still unevaluated. Nearest registry match is memory_store_unify, which unifies cwd-derived Claude memory stores but does not choose CLAUDE_CONFIG_DIR or CODEX_HOME per project. agentenv would put sessions under ~/.agentenv/profiles/<name>/{claude,codex}. A systray that reads only ~/.claude and ~/.codex would undercount usage for those profiles, including the codex usage that project_codex_usage_systray_is_part_of_claude_usage_systray folds into this project. Adopting tests both the switching workflow and the systray's assumptions about which config dir to read.
**Cost if adopted:** [unmeasured]
**Revisit-if:** —
**Ref:** gap:180 rev:f55db9310e0741e2b9baa6e643b71e69
source: gap 180
drafted-by: gap loop (claude-opus-5-5, from untrusted evidence)

## R5 — Show HN: Tokenkitty – self-hosted dashboard for AI coding agent spend — reject

**Artifact:** Show HN: Tokenkitty – self-hosted dashboard for AI coding agent spend — https://news.ycombinator.com/item?id=50920502
**Question:** does it enhance claude-usage-systray?
**What it does:** [inference] Tokenkitty is an alpha-stage, team-oriented, self-hosted AI coding spend dashboard (Docker/Postgres server plus per-machine collectors). claude-usage-systray already covers local Claude/Codex usage; the remaining multi-vendor and team rollup doesn't justify the cost or the alpha risk.
**Evidence:** stored snapshot SHA-256 b16b4fe6fb2ed012b6745ec69bdd891e308db1ecbf224b2e01e0e984d9cefebf; runtime capability [unmeasured].
**Verdict:** reject
**Justification:** [inference] claude-usage-systray (including the codex usage systray, which is part of it) already shows per-tool local usage for Claude Code and Codex. Tokenkitty adds multi-vendor rollup (Cursor, Copilot, Antigravity, OpenCode, Gemini CLI), cost per merged PR, team/person attribution, budgets and alerts, and vendor admin-API importers. Those are team/fleet features for an org with several developers and several bills. For a single operator they are a marginal gap. The cost is an always-on Docker Compose + Postgres server, per-machine collectors and a reverse proxy with HTTPS, outside the Python/FastAPI/SQLite local-first stack. It is alpha: vendor importers are untested against live admin accounts, and breaking changes are expected before 1.0. The adopt gate already parked it on these grounds. A cheaper path is borrowing ideas (per-repo attribution from the git remote, API-list-price cost estimation, ccusage as a reference for checking totals) into claude-usage-systray if the need arises.
**Cost if adopted:** n/a
**Revisit-if:** —
**Ref:** gap:182 rev:d4e0eae4abe440389656b862b86b46fa
source: gap 182
drafted-by: gap loop (claude-opus-5-5, from untrusted evidence)

## R6 — Show HN: Allowance – Claude Code and Codex limits without touching credentials — reject

**Artifact:** Show HN: Allowance – Claude Code and Codex limits without touching credentials — https://news.ycombinator.com/item?id=50982926
**Question:** does it enhance claude-usage-systray?
**What it does:** [inference] Allowance is a macOS 15+ menu-bar app showing Claude Code and Codex 5-hour and weekly limits. It duplicates claude-usage-systray, which already covers Claude and Codex usage, and its approach of injecting a status line and reading internal config is fragile.
**Evidence:** stored snapshot SHA-256 ecbeeda7d4787243fd32a81d795df0a37b75ac0de7437772c45b0a7b5a1b41dc; runtime capability [unmeasured].
**Verdict:** reject
**Justification:** [inference] There is little real gap. claude-usage-systray already covers this capability, and project_codex_usage_systray_is_part_of_claude_usage_systray folds Codex into it. Adopting Allowance would add a second always-on background app showing the same numbers. It would also add costs: it writes its own status line into Claude Code settings, reads internal Claude Code and Codex files and logs, and relies on detection heuristics with documented blind spots (alias or function-scoped CLAUDE_CONFIG_DIR and CODEX_HOME, unrecognised account formats). It is macOS-only and offers no CLI or local-service integration. Its account handling also overlaps the queued project_cc_switch_eval_queued work. The most useful parts are techniques the existing project could borrow later: querying limits through `claude -p "/usage"` and `codex app-server` instead of touching credentials, showing stale readings as dashes, ignoring future-dated readings, and taking status-line commands only from /usr/bin and /bin. These
**Cost if adopted:** n/a
**Revisit-if:** —
**Ref:** gap:199 rev:dc5fc2477f5147248578b6ea1de8d80c
source: gap 199
drafted-by: gap loop (claude-opus-5-5, from untrusted evidence)
