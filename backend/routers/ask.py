"""Ask Hokie Rec: plain-English questions answered by LLM-written, read-only SQL."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

import text_to_sql
from routers.auth import AuthenticatedUser, limit_attempts

router = APIRouter()

RATE_LIMIT = 30  # questions per user per 15 minutes; ARC allows 10 concurrent requests per model per key


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    condition: Literal["A", "B", "C"] = "C"


# Open decision: who may use Ask? Interim: any signed-in user; admins query the full read-only role,
# everyone else the public role, so nothing the app hides from them becomes visible here.
@router.post("/api/ask")
def ask(body: Question, user: AuthenticatedUser):
    limit_attempts(f"ask:{user['user_id']}", RATE_LIMIT, "Too many questions. Try again in 15 minutes.")
    try:
        return text_to_sql.ask(body.question, body.condition, full=user["role"] == "admin")
    except text_to_sql.AskError as e:
        raise HTTPException(422, str(e)) from e
    except text_to_sql.LlmUnavailable as e:
        raise HTTPException(502, str(e)) from e
