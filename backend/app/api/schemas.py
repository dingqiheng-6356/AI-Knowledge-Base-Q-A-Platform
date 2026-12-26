"""Pydantic v2 request/response models (structural errors -> 422 per §6.4)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.constants import FEEDBACK_TYPES


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class CreateConversationRequest(StrictModel):
    course_id: int = Field(gt=0)


class ChatRequest(StrictModel):
    course_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    question: str = Field(min_length=1)
    client_request_id: str = Field(min_length=1, max_length=128)


class FeedbackRequest(StrictModel):
    message_id: int = Field(gt=0)
    type: str

    def feedback_type(self) -> str:
        if self.type not in FEEDBACK_TYPES:
            from app.api.errors import ApiError
            raise ApiError(400, "INVALID_ARGUMENT",
                           f"feedback.type must be one of {list(FEEDBACK_TYPES)}")
        return self.type
