import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ChatRequest(BaseModel):
    """Request model for chat endpoint."""

    message: str = Field(..., min_length=1, description="User's message to the agent")
    session_id: uuid.UUID | None = Field(
        None, description="Conversation to continue. Omit to start a new one."
    )

    model_config = ConfigDict(
        json_schema_extra={"example": {"message": "Find me flights from NYC to Paris"}}
    )


class ChatResponse(BaseModel):
    """Response model for chat endpoint."""

    response: str = Field(..., description="Agent's response")
    session_id: str = Field(..., description="Session ID for this conversation")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "response": "I found 3 flights from NYC to Paris",
                "session_id": "3f2b8c1e-6a4d-4d57-9a0e-2f1c5b7d9e10",
            }
        }
    )


class HealthResponse(BaseModel):
    """Response model for health check."""

    status: str
    message: str
    version: str


class Message(BaseModel):
    """A single message in a conversation."""

    role: str = Field(..., description="Message role: system, user, assistant, or tool")
    content: str | None = Field(None, description="Message content")

    model_config = ConfigDict(
        json_schema_extra={"example": {"role": "user", "content": "Find flights to paris"}}
    )


class ConversationHistory(BaseModel):
    """Full conversation history for a session."""

    session_id: str
    messages: list[dict[str, Any]]
    message_count: int

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "abc123",
                "messages": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi! How can I help?"},
                ],
                "message_count": 2,
            }
        }
    )


class ConversationSummary(BaseModel):
    """One row in the user's conversation list."""

    session_id: uuid.UUID
    title: str | None
    updated_at: datetime
    message_count: int


class ItineraryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    destination: str
    departure_date: date
    return_date: date | None
    summary: str | None
    created_at: datetime


class RegisterRequest(BaseModel):
    email: EmailStr
    # 8+ characters; the upper bound stops someone sending a 10 MB "password" to burn CPU
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    """What the API may reveal about a user. Notably NOT the password hash."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    created_at: datetime
