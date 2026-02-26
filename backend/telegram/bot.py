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
    project = _user_scopes.get(user_id)

    scope_msg = f" (project: {project})" if project else ""
    await update.message.reply_text(f"Searching{scope_msg}...")

    from backend.retrieval.search import retrieve
    from backend.retrieval.generator import generate_answer
    from backend.retrieval.feedback import self_feedback_loop
    from backend.retrieval.verifier import verify_citations

    results = retrieve(question, top_k=15, project=project)
    if not results:
        await update.message.reply_text("No relevant papers found.")
        return

    try:
        answer = generate_answer(question, results)
        answer, results = self_feedback_loop(
            question, answer, results, project=project,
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
        if current:
            await update.message.reply_text(f"Current scope: {current}")
        else:
            await update.message.reply_text("No scope set. Querying all papers.")
        return

    name = args[0]
    if name == "all":
        _user_scopes.pop(user_id, None)
        await update.message.reply_text("Scope cleared. Querying all papers.")
    else:
        pm = get_project_manager()
        if pm.get(name) is None:
            await update.message.reply_text(f"Project '{name}' not found.")
            return
        _user_scopes[user_id] = name
        await update.message.reply_text(f"Scope set to '{name}'. All queries will target this project.")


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
        await update.message.reply_text("Usage: /add <doi_url> [project]")
        return

    doi_input = args[0]
    project = args[1] if len(args) >= 2 else "general"
    doi = extract_doi(doi_input)
    if not doi:
        await update.message.reply_text("Invalid DOI.")
        return

    # Auto-create "general" project if needed
    if project == "general":
        pm = get_project_manager()
        if pm.get("general") is None:
            pm.create("general", "Default collection")

    await update.message.reply_text(f"Fetching paper {doi}...")

    from backend.ingestion.router import _ingest_pdf
    import httpx

    # Fetch PDF via Unpaywall
    pdf_path = None
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"https://api.unpaywall.org/v2/{doi}",
                params={"email": backend.config.settings.crossref_email or "test@example.com"},
            )
            if resp.status_code == 200:
                data = resp.json()
                oa_loc = data.get("best_oa_location") or {}
                pdf_url = oa_loc.get("url_for_pdf")
                if pdf_url:
                    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
                    pdf_resp = await client.get(pdf_url, follow_redirects=True)
                    if pdf_resp.status_code == 200:
                        pdf_path = backend.config.settings.raw_dir / f"{doi.replace('/', '_')}.pdf"
                        pdf_path.write_bytes(pdf_resp.content)
    except Exception as e:
        logger.warning("Failed to fetch PDF: %s", e)

    if not pdf_path:
        await update.message.reply_text("Could not fetch PDF. Please upload via web UI.")
        return

    result = await _ingest_pdf(pdf_path, project=project, doi=doi)

    from backend.ingestion.router import _append_to_catalog
    from backend.ingestion.dependencies import get_catalog
    _append_to_catalog(get_catalog(), result)
    if result.get("doi") and result.get("chunks", 0) > 0 and not result.get("duplicate"):
        get_project_manager().add_paper(project, result["doi"])

    chunks = result.get("chunks", 0)
    title = result.get("title", "Unknown")
    await update.message.reply_text(f"Added '{title}' to project '{project}' ({chunks} chunks).")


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

    app.add_handler(CommandHandler("create", _create_project, filters=allow))
    app.add_handler(CommandHandler("list", _list_projects, filters=allow))
    app.add_handler(CommandHandler("add", _add_paper, filters=allow))
    app.add_handler(CommandHandler("scope", _scope, filters=allow))
    app.add_handler(MessageHandler(allow & filters.TEXT & ~filters.COMMAND, _handle_query))

    if deny is not None:
        app.add_handler(MessageHandler(deny, _unauthorized))

    return app
