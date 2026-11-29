import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.agents.travel_agent import create_travel_agent
from src.api.config import settings
from src.api.models import (
    ChatRequest,
    ChatResponse,
    ConversationHistory,
    ConversationSummary,
    HealthResponse,
)
from src.api.ratelimit import limit_chat
from src.api.routes.auth import router as auth_router
from src.api.routes.itineraries import router as itineraries_router
from src.auth.deps import get_current_user
from src.db import repository as repo
from src.db.models import Conversation, User
from src.db.session import engine, get_db

# src/api/server.py -> src/api -> src -> project root
STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
# httpx logs every request URL at INFO, and our API keys are sent as query parameters
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Close the database connection pool cleanly when the server shuts down."""
    logger.info("Starting Travel Agent API (docs at /docs)")
    yield
    await engine.dispose()
    logger.info("Travel Agent API stopped")


# Create FastAPI app
app = FastAPI(
    title=settings.app_name,
    description="An intelligent travel assistant powered by LLMs and real-time APIs",
    version=settings.app_version,
    debug=settings.debug,
    lifespan=lifespan
)

app.include_router(auth_router)
app.include_router(itineraries_router)

# Add CORS middleware (allows frontend apps to call this API).
# Configure ALLOWED_ORIGINS in .env for production instead of the "*" default.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def get_conversation_or_404(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Conversation:
    """
    Dependency for every /{session_id} route: load the conversation if it is the caller's.

    "Doesn't exist" and "belongs to someone else" give the same 404, so the API never
    confirms that another user's conversation id is real.
    """
    conversation = await repo.get_owned_conversation(db, user.id, session_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


@app.get("/", include_in_schema=False)
async def serve_frontend():
    """Serve the chat UI. API docs remain available at /docs regardless."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check(db: AsyncSession = Depends(get_db)):
    """Liveness + readiness: the API is up AND the database answers."""
    try:
        await db.execute(text("SELECT 1"))
    except Exception as e:
        logger.exception("Health check failed: database unreachable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable"
        ) from e
    return HealthResponse(
        status="healthy",
        message="API and database operational.",
        version=settings.app_version,
    )


@app.post(
    "/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(limit_chat)],
)
async def chat(
    request: ChatRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Send a message to the travel agent.

    Leave `session_id` out to start a new conversation; pass the id from an earlier
    response to continue it. History lives in the database, so it survives restarts.
    """
    # 1. Find (or create) the conversation. It must belong to the caller.
    if request.session_id:
        conversation = await repo.get_owned_conversation(db, user.id, request.session_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
    else:
        conversation = await repo.create_conversation(db, user.id, title=request.message)

    # 2. Load earlier turns, then END the transaction. We must not hold a database
    #    connection open while waiting seconds for the LLM.
    history = await repo.load_history(db, conversation.id)
    await db.commit()

    logger.info(f"Chat - conversation {conversation.id}, {len(history)} earlier messages")

    # 3. Run the agent on top of that history (stateless: a fresh agent per request).
    try:
        agent = create_travel_agent(
            history=history, user_id=user.id, conversation_id=conversation.id
        )
        first_new_index = len(agent.messages)  # everything after this index is new this turn
        response = await agent.run(request.message)
    except Exception as e:
        logger.error(f"Agent failure in conversation {conversation.id}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Something went wrong while processing your request."
        ) from e

    # 4. Save only what this turn added (user message, tool calls/results, final answer).
    await repo.save_turn(db, conversation, agent.messages[first_new_index:], agent.get_traces())

    return ChatResponse(response=response, session_id=str(conversation.id))


@app.get("/conversations", response_model=list[ConversationSummary])
async def list_my_conversations(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    """The caller's conversations, most recently active first."""
    rows = await repo.list_conversations(db, user.id)
    return [
        ConversationSummary(
            session_id=c.id, title=c.title, updated_at=c.updated_at, message_count=count
        )
        for c, count in rows
    ]


@app.get("/history/{session_id}", response_model=ConversationHistory)
async def get_conversation_history(
    conversation: Conversation = Depends(get_conversation_or_404),
    db: AsyncSession = Depends(get_db),
):
    """The full message history of one conversation (system prompt not included)."""
    messages = await repo.load_history(db, conversation.id)
    return ConversationHistory(
        session_id=str(conversation.id), messages=messages, message_count=len(messages)
    )


@app.get("/traces/{session_id}")
async def get_traces(
    conversation: Conversation = Depends(get_conversation_or_404),
    db: AsyncSession = Depends(get_db),
):
    """
    OBSERVABILITY ENDPOINT: the agent's step-by-step log for this conversation
    (every model step, tool call, result, error and tool latency).
    """
    return {"traces": await repo.load_traces(db, conversation.id)}


@app.post("/reset/{session_id}", status_code=status.HTTP_202_ACCEPTED)
async def reset_session(
    conversation: Conversation = Depends(get_conversation_or_404),
    db: AsyncSession = Depends(get_db),
):
    """Clear the messages and traces of a conversation but keep the conversation itself."""
    await repo.clear_conversation(db, conversation.id)
    return {"message": f"Conversation {conversation.id} reset successfully."}


@app.delete("/session/{session_id}", status_code=status.HTTP_202_ACCEPTED)
async def delete_session(
    conversation: Conversation = Depends(get_conversation_or_404),
    db: AsyncSession = Depends(get_db),
):
    """Delete a conversation completely (its messages and traces go with it)."""
    await db.delete(conversation)
    await db.commit()
    return {"message": f"Conversation {conversation.id} deleted successfully"}
