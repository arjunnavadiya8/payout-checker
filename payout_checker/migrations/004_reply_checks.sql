-- One investigation of a platform's refusal. LangGraph keeps its own unfinished steps in its own tables.
CREATE TABLE reply_checks (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approval_id  bigint NOT NULL REFERENCES approvals,
    case_id      bigint NOT NULL REFERENCES cases,
    reply        text NOT NULL,
    status       text NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'QUESTION', 'READY', 'DECIDED')),
    problem      text NOT NULL DEFAULT '',      -- why it stopped; it can be continued
    question     text NOT NULL DEFAULT '',
    answer       text NOT NULL DEFAULT '',
    result       jsonb NOT NULL DEFAULT '{}',
    evidence     jsonb NOT NULL DEFAULT '[]',
    steps        jsonb NOT NULL DEFAULT '[]',
    message      text NOT NULL DEFAULT '',      -- the challenge: a draft, then what the owner sent
    decision     text CHECK (decision IN ('ACCEPT', 'CHALLENGE')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'DECIDED') = (decision IS NOT NULL))
);
CREATE UNIQUE INDEX one_open_check_per_case ON reply_checks (case_id) WHERE status <> 'DECIDED';
