"""Instructor teaching flow with temporary scenarios; no real tokens or API calls."""

import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_nursebot_scenarios as fixtures
from artifacts.nursebot import storage, main as backend
from artifacts.nursebot import atsakymai
from main import app


class TeachingTests(fixtures.ScenarioFixture, unittest.TestCase):
    connect = fixtures.ScenarioWebSocketTests.connect
    reply = fixtures.ScenarioWebSocketTests.reply
    tearDown = fixtures.ScenarioWebSocketTests.tearDown

    def setUp(self):
        super().setUp()
        self.previous_mode, self.previous_name = app.state.rezimas, backend.active_scenario
        app.state.rezimas, backend.active_scenario = "intent", "jonas"
        env = patch.dict(os.environ, {"NURSEBOT_TOKENAS": "test-only-not-a-real-token"})
        env.start()
        self.addCleanup(env.stop)

    def unmatched(self, student, observer, question="Zebriukas?"):
        replies = self.reply(student, question)
        self.assertEqual(observer.receive_json()["autorius"], "studentas")
        event = observer.receive_json()
        self.assertEqual(event["tipas"], "neatpazintas_klausimas")
        for reply in replies:
            if reply["tipas"] == "sakinys":
                self.assertEqual(observer.receive_json()["autorius"], "pacientas")
        return event

    def save(self, observer, entry, **overrides):
        data = {
            "veiksmas": "prideti_atsakyma", "id": entry["id"],
            "scenarijus": backend.active_scenario,
            "raktai": "zebr, dryz", "atsakymas": "Naujas atsakymas.",
        }
        data.update(overrides)
        observer.send_json(data)
        return observer.receive_json()

    def test_teach_download_reconnect_and_immediate_answer(self):
        with TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer, self.connect(client, "/pacientas") as student:
                self.assertEqual(observer.receive_json()["klausimai"], [])
                observer.receive_json()
                student.receive_json()
                entry = self.unmatched(student, observer)
                self.assertEqual(entry["klausimai"][0]["id"], entry["id"])
                with self.connect(client, "/stebejimas") as second:
                    self.assertEqual(second.receive_json()["klausimai"][0]["id"], entry["id"])
                    observer.send_json({"veiksmas": "parsisiusti"})
                    download = observer.receive_json()
                    self.assertEqual(download["tipas"], "klausimu_failas")
                    self.assertEqual(json.loads(download["tekstas"])["question"], "Zebriukas?")
                    self.assertEqual(download["scenarijus"], "jonas")
                    self.assertEqual(self.save(observer, entry)["tipas"], "atsakymas_pridetas")
                    self.assertTrue(observer.receive_json()["klausimai"][0]["atsakyta"])
                    self.assertTrue(second.receive_json()["klausimai"][0]["atsakyta"])
                    result = self.reply(student, "Zebriukas?")
                    self.assertEqual(result[0]["tekstas"], "Naujas atsakymas.")
                    self.assertEqual(observer.receive_json()["autorius"], "studentas")
                    self.assertEqual(observer.receive_json()["autorius"], "pacientas")
                    self.assertEqual(self.save(observer, entry)["tipas"], "klaida")
                self.assertEqual(client.get("/neatpazinti_klausimai.txt").status_code, 404)

    def test_validation_and_failed_write_keep_question_and_original(self):
        with TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer, self.connect(client, "/pacientas") as student:
                observer.receive_json()
                observer.receive_json()
                student.receive_json()
                entry = self.unmatched(student, observer)
                path = self.scenarios / "jonas.json"
                original = path.read_bytes()
                for changes in [
                    {"raktai": ""}, {"atsakymas": " "}, {"raktai": "a" * 201},
                    {"atsakymas": "a" * 201}, {"raktai": "žodis"},
                    {"raktai": "vienas,,du"}, {"raktai": ["zebr"]},
                    {"scenarijus": "../jonas"},
                ]:
                    self.assertEqual(self.save(observer, entry, **changes)["tipas"], "klaida")
                with patch.object(storage, "teach_question", side_effect=storage.StorageUnavailable):
                    self.assertEqual(self.save(observer, entry)["tipas"], "klaida")
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(len(self.store.rows), 1)
                self.assertEqual(self.store.intents, [])

    def test_active_scenario_and_stale_form_protection(self):
        with TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer, self.connect(client, "/pacientas") as student:
                observer.receive_json()
                observer.receive_json()
                student.receive_json()
                entry = self.unmatched(student, observer)
                observer.send_json({"scenarijus": "ona"})
                observer.receive_json()
                student.receive_json()
                self.assertEqual(self.save(observer, entry, scenarijus="jonas")["tipas"], "klaida")
                self.assertEqual(self.save(observer, entry)["tipas"], "klaida")
                self.assertEqual(storage.additional_intents("ona"), [])

    def test_group_counts_order_active_filter_and_delete_only_after_teaching(self):
        for question in ("Retas?", "Dažnas?", "Dažnas?"):
            storage.insert_question("jonas", question, "test")
        storage.insert_question("ona", "Kitas?", "test")
        groups = storage.list_questions("jonas")
        self.assertEqual([g["kiekis"] for g in groups], [2, 1])
        ident = groups[0]["id"]
        with TestClient(app) as client, self.connect(client, "/stebejimas") as observer:
            observer.receive_json()
            deletion = {"veiksmas": "istrinti_klausima", "id": ident, "scenarijus": "jonas"}
            observer.send_json(deletion)
            self.assertEqual(observer.receive_json()["tipas"], "klaida")
            self.assertEqual(self.save(observer, {"id": ident})["tipas"], "atsakymas_pridetas")
            observer.receive_json()
            observer.send_json(deletion)
            self.assertEqual(len(observer.receive_json()["klausimai"]), 1)
            self.assertEqual(len(storage.additional_intents("jonas")), 1)
            self.assertEqual(len(storage.list_questions("ona")), 1)

    def test_openai_mode_rejects_teaching(self):
        app.state.rezimas = "openai"
        with patch.object(backend, "openai_configured", return_value=True), TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer:
                observer.receive_json()
                self.assertEqual(self.save(observer, {"id": "unknown"})["tipas"], "klaida")

    def test_outage_and_failed_file_log_do_not_break_patient_reply(self):
        with patch.object(storage, "additional_intents", side_effect=storage.StorageUnavailable), \
             patch.object(storage, "insert_question", side_effect=storage.StorageUnavailable), \
             patch.object(storage, "list_questions", side_effect=storage.StorageUnavailable), \
             patch.object(atsakymai, "log_unmatched_question", side_effect=OSError("test")), \
             TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer, self.connect(client, "/pacientas") as student:
                self.assertTrue(observer.receive_json()["saugyklos_klaida"])
                observer.receive_json()
                student.receive_json()
                events = self.reply(student, "Zebriukas?")
                self.assertEqual(" ".join(e["tekstas"] for e in events if e["tipas"] == "sakinys"), "Ką? Gal galite pakartoti?")
                self.assertEqual(events[-1]["tipas"], "pabaiga")

    def test_successful_sql_logging_does_not_write_fallback_file(self):
        with patch.object(atsakymai, "log_unmatched_question", side_effect=AssertionError("No file")), TestClient(app) as client:
            with self.connect(client, "/pacientas") as student:
                student.receive_json()
                self.reply(student, "Zebriukas?")
        self.assertFalse(self.log.exists())
