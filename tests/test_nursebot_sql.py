"""Opt-in real development PostgreSQL tests. All test-owned rows are cleaned up."""

import asyncio
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from artifacts.nursebot import atsakymai, scenarijai, storage, main as backend
from main import app


@unittest.skipUnless(os.environ.get("NURSEBOT_TEST_DATABASE") == "1", "Opt-in development SQL tests")
class RealSQLTests(unittest.TestCase):
    def setUp(self):
        self.scenario = "patikra_" + uuid4().hex[:16]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.path = base / f"{self.scenario}.json"
        self.path.write_text(json.dumps({
            "vardas": "Bandymas", "nezinau": "Nežinau.",
            "intentai": [{"raktai": ["vard"], "atsakymas": "Bazinis atsakymas."}],
        }), encoding="utf-8")
        self.original = self.path.read_bytes()
        files = patch.object(scenarijai, "SCENARIOS", base)
        files.start()
        self.addCleanup(files.stop)

    def tearDown(self):
        # Only this test's unpredictable, test-owned scenario is removed.
        with storage.connection() as conn:
            conn.execute("DELETE FROM neatpazinti_klausimai WHERE scenario = %s", (self.scenario,))
            conn.execute("DELETE FROM papildomi_intentai WHERE scenario = %s", (self.scenario,))

    def test_patient_fallback_row_and_reconnect_persistence(self):
        previous = backend.active_scenario
        backend.active_scenario = self.scenario
        self.addCleanup(setattr, backend, "active_scenario", previous)
        question = "Nežinomas\n\tklausimas " + "z" * 400
        with patch.dict(os.environ, {"NURSEBOT_TOKENAS": "sql-test-only"}), TestClient(app) as client:
            with client.websocket_connect("/pacientas?tokenas=sql-test-only") as ws:
                ws.receive_json()
                ws.send_json({"tekstas": question})
                self.assertEqual(ws.receive_json()["tekstas"], "Nežinau.")
                self.assertEqual(ws.receive_json()["tipas"], "pabaiga")
        # New connections read committed data; no in-memory question store exists.
        rows = storage.export_questions(self.scenario)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["question"], storage.sanitize_question(question))
        self.assertEqual(len(rows[0]["question"]), 300)
        self.assertEqual(len(rows[0]["session"]), 8)
        self.assertNotIn("token", json.dumps(rows))

    def test_grouping_counts_order_export_and_scenario_isolation(self):
        for question in ("Retas", "Dažnas\nklausimas", "Dažnas\tklausimas"):
            storage.insert_question(self.scenario, question, "test-session")
        groups = storage.list_questions(self.scenario)
        self.assertEqual([row["kiekis"] for row in groups], [2, 1])
        self.assertEqual(groups[0]["klausimas"], "Dažnas klausimas")
        self.assertEqual(len(storage.export_questions(self.scenario)), 3)
        self.assertEqual(storage.list_questions(self.scenario + "_nera"), [])

    def test_teach_merge_immediate_survives_reconnection_and_keeps_json(self):
        entry = storage.insert_question(self.scenario, "Zebriukas?", "test")
        storage.teach_question(self.scenario, entry["id"], ["zebr"], "Papildomas atsakymas.")
        self.assertEqual(asyncio.run(atsakymai.generuoti_intent_atsakyma(
            "Zebriukas?", [], self.scenario,
        )), "Papildomas atsakymas.")
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(storage.list_questions(self.scenario)[0]["atsakyta"])
        self.assertEqual(len(storage.additional_intents(self.scenario)), 1)
        storage.delete_answered_question(self.scenario, entry["id"])
        self.assertEqual(storage.list_questions(self.scenario), [])
        self.assertEqual(len(storage.additional_intents(self.scenario)), 1)

    def test_json_wins_ties_over_sql_additions(self):
        entry = storage.insert_question(self.scenario, "Vardas?", "test")
        storage.teach_question(self.scenario, entry["id"], ["vard"], "Papildomas.")
        self.assertEqual(asyncio.run(atsakymai.generuoti_intent_atsakyma(
            "Vardas?", [], self.scenario,
        )), "Bazinis atsakymas.")

    def test_unanswered_cannot_be_deleted(self):
        entry = storage.insert_question(self.scenario, "Klausimas", "test")
        with self.assertRaises(scenarijai.ScenarijausKlaida):
            storage.delete_answered_question(self.scenario, entry["id"])
        self.assertEqual(len(storage.export_questions(self.scenario)), 1)

    def test_concurrent_teaching_adds_only_one_intent(self):
        entry = storage.insert_question(self.scenario, "Klausimas", "test")
        def teach(_):
            try:
                storage.teach_question(self.scenario, entry["id"], ["zebr"], "Atsakymas.")
                return True
            except scenarijai.ScenarijausKlaida:
                return False
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(teach, range(2)))
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertEqual(len(storage.additional_intents(self.scenario)), 1)

    def test_transaction_rolls_back_if_marking_answered_fails(self):
        entry = storage.insert_question(self.scenario, "Klausimas", "test")
        original_connection = storage.connection
        class FailingConnection:
            def __init__(self, conn):
                self.conn = conn
            def execute(self, query, params=None):
                if query.lstrip().startswith("UPDATE"):
                    raise psycopg.OperationalError("simulated")
                return self.conn.execute(query, params)
        @contextmanager
        def fail_update():
            with original_connection() as conn:
                yield FailingConnection(conn)
        with patch.object(storage, "connection", fail_update):
            with self.assertRaises(storage.StorageUnavailable):
                storage.teach_question(self.scenario, entry["id"], ["zebr"], "Atsakymas.")
        self.assertEqual(storage.additional_intents(self.scenario), [])
        self.assertFalse(storage.list_questions(self.scenario)[0]["atsakyta"])
