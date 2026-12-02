-- Relay Ingest, slice I-1 (docs/INGEST.md, D-29 to D-32): a run pins a snapshot of one
-- checkout of a registered project and takes a deterministic inventory of it. No model.
--
-- A run is recorded whole, in one transaction, when its snapshot is pinned and its
-- inventory taken: there is no run of which only part is known.
CREATE TABLE ingestion_runs (
    run_id             uuid PRIMARY KEY,
    project_id         text NOT NULL REFERENCES projects,
    -- The durable order of runs: which is the later of two.
    run_order          bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    -- inventoried: recorded, its projections not yet all published. published: done.
    state              text NOT NULL CHECK (state IN ('inventoried', 'published')),
    -- The checkout it was taken from, as a place on this machine.
    root               text NOT NULL,
    -- The snapshot: what `HEAD` named, before and after everything was observed.
    commit_hash        text NOT NULL,
    branch             text,
    tree               text NOT NULL,
    -- False for a run made on purpose of a commit that is not the project's trunk:
    -- nothing of it can be published as the project's theory of its trunk (D-29).
    on_trunk           boolean NOT NULL,
    -- Whether the working versions of changed and untracked files were read and kept.
    include_dirty      boolean NOT NULL,
    configuration      jsonb NOT NULL,
    configuration_hash text NOT NULL,
    classifier_version text NOT NULL,
    -- An inventory is immutable: written once, whole, and known by this digest of its rows.
    inventory_version  integer NOT NULL DEFAULT 1 CHECK (inventory_version > 0),
    inventory_digest   text NOT NULL,
    -- What taking it cost: directories listed, bytes read.
    effort             jsonb NOT NULL,
    recorded_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- The time its projections say they were generated: recorded, so that they can be
    -- made again byte for byte.
    generated_at       timestamptz NOT NULL,
    published_at       timestamptz,
    -- When the Product Owner had the bytes it kept removed (D-30).
    forgotten_at       timestamptz
);
CREATE INDEX ingestion_runs_of_project ON ingestion_runs (project_id, run_order);

-- One row a path: of one version, in one state.
CREATE TABLE ingest_inventory (
    run_id      uuid NOT NULL REFERENCES ingestion_runs,
    path        text NOT NULL,
    version     text NOT NULL CHECK (version IN ('commit', 'working')),
    state       text NOT NULL CHECK (state IN (
        'classified', 'metadata only', 'excluded', 'unexamined', 'absent', 'omitted')),
    reason      text,
    kind        text,
    language    text,
    decided_by  text,
    size        bigint,
    content     text,
    link_target text,
    PRIMARY KEY (run_id, path),
    CHECK (state = 'classified' OR reason IS NOT NULL)
);

-- What Git said of the working tree when the snapshot was pinned. Apart from the
-- inventory, and no part of its coverage.
CREATE TABLE ingest_dirty (
    run_id    uuid NOT NULL REFERENCES ingestion_runs,
    path      text NOT NULL,
    change    text NOT NULL,
    how       text NOT NULL,
    head_oid  text,
    index_oid text,
    working   text NOT NULL,
    PRIMARY KEY (run_id, path)
);

-- A part of the scope that was not listed, as a whole. How many files it holds is not known.
CREATE TABLE ingest_gaps (
    run_id    uuid NOT NULL REFERENCES ingestion_runs,
    position  integer NOT NULL,
    directory text NOT NULL,
    what      text NOT NULL,
    reason    text NOT NULL,
    PRIMARY KEY (run_id, position)
);

-- The bytes of working files a run read, kept once by their SHA-256, for as long as a
-- run refers to them. No command returns them.
CREATE TABLE ingest_kept (
    digest text PRIMARY KEY,
    bytes  bytea NOT NULL
);
CREATE TABLE ingest_kept_of (
    run_id uuid NOT NULL REFERENCES ingestion_runs,
    path   text NOT NULL,
    digest text NOT NULL REFERENCES ingest_kept,
    PRIMARY KEY (run_id, path)
);
CREATE INDEX ingest_kept_of_digest ON ingest_kept_of (digest);

-- What Relay published for a run, by the digest of what it wrote.
CREATE TABLE ingest_projections (
    run_id       uuid NOT NULL REFERENCES ingestion_runs,
    name         text NOT NULL,
    digest       text NOT NULL,
    published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, name)
);

-- Which run the project's `.relay/ingest/manifest.yaml` is of, and the digest of what
-- Relay wrote there: one file, one generation.
CREATE TABLE ingest_latest (
    project_id text PRIMARY KEY REFERENCES projects,
    run_id     uuid NOT NULL REFERENCES ingestion_runs,
    run_order  bigint NOT NULL,
    digest     text NOT NULL
);
