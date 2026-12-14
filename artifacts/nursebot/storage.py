"""Nursebot's two durable datasets. Never log connection details or raw errors."""

import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from .scenarijai import ScenarijausKlaida


class StorageUnavailable(Exception):
    pass


def database_notice():
    print("DUOMENŲ BAZĖ: operacija nepavyko.", flush=True)


def sanitize_question(question: str) -> str:
    return re.sub(r"\s+", " ", question.replace("\x00", "")).strip()[:300]


@contextmanager
def connection():
    try:
        url = os.environ.get("DATABASE_URL")
        if not url:
            raise StorageUnavailable()
        with psycopg.connect(
            url, connect_timeout=2, options="-c statement_timeout=2000 -c lock_timeout=1500",
            row_factory=dict_row,
        ) as conn:
            yield conn
    except (psycopg.Error, OSError, StorageUnavailable):
        database_notice()
        raise StorageUnavailable() from None


def check_schema() -> bool:
    """Publish owns schema migration; startup only verifies its availability."""
    try:
        with connection() as conn:
            conn.execute("SELECT id, created_at, scenario, session, question, answered_at FROM neatpazinti_klausimai LIMIT 0")
            conn.execute("SELECT id, scenario, keywords, answer, created_at FROM papildomi_intentai LIMIT 0")
        return True
    except StorageUnavailable:
        return False


def additional_intents(scenario: str) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT keywords, answer FROM papildomi_intentai WHERE scenario = %s ORDER BY created_at, id",
            (scenario,),
        ).fetchall()
    return [{"raktai": row["keywords"], "visi": False, "atsakymas": row["answer"]} for row in rows]


def insert_question(scenario: str, question: str, session: str) -> dict:
    entry = {
        "id": str(uuid4()), "scenarijus": scenario,
        "klausimas": sanitize_question(question), "sesija": session,
        "laikas": datetime.now(timezone.utc).isoformat(),
    }
    with connection() as conn:
        conn.execute(
            "INSERT INTO neatpazinti_klausimai (id, created_at, scenario, session, question) VALUES (%s,%s,%s,%s,%s)",
            (entry["id"], entry["laikas"], scenario, session, entry["klausimas"]),
        )
    return entry


def list_questions(scenario: str) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """SELECT min(id::text) AS id, question, count(*) AS count,
                      max(created_at) AS last_asked, bool_and(answered_at IS NOT NULL) AS answered
               FROM neatpazinti_klausimai WHERE scenario = %s
               GROUP BY question ORDER BY count(*) DESC, max(created_at) DESC, question LIMIT 100""",
            (scenario,),
        ).fetchall()
    return [{
        "id": row["id"], "scenarijus": scenario, "klausimas": row["question"],
        "kiekis": row["count"], "atsakyta": row["answered"],
        "laikas": row["last_asked"].isoformat(),
    } for row in rows]


def export_questions(scenario: str) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """SELECT id, created_at, scenario, session, question FROM neatpazinti_klausimai
               WHERE scenario = %s ORDER BY created_at, id""", (scenario,),
        ).fetchall()
    return [{
        "id": str(row["id"]), "created_at": row["created_at"].isoformat(),
        "scenario": row["scenario"], "session": row["session"], "question": row["question"],
    } for row in rows]


def question_id(value) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ScenarijausKlaida("Klausimas nerastas.") from None


def teach_question(scenario: str, ident: str, keywords: list[str], answer: str):
    ident = question_id(ident)
    with connection() as conn:
        row = conn.execute(
            "SELECT question FROM neatpazinti_klausimai WHERE id = %s AND scenario = %s",
            (ident, scenario),
        ).fetchone()
        if row is None:
            raise ScenarijausKlaida("Klausimas nerastas aktyviame scenarijuje.")
        # Serialize teaching the same grouped question, including simultaneous instructors.
        rows = conn.execute(
            """SELECT answered_at FROM neatpazinti_klausimai
               WHERE scenario = %s AND question = %s ORDER BY id FOR UPDATE""",
            (scenario, row["question"]),
        ).fetchall()
        if all(r["answered_at"] is not None for r in rows):
            raise ScenarijausKlaida("Šiam klausimui atsakymas jau pridėtas.")
        conn.execute(
            "INSERT INTO papildomi_intentai (id, scenario, keywords, answer) VALUES (%s,%s,%s,%s)",
            (str(uuid4()), scenario, keywords, answer),
        )
        conn.execute(
            """UPDATE neatpazinti_klausimai SET answered_at = CURRENT_TIMESTAMP
               WHERE scenario = %s AND question = %s AND answered_at IS NULL""",
            (scenario, row["question"]),
        )


def delete_answered_question(scenario: str, ident: str):
    ident = question_id(ident)
    with connection() as conn:
        row = conn.execute(
            "SELECT question FROM neatpazinti_klausimai WHERE id = %s AND scenario = %s AND answered_at IS NOT NULL",
            (ident, scenario),
        ).fetchone()
        if row is None:
            raise ScenarijausKlaida("Galima ištrinti tik klausimus, kuriems jau pridėtas atsakymas.")
        conn.execute(
            """DELETE FROM neatpazinti_klausimai
               WHERE scenario = %s AND question = %s AND answered_at IS NOT NULL""",
            (scenario, row["question"]),
        )
