"""Nursebot: token-protected simulation with SQL-backed teaching data."""

import asyncio
import hmac
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .atsakymai import (
    close_openai_client,
    generuoti_intent_atsakyma,
    generuoti_openai_atsakyma,
    openai_configured,
    take_sentences,
)
from . import scenarijai, storage
from .scenarijai import ScenarijausKlaida

STATIC = Path(__file__).resolve().parent / "static"
APOLOGY = "Atsiprašau, šiuo metu negaliu atsakyti. Pabandykite dar kartą."
active_scenario = "jonas"
observers: dict[WebSocket, asyncio.Lock] = {}
students: dict[WebSocket, asyncio.Lock] = {}
scenario_edit_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if app.state.rezimas not in {"intent", "openai"}:
        raise ValueError('REŽIMAS turi būti "intent" arba "openai".')
    if app.state.rezimas == "openai" and not openai_configured():
        print("KLAIDA: OpenAI režimas nesukonfigūruotas.", flush=True)
    if not os.environ.get("NURSEBOT_TOKENAS"):
        print("KLAIDA: nenustatytas NURSEBOT_TOKENAS.", flush=True)
    await asyncio.to_thread(storage.check_schema)
    try:
        yield
    finally:
        await close_openai_client()


app = FastAPI(title="Nursebot", lifespan=lifespan, docs_url=None, redoc_url=None)
app.state.rezimas = "intent"  # The root main.py applies the REŽIMAS constant.


@app.middleware("http")
async def privacy_headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
async def student_page():
    return FileResponse(STATIC / "index.html")


@app.get("/instruktorius")
async def instructor_page():
    return FileResponse(STATIC / "instruktorius.html")


@app.get("/style.css")
async def stylesheet():
    return FileResponse(STATIC / "style.css")


@app.get("/app.js")
async def javascript():
    return FileResponse(STATIC / "app.js")


@app.get("/logo.svg")
async def logo():
    return FileResponse(STATIC / "logo.svg")


@app.get("/busena")
async def status():
    missing = []
    if not os.environ.get("NURSEBOT_TOKENAS"):
        missing.append("NURSEBOT_TOKENAS")
    if app.state.rezimas == "openai" and not openai_configured():
        missing.append("OpenAI konfigūraciją")
    ready = not missing
    return {
        "paruosta": ready,
        "rezimas": app.state.rezimas,
        "pranesimas": (
            "Sistema paruošta. Įveskite prieigos kodą."
            if ready
            else "Sistema dar neparuošta: administratorius turi nustatyti "
            + " ir ".join(missing) + "."
        ),
    }


def scenario_names() -> list[str]:
    return scenarijai.scenario_names(app.state.rezimas)


def state() -> dict:
    return {
        "tipas": "busena",
        "scenarijus": active_scenario,
        "scenarijai": scenario_names(),
        "rezimas": app.state.rezimas,
    }


async def authorize(ws: WebSocket) -> bool:
    expected = os.environ.get("NURSEBOT_TOKENAS", "")
    received = ws.query_params.get("tokenas", "")
    # Accept then close so browsers see the required policy-violation code.
    await ws.accept()
    if not expected or not hmac.compare_digest(
        expected.encode("utf-8"), received.encode("utf-8")
    ):
        await ws.close(code=1008, reason="Neteisingas prieigos kodas.")
        return False
    return True


async def broadcast(peers: dict[WebSocket, asyncio.Lock], event: dict):
    async def deliver(ws, lock):
        try:
            async with asyncio.timeout(2):
                async with lock:
                    await ws.send_json(event)
        except Exception:
            peers.pop(ws, None)
            try:
                await ws.close(code=1011)
            except Exception:
                pass

    await asyncio.gather(*(deliver(ws, lock) for ws, lock in list(peers.items())))


async def observe_message(author: str, text: str, session: str):
    await broadcast(
        observers,
        {
            "tipas": "zinute",
            "autorius": author,
            "tekstas": text,
            "sesija": session,
            "laikas": datetime.now(timezone.utc).isoformat(),
        },
    )


