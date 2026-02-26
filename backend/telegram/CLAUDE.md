# Telegram Bot

Query the vault and manage papers/projects via Telegram. Runs inside FastAPI lifespan (initialized with retry logic: 5 attempts, 3s intervals).

## Commands

| Command | Action |
|---------|--------|
| *(any text)* | Query the vault (scoped to current project if set) |
| `/p` | Show current project scope |
| `/p <name>` | Set project scope for queries and `/add` |
| `/p all` | Clear scope (query all papers) |
| `/add <doi> [core\|project]` | Add paper by DOI (uses multi-source PDF fetcher, respects `/p` scope) |
| `/create <name> [desc]` | Create a project |
| `/list` | List all projects |
| `/help` | Show available commands |

## Key behaviors

- Messages >4096 chars are split automatically (Telegram limit).
- LLM errors are surfaced to the user, not swallowed.
- Access restricted to `TELEGRAM_ALLOWED_USER_IDS` (JSON list in `.env`).
- `/add` defaults to core if no scope is set and no explicit target given.
