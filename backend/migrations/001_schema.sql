CREATE TABLE users (
    id uuid PRIMARY KEY,
    username text NOT NULL UNIQUE,
    role text NOT NULL CHECK (role IN ('analyst','reviewer','reader')),
    active boolean NOT NULL DEFAULT true,
    password_hash text NOT NULL
);
CREATE TABLE batches (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    threshold_pct numeric(6,3) NOT NULL DEFAULT 10 CHECK (threshold_pct BETWEEN 0 AND 100),
    last_event_seq bigint NOT NULL DEFAULT 0,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE labels (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES batches(id),
    label_code text NOT NULL,
    gun_model text NOT NULL,
    scan_status text NOT NULL DEFAULT 'unscanned'
        CHECK (scan_status IN ('unscanned','ok','bad')),
    latest_scan_event bigint,
    ordinal integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, label_code)
);
CREATE TABLE scan_events (
    seq bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    batch_id uuid NOT NULL REFERENCES batches(id),
    label_id uuid NOT NULL REFERENCES labels(id),
    gun_model text NOT NULL,
    result text NOT NULL CHECK (result IN ('ok','bad')),
    kind text NOT NULL CHECK (kind IN ('initial','correction')),
    corrects_seq bigint REFERENCES scan_events(seq),
    actor_id uuid REFERENCES users(id),
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE evaluations (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES batches(id),
    watermark_seq bigint NOT NULL,
    threshold_pct numeric(6,3) NOT NULL,
    decision text NOT NULL CHECK (decision IN ('release_eligible','rescan_required')),
    model_stats jsonb NOT NULL CHECK (jsonb_typeof(model_stats) = 'array'),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE releases (
    id uuid PRIMARY KEY,
    version bigint NOT NULL,
    batch_id uuid NOT NULL REFERENCES batches(id),
    state text NOT NULL CHECK (state IN ('active','suspended','superseded')),
    evaluation_id uuid NOT NULL REFERENCES evaluations(id),
    watermark_seq bigint NOT NULL,
    threshold_pct numeric(6,3) NOT NULL,
    model_stats jsonb NOT NULL CHECK (jsonb_typeof(model_stats) = 'array'),
    superseded_by uuid REFERENCES releases(id),
    suspended_reason text NOT NULL DEFAULT '',
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, version)
);
CREATE TABLE release_citations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id uuid NOT NULL REFERENCES releases(id),
    event_seq bigint NOT NULL REFERENCES scan_events(seq),
    UNIQUE (release_id, event_seq)
);
CREATE TABLE release_suspensions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id uuid NOT NULL REFERENCES releases(id),
    gun_model text NOT NULL,
    event_seq bigint NOT NULL REFERENCES scan_events(seq),
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (release_id, event_seq)
);
CREATE TABLE reprint_orders (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES batches(id),
    label_id uuid NOT NULL REFERENCES labels(id),
    scan_event bigint NOT NULL REFERENCES scan_events(seq),
    state text NOT NULL DEFAULT 'dispatched' CHECK (state IN ('dispatched','fulfilled')),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    fulfilled_at timestamptz
);
CREATE TABLE label_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES batches(id),
    label_id uuid NOT NULL REFERENCES labels(id),
    disposition text NOT NULL CHECK (disposition IN (
        'held','released','rescan_routed','reprint_dispatched','reprint_fulfilled'
    )),
    reason text NOT NULL,
    release_id uuid,
    actor_id uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id uuid REFERENCES users(id),
    action text NOT NULL,
    resource text NOT NULL,
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
