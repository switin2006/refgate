CREATE TABLE users (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE
);

CREATE TABLE repos (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id       bigint NOT NULL REFERENCES users (id),
    name           text NOT NULL,
    default_branch text NOT NULL DEFAULT 'main',
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX repos_owner_name ON repos (owner_id, lower(name));

-- A sequence rather than a per-ref counter, so versions keep rising even when a
-- branch is deleted and created again.
CREATE SEQUENCE ref_version_seq;

-- The source of truth for where every branch and tag points. The refs in the
-- repos on disk are a copy that can be rebuilt from this table.
CREATE TABLE refs (
    repo_id  bigint NOT NULL REFERENCES repos (id),
    name     text COLLATE "C" NOT NULL CHECK (name LIKE 'refs/%'),
    head_oid text NOT NULL CHECK (head_oid ~ '^[0-9a-f]{40}$'),
    version  bigint NOT NULL DEFAULT nextval('ref_version_seq'),
    PRIMARY KEY (repo_id, name)
);
