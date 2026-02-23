# claude-notion

Notion integration for Claude Code — a personal Kanban board and a hierarchical knowledge base, built as Claude Code skills.

## Why Not MCP?

Notion has an [official MCP server](https://github.com/modelcontextprotocol/servers/tree/main/src/notion). It works. But in practice, Claude Code performs significantly better with this pattern:

| | MCP Server | This (SKILL.md + helper script) |
|---|---|---|
| **Claude's understanding** | Generic tool descriptions, Claude has to figure out multi-step operations from raw API calls | SKILL.md teaches patterns, gotchas, and workflows — Claude has "muscle memory" |
| **Error recovery** | Claude rediscovers the same mistakes each session | SKILL.md documents common mistakes and correct patterns. Skills self-improve when errors are found |
| **Architecture** | Running server process, JSON-RPC overhead | Single Python script, subprocess call, pure stdlib |
| **Reliability** | Server crashes, timeouts, reconnection issues | Script runs, returns, done. No state to manage |
| **Customization** | Fork the server, modify TypeScript | Edit SKILL.md (natural language) or the Python script |

The core insight: **Claude Code doesn't need a generic Notion API client. It needs purpose-built tools with instructions on how to use them well.** A 200-line Python script that does exactly what you need, paired with a SKILL.md that teaches Claude the patterns, outperforms a full API client with generic tool descriptions.

## What's Included

### Konban — Personal Kanban Board

A personal task tracker with priorities, time estimates, and progress logging. Cross-domain: tracks tasks from all your projects in one board.

**Commands:** `board`, `search`, `create`, `log`, `done`, `update`, `history`, `all`, `trash`

Features:
- Grouped standup view (Doing → To Do → Pending Externally)
- Timestamped progress logs on each task
- Task hierarchy and dependencies via Notion relations
- Deduplication guidance (search before create)

### Notion-Docs — Hierarchical Knowledge Base

A structured knowledge base with five sections (Strategy, Operations, Product, Research, Archive). Pages have metadata (domain, status, summary) and are found by title across all sections.

**Commands:** `index`, `read`, `create`, `update`, `patch`, `move`, `search`, `comments`, `comment`, `archive`, `meta`

Features:
- Semantic index (hierarchical map of all pages with summaries)
- Section-based patching (update one section without rewriting the whole doc)
- Comment-aware editing (abort if open comments, use `patch` to preserve them)
- Move via copy-and-archive (workaround for Notion API's reparenting limitation)
- Full markdown ↔ Notion block conversion (headings, lists, tables, code blocks, inline formatting)

## Quick Start

### 1. Create a Notion Integration

1. Go to [notion.so/my-integrations](https://www.notion.so/my-integrations)
2. Click "New integration"
3. Name it (e.g., "Claude Code")
4. Select your workspace
5. Under Capabilities, enable: Read content, Update content, Insert content
6. Copy the Internal Integration Token

### 2. Share Your Pages with the Integration

In Notion, go to each page/database you want to access:
1. Click "..." menu → "Connections" → find your integration → "Confirm"

For the Kanban: share the database page.
For the Knowledge Base: share the root Brain page (children inherit access).

### 3. Set Up Credentials

```bash
mkdir -p ~/.claude/secrets
cat > ~/.claude/secrets/notion.env << 'EOF'
NOTION_TOKEN=ntn_your_token_here
KONBAN_DATABASE_ID=your_database_uuid_here
BRAIN_PAGE_ID=your_brain_root_page_uuid_here
EOF
chmod 600 ~/.claude/secrets/notion.env
```

To find IDs: open the page in Notion, copy the URL. The UUID is the 32-character hex string in the URL (add dashes to make it standard format: `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`).

### 4. Install the Skills

Copy both skills to your Claude Code skills directory:

```bash
cp -r konban ~/.claude/skills/konban
cp -r notion-docs ~/.claude/skills/notion-docs
```

### 5. Test

```bash
python3 ~/.claude/skills/konban/notion-api.py board
python3 ~/.claude/skills/notion-docs/notion-api.py index
```

If both return data, you're set. Claude Code will automatically discover the SKILL.md files and use the helper scripts.

### 6. Create the Notion Database (Konban only)

If you're setting up a fresh Kanban, create a Notion database with these properties:

| Property | Type | Options |
|----------|------|---------|
| Task name | Title | — |
| Status | Status | `To Do 📝`, `Doing ⚡️`, `Pending Externally ↺`, `Done 🙌`, `Grave 🪦` |
| Priority | Select | `Urgent`, `High`, `Medium`, `Low`, `On Hold` |
| Timebox | Select | `<7 min (do it right now!)`, `20 min`, `1 h`, `3 h`, `Full Day`, `Multiple slots (groom)` |
| Due | Date | — |

The emoji in status names are required — the script filters on them.

## Integration with knowledge-base

These skills work standalone, but they also serve as the external tool adapters for the [knowledge-base](https://github.com/kkauf/knowledge-base) reconciliation pipeline. Configure them in `~/.knowledge-base/config.json`:

```json
{
  "external_tools": {
    "konban_script": "~/.claude/skills/konban/notion-api.py",
    "brain_script": "~/.claude/skills/notion-docs/notion-api.py"
  }
}
```

The pipeline will then create tasks, log progress, mark items done, and create/enrich Brain documents based on what it extracts from your Claude Code sessions.

See the [adapter interface spec](https://github.com/kkauf/knowledge-base/blob/main/docs/adapter-interface.md) for the full contract.

## The SKILL.md Pattern

Each skill has two files:

- **`SKILL.md`** — What Claude reads. Natural language documentation of commands, patterns, common mistakes, and workflows. Claude loads this when the skill is triggered and uses it as "muscle memory" for the session.

- **`notion-api.py`** — What Claude calls. A focused CLI script that handles one domain well. Pure Python stdlib (no dependencies), subprocess-callable, handles Notion API auth and rate limiting internally.

This pattern works because:

1. **SKILL.md is a teaching document, not a reference manual.** It includes "WRONG / RIGHT" examples, warns about common mistakes, and describes workflows (not just API calls). Claude learns the patterns, not just the interface.

2. **Skills self-improve.** When Claude makes a mistake (wrong flag, missing step), the error gets documented in SKILL.md. Next session, Claude doesn't make the same mistake. This compounds over time.

3. **The helper script is purpose-built.** It doesn't expose every Notion API endpoint — it exposes the operations you actually need, with sensible defaults and safety checks built in.

4. **No running process.** The script runs, does its thing, returns. No server to start, no connection to maintain, no state to manage.

## Dependencies

None. Both scripts use only Python stdlib (`urllib`, `json`, `argparse`, `datetime`, `concurrent.futures`). Python 3.8+ required.

## License

MIT
