CREATE TABLE campus_entities (
    entity_id varchar(64) PRIMARY KEY,
    category text NOT NULL CHECK (category IN ('course','food','hostel','tip')),
    code varchar(32),
    title text NOT NULL,
    aliases text[] NOT NULL DEFAULT '{}',
    metadata jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX campus_entities_aliases ON campus_entities USING gin(aliases);
CREATE INDEX campus_entities_category ON campus_entities(category);

CREATE TABLE campus_reviews (
    review_id bigserial PRIMARY KEY,
    entity_id varchar(64) NOT NULL REFERENCES campus_entities,
    semester_tag varchar(16) NOT NULL,
    author_hash char(64) NOT NULL,
    author_programme varchar(32),
    author_entry_year smallint,
    overall_rating smallint NOT NULL CHECK (overall_rating BETWEEN 1 AND 5),
    metrics jsonb NOT NULL DEFAULT '{}',
    body text NOT NULL CHECK (length(body) BETWEEN 10 AND 1200),
    search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english',body)) STORED,
    upvotes integer NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'published',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (entity_id,semester_tag,author_hash)
);
CREATE INDEX campus_reviews_lookup ON campus_reviews(entity_id,status,created_at DESC);
CREATE INDEX campus_reviews_fts ON campus_reviews USING gin(search_tsv);

CREATE TABLE campus_hostel_issues (
    issue_id bigserial PRIMARY KEY,
    entity_id varchar(64) NOT NULL REFERENCES campus_entities,
    issue_type text NOT NULL CHECK (issue_type IN ('wifi','water','electricity','hygiene','washing_machine','other')),
    location_detail varchar(128) NOT NULL,
    summary text NOT NULL CHECK (length(summary) BETWEEN 10 AND 500),
    author_hash char(64) NOT NULL,
    confirmations integer NOT NULL DEFAULT 0,
    resolved_votes integer NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','expired')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '14 days'
);
CREATE UNIQUE INDEX campus_issue_open ON campus_hostel_issues(entity_id,issue_type) WHERE status='open';
CREATE TABLE campus_issue_votes (
    issue_id bigint NOT NULL REFERENCES campus_hostel_issues,
    author_hash char(64) NOT NULL,
    vote text NOT NULL CHECK (vote IN ('confirm','resolve')),
    PRIMARY KEY(issue_id,author_hash,vote)
);
CREATE TABLE campus_pulse_receipts (draft_id uuid PRIMARY KEY, outcome text NOT NULL);
CREATE TABLE campus_pulse_versions (category text PRIMARY KEY, version bigint NOT NULL DEFAULT 0);
INSERT INTO campus_pulse_versions(category) VALUES ('course'),('food'),('hostel'),('tip');

GRANT SELECT, INSERT, UPDATE ON campus_entities,campus_reviews,campus_hostel_issues,campus_issue_votes,campus_pulse_receipts,campus_pulse_versions TO aura_app;
GRANT USAGE ON SEQUENCE campus_reviews_review_id_seq,campus_hostel_issues_issue_id_seq TO aura_app;
DO $$
DECLARE grantee text;
BEGIN
    FOREACH grantee IN ARRAY ARRAY['PUBLIC','anon','authenticated'] LOOP
        IF grantee = 'PUBLIC' OR EXISTS (SELECT FROM pg_roles WHERE rolname=grantee) THEN
            EXECUTE 'REVOKE ALL ON campus_entities,campus_reviews,campus_hostel_issues,campus_issue_votes,campus_pulse_receipts,campus_pulse_versions FROM ' || grantee;
            EXECUTE 'REVOKE ALL ON SEQUENCE campus_reviews_review_id_seq,campus_hostel_issues_issue_id_seq FROM ' || grantee;
        END IF;
    END LOOP;
END $$;
