CREATE TABLE users (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cafe_id        bigint NOT NULL REFERENCES cafes,
    email          text NOT NULL UNIQUE CHECK (email = lower(email)),
    password_hash  text NOT NULL,
    failed_logins  int NOT NULL DEFAULT 0,
    locked_until   timestamptz
);

CREATE TABLE sessions (
    token_hash  text PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users,
    expires_at  timestamptz NOT NULL
);

-- What the AI said about a note. It applies only while the case still has that note.
CREATE TABLE ai_answers (
    case_id      bigint PRIMARY KEY REFERENCES cases,
    note         text NOT NULL,
    decision     text NOT NULL,
    explanation  text NOT NULL,
    quote        text NOT NULL,
    suspicious   boolean NOT NULL,
    english      text                           -- NULL: not translated yet. Empty: none needed or none safe
);

-- What the owner decided. It applies only while the facts they saw are unchanged.
CREATE TABLE owner_answers (
    case_id    bigint PRIMARY KEY REFERENCES cases,
    choice     text NOT NULL CHECK (choice IN ('CLAIM', 'EXPLAIN', 'DROP')),
    amount     numeric NOT NULL,
    decision   text NOT NULL,
    note       text NOT NULL
);

-- The owner's own wording for a message that is not approved yet.
CREATE TABLE message_edits (
    cafe_id    bigint NOT NULL REFERENCES cafes,
    payout_id  text NOT NULL,
    text       text NOT NULL,
    basis      text NOT NULL,                   -- which version of the cases it was written for
    PRIMARY KEY (cafe_id, payout_id)
);

CREATE TABLE approvals (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cafe_id       bigint NOT NULL REFERENCES cafes,
    payout_id     text NOT NULL,
    subject       text NOT NULL,
    text          text NOT NULL,
    total         numeric NOT NULL,
    basis         text NOT NULL,
    approved_by   bigint NOT NULL REFERENCES users,
    approved_at   timestamptz NOT NULL DEFAULT now(),
    withdrawn_at  timestamptz
);

CREATE TABLE approval_items (
    case_id      bigint PRIMARY KEY REFERENCES cases,   -- so a case can never be claimed twice
    approval_id  bigint NOT NULL REFERENCES approvals,
    amount       numeric NOT NULL
);

CREATE TABLE history (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id  bigint NOT NULL REFERENCES cases,
    user_id  bigint NOT NULL REFERENCES users,
    action   text NOT NULL,
    at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON history (case_id);

-- Each case with its current decision: the owner's if there is one, then the AI's, then the rules'.
CREATE VIEW case_view AS
SELECT c.id, c.cafe_id, c.case_type, c.payout_id, c.week, c.order_id, c.line_id, c.amount, c.note, c.deadline,
       c.first_upload_id, c.last_upload_id, c.cleared_at,
       c.decision AS rule_decision, a.decision AS ai_decision, a.quote, a.suspicious, a.english, o.choice,
       COALESCE(CASE o.choice WHEN 'CLAIM' THEN 'DISPUTE' WHEN 'EXPLAIN' THEN 'NEED_INFO' WHEN 'DROP' THEN 'DROPPED' END,
                a.decision, c.decision) AS decision,
       COALESCE(a.explanation, c.explanation) AS explanation,
       i.approval_id, i.amount AS approved_amount
FROM cases c
LEFT JOIN ai_answers a ON a.case_id = c.id AND a.note = c.note
LEFT JOIN owner_answers o ON o.case_id = c.id AND o.amount = c.amount AND o.decision = c.decision AND o.note = c.note
LEFT JOIN approval_items i ON i.case_id = c.id;
