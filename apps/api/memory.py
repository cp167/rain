"""Long-term memory: what Rain knows about the user across conversations.

Three jobs:

  recall()    Before each reply: find the stored memories most related to
              what the user just said, so they can go into the prompt.

  learn()     After each reply, in the background: ask the model whether
              the exchange contained anything worth remembering, and store
              it (or update the memory it repeats).

  remember() / forget()
              The user asking directly: "remember that...", "forget...".

Memories are searched by meaning, not by matching words. Each one is stored
with an embedding (see llm.embed), and Postgres's pgvector extension finds
the closest ones with a single query. So "what should I get my sister for
her birthday?" finds "Sister Riya loves sketching", though no word matches.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import delete, func, select, update

import llm
from db import SessionLocal
from models import Memory

logger = logging.getLogger(__name__)

# How many memories to put into a reply's prompt, at most.
RECALL_LIMIT = 6

# Cosine distance runs from 0 (same meaning) to 2 (opposite). Memories
# further than this from the question aren't relevant enough to include.
RECALL_MAX_DISTANCE = 0.55

# A new memory this close to an existing one is the same fact again (maybe
# updated), so the old one is replaced instead of keeping both.
DUPLICATE_DISTANCE = 0.15

# Messages this short ("ok", "stop", "thanks") have nothing to search with,
# so recall is skipped and the reply starts sooner.
MIN_WORDS_TO_RECALL = 3

MEMORY_KINDS = ["about_user", "person", "preference", "plan", "how_to_respond"]


@dataclass
class Recalled:
    id: str
    text: str
    score: float  # 1 = same meaning, lower = less related


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


async def nearest(user_id: str, embedding: list[float], limit: int) -> list[tuple[Memory, float]]:
    """The user's memories closest in meaning to `embedding`, with distances.

    `<=>` is pgvector's cosine distance operator; SQLAlchemy writes it for us
    via cosine_distance(). The database does the comparison, so only the
    winners come back over the network.
    """
    distance = Memory.embedding.cosine_distance(embedding).label("distance")
    statement = (
        select(Memory, distance)
        .where(Memory.user_id == user_id)
        .order_by(distance)
        .limit(limit)
    )
    async with SessionLocal() as session:
        return [(row.Memory, float(row.distance)) for row in await session.execute(statement)]


async def recall(user_id: str | None, text: str) -> list[Recalled]:
    """Memories relevant to what the user just said."""
    if user_id is None or len(text.split()) < MIN_WORDS_TO_RECALL:
        return []

    [query] = await llm.embed([text], task="RETRIEVAL_QUERY")
    matches = [
        (memory, distance)
        for memory, distance in await nearest(user_id, query, RECALL_LIMIT)
        if distance <= RECALL_MAX_DISTANCE
    ]
    if not matches:
        return []

    async with SessionLocal() as session:
        await session.execute(
            update(Memory)
            .where(Memory.id.in_([m.id for m, _ in matches]))
            .values(use_count=Memory.use_count + 1)
        )
        await session.commit()

    return [Recalled(id=m.id, text=m.text, score=round(1 - d, 3)) for m, d in matches]


# ---------------------------------------------------------------------------
# Storing
# ---------------------------------------------------------------------------


async def store(user_id: str, text: str, kind: str = "about_user", source: str = "conversation") -> Memory:
    """Save one memory, or update the existing memory it repeats."""
    [embedding] = await llm.embed([text], task="RETRIEVAL_DOCUMENT")

    closest = await nearest(user_id, embedding, 1)
    async with SessionLocal() as session:
        if closest and closest[0][1] <= DUPLICATE_DISTANCE:
            # Same fact again. Keep the newer wording: it may be a correction
            # ("moved to Bangalore" replacing "lives in Pune").
            memory = await session.get(Memory, closest[0][0].id)
            memory.text = text
            memory.kind = kind
            memory.embedding = embedding
        else:
            memory = Memory(user_id=user_id, text=text, kind=kind, source=source, embedding=embedding)
            session.add(memory)
        await session.commit()
        await session.refresh(memory)
        return memory


EXTRACT_PROMPT = """You maintain the long-term memory of a personal assistant called Rain.

Read this exchange and list anything worth remembering about the user for
future conversations: who they are, people in their life, what they like or
dislike, their plans and ongoing projects, and how they want Rain to talk
or behave.

Rules:
- Only things the user said or clearly confirmed. Not Rain's suggestions.
- Durable things only. Skip moods, small talk and one-off requests ("what's
  the weather").
- Never store passwords, codes, card or account numbers.
- One fact per item, written as a short standalone sentence about "the
  user", e.g. "The user's sister is called Riya and loves sketching."
- Return an empty list if there is nothing worth keeping. Most exchanges
  have nothing.

Things already remembered (don't repeat these unless the user changed them):
{known}

The exchange:
User: {user}
Rain: {assistant}
"""

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": MEMORY_KINDS},
                },
                "required": ["text", "kind"],
            },
        }
    },
    "required": ["memories"],
}


async def learn(user_id: str, user_text: str, assistant_text: str, already_known: list[str]) -> int:
    """Pull memories out of one exchange and store them. Returns how many.

    Runs in the background after the reply is finished, so it never slows a
    reply down. Failures are logged, not raised: a missed memory isn't worth
    interrupting anything for.
    """
    if not user_text.strip():
        return 0
    try:
        prompt = EXTRACT_PROMPT.format(
            known="\n".join(f"- {k}" for k in already_known) or "(nothing relevant)",
            user=user_text[:2000],
            assistant=assistant_text[:2000],
        )
        result = await llm.generate_json(prompt, EXTRACT_SCHEMA)
        items = (result or {}).get("memories", []) if isinstance(result, dict) else []

        stored = 0
        for item in items[:5]:
            text = str(item.get("text", "")).strip()
            kind = item.get("kind") if item.get("kind") in MEMORY_KINDS else "about_user"
            if 8 <= len(text) <= 400:
                await store(user_id, text, kind=kind)
                stored += 1
        if stored:
            logger.info("Learned %d new memories", stored)
        return stored
    except Exception:
        logger.exception("Memory extraction failed")
        return 0


# ---------------------------------------------------------------------------
# Managing (memory page and the forget tool)
# ---------------------------------------------------------------------------


async def list_all(user_id: str) -> list[Memory]:
    async with SessionLocal() as session:
        result = await session.execute(
            select(Memory).where(Memory.user_id == user_id).order_by(Memory.updated_at.desc())
        )
        return list(result.scalars().all())


async def edit(user_id: str, memory_id: str, text: str) -> Memory | None:
    [embedding] = await llm.embed([text], task="RETRIEVAL_DOCUMENT")
    async with SessionLocal() as session:
        memory = await session.get(Memory, memory_id)
        if memory is None or memory.user_id != user_id:
            return None
        memory.text = text
        memory.embedding = embedding
        await session.commit()
        await session.refresh(memory)
        return memory


async def remove(user_id: str, memory_id: str) -> bool:
    async with SessionLocal() as session:
        result = await session.execute(
            delete(Memory).where(Memory.id == memory_id, Memory.user_id == user_id)
        )
        await session.commit()
        return result.rowcount > 0


async def count(user_id: str) -> int:
    async with SessionLocal() as session:
        return await session.scalar(select(func.count(Memory.id)).where(Memory.user_id == user_id)) or 0
