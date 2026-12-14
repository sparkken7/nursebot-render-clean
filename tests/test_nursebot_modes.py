"""Mode regression checks; no real credentials or external API requests."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from main import app
from artifacts.nursebot import atsakymai, main as backend
from fake_nursebot_storage import isolate_storage


class IntentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = isolate_storage(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        log = patch.object(atsakymai, "UNSEEN_QUESTIONS", Path(directory.name) / "unseen.txt")
        log.start()
        self.addCleanup(log.stop)

    async def test_required_intents_and_case_insensitivity(self):
        cases = [
            ("Koks jūsų VARDAS?", "Jonas... Jonas Petraitis."),
            ("Kaip vadinasi?", "Jonas... Jonas Petraitis."),
            ("Pajudinkite kairę ranką", "Bandau... bet nejuda. Visai nejaučiu."),
            ("Kairė ranka?", "Bandau... bet nejuda. Visai nejaučiu."),
            ("Dešinė ranka?", "Šita veikia."),
            ("Pakelkite dešinę ranką", "Šita veikia."),
            ("Ar sunku ryti?", "Sunku... kai geriu, springstu. Bijau gerti."),
            ("Ar norite gerti?", "Sunku... kai geriu, springstu. Bijau gerti."),
            ("Ar pacientas springsta?", "Sunku... kai geriu, springstu. Bijau gerti."),
            ("ŠLAPIMAS?", "Man... nepatogu apie tai kalbėti... bet kartais nepavyksta sulaikyti."),
            ("Tualetas?", "Man... nepatogu apie tai kalbėti... bet kartais nepavyksta sulaikyti."),
            ("Kaip jautiesi?", "Truputį bijau... Nesuprantu, kas man atsitiko."),
            ("Kaip jaučiatės?", "Truputį bijau... Nesuprantu, kas man atsitiko."),
            ("Ar skauda?", "Neskauda... tik silpna ir pavargęs."),
            ("Skausmas?", "Neskauda... tik silpna ir pavargęs."),
            ("Kas atsitiko?", "Sakė, kad mane ištiko insultas."),
            ("Kodėl čia?", "Sakė, kad mane ištiko insultas."),
            ("Neatpažintas klausimas", "Ką? Gal galite pakartoti?"),
        ]
        history = [{"role": "user", "content": "Ankstesnė žinutė"}]
        with patch.object(atsakymai, "AsyncOpenAI", side_effect=AssertionError("API forbidden")):
            for text, expected in cases:
                with self.subTest(text=text):
                    self.assertEqual(
                        await atsakymai.generuoti_intent_atsakyma(text, history, "jonas"), expected
                    )
        self.assertEqual(len(history), 1)

    async def test_openai_stream_splits_sentences_not_ellipses(self):
        class Stream:
            closed = False

            async def __aiter__(self):
                for text in ["Bandau.", ".. bet nejuda.", " Visai ", "nejaučiu."]:
                    yield SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content=text))]
                    )

            async def close(self):
                self.closed = True

        stream = Stream()
        create = AsyncMock(return_value=stream)
        fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        history = [{"role": "user", "content": str(i)} for i in range(30)]
        with patch.object(atsakymai, "get_openai_client", return_value=fake):
            result = [
                sentence async for sentence in atsakymai.generuoti_openai_atsakyma(
                    "Kairė ranka?", history, "Jono scenarijus"
                )
            ]
        self.assertEqual(result, ["Bandau... bet nejuda.", "Visai nejaučiu."])
        sent = create.call_args.kwargs
        self.assertEqual(sent["model"], "gpt-4o-mini")
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["messages"][0], {"role": "system", "content": "Jono scenarijus"})
        self.assertEqual(sent["messages"][-1], {"role": "user", "content": "Kairė ranka?"})
        self.assertEqual(len(sent["messages"]), 22)
        self.assertTrue(stream.closed)


class WebSocketTests(unittest.TestCase):
    def setUp(self):
        self.store = isolate_storage(self)
        self.previous_mode = app.state.rezimas
        self.previous_scenario = backend.active_scenario
        app.state.rezimas = "intent"
        backend.active_scenario = "jonas"
        self.env = patch.dict(os.environ, {"NURSEBOT_TOKENAS": "test-only-not-a-real-token"}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        app.state.rezimas = self.previous_mode
        backend.active_scenario = self.previous_scenario

    def connect(self, client, path):
        return client.websocket_connect(path + "?tokenas=test-only-not-a-real-token")

    def read_reply(self, ws):
        sentences = []
        while True:
            event = ws.receive_json()
            if event["tipas"] == "pabaiga":
                return " ".join(sentences)
            self.assertEqual(event["tipas"], "sakinys")
            sentences.append(event["tekstas"])

    def test_intent_is_ready_without_ai_and_observer_gets_transcript(self):
        with patch.object(atsakymai, "AsyncOpenAI", side_effect=AssertionError("API forbidden")), \
             patch.object(backend, "openai_configured", side_effect=AssertionError("AI config forbidden")), \
             patch.object(backend, "generuoti_openai_atsakyma", side_effect=AssertionError("API forbidden")), \
             TestClient(app) as client:
            self.assertTrue(client.get("/busena").json()["paruosta"])
            with self.connect(client, "/stebejimas") as observer:
                self.assertEqual(observer.receive_json()["rezimas"], "intent")
                with self.connect(client, "/pacientas") as student:
                    self.assertEqual(student.receive_json()["scenarijus"], "jonas")
                    self.assertEqual(observer.receive_json()["tipas"], "prisijungimas")
                    student.send_json({"tekstas": "Koks jūsų vardas?"})
                    self.assertEqual(self.read_reply(student), "Jonas... Jonas Petraitis.")
                    self.assertEqual(observer.receive_json()["autorius"], "studentas")
                    self.assertEqual(observer.receive_json()["tekstas"], "Jonas... Jonas Petraitis.")
                    observer.send_json({"scenarijus": "jonas"})
                    self.assertEqual(observer.receive_json()["scenarijus"], "jonas")
                    self.assertEqual(student.receive_json()["scenarijus"], "jonas")

    def test_invalid_tokens_still_close_with_1008(self):
        with TestClient(app) as client:
            for path in ["/pacientas", "/stebejimas"]:
                with client.websocket_connect(path + "?tokenas=wrong") as ws:
                    with self.assertRaises(WebSocketDisconnect) as error:
                        ws.receive_json()
                    self.assertEqual(error.exception.code, 1008)

    def test_openai_branch_keeps_history_and_sends_completion(self):
        received = []

        async def generate(text, history, system_prompt):
            received.append((text, list(history), system_prompt))
            yield "Pirmas sakinys."
            yield "Antras sakinys."

        app.state.rezimas = "openai"
        with patch.object(backend, "openai_configured", return_value=True), \
             patch.object(backend, "generuoti_openai_atsakyma", new=generate), \
             TestClient(app) as client:
            with self.connect(client, "/pacientas") as ws:
                self.assertEqual(ws.receive_json()["rezimas"], "openai")
                for i in range(13):
                    ws.send_json({"tekstas": f"Klausimas {i}"})
                    self.assertEqual(self.read_reply(ws), "Pirmas sakinys. Antras sakinys.")
        self.assertEqual(received[0][1], [])
        self.assertEqual(len(received[-1][1]), 21)
        self.assertEqual(received[-1][1][-1]["role"], "assistant")
        self.assertIn("Jonas", received[0][2])

    def test_provider_failure_returns_apology_and_completion(self):
        async def failing(*args):
            raise RuntimeError("simulated failure")
            yield  # This function must remain an async generator.

        app.state.rezimas = "openai"
        with patch.object(backend, "openai_configured", return_value=True), \
             patch.object(backend, "generuoti_openai_atsakyma", new=failing), \
             TestClient(app) as client:
            with self.connect(client, "/pacientas") as ws:
                ws.receive_json()
                ws.send_json({"tekstas": "Labas"})
                self.assertEqual(self.read_reply(ws), backend.APOLOGY)


if __name__ == "__main__":
    unittest.main()
