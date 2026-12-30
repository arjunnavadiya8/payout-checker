CREATE TABLE cafes (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL CHECK (name <> ''),
    key_hash    text NOT NULL UNIQUE,           -- the access key itself is never stored
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE uploads (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cafe_id      bigint NOT NULL REFERENCES cafes,
    fingerprint  text NOT NULL,                 -- same files and settings give the same value
    as_of        date NOT NULL,
    column_map   jsonb NOT NULL,
    orders       int NOT NULL,
    payout_lines int NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (cafe_id, fingerprint),
    UNIQUE (cafe_id, id)
);

CREATE TABLE upload_files (
    upload_id  bigint NOT NULL REFERENCES uploads,
    name       text NOT NULL,
    content    bytea NOT NULL,
    PRIMARY KEY (upload_id, name)
);

CREATE TABLE cases (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cafe_id          bigint NOT NULL REFERENCES cafes,
    case_type        text NOT NULL,
    payout_id        text NOT NULL,
    week             date,                      -- set only when there is no payout yet
    order_id         text NOT NULL,
    line_id          text NOT NULL,
    decision         text NOT NULL,
    amount           numeric NOT NULL CHECK (amount >= 0),
    explanation      text NOT NULL,
    note             text NOT NULL,
    deadline         date,
    first_upload_id  bigint NOT NULL,
    last_upload_id   bigint NOT NULL,
    cleared_at       timestamptz,               -- a later upload no longer shows the problem
    UNIQUE NULLS NOT DISTINCT (cafe_id, case_type, payout_id, week, order_id, line_id),
    -- a case can only point at its own cafe's uploads
    FOREIGN KEY (cafe_id, first_upload_id) REFERENCES uploads (cafe_id, id),
    FOREIGN KEY (cafe_id, last_upload_id) REFERENCES uploads (cafe_id, id)
);
