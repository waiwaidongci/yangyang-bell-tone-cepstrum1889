-- 双锤校正后的复听订单看板：补场单与新对单统一按确认先后排队。
CREATE TABLE listening_orders (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    sequence integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('new_pair','makeup')),
    status text NOT NULL CHECK (status IN ('accepted','withdrawn')),
    profile text NOT NULL,
    bell text NOT NULL,
    note text NOT NULL DEFAULT '',
    confirmed_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES users(id),
    UNIQUE (run_id, sequence),
    CHECK (char_length(note) <= 600)
);
CREATE TABLE listening_sessions (
    session_id text PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    order_id uuid NOT NULL REFERENCES listening_orders(id),
    kind text NOT NULL CHECK (kind IN ('new_pair','makeup')),
    profile text NOT NULL,
    bell text NOT NULL,
    striker text NOT NULL,
    side text NOT NULL,
    status text NOT NULL CHECK (status IN ('scheduled','heard','withdrawn')),
    replaces_session text REFERENCES listening_sessions(session_id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE listening_verdicts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    session_id text NOT NULL REFERENCES listening_sessions(session_id),
    bell text NOT NULL,
    profile text NOT NULL,
    striker text NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('normal','off_tune','re_record')),
    note text NOT NULL DEFAULT '',
    heard_by uuid REFERENCES users(id),
    heard_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id),
    CHECK (char_length(note) <= 600)
);

CREATE INDEX listening_orders_run ON listening_orders (run_id, sequence);
CREATE INDEX listening_sessions_run ON listening_sessions (run_id, bell);
CREATE INDEX listening_verdicts_run ON listening_verdicts (run_id, bell);
