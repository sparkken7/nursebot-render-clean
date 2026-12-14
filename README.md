# NurseBot – Render prototipas

FastAPI, WebSocket, PostgreSQL, statinė HTML/CSS/JS sąsaja. Python 3.12+.

## Render
- Root Directory: repozitorijos šaknis.
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1 --no-access-log`
- Environment: `NURSEBOT_TOKENAS`, `DATABASE_URL` (Render PostgreSQL internal URL, jei tame pačiame regione), `OPENAI_API_KEY` (tik OpenAI režimui).
- Prieš paleidimą patikrinkite DB struktūrą, padarykite atsarginę kopiją ir pritaikykite `database/schema.sql` per PostgreSQL klientą. SQL neperrašo įrašų, tačiau netaiso visų galimų ankstesnės schemos neatitikimų.
- Režimas pasirenkamas šakniniame `main.py`: `intent` arba `openai`.
- Studentas: `/`; instruktorius: `/instruktorius`; būsena: `/busena` (nepatvirtina DB veikimo).

## Svarbu
Ši kopija tik išvalyta nuo nenaudojamų Replit/Node failų. Python ir UI logika nepakeista. Pakeiskite anksčiau Git įrašytą prieigos kodą. Studentas ir instruktorius dar naudoja tą patį kodą – prieš viešą demonstraciją atskirkite teises ir apribokite užklausas. WebSocket kodas perduodamas URL; neįrašykite jo į žurnalus. Vietinis atsarginis klausimų žurnalas Render gali neišlikti po diegimo.

## Scenarijai
Intent režimas skaito `.json`, OpenAI – `.txt`. Failų varduose leidžiami A–Z, skaičiai, brūkšneliai ir pabraukimai. Visi originalūs scenarijai išsaugoti, įskaitant nebaigtus. Numatytojo `jonas.txt` trūksta; prieš įjungiant OpenAI režimą jį reikia parengti.

## Testai
`pip install httpx` ir `python -m unittest discover -s tests -v`. Tikros DB testai įjungiami `NURSEBOT_TEST_DATABASE=1` tik atskiroje testavimo bazėje. Šiame archyve testai nebuvo paleisti (trūksta priklausomybių). Priklausomybių versijos iš originalo, išskyrus pašalintą nenaudojamą anthropic.
