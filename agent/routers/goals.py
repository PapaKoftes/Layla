"""Goals router (BL-240) — dashboard + proactive suggestions over the goals store."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/goals", tags=["goals"])


class GoalBody(BaseModel):
    title: str
    description: str = ""
    project_id: str = ""


class ProgressBody(BaseModel):
    note: str = ""
    progress_pct: float = 0.0


class StatusBody(BaseModel):
    status: str  # active | done | paused | dropped


@router.get("")
def dashboard(project_id: str = ""):
    from services.planning.goal_tracker import goal_dashboard
    return goal_dashboard(project_id)


@router.get("/suggestions")
def suggestions(project_id: str = ""):
    from services.planning.goal_tracker import proactive_suggestions
    return {"suggestions": proactive_suggestions(project_id)}


@router.post("")
def create(body: GoalBody):
    from layla.memory.user_profile import add_goal
    if not body.title.strip():
        raise HTTPException(400, "title required")
    return {"ok": True, "goal_id": add_goal(body.title, body.description, body.project_id)}


@router.post("/{goal_id}/progress")
def progress(goal_id: str, body: ProgressBody):
    from layla.memory.user_profile import add_goal_progress
    if not add_goal_progress(goal_id, body.note, body.progress_pct):
        raise HTTPException(404, "no such goal")
    return {"ok": True}


@router.post("/{goal_id}/status")
def set_status(goal_id: str, body: StatusBody):
    from layla.memory.user_profile import GOAL_STATUSES, set_goal_status
    if body.status not in GOAL_STATUSES:
        raise HTTPException(400, f"status must be one of {', '.join(GOAL_STATUSES)}")
    if not set_goal_status(goal_id, body.status):
        raise HTTPException(404, "no such goal")
    return {"ok": True}
