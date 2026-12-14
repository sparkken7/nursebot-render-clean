"""Independent local-intent and OpenAI sentence generators."""

import asyncio
import json
import os
import random
import re
import unicodedata
from collections.abc import AsyncGenerator
from pathlib import Path

from openai import AsyncOpenAI

from .scenarijai import load_intent_scenario
from . import storage

SENTENCE = re.compile(r"(?<!\.)[.!?](?!\.)\s+")
UNSEEN_QUESTIONS = Path(__file__).resolve().parents[2] / "nematyti_klausimai.txt"
client: AsyncOpenAI | None = None


def take_sentences(buffer: str) -> tuple[list[str], str]:
    """Consume only complete boundaries; ellipses are never boundaries."""
    sentences = []
    while match := SENTENCE.search(buffer):
        sentence = buffer[: match.end()].strip()
        buffer = buffer[match.end() :]
        if sentence:
            sentences.append(sentence)
    return sentences, buffer


def log_unmatched_question(scenario: str, question: str):
    """Append one escaped record, keeping questions out of public/static files."""
    record = json.dumps(
        {"scenarijus": scenario, "klausimas": question}, ensure_ascii=False
    ) + "\n"
    descriptor = os.open(UNSEEN_QUESTIONS, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
        handle.write(record)


async def generuoti_intent_atsakyma(
    tekstas: str, history: list, scenarijus: str, *, on_unmatched=None, session=""
) -> str:
    """Match the active scenario's JSON rules without creating an API client."""
    data = await asyncio.to_thread(load_intent_scenario, scenarijus)
    try:
        additions = await asyncio.to_thread(storage.additional_intents, scenarijus)
    except Exception:
        # Base scenarios still work during a SQL outage.
        storage.database_notice()
        additions = []
    normalized = unicodedata.normalize("NFKD", tekstas.casefold())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = " ".join(re.sub(r"[^\w\s]", " ", normalized).split())

    best_intent = None
    best_score = 0
    for intent in [*data["intentai"], *additions]:
        score = sum(key in normalized for key in intent["raktai"])
        if intent.get("visi", False) and score != len(intent["raktai"]):
            continue
        # Ties deliberately keep the first intent in file order.
        if score > best_score:
            best_intent, best_score = intent, score
    if best_intent is not None:
        if "atsakymai" in best_intent:
            return random.choice(best_intent["atsakymai"])
        return best_intent["atsakymas"]
    question = storage.sanitize_question(tekstas)
    entry = {
        "id": None, "scenarijus": scenarijus, "klausimas": question,
        "sesija": session,
    }
    try:
        entry = await asyncio.to_thread(storage.insert_question, scenarijus, question, session)
    except Exception:
        storage.database_notice()
        try:
            await asyncio.to_thread(log_unmatched_question, scenarijus, question)
        except Exception:
            print("ŽURNALAS: nepavyko išsaugoti klausimo.", flush=True)
    if on_unmatched is not None:
        try:
            await on_unmatched(entry)
        except Exception:
            print("STEBĖJIMAS: nepavyko perduoti įvykio.", flush=True)
    return data["nezinau"]


def openai_configured() -> bool:
    """Check availability without constructing a client or making a request."""
    return bool(
        (
            os.environ.get("AI_INTEGRATIONS_OPENAI_BASE_URL")
            and os.environ.get("AI_INTEGRATIONS_OPENAI_API_KEY")
        )
        or os.environ.get("OPENAI_API_KEY")
    )


def get_openai_client() -> AsyncOpenAI:
    global client
    if client is None:
        base_url = os.environ.get("AI_INTEGRATIONS_OPENAI_BASE_URL")
        integration_key = os.environ.get("AI_INTEGRATIONS_OPENAI_API_KEY")
        if base_url and integration_key:
            client = AsyncOpenAI(
                api_key=integration_key, base_url=base_url, max_retries=1, timeout=30.0
            )
        elif os.environ.get("OPENAI_API_KEY"):
            client = AsyncOpenAI(max_retries=1, timeout=30.0)
        else:
            raise RuntimeError("OpenAI režimas nesukonfigūruotas.")
    return client


async def close_openai_client():
    global client
    if client is not None:
        await client.close()
        client = None


async def generuoti_openai_atsakyma(
    tekstas: str, history: list, system_prompt: str
) -> AsyncGenerator[str, None]:
    """Yield streamed sentences, preserving the existing ellipsis rules."""
    messages = (history + [{"role": "user", "content": tekstas}])[-21:]
    stream = await get_openai_client().chat.completions.create(
        model="gpt-4o-mini",
        max_tokens=150,
        messages=[{"role": "system", "content": system_prompt}, *messages],
        stream=True,
    )
    pending = ""
    try:
        async for chunk in stream:
            if not chunk.choices:
                continue
            pending += chunk.choices[0].delta.content or ""
            sentences, pending = take_sentences(pending)
            for sentence in sentences:
                yield sentence
        if pending.strip():
            yield pending.strip()
    finally:
        await stream.close()
