# Telegram Bot

Query the vault and manage papers/projects via Telegram. Runs inside FastAPI lifespan (initialized with retry logic: 5 attempts, 3s intervals).

## Commands

| Command | Action |
|---------|--------|
| *(any text)* | Query the vault (scoped to current `/p` setting) |
| `/p` | Show current scope |
| `/p all` | All Papers — queries search everything, `/add` targets Core Library |
| `/p core` | Core Library — queries search core papers only, `/add` targets Core Library |
| `/p <name>` | Project — queries search core + project papers, `/add` targets project |
| `/add <doi> [core\|project]` | Add paper by DOI; defaults to current `/p` scope, core if unset |
| `/create <name> [desc]` | Create a project |
| `/list` | List all projects |
| `/help` | Show available commands |

## Scope system

Matches the frontend scope system exactly (see `frontend/CLAUDE.md`):

| Scope | Query searches | `/add` targets |
|-------|---------------|----------------|
| All (default) | Core + all project papers | Core Library |
| Core | Core papers only | Core Library |
| Project X | Core + project X papers | Project X |

## Key behaviors

- Messages >4096 chars are split automatically (Telegram limit).
- LLM errors are surfaced to the user, not swallowed.
- Access restricted to `TELEGRAM_ALLOWED_USER_IDS` (JSON list in `.env`).
