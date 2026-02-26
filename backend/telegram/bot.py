import logging

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import backend.config
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.ingestion.dependencies import get_project_manager

logger = logging.getLogger(__name__)

# Per-user project scope: {user_id: project_name | None}
_user_scopes: dict[int, str | None] = {}


async def _handle_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Any text message = query the vault, scoped to current project if set."""
    question = update.message.text
    user_id = update.effective_user.id
    scope = _user_scopes.get(user_id)

    # Map scope to query params (matches frontend behavior):
    # None/"all" → no filter (search everything)
    # "core" → core_only (only core papers)
    # project → project filter (core + project papers)
    core_only = scope == "core"
    project = scope if scope and scope != "core" else None

    scope_msg = (
        f" (project: {scope})" if project else
        " (Core Library)" if core_only else ""
    )
    await update.message.reply_text(f"Searching{scope_msg}...")

    from backend.retrieval.search import retrieve
    from backend.retrieval.generator import generate_answer
    from backend.retrieval.feedback import self_feedback_loop
    from backend.retrieval.verifier import verify_citations

    results = retrieve(question, top_k=15, project=project, core_only=core_only)
    if not results:
        await update.message.reply_text("No relevant papers found.")
        return

    try:
        answer = generate_answer(question, results)
        answer, results = self_feedback_loop(
            question, answer, results, project=project, core_only=core_only,
        )
        verified = verify_citations(answer, results)
    except Exception as e:
        logger.error("LLM call failed during answer generation: %s", e)
        await update.message.reply_text(f"LLM error: {e}")
        return

    # Split long messages (Telegram limit: 4096 chars)
    if len(verified) <= 4096:
        await update.message.reply_text(verified)
    else:
        for i in range(0, len(verified), 4096):
            await update.message.reply_text(verified[i:i + 4096])


async def _scope(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set, show, or clear project scope for queries."""
    args = context.args or []
    user_id = update.effective_user.id

    if not args:
        current = _user_scopes.get(user_id)
        if current == "core":
            await update.message.reply_text("Scope: Core Library\nUse /p all to query everything, or /p <name> for a project.")
        elif current:
            await update.message.reply_text(f"Scope: project '{current}'\nUse /p all or /p core to change.")
        else:
            await update.message.reply_text("Scope: All Papers\nUse /p core or /p <name> to narrow scope.")
        return

    name = args[0]
    if name == "all":
        _user_scopes.pop(user_id, None)
        await update.message.reply_text("Scope: All Papers. Queries search everything, /add targets Core Library.")
    elif name == "core":
        _user_scopes[user_id] = "core"
        await update.message.reply_text("Scope: Core Library. Queries search core papers only, /add targets Core Library.")
    else:
        pm = get_project_manager()
        if pm.get(name) is None:
            await update.message.reply_text(f"Project '{name}' not found. Use /list to see projects.")
            return
        _user_scopes[user_id] = name
        await update.message.reply_text(f"Scope: project '{name}'. Queries and /add will target this project.")


async def _create_project(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    if not args:
        await update.message.reply_text("Usage: /create <name> [description]")
        return
    name = args[0]
    description = " ".join(args[1:])
    pm = get_project_manager()
    try:
        pm.create(name, description)
        await update.message.reply_text(f"Project '{name}' created.")
    except ValueError as e:
        await update.message.reply_text(str(e))


async def _list_projects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pm = get_project_manager()
    projects = pm.list_all()
    if not projects:
        await update.message.reply_text("No projects yet. Use /create <name> to create one.")
        return
    lines = [f"- {p['name']}: {p.get('description', '')}" for p in projects]
    await update.message.reply_text("Projects:\n" + "\n".join(lines))


async def _add_paper(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    if not args:
        await update.message.reply_text("Usage: /add <doi_url> [core|project_name]")
        return

    doi_input = args[0]
    doi = extract_doi(doi_input)
    if not doi:
        await update.message.reply_text("Invalid DOI.")
        return

    # Determine destination: explicit arg > current scope > core
    user_id = update.effective_user.id
    dest = args[1] if len(args) >= 2 else None
    if dest is None:
        dest = _user_scopes.get(user_id) or "core"

    is_core = dest == "core"
    project = None if is_core else dest

    # Validate project exists
    if project:
        pm = get_project_manager()
        if pm.get(project) is None:
            await update.message.reply_text(f"Project '{project}' not found. Use /create first.")
            return

    dest_label = "Core Library" if is_core else f"project '{project}'"
    await update.message.reply_text(f"Fetching and indexing {doi} → {dest_label}...")

    from backend.ingestion.pdf_fetcher import fetch_pdf_for_doi
    from backend.ingestion.router import _ingest_pdf, _route_paper

    pdf_path = await fetch_pdf_for_doi(doi)
    if not pdf_path:
        await update.message.reply_text("Could not fetch PDF from any open-access source. Please upload via web UI.")
        return

    result = await _ingest_pdf(pdf_path, project=project, doi=doi)

    if result.get("duplicate"):
        await update.message.reply_text(f"Already in the library: {result.get('title', 'Unknown')}")
        return

    _route_paper(result, project=project, core=is_core)

    chunks = result.get("chunks", 0)
    title = result.get("title", "Unknown")
    warnings = result.get("warnings", [])
    msg = f"Added '{title}' to {dest_label} ({chunks} chunks)."
    if warnings:
        msg += "\nWarnings: " + "; ".join(warnings)
    await update.message.reply_text(msg)


async def _help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Skalalab Vault Bot\n\n"
        "Just type a question to query the paper library.\n\n"
        "Scopes:\n"
        "/p - show current scope\n"
        "/p all - All Papers (query everything, /add targets core)\n"
        "/p core - Core Library (query core only, /add targets core)\n"
        "/p <name> - project scope (query & /add target project)\n\n"
        "Commands:\n"
        "/add <doi> [core|project] - add paper by DOI\n"
        "/create <name> [description] - create a project\n"
        "/list - list all projects\n"
        "/help - show this message"
    )


async def _unauthorized(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.warning("Unauthorized access from user %s", update.effective_user.id)
    await update.message.reply_text("Unauthorized.")


def create_bot() -> Application:
    settings = backend.config.settings
    from telegram.request import HTTPXRequest

    request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0)
    get_updates_request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0)
    app = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(request)
        .get_updates_request(get_updates_request)
        .build()
    )

    allowed_ids = settings.telegram_allowed_user_ids
    if allowed_ids:
        allow = filters.User(user_id=allowed_ids)
        deny = ~allow
    else:
        allow = filters.ALL
        deny = None

    app.add_handler(CommandHandler("help", _help, filters=allow))
    app.add_handler(CommandHandler("start", _help, filters=allow))
    app.add_handler(CommandHandler("create", _create_project, filters=allow))
    app.add_handler(CommandHandler("list", _list_projects, filters=allow))
    app.add_handler(CommandHandler("add", _add_paper, filters=allow))
    app.add_handler(CommandHandler("p", _scope, filters=allow))
    app.add_handler(MessageHandler(allow & filters.TEXT & ~filters.COMMAND, _handle_query))

    if deny is not None:
        app.add_handler(MessageHandler(deny, _unauthorized))

    return app
