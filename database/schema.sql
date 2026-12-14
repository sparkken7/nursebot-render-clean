BEGIN;
CREATE TABLE IF NOT EXISTS neatpazinti_klausimai (
 id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
 scenario varchar(64) NOT NULL, session varchar(32) NOT NULL,
 question varchar(300) NOT NULL, answered_at timestamptz
);
ALTER TABLE neatpazinti_klausimai ADD COLUMN IF NOT EXISTS answered_at timestamptz;
CREATE INDEX IF NOT EXISTS neatpazinti_scenario_question_idx ON neatpazinti_klausimai (scenario, question);
CREATE TABLE IF NOT EXISTS papildomi_intentai (
 id uuid PRIMARY KEY, scenario varchar(64) NOT NULL, keywords text[] NOT NULL,
 answer varchar(200) NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS papildomi_scenario_idx ON papildomi_intentai (scenario);
COMMIT;