async def unmatched_state() -> dict:
    scenario = active_scenario
    try:
        questions = await asyncio.to_thread(storage.list_questions, scenario)
        error = None
    except storage.StorageUnavailable:
        questions = []
        error = "Duomenų bazė nepasiekiama. Klausimų sąrašo įkelti nepavyko."
    return {
        "tipas": "neatpazinti_klausimai", "scenarijus": scenario,
        "klausimai": questions, "saugyklos_klaida": error,
    }


async def record_unmatched(entry: dict):
    snapshot = await unmatched_state()
    await broadcast(observers, {
        "tipas": "neatpazintas_klausimas", **entry,
        "laikas": entry.get("laikas", datetime.now(timezone.utc).isoformat()),
        "klausimai": snapshot["klausimai"],
        "sarasas_scenarijus": snapshot["scenarijus"],
        "saugyklos_klaida": snapshot["saugyklos_klaida"],
    })


@app.websocket("/pacientas")
async def patient(ws: WebSocket):
    if not await authorize(ws):
        return
    lock = asyncio.Lock()
    students[ws] = lock
    session = uuid4().hex[:8]
    history: list[dict[str, str]] = []

    async def send(event):
        async with lock:
            await ws.send_json(event)

    try:
        await send(state())
        await broadcast(
            observers,
            {"tipas": "prisijungimas", "sesija": session, "prisijunges": True},
        )
        while True:
            raw = await ws.receive_text()
            if len(raw) > 12000:
                await send({"tipas": "klaida", "tekstas": "Žinutė per ilga."})
                continue
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                await send({"tipas": "klaida", "tekstas": "Netinkamas žinutės formatas."})
                continue
            text = data.get("tekstas") if isinstance(data, dict) else None
            if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                await send(
                    {"tipas": "klaida", "tekstas": "Įveskite žinutę iki 4000 simbolių."}
                )
                continue
            text = text.strip()
            await observe_message("studentas", text, session)
            try:
                # Snapshot the active name for this turn; never substitute Jonas.
                name = active_scenario
                messages = (history + [{"role": "user", "content": text}])[-21:]
                replies = []

                async def deliver_sentence(sentence: str):
                    replies.append(sentence)
                    await send({"tipas": "sakinys", "tekstas": sentence})
                    await observe_message("pacientas", sentence, session)

                if app.state.rezimas == "intent":
                    reply = await generuoti_intent_atsakyma(
                        text, history, name, on_unmatched=record_unmatched, session=session
                    )
                    sentences, trailing = take_sentences(reply)
                    for sentence in sentences:
                        await deliver_sentence(sentence)
                    if trailing.strip():
                        await deliver_sentence(trailing.strip())
                elif app.state.rezimas == "openai":
                    path = scenarijai.scenario_path(name, "openai")
                    prompt = await asyncio.to_thread(path.read_text, encoding="utf-8")
                    if not prompt.strip():
                        raise ScenarijausKlaida(
                            f"Scenarijaus „{name}“ tekstinis failas tuščias."
                        )
                    async for sentence in generuoti_openai_atsakyma(text, history, prompt):
                        await deliver_sentence(sentence)
                else:
                    raise ValueError("invalid_mode")
                complete = " ".join(replies)
                if complete.strip():
                    history = (
                        messages + [{"role": "assistant", "content": complete}]
                    )[-21:]
                else:
                    raise ValueError("empty_response")
            except WebSocketDisconnect:
                raise
            except ScenarijausKlaida as exc:
                await send({"tipas": "klaida", "tekstas": str(exc)})
                await observe_message("pacientas", str(exc), session)
            except Exception as exc:
                # Never log SDK request bodies, URLs, credentials, or patient dialogue.
                print(f"KLAIDA: nepavyko gauti atsakymo ({type(exc).__name__}).", flush=True)
                await send({"tipas": "sakinys", "tekstas": APOLOGY})
                await observe_message("pacientas", APOLOGY, session)
            finally:
                # A closed socket can make this fail; cleanup below still executes.
                await send({"tipas": "pabaiga"})
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        students.pop(ws, None)
        await broadcast(
            observers,
            {"tipas": "prisijungimas", "sesija": session, "prisijunges": False},
        )


