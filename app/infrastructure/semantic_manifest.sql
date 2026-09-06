CREATE TABLE IF NOT EXISTS ontology.semantic_manifest (
    manifest_id TEXT NOT NULL CHECK (btrim(manifest_id) <> ''),
    version INTEGER NOT NULL CHECK (version > 0),
    status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'rejected')),
    name TEXT NOT NULL CHECK (btrim(name) <> ''),
    owner TEXT NOT NULL CHECK (btrim(owner) <> ''),
    content_hash TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    document JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (manifest_id, version),
    UNIQUE (content_hash),
    CHECK (document->>'manifest_id' = manifest_id),
    CHECK ((document->>'version')::INTEGER = version),
    CHECK (document->>'status' = status),
    CHECK (document->>'name' = name),
    CHECK (document->>'owner' = owner),
    CHECK (document->>'content_hash' = content_hash)
);

CREATE INDEX IF NOT EXISTS idx_semantic_manifest_published
    ON ontology.semantic_manifest (version DESC, published_at DESC)
    WHERE status = 'published';

CREATE OR REPLACE FUNCTION ontology.protect_published_semantic_manifest()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, ontology
AS $$
BEGIN
    IF OLD.status = 'published' THEN
        RAISE EXCEPTION 'published semantic manifests are immutable';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger
        WHERE tgname = 'protect_published_semantic_manifest'
          AND tgrelid = 'ontology.semantic_manifest'::regclass
    ) THEN
        CREATE TRIGGER protect_published_semantic_manifest
        BEFORE UPDATE OR DELETE ON ontology.semantic_manifest
        FOR EACH ROW EXECUTE FUNCTION ontology.protect_published_semantic_manifest();
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION ontology.bootstrap_semantic_manifest(
    published_document JSONB
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, ontology
AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(
        pg_catalog.hashtextextended('ontology.semantic_manifest.publish', 0)
    );
    IF EXISTS (SELECT 1 FROM ontology.semantic_manifest) THEN
        RETURN FALSE;
    END IF;
    IF jsonb_typeof(published_document) <> 'object'
       OR published_document->>'status' <> 'published'
       OR (published_document->>'version')::INTEGER <> 1 THEN
        RAISE EXCEPTION 'bootstrap semantic manifest must be published version 1'
            USING ERRCODE = '23514';
    END IF;
    INSERT INTO ontology.semantic_manifest (
        manifest_id, version, status, name, owner, content_hash, document
    ) VALUES (
        published_document->>'manifest_id',
        (published_document->>'version')::INTEGER,
        published_document->>'status',
        published_document->>'name',
        published_document->>'owner',
        published_document->>'content_hash',
        published_document
    );
    RETURN TRUE;
END
$$;

ALTER FUNCTION ontology.bootstrap_semantic_manifest(JSONB) OWNER TO analytics;
REVOKE ALL ON FUNCTION ontology.bootstrap_semantic_manifest(JSONB) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ontology.bootstrap_semantic_manifest(JSONB) TO ontology_app;

REVOKE ALL ON ontology.semantic_manifest FROM ontology_app;
GRANT SELECT ON ontology.semantic_manifest TO ontology_app;

CREATE TABLE IF NOT EXISTS ontology.manifest_change_request (
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    change_id TEXT NOT NULL CHECK (btrim(change_id) <> ''),
    base_version INTEGER NOT NULL CHECK (base_version > 0),
    document JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    content_hash TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    reason TEXT NOT NULL CHECK (btrim(reason) <> ''),
    status TEXT NOT NULL CHECK (status IN (
        'draft', 'pending_review', 'published', 'rejected'
    )),
    created_by_subject TEXT NOT NULL CHECK (btrim(created_by_subject) <> ''),
    reviewed_by_subject TEXT,
    review_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    submitted_at TIMESTAMPTZ,
    reviewed_at TIMESTAMPTZ,
    version INTEGER NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, change_id),
    CHECK ((document->>'version')::INTEGER = base_version + 1),
    CHECK (document->>'status' = 'draft'),
    CHECK (document->>'content_hash' = content_hash)
);

