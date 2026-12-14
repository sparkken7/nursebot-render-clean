"""Isolated test double; SQL behavior is separately tested against development PostgreSQL."""
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import patch

from artifacts.nursebot import storage
from artifacts.nursebot.scenarijai import ScenarijausKlaida


class FakeStore:
    def __init__(self):
        self.rows = []
        self.intents = []

    def insert_question(self, scenario, question, session):
        row = {
            "id": str(uuid4()), "scenarijus": scenario,
            "klausimas": storage.sanitize_question(question), "sesija": session,
            "laikas": datetime.now(timezone.utc).isoformat(), "atsakyta": False,
        }
        self.rows.append(row)
        return dict(row)

    def additional_intents(self, scenario):
        return [dict(r) for s, r in self.intents if s == scenario]

    def list_questions(self, scenario):
        groups = {}
        for row in self.rows:
            if row["scenarijus"] != scenario:
                continue
            key = row["klausimas"]
            if key not in groups:
                groups[key] = {**row, "kiekis": 0, "atsakyta": True}
            group = groups[key]
            group["kiekis"] += 1
            group["atsakyta"] &= row["atsakyta"]
        return sorted(groups.values(), key=lambda row: -row["kiekis"])[:100]

    def export_questions(self, scenario):
        return [{
            "id": r["id"], "scenario": scenario, "question": r["klausimas"],
            "session": r["sesija"], "created_at": r["laikas"],
        } for r in self.rows if r["scenarijus"] == scenario]

    def group(self, scenario, ident):
        row = next((r for r in self.rows if r["id"] == ident and r["scenarijus"] == scenario), None)
        if not row:
            raise ScenarijausKlaida("Klausimas nerastas.")
        return [r for r in self.rows if r["scenarijus"] == scenario and r["klausimas"] == row["klausimas"]]

    def teach_question(self, scenario, ident, keys, answer):
        group = self.group(scenario, ident)
        if all(r["atsakyta"] for r in group):
            raise ScenarijausKlaida("Atsakymas jau pridėtas.")
        self.intents.append((scenario, {"raktai": keys, "visi": False, "atsakymas": answer}))
        for row in group:
            row["atsakyta"] = True

    def delete_answered_question(self, scenario, ident):
        group = self.group(scenario, ident)
        if not any(r["atsakyta"] for r in group):
            raise ScenarijausKlaida("Atsakymas dar nepridėtas.")
        self.rows = [r for r in self.rows if r not in group or not r["atsakyta"]]


def isolate_storage(test):
    fake = FakeStore()
    for name in (
        "insert_question", "additional_intents", "list_questions",
        "export_questions", "teach_question", "delete_answered_question",
    ):
        mock = patch.object(storage, name, side_effect=getattr(fake, name))
        mock.start()
        test.addCleanup(mock.stop)
    mock = patch.object(storage, "check_schema", return_value=True)
    mock.start()
    test.addCleanup(mock.stop)
    return fake
