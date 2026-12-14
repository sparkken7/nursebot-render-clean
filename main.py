"""Run from the project root: uvicorn main:app --host 0.0.0.0 --port 8000."""

REŽIMAS = "intent"  # galimos reikšmės: "intent" arba "openai"

from artifacts.nursebot.main import app
from artifacts.nursebot.atsakymai import (
    generuoti_intent_atsakyma,
    generuoti_openai_atsakyma,
)

app.state.rezimas = REŽIMAS

__all__ = ["app", "REŽIMAS", "generuoti_intent_atsakyma", "generuoti_openai_atsakyma"]