@app.websocket("/stebejimas")
async def instructor(ws: WebSocket):
    global active_scenario
    if not await authorize(ws):
        return
    lock = asyncio.Lock()
    observers[ws] = lock
    try:
        snapshot = await unmatched_state()
        async with lock:
            await ws.send_json({**state(), "klausimai": snapshot["klausimai"],
                                "saugyklos_klaida": snapshot["saugyklos_klaida"]})
        while True:
            raw = await ws.receive_text()
            try:
                if len(raw) > 12000:
                    raise ValueError("too_long")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("invalid_message")
                action = data.get("veiksmas")
                if action == "parsisiusti":
                    name = active_scenario
                    rows = await asyncio.to_thread(storage.export_questions, name)
                    content = "\n".join(
                        json.dumps(row, ensure_ascii=False) for row in rows
                    )
                    async with lock:
                        await ws.send_json({
                            "tipas": "klausimu_failas",
                            "scenarijus": name,
                            "tekstas": content + ("\n" if content else ""),
                        })
                    continue
                if action == "prideti_atsakyma":
                    async with scenario_edit_lock:
                        if app.state.rezimas != "intent":
                            raise ScenarijausKlaida("Atsakymus galima pridėti tik taisyklių režimu.")
                        if data.get("scenarijus") != active_scenario:
                            raise ScenarijausKlaida(
                                "Aktyvus scenarijus pasikeitė. Atidarykite formą iš naujo."
                            )
                        # Validate the base file, but never modify it.
                        await asyncio.to_thread(scenarijai.load_intent_scenario, active_scenario)
                        keys, answer = scenarijai.validate_intent(
                            data.get("raktai"), data.get("atsakymas")
                        )
                        await asyncio.to_thread(
                            storage.teach_question, active_scenario, data.get("id"), keys, answer,
                        )
                    async with lock:
                        await ws.send_json({
                            "tipas": "atsakymas_pridetas", "id": data.get("id"),
                            "tekstas": "Atsakymas išsaugotas.",
                        })
                    await broadcast(observers, await unmatched_state())
                    continue
                if action == "istrinti_klausima":
                    async with scenario_edit_lock:
                        if data.get("scenarijus") != active_scenario:
                            raise ScenarijausKlaida("Aktyvus scenarijus pasikeitė. Atnaujinkite sąrašą.")
                        await asyncio.to_thread(
                            storage.delete_answered_question, active_scenario, data.get("id"),
                        )
                    await broadcast(observers, await unmatched_state())
                    continue
                if action == "atnaujinti":
                    async with lock:
                        await ws.send_json(await unmatched_state())
                    continue
                if action is not None:
                    raise ScenarijausKlaida("Nežinomas veiksmas.")
                name = data.get("scenarijus") if isinstance(data, dict) else None
                scenarijai.scenario_path(name, app.state.rezimas)
            except (ScenarijausKlaida, storage.StorageUnavailable) as exc:
                async with lock:
                    await ws.send_json({
                        "tipas": "klaida",
                        "tekstas": "Duomenų bazė nepasiekiama. Veiksmas neišsaugotas; bandykite vėliau."
                        if isinstance(exc, storage.StorageUnavailable) else str(exc),
                    })
                continue
            except (ValueError, TypeError):
                async with lock:
                    await ws.send_json(
                        {"tipas": "klaida", "tekstas": "Pasirinktas scenarijus nerastas."}
                    )
                continue
            async with scenario_edit_lock:
                active_scenario = name
            snapshot = await unmatched_state()
            await broadcast(observers, {
                **state(), "klausimai": snapshot["klausimai"],
                "saugyklos_klaida": snapshot["saugyklos_klaida"],
            })
            await broadcast(students, state())
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        observers.pop(ws, None)


# Only static assets are public; scenarios and Python files are never served.
app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
