"""Mode-specific scenario discovery and validated, uncached JSON loading."""

import json
import re
from pathlib import Path

SCENARIOS = Path(__file__).resolve().parents[2] / "scenarijai"
NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")
EXTENSIONS = {"intent": ".json", "openai": ".txt"}


class ScenarijausKlaida(ValueError):
    """A scenario error safe to show to students and instructors."""


def validate_intent(keywords: str, answer: str) -> tuple[list[str], str]:
    """Validate instructor fields; JSON files remain the read-only base."""
    for value in (keywords, answer):
        if not isinstance(value, str) or not value.strip() or len(value) > 200 or "\x00" in value:
            raise ScenarijausKlaida("Abu laukai turi būti netušti ir ne ilgesni nei 200 simbolių.")
    keys = [key.strip() for key in keywords.split(",")]
    if any(not re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", key) for key in keys):
        raise ScenarijausKlaida(
            "Raktažodžius rašykite mažosiomis raidėmis be diakritinių ženklų, atskirkite kableliais."
        )
    return list(dict.fromkeys(keys)), answer.strip()


def scenario_path(name: str, mode: str) -> Path:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ScenarijausKlaida(
            "Netinkamas scenarijaus pavadinimas. Naudokite tik raides A–Z, "
            "skaitmenis, brūkšnelį arba pabraukimą (iki 64 simbolių)."
        )
    if mode not in EXTENSIONS:
        raise ScenarijausKlaida("Nežinomas atsakymų režimas.")
    path = SCENARIOS / f"{name}{EXTENSIONS[mode]}"
    if path.is_symlink() or not path.is_file():
        raise ScenarijausKlaida(
            f"Scenarijui „{name}“ trūksta „{mode}“ režimo failo: {path.name}."
        )
    return path


def scenario_names(mode: str) -> list[str]:
    extension = EXTENSIONS.get(mode)
    if extension is None:
        return []
    return sorted(
        p.stem for p in SCENARIOS.glob(f"*{extension}")
        if NAME.fullmatch(p.stem) and p.is_file() and not p.is_symlink()
    )


def load_intent_scenario(name: str) -> dict:
    """Always read from disk; a broken file must never fall back to Jonas."""
    path = scenario_path(name, "intent")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ScenarijausKlaida(
            f"Scenarijaus „{name}“ JSON failas netaisyklingas."
        ) from exc
    except OSError as exc:
        raise ScenarijausKlaida(
            f"Nepavyko perskaityti scenarijaus „{name}“ failo."
        ) from exc

    def invalid(detail):
        raise ScenarijausKlaida(f"Scenarijaus „{name}“ struktūros klaida: {detail}")

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    if not isinstance(data, dict):
        invalid("JSON turi būti objektas.")
    if not text(data.get("vardas")) or not text(data.get("nezinau")):
        invalid("būtini netušti „vardas“ ir „nezinau“ tekstai.")
    if not isinstance(data.get("intentai"), list):
        invalid("„intentai“ turi būti sąrašas.")
    for intent in data["intentai"]:
        if not isinstance(intent, dict):
            invalid("kiekvienas intentas turi būti objektas.")
        keys = intent.get("raktai")
        if not isinstance(keys, list) or not keys or any(
            not text(key) or not re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", key)
            for key in keys
        ):
            invalid("„raktai“ turi būti netušti, mažosiomis raidėmis, be diakritinių ženklų.")
        if len(set(keys)) != len(keys):
            invalid("to paties intento „raktai“ negali kartotis.")
        if not isinstance(intent.get("visi", False), bool):
            invalid("„visi“ turi būti true arba false.")
        has_one = "atsakymas" in intent
        has_many = "atsakymai" in intent
        if has_one == has_many:
            invalid("nurodykite tik vieną lauką: „atsakymas“ arba „atsakymai“.")
        if has_one and not text(intent["atsakymas"]):
            invalid("„atsakymas“ turi būti netuščias tekstas.")
        if has_many and (
            not isinstance(intent["atsakymai"], list)
            or not intent["atsakymai"]
            or not all(text(answer) for answer in intent["atsakymai"])
        ):
            invalid("„atsakymai“ turi būti netuščias tekstų sąrašas.")
    return data