CREATE INDEX IF NOT EXISTS idx_manifest_change_request_tenant_status
    ON ontology.manifest_change_request (tenant_id, status, updated_at DESC);

CREATE OR REPLACE FUNCTION ontology.validate_manifest_change_transition()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, ontology
AS $$
BEGIN
    IF OLD.status IN ('published', 'rejected') THEN
        RAISE EXCEPTION 'final manifest change requests are immutable';
    END IF;
    IF OLD.tenant_id <> NEW.tenant_id
       OR OLD.change_id <> NEW.change_id
       OR OLD.base_version <> NEW.base_version
       OR OLD.document <> NEW.document
       OR OLD.content_hash <> NEW.content_hash
       OR OLD.reason <> NEW.reason
       OR OLD.created_by_subject <> NEW.created_by_subject
       OR OLD.created_at <> NEW.created_at THEN
        RAISE EXCEPTION 'manifest change identity is immutable';
    END IF;
    IF (OLD.status = 'draft' AND NEW.status <> 'pending_review')
       OR (OLD.status = 'pending_review' AND NEW.status NOT IN ('published', 'rejected')) THEN
        RAISE EXCEPTION 'invalid manifest change transition';
    END IF;
    IF OLD.status = 'draft' AND (
        OLD.created_by_subject <> current_setting('ontology.subject', true)
        OR NOT COALESCE('ontology:edit' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        ), FALSE)
    ) THEN
        RAISE EXCEPTION 'manifest change submit requires its author with ontology:edit'
            USING ERRCODE = '42501';
    END IF;
    IF OLD.status = 'pending_review' AND (
        OLD.created_by_subject = current_setting('ontology.subject', true)
        OR NEW.reviewed_by_subject IS DISTINCT FROM current_setting('ontology.subject', true)
        OR NOT COALESCE('ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        ), FALSE)
    ) THEN
        RAISE EXCEPTION 'manifest review requires another ontology:approve subject'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger
        WHERE tgname = 'validate_manifest_change_transition'
          AND tgrelid = 'ontology.manifest_change_request'::regclass
    ) THEN
        CREATE TRIGGER validate_manifest_change_transition
        BEFORE UPDATE ON ontology.manifest_change_request
        FOR EACH ROW EXECUTE FUNCTION ontology.validate_manifest_change_transition();
    END IF;
END
$$;

ALTER TABLE ontology.manifest_change_request ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS manifest_change_request_select
    ON ontology.manifest_change_request;
CREATE POLICY manifest_change_request_select ON ontology.manifest_change_request
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND (
            created_by_subject = current_setting('ontology.subject', true)
            OR (
                status = 'pending_review'
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                status IN ('published', 'rejected')
                AND reviewed_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    );

DROP POLICY IF EXISTS manifest_change_request_insert
    ON ontology.manifest_change_request;
CREATE POLICY manifest_change_request_insert ON ontology.manifest_change_request
    FOR INSERT TO ontology_app
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND created_by_subject = current_setting('ontology.subject', true)
        AND current_setting('ontology.scopes', true) ~ '(^|,)ontology:edit(,|$)'
    );

DROP POLICY IF EXISTS manifest_change_request_update
    ON ontology.manifest_change_request;
