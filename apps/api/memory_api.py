"""Routes for the memory page and the onboarding questions.

Everything Rain knows about the user can be seen, corrected and deleted
here. That transparency is deliberate: an assistant that remembers things
about you should never be a black box.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import llm
import memory
import user_profile
from auth import current_user
from db import get_session

router = APIRouter(tags=["memory"])


async def _user_id(request: Request, session: AsyncSession) -> str:
    return (await current_user(request, session)).id


# ---------------------------------------------------------------------------
# Memory page
# ---------------------------------------------------------------------------


@router.get("/memories")
async def list_memories(request: Request, session: AsyncSession = Depends(get_session)):
    user_id = await _user_id(request, session)
    profile = await user_profile.get(user_id)
    memories = await memory.list_all(user_id)
    return {
        "preferred_name": profile.preferred_name,
        "style": profile.style_summary,
        "style_updated_at": profile.style_updated_at,
        "onboarding_done": profile.onboarding_done,
        "memories": [
            {
                "id": m.id,
                "text": m.text,
                "kind": m.kind,
                "source": m.source,
                "updated_at": m.updated_at,
                "use_count": m.use_count,
            }
            for m in memories
        ],
    }


class EditMemory(BaseModel):
    text: str = Field(min_length=3, max_length=600)


@router.patch("/memories/{memory_id}")
async def edit_memory(
    memory_id: str, body: EditMemory, request: Request, session: AsyncSession = Depends(get_session)
):
    user_id = await _user_id(request, session)
    updated = await memory.edit(user_id, memory_id, body.text.strip())
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such memory")
    return {"id": updated.id, "text": updated.text}


@router.delete("/memories/{memory_id}")
async def delete_memory(memory_id: str, request: Request, session: AsyncSession = Depends(get_session)):
    user_id = await _user_id(request, session)
    if not await memory.remove(user_id, memory_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such memory")
    return {"deleted": True}


@router.delete("/profile/style")
async def reset_style(request: Request, session: AsyncSession = Depends(get_session)):
    """Forget the learned speaking style; it's re-learned from new messages."""
    user_id = await _user_id(request, session)
    await user_profile.update(user_id, style_summary=None, style_updated_at=None, messages_since_style=0)
    return {"reset": True}


# ---------------------------------------------------------------------------
# Onboarding
# ---------------------------------------------------------------------------

# Each answer becomes one memory, written from the template, so it reads as
# a standalone fact when it's recalled later.
QUESTIONS = [
    {"key": "name", "question": "What should I call you?",
     "placeholder": "Kaashvi, K, boss…", "template": "The user likes to be called {}.", "kind": "about_user"},
    {"key": "about", "question": "Tell me a bit about yourself. What do you do?",
     "placeholder": "Final-year CS at BITS, doing PS2 at…", "template": "About the user: {}", "kind": "about_user"},
    {"key": "routine", "question": "What does a normal weekday look like for you?",
     "placeholder": "Up at 8, work 10 to 6, gym after…", "template": "The user's usual weekday: {}", "kind": "about_user"},
    {"key": "people", "question": "Who are the important people in your life?",
     "placeholder": "Names and who they are: my sister Riya, my best friend…", "template": "Important people in the user's life: {}", "kind": "person"},
    {"key": "goals", "question": "What are you working towards right now?",
     "placeholder": "Placements, finishing my thesis…", "template": "The user is currently working towards: {}", "kind": "plan"},
    {"key": "likes", "question": "What do you love? Hobbies, food, music, shows.",
     "placeholder": "Sketching, Taylor Swift, chole bhature…", "template": "Things the user loves: {}", "kind": "preference"},
    {"key": "dislikes", "question": "Anything you can't stand, or topics I should avoid?",
     "placeholder": "Long answers, being woken up before 9…", "template": "Things the user dislikes or wants avoided: {}", "kind": "preference"},
    {"key": "tone", "question": "How should I talk to you?",
     "placeholder": "Short and blunt? Warm and chatty? Roast me a bit?", "template": "How the user wants Rain to talk: {}", "kind": "how_to_respond"},
    {"key": "languages", "question": "Which languages do you mix when you talk?",
     "placeholder": "English with some Hindi…", "template": "Languages the user mixes when talking: {}", "kind": "how_to_respond"},
    {"key": "help", "question": "What do you most want my help with?",
     "placeholder": "Keeping track of deadlines, mornings, emails…", "template": "What the user most wants Rain's help with: {}", "kind": "plan"},
]


@router.get("/onboarding/questions")
async def onboarding_questions():
    return {
        "questions": [
            {"key": q["key"], "question": q["question"], "placeholder": q["placeholder"]}
            for q in QUESTIONS
        ]
    }


class OnboardingAnswers(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
    # Messages the user has written to friends, to learn their style from
    # before there's any conversation history.
    writing_sample: str = Field(default="", max_length=6000)


@router.post("/onboarding")
async def submit_onboarding(
    body: OnboardingAnswers, request: Request, session: AsyncSession = Depends(get_session)
):
    user_id = await _user_id(request, session)

    saved = 0
    for q in QUESTIONS:
        answer = (body.answers.get(q["key"]) or "").strip()[:600]
        if not answer:
            continue
        await memory.store(user_id, q["template"].format(answer), kind=q["kind"], source="onboarding")
        saved += 1

    fields: dict[str, object] = {"onboarding_done": True}
    if name := (body.answers.get("name") or "").strip():
        fields["preferred_name"] = name[:100]

    sample = [line.strip() for line in body.writing_sample.splitlines() if line.strip()]
    if len(sample) >= 3:
        result = await llm.generate_json(
            user_profile.STYLE_PROMPT.format(messages="\n".join(f"- {m[:300]}" for m in sample[:80])),
            user_profile.STYLE_SCHEMA,
        )
        style = str((result or {}).get("style", "")).strip() if isinstance(result, dict) else ""
        if style:
            fields["style_summary"] = style[:600]

    await user_profile.update(user_id, **fields)
    return {"saved": saved, "style_learned": "style_summary" in fields}
