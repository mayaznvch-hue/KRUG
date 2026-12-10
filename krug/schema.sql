CREATE TABLE IF NOT EXISTS guests (
    id bigint PRIMARY KEY,
    name text NOT NULL,
    nickname text NOT NULL,
    consent_version text NOT NULL,
    consent_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS clubs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE,
    address text NOT NULL
);

CREATE TABLE IF NOT EXISTS staff (
    club_id bigint REFERENCES clubs ON DELETE CASCADE,
    user_id bigint NOT NULL,
    role text NOT NULL CHECK (role IN ('manager', 'door')),
    PRIMARY KEY (club_id, user_id)
);

CREATE TABLE IF NOT EXISTS events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    club_id bigint NOT NULL REFERENCES clubs,
    name text NOT NULL,
    starts_at timestamptz NOT NULL,
    description text NOT NULL,
    lineup text NOT NULL,
    photo text,
    price integer NOT NULL CHECK (price >= 0),
    capacity integer NOT NULL CHECK (capacity > 0),
    created_by bigint NOT NULL,
    canceled boolean NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS events_starts ON events (starts_at, id) WHERE NOT canceled;

CREATE TABLE IF NOT EXISTS tickets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES events,
    user_id bigint NOT NULL REFERENCES guests ON DELETE CASCADE,
    code text NOT NULL UNIQUE,
    booked_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (event_id, user_id)
);

CREATE TABLE IF NOT EXISTS visits (
    ticket_id bigint PRIMARY KEY REFERENCES tickets ON DELETE CASCADE,
    scanned_by bigint NOT NULL,
    scanned_at timestamptz NOT NULL DEFAULT now()
);
