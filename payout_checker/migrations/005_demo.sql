ALTER TABLE cafes ADD demo_expires_at timestamptz;      -- set only for a visitor's private demo
CREATE INDEX ON cafes (demo_expires_at) WHERE demo_expires_at IS NOT NULL;

-- AI requests per day. Cafe 0 is the total for everyone, so it survives when a demo is deleted.
CREATE TABLE ai_usage (
    day      date NOT NULL,
    cafe_id  bigint NOT NULL,
    calls    int NOT NULL,
    PRIMARY KEY (day, cafe_id)
);