CREATE POLICY manifest_change_request_update ON ontology.manifest_change_request
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND (
            (
                status = 'draft'
                AND created_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:edit' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                status = 'pending_review'
                AND created_by_subject <> current_setting('ontology.subject', true)
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND (
            (
                status = 'pending_review'
                AND created_by_subject = current_setting('ontology.subject', true)
                AND reviewed_by_subject IS NULL
                AND 'ontology:edit' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                status IN ('published', 'rejected')
                AND created_by_subject <> current_setting('ontology.subject', true)
                AND reviewed_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    );

REVOKE ALL ON ontology.manifest_change_request FROM ontology_app;
GRANT SELECT, INSERT ON ontology.manifest_change_request TO ontology_app;
GRANT UPDATE (
    status, reviewed_by_subject, review_reason, updated_at,
    submitted_at, reviewed_at, version
) ON ontology.manifest_change_request TO ontology_app;

CREATE OR REPLACE FUNCTION ontology.publish_semantic_manifest(
    requested_change_id TEXT,
    expected_request_version INTEGER,
    expected_manifest_version INTEGER,
    published_document JSONB,
    requested_reviewed_at TIMESTAMPTZ,
    requested_updated_at TIMESTAMPTZ
)
RETURNS ontology.manifest_change_request
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, ontology
AS $$
DECLARE
    change_request ontology.manifest_change_request%ROWTYPE;
    current_manifest ontology.semantic_manifest%ROWTYPE;
    principal_tenant TEXT := current_setting('ontology.tenant_id', true);
    principal_subject TEXT := current_setting('ontology.subject', true);
BEGIN
    IF COALESCE(btrim(principal_tenant), '') = ''
       OR COALESCE(btrim(principal_subject), '') = ''
       OR NOT COALESCE('ontology:approve' = ANY (
           string_to_array(current_setting('ontology.scopes', true), ',')
       ), FALSE) THEN
        RAISE EXCEPTION 'semantic manifest publication requires ontology:approve'
            USING ERRCODE = '42501';
    END IF;

    PERFORM pg_advisory_xact_lock(
        pg_catalog.hashtextextended('ontology.semantic_manifest.publish', 0)
    );
    SELECT * INTO change_request
    FROM ontology.manifest_change_request
    WHERE tenant_id = principal_tenant
      AND change_id = requested_change_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'manifest change was not found' USING ERRCODE = '02000';
    END IF;
    IF change_request.created_by_subject = principal_subject THEN
        RAISE EXCEPTION 'manifest authors cannot publish their own changes'
            USING ERRCODE = '42501';
    END IF;
    IF change_request.status <> 'pending_review'
       OR change_request.version <> expected_request_version THEN
        RAISE EXCEPTION 'manifest change version is stale' USING ERRCODE = '40001';
    END IF;

    SELECT * INTO current_manifest
    FROM ontology.semantic_manifest
    WHERE status = 'published'
    ORDER BY published_at DESC, version DESC, manifest_id
    LIMIT 1;
    IF NOT FOUND
       OR current_manifest.version <> expected_manifest_version
       OR change_request.base_version <> expected_manifest_version THEN
        RAISE EXCEPTION 'manifest version is stale' USING ERRCODE = '40001';
    END IF;
    IF jsonb_typeof(published_document) <> 'object'
       OR published_document->>'status' <> 'published'
       OR (published_document->>'version')::INTEGER <> expected_manifest_version + 1
       OR published_document->>'manifest_id' <> current_manifest.manifest_id
       OR change_request.document->>'manifest_id' <> current_manifest.manifest_id
       OR (published_document - 'status' - 'content_hash') <>
          (change_request.document - 'status' - 'content_hash') THEN
        RAISE EXCEPTION 'published semantic manifest does not match the reviewed draft'
            USING ERRCODE = '23514';
    END IF;

    INSERT INTO ontology.semantic_manifest (
        manifest_id, version, status, name, owner, content_hash, document
    ) VALUES (
        published_document->>'manifest_id',
        (published_document->>'version')::INTEGER,
        published_document->>'status',
        published_document->>'name',
        published_document->>'owner',
        published_document->>'content_hash',
        published_document
    );
    UPDATE ontology.manifest_change_request
    SET status = 'published',
        reviewed_by_subject = principal_subject,
        review_reason = NULL,
        reviewed_at = requested_reviewed_at,
        updated_at = requested_updated_at,
        version = expected_request_version + 1
    WHERE tenant_id = principal_tenant
      AND change_id = requested_change_id
    RETURNING * INTO change_request;
    RETURN change_request;
END
$$;

ALTER FUNCTION ontology.publish_semantic_manifest(
    TEXT, INTEGER, INTEGER, JSONB, TIMESTAMPTZ, TIMESTAMPTZ
) OWNER TO analytics;
REVOKE ALL ON FUNCTION ontology.publish_semantic_manifest(
    TEXT, INTEGER, INTEGER, JSONB, TIMESTAMPTZ, TIMESTAMPTZ
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ontology.publish_semantic_manifest(
    TEXT, INTEGER, INTEGER, JSONB, TIMESTAMPTZ, TIMESTAMPTZ
) TO ontology_app;
