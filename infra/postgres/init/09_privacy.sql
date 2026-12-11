-- Datenschutzfilter (Pseudonymisierung vor externen Modellen)
-- Global (eine Installation = ein Mandant), wie ai_models/system_settings.
-- COMPLIANCE: Keine Prompts, keine Antworten, kein Mapping. Private Namen nur als HMAC.

CREATE TABLE IF NOT EXISTS privacy_allowlist (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL UNIQUE,
    category    TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('admin', 'suggestion', 'learned')),
    status      TEXT NOT NULL DEFAULT 'aktiv' CHECK (status IN ('aktiv', 'widerrufen')),
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS privacy_suggestions (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL,
    category    TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    count       INT NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'offen'
                CHECK (status IN ('offen', 'freigegeben', 'abgelehnt')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term_norm, category)
);

CREATE TABLE IF NOT EXISTS privacy_private_hashes (
    hmac       TEXT PRIMARY KEY,
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS privacy_stats (
    month     DATE NOT NULL,
    category  TEXT NOT NULL,
    value     INT NOT NULL DEFAULT 0,
    PRIMARY KEY (month, category)
);

GRANT SELECT, INSERT, UPDATE, DELETE
    ON privacy_allowlist, privacy_suggestions, privacy_private_hashes, privacy_stats
    TO drk_app;

INSERT INTO system_settings (key, value) VALUES
    ('privacy_enabled', 'true'),
    ('privacy_categories', 'PERSON,EMAIL,TELEFON,ADRESSE,IBAN,DATUM,KENNUNG,GESUNDHEIT,SENSIBEL'),
    ('privacy_max_chars', '200000'),
    ('privacy_model', '')
ON CONFLICT (key) DO NOTHING;
