-- What happened after an approval: sent, answered, paid.
ALTER TABLE approvals
    ADD sent_on          date,
    ADD ticket           text NOT NULL DEFAULT '',
    ADD last_contact_on  date;                  -- the last time either side wrote; reminders count from here

ALTER TABLE approval_items
    ADD agreed      numeric CHECK (agreed >= 0 AND agreed <= amount),   -- NULL: no reply yet. 0: refused or explained
    ADD reply_note  text NOT NULL DEFAULT '';

-- Money the owner has seen in the bank.
CREATE TABLE receipts (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approval_id  bigint NOT NULL REFERENCES approvals,
    amount       numeric NOT NULL CHECK (amount > 0),
    received_on  date NOT NULL,
    reference    text NOT NULL,
    UNIQUE (approval_id, received_on, amount, reference)    -- a double click records it once
);

-- A history line can now be about a whole message.
ALTER TABLE history ALTER case_id DROP NOT NULL,
    ADD approval_id bigint REFERENCES approvals,
    ADD CHECK (case_id IS NOT NULL OR approval_id IS NOT NULL);
CREATE INDEX ON history (approval_id);
