"""Scenario matching and WebSocket checks, with isolated files and no real API."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from artifacts.nursebot import atsakymai, scenarijai, main as backend
from artifacts.nursebot import storage
from fake_nursebot_storage import isolate_storage

SOURCE_SCENARIOS = scenarijai.SCENARIOS


class ScenarioFixture:
    def setUp(self):
        self.store = isolate_storage(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.scenarios = self.directory / "scenarijai"
        self.scenarios.mkdir()
        for name in ("jonas", "ona"):
            shutil.copyfile(SOURCE_SCENARIOS / f"{name}.json", self.scenarios / f"{name}.json")
            (self.scenarios / f"{name}.txt").write_text(f"{name} testinis aprašymas", encoding="utf-8")
        self.log = self.directory / "nematyti_klausimai.txt"
        for target, attr, value in [
            (scenarijai, "SCENARIOS", self.scenarios),
            (atsakymai, "UNSEEN_QUESTIONS", self.log),
        ]:
            mock = patch.object(target, attr, value)
            mock.start()
            self.addCleanup(mock.stop)

    def write_scenario(self, name, intents, fallback="Nežinau."):
        data = {"vardas": name, "nezinau": fallback, "intentai": intents}
        path = self.scenarios / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path


class ScenarioMatchingTests(ScenarioFixture, unittest.IsolatedAsyncioTestCase):
    async def answer(self, question, name="jonas"):
        with patch.object(atsakymai, "get_openai_client", side_effect=AssertionError("No AI")):
            return await atsakymai.generuoti_intent_atsakyma(question, [], name)

    async def test_ona_uses_her_own_answers(self):
        cases = [
            ("Koks jūsų vardas?", "Ona... Ona Kazlauskienė."),
            ("Kaip jaučiatės?", "Silpna... truputį svaigsta galva."),
            ("Ar galite vaikščioti?", "Viena bijau... reikia pagalbos arba vaikštynės."),
            ("Ar skauda?", "Neskauda... tik silpna."),
            ("Ar galite pati nueiti į tualetą?", "Taip... norėčiau, bet sunku nueiti."),
            ("Kiek jums metų?", "Man 78 metai."),
            ("Kokius vaistus vartojate?", "Nežinau, to reikia klausti gydytojo."),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                self.assertEqual(await self.answer(question, "ona"), expected)
        self.assertIn(await self.answer("Kur esate?", "ona"), [
            "Esu ligoninėje... palatoje.", "Namie?.. Ne, čia ligoninė..."
        ])

    async def test_added_jonas_intents(self):
        for question in ("Ar galite nuryti?", "Ar ryjant sunku?", "Rijimas?"):
            self.assertEqual(await self.answer(question), "Sunku... kai geriu, springstu. Bijau gerti.")
        self.assertEqual(await self.answer("Kiek jums metų?"), "Neprisimenu... kiek man metų.")
        for question in ("Kokie vaistai?", "Ar turite alergijų?"):
            self.assertEqual(await self.answer(question), "Nežinau, to reikia klausti gydytojo.")
        self.assertEqual(await self.answer("Kur esate?"), "Esu ligoninėje... palatoje.")
        self.assertEqual(await self.answer("Suprantu jus, padėsiu."), "Ačiū... man ramiau, kai esate šalia.")

    async def test_most_matches_wins_and_all_requires_every_key(self):
        self.write_scenario("bandymas", [
            {"raktai": ["rank"], "visi": False, "atsakymas": "Bendra."},
            {"raktai": ["kair", "rank"], "visi": True, "atsakymas": "Kairė."},
        ])
        self.assertEqual(await self.answer("KAIRĘ RANKĄ", "bandymas"), "Kairė.")
        self.assertEqual(await self.answer("Ranka", "bandymas"), "Bendra.")
        self.assertEqual(await self.answer("Kairė", "bandymas"), "Nežinau.")

    async def test_equal_scores_use_first_intent(self):
        self.write_scenario("bandymas", [
            {"raktai": ["rank"], "atsakymas": "Pirma."},
            {"raktai": ["rank"], "atsakymas": "Antra."},
        ])
        self.assertEqual(await self.answer("Ranka", "bandymas"), "Pirma.")

    async def test_random_answer_selection(self):
        self.write_scenario("bandymas", [
            {"raktai": ["vard"], "atsakymai": ["Pirma.", "Antra."]},
        ])
        with patch.object(atsakymai.random, "choice", return_value="Antra.") as choose:
            self.assertEqual(await self.answer("Vardas?", "bandymas"), "Antra.")
            choose.assert_called_once_with(["Pirma.", "Antra."])

    async def test_json_is_reloaded_on_every_question(self):
        rule = {"raktai": ["vard"], "atsakymas": "Senas atsakymas."}
        self.write_scenario("bandymas", [rule])
        self.assertEqual(await self.answer("Vardas?", "bandymas"), "Senas atsakymas.")
        rule["atsakymas"] = "Naujas atsakymas."
        self.write_scenario("bandymas", [rule])
        self.assertEqual(await self.answer("Vardas?", "bandymas"), "Naujas atsakymas.")

    async def test_unmatched_uses_active_fallback_and_logs_question(self):
        with patch.object(storage, "insert_question", side_effect=storage.StorageUnavailable):
            self.assertEqual(await self.answer("Nežinomas klausimas\nKita eilutė", "ona"),
                             "Ką sakėte? Gal galite garsiau?")
        records = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(records), 1)
        self.assertEqual(json.loads(records[0]), {
            "scenarijus": "ona", "klausimas": "Nežinomas klausimas Kita eilutė"
        })
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    async def test_missing_or_invalid_json_never_uses_jonas(self):
        with self.assertRaisesRegex(scenarijai.ScenarijausKlaida, "trūksta"):
            await self.answer("Vardas?", "nera")
        path = self.scenarios / "ona.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(scenarijai.ScenarijausKlaida, "netaisyklingas"):
            await self.answer("Vardas?", "ona")
        path.write_text('{"vardas":"Ona","nezinau":"Ką?","intentai":[{}]}', encoding="utf-8")
        with self.assertRaisesRegex(scenarijai.ScenarijausKlaida, "struktūros"):
            await self.answer("Vardas?", "ona")

    def test_discovery_is_mode_specific_and_keeps_filename_restrictions(self):
        self.write_scenario("Tik-JSON_2", [])
        (self.scenarios / "tik_tekstas.txt").write_text("Tekstas", encoding="utf-8")
        for name in ("blogas vardas", "ąžuolas", "." + "hidden", "x" * 65):
            (self.scenarios / f"{name}.json").write_text("{}", encoding="utf-8")
        (self.scenarios / "nuoroda.json").symlink_to(self.scenarios / "ona.json")
        (self.scenarios / "aplankas.json").mkdir()
        self.assertEqual(scenarijai.scenario_names("intent"), ["Tik-JSON_2", "jonas", "ona"])
        self.assertEqual(scenarijai.scenario_names("openai"), ["jonas", "ona", "tik_tekstas"])
        for name in ("../ona", "ona.json", "ona/txt", "ąžuolas", "blogas vardas"):
            with self.subTest(name=name), self.assertRaises(scenarijai.ScenarijausKlaida):
                scenarijai.scenario_path(name, "intent")


class ScenarioWebSocketTests(ScenarioFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.previous_mode, self.previous_name = app.state.rezimas, backend.active_scenario
        app.state.rezimas, backend.active_scenario = "intent", "jonas"
        env = patch.dict(os.environ, {"NURSEBOT_TOKENAS": "test-only-not-a-real-token"})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        app.state.rezimas, backend.active_scenario = self.previous_mode, self.previous_name

    def connect(self, client, path):
        return client.websocket_connect(path + "?tokenas=test-only-not-a-real-token")

    def reply(self, ws, question):
        ws.send_json({"tekstas": question})
        events = []
        while True:
            event = ws.receive_json()
            events.append(event)
            if event["tipas"] == "pabaiga":
                return events

    def test_instructor_switch_changes_existing_student_connection(self):
        with patch.object(atsakymai, "get_openai_client", side_effect=AssertionError("No AI")), TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer, self.connect(client, "/pacientas") as student:
                self.assertEqual(observer.receive_json()["scenarijai"], ["jonas", "ona"])
                observer.receive_json()  # student connected
                student.receive_json()
                observer.send_json({"scenarijus": "ona"})
                self.assertEqual(observer.receive_json()["scenarijus"], "ona")
                self.assertEqual(student.receive_json()["scenarijus"], "ona")
                result = self.reply(student, "Koks jūsų vardas?")
                self.assertEqual(result[0]["tekstas"], "Ona... Ona Kazlauskienė.")
                self.assertEqual(result[-1]["tipas"], "pabaiga")
                self.assertEqual(observer.receive_json()["autorius"], "studentas")
                self.assertEqual(observer.receive_json()["tekstas"], "Ona... Ona Kazlauskienė.")

    def test_missing_current_mode_file_sends_clear_error_and_completion(self):
        for mode, name, suffix in [("intent", "tik_txt", ".json"), ("openai", "tik_json", ".txt")]:
            app.state.rezimas, backend.active_scenario = mode, name
            with self.subTest(mode=mode), patch.object(backend, "openai_configured", return_value=True), TestClient(app) as client:
                with self.connect(client, "/pacientas") as student:
                    student.receive_json()
                    events = self.reply(student, "Koks jūsų vardas?")
                    self.assertEqual([e["tipas"] for e in events], ["klaida", "pabaiga"])
                    self.assertIn(name + suffix, events[0]["tekstas"])
                    self.assertNotIn("Petraitis", events[0]["tekstas"])

    def test_invalid_scenario_selection_does_not_change_active_scenario(self):
        with TestClient(app) as client:
            with self.connect(client, "/stebejimas") as observer:
                observer.receive_json()
                for name in ("../ona", "nera"):
                    observer.send_json({"scenarijus": name})
                    self.assertEqual(observer.receive_json()["tipas"], "klaida")
                    self.assertEqual(backend.active_scenario, "jonas")
            self.assertEqual(client.get("/nematyti_klausimai.txt").status_code, 404)


if __name__ == "__main__":
    unittest.main()
