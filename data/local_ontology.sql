CREATE SCHEMA IF NOT EXISTS ontology;

-- This fixed credential is only for the local Docker demonstration. Production
-- deployments must provision the role through their migration and secret system.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ontology_app') THEN
        CREATE ROLE ontology_app LOGIN PASSWORD 'ontology_app' NOSUPERUSER NOBYPASSRLS NOINHERIT;
    END IF;
END
$$;

ALTER ROLE ontology_app LOGIN PASSWORD 'ontology_app' NOSUPERUSER NOBYPASSRLS NOINHERIT;
GRANT CONNECT ON DATABASE analytics TO ontology_app;
GRANT USAGE ON SCHEMA ontology TO ontology_app;
REVOKE ALL ON SCHEMA analytics FROM ontology_app;
REVOKE ALL ON ALL TABLES IN SCHEMA analytics FROM ontology_app;

CREATE TABLE IF NOT EXISTS ontology.schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ontology.business_object (
    tenant_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    object_type TEXT NOT NULL CHECK (object_type IN ('region', 'product_category', 'campaign')),
    name TEXT NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    PRIMARY KEY (tenant_id, object_id),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE IF NOT EXISTS ontology.object_link (
    tenant_id TEXT NOT NULL,
    link_id TEXT NOT NULL,
    link_type TEXT NOT NULL CHECK (link_type IN (
        'campaign_active_in_region', 'campaign_targets_product_category'
    )),
    source_object_id TEXT NOT NULL,
    target_object_id TEXT NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    PRIMARY KEY (tenant_id, link_id),
    FOREIGN KEY (tenant_id, source_object_id)
        REFERENCES ontology.business_object (tenant_id, object_id),
    FOREIGN KEY (tenant_id, target_object_id)
        REFERENCES ontology.business_object (tenant_id, object_id),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE IF NOT EXISTS ontology.business_event (
    tenant_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type = 'campaign_ended_early'),
    campaign_id TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    planned_end_on DATE NOT NULL,
    actual_end_on DATE NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    PRIMARY KEY (tenant_id, event_id),
    FOREIGN KEY (tenant_id, campaign_id)
        REFERENCES ontology.business_object (tenant_id, object_id),
    CHECK (actual_end_on < planned_end_on),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE IF NOT EXISTS ontology.dimension_binding (
    tenant_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    object_type TEXT NOT NULL CHECK (object_type IN ('region', 'product_category')),
    cube_member_id TEXT NOT NULL CHECK (cube_member_id IN ('sales.region', 'sales.product_category')),
    cube_filter_value TEXT NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    PRIMARY KEY (tenant_id, binding_id),
    FOREIGN KEY (tenant_id, object_id)
        REFERENCES ontology.business_object (tenant_id, object_id),
    CHECK (
        (object_type = 'region' AND cube_member_id = 'sales.region')
        OR (object_type = 'product_category' AND cube_member_id = 'sales.product_category')
    ),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE IF NOT EXISTS ontology.metric_reference (
    tenant_id TEXT NOT NULL,
    metric_id TEXT NOT NULL,
    cube_member_id TEXT NOT NULL CHECK (cube_member_id = 'sales.net_revenue'),
    display_name TEXT NOT NULL,
    owner TEXT NOT NULL,
    certification_status TEXT NOT NULL CHECK (certification_status IN ('draft', 'certified', 'deprecated')),
    valid_from DATE NOT NULL,
    valid_to DATE,
    PRIMARY KEY (tenant_id, metric_id),
    UNIQUE (tenant_id, cube_member_id),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE IF NOT EXISTS ontology.object_grant (
    tenant_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    region TEXT NOT NULL,
    PRIMARY KEY (tenant_id, object_id, region),
    FOREIGN KEY (tenant_id, object_id)
        REFERENCES ontology.business_object (tenant_id, object_id)
);

CREATE TABLE IF NOT EXISTS ontology.campaign_review (
    tenant_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    reason TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, campaign_id)
        REFERENCES ontology.business_object (tenant_id, object_id)
);

ALTER TABLE ontology.business_object
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0);
ALTER TABLE ontology.object_link
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0);
ALTER TABLE ontology.business_event
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0);
ALTER TABLE ontology.dimension_binding
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0);
ALTER TABLE ontology.metric_reference
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0);

CREATE TABLE IF NOT EXISTS ontology.change_request (
    tenant_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK (target_kind IN (
        'object', 'link', 'event', 'binding', 'metric_reference'
    )),
    target_id TEXT NOT NULL,
    base_version INTEGER NOT NULL CHECK (base_version > 0),
    proposed_payload JSONB NOT NULL CHECK (jsonb_typeof(proposed_payload) = 'object'),
    reason TEXT NOT NULL CHECK (btrim(reason) <> ''),
    source_run_id TEXT,
    source_evidence_id TEXT,
    status TEXT NOT NULL CHECK (status IN (
        'draft', 'pending_review', 'approved', 'rejected'
    )),
    created_by_subject TEXT NOT NULL CHECK (btrim(created_by_subject) <> ''),
    reviewed_by_subject TEXT,
    review_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    submitted_at TIMESTAMPTZ,
    reviewed_at TIMESTAMPTZ,
    version INTEGER NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, change_id)
);

CREATE TABLE IF NOT EXISTS ontology.change_audit (
    tenant_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    request_version INTEGER NOT NULL CHECK (request_version > 0),
    target_kind TEXT NOT NULL CHECK (target_kind IN (
        'object', 'link', 'event', 'binding', 'metric_reference'
    )),
    target_id TEXT NOT NULL,
    transition TEXT NOT NULL CHECK (transition IN (
        'draft', 'pending_review', 'approved', 'rejected'
    )),
    actor_subject TEXT NOT NULL CHECK (btrim(actor_subject) <> ''),
    target_version INTEGER NOT NULL CHECK (target_version > 0),
    before_payload JSONB,
    after_payload JSONB NOT NULL CHECK (jsonb_typeof(after_payload) = 'object'),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, change_id, request_version),
    CONSTRAINT change_audit_request_fk FOREIGN KEY (tenant_id, change_id)
        REFERENCES ontology.change_request (tenant_id, change_id) ON DELETE RESTRICT,
    CHECK (before_payload IS NULL OR jsonb_typeof(before_payload) = 'object')
);

ALTER TABLE ontology.change_audit
    DROP CONSTRAINT IF EXISTS change_audit_tenant_id_change_id_fkey;
ALTER TABLE ontology.change_audit
    DROP CONSTRAINT IF EXISTS change_audit_request_fk;
ALTER TABLE ontology.change_audit
    ADD CONSTRAINT change_audit_request_fk
    FOREIGN KEY (tenant_id, change_id)
    REFERENCES ontology.change_request (tenant_id, change_id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS idx_business_object_tenant_name
    ON ontology.business_object (tenant_id, name);
CREATE INDEX IF NOT EXISTS idx_object_link_tenant_source
    ON ontology.object_link (tenant_id, source_object_id);
CREATE INDEX IF NOT EXISTS idx_business_event_tenant_campaign
    ON ontology.business_event (tenant_id, campaign_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_dimension_binding_tenant_object
    ON ontology.dimension_binding (tenant_id, object_id);
CREATE INDEX IF NOT EXISTS idx_change_request_tenant_status
    ON ontology.change_request (tenant_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_change_request_tenant_target
    ON ontology.change_request (tenant_id, target_kind, target_id);
CREATE INDEX IF NOT EXISTS idx_change_audit_tenant_target
    ON ontology.change_audit (tenant_id, target_kind, target_id, occurred_at);

CREATE OR REPLACE FUNCTION ontology.change_target_is_visible(
    requested_kind TEXT,
    requested_id TEXT
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, ontology
AS $$
    SELECT CASE requested_kind
        WHEN 'object' THEN EXISTS (
            SELECT 1 FROM ontology.business_object WHERE object_id = requested_id
        )
        WHEN 'link' THEN EXISTS (
            SELECT 1 FROM ontology.object_link WHERE link_id = requested_id
        )
        WHEN 'event' THEN EXISTS (
            SELECT 1 FROM ontology.business_event WHERE event_id = requested_id
        )
        WHEN 'binding' THEN EXISTS (
            SELECT 1 FROM ontology.dimension_binding WHERE binding_id = requested_id
        )
        WHEN 'metric_reference' THEN EXISTS (
            SELECT 1 FROM ontology.metric_reference WHERE metric_id = requested_id
        )
        ELSE FALSE
    END
$$;

REVOKE ALL ON FUNCTION ontology.change_target_is_visible(TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ontology.change_target_is_visible(TEXT, TEXT) TO ontology_app;

CREATE OR REPLACE FUNCTION ontology.validate_object_link_semantics()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    source_row ontology.business_object%ROWTYPE;
    target_row ontology.business_object%ROWTYPE;
BEGIN
    SELECT * INTO STRICT source_row
    FROM ontology.business_object
    WHERE tenant_id = NEW.tenant_id AND object_id = NEW.source_object_id;
    SELECT * INTO STRICT target_row
    FROM ontology.business_object
    WHERE tenant_id = NEW.tenant_id AND object_id = NEW.target_object_id;

    IF source_row.object_type <> 'campaign'
       OR (NEW.link_type = 'campaign_active_in_region' AND target_row.object_type <> 'region')
       OR (NEW.link_type = 'campaign_targets_product_category'
           AND target_row.object_type <> 'product_category') THEN
        RAISE EXCEPTION 'object_link endpoints do not match link type'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.valid_from < source_row.valid_from
       OR NEW.valid_from < target_row.valid_from
       OR COALESCE(NEW.valid_to, 'infinity'::date) > COALESCE(source_row.valid_to, 'infinity'::date)
       OR COALESCE(NEW.valid_to, 'infinity'::date) > COALESCE(target_row.valid_to, 'infinity'::date) THEN
        RAISE EXCEPTION 'object_link validity must be contained by both endpoints'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS object_link_semantics ON ontology.object_link;
CREATE TRIGGER object_link_semantics
BEFORE INSERT OR UPDATE ON ontology.object_link
FOR EACH ROW EXECUTE FUNCTION ontology.validate_object_link_semantics();

CREATE OR REPLACE FUNCTION ontology.validate_business_event_semantics()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    campaign_row ontology.business_object%ROWTYPE;
BEGIN
    SELECT * INTO STRICT campaign_row
    FROM ontology.business_object
    WHERE tenant_id = NEW.tenant_id AND object_id = NEW.campaign_id;
    IF campaign_row.object_type <> 'campaign' THEN
        RAISE EXCEPTION 'business_event target must be a campaign'
            USING ERRCODE = '23514';
    END IF;
    IF (NEW.occurred_at AT TIME ZONE 'Asia/Shanghai')::date <> NEW.actual_end_on
       OR (NEW.occurred_at AT TIME ZONE 'Asia/Shanghai')::date < NEW.valid_from
       OR (NEW.occurred_at AT TIME ZONE 'Asia/Shanghai')::date
          > COALESCE(NEW.valid_to, 'infinity'::date) THEN
        RAISE EXCEPTION 'business_event occurrence must match actual_end_on and event validity'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.valid_from < campaign_row.valid_from
       OR COALESCE(NEW.valid_to, 'infinity'::date) > COALESCE(campaign_row.valid_to, 'infinity'::date)
       OR (NEW.occurred_at AT TIME ZONE 'Asia/Shanghai')::date < campaign_row.valid_from
       OR (NEW.occurred_at AT TIME ZONE 'Asia/Shanghai')::date
          > COALESCE(campaign_row.valid_to, 'infinity'::date) THEN
        RAISE EXCEPTION 'business_event validity must be contained by its campaign'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS business_event_semantics ON ontology.business_event;
CREATE TRIGGER business_event_semantics
BEFORE INSERT OR UPDATE ON ontology.business_event
FOR EACH ROW EXECUTE FUNCTION ontology.validate_business_event_semantics();

CREATE OR REPLACE FUNCTION ontology.validate_dimension_binding_semantics()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    object_row ontology.business_object%ROWTYPE;
BEGIN
    SELECT * INTO STRICT object_row
    FROM ontology.business_object
    WHERE tenant_id = NEW.tenant_id AND object_id = NEW.object_id;
    IF object_row.object_type <> NEW.object_type THEN
        RAISE EXCEPTION 'dimension_binding object type does not match target'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.valid_from < object_row.valid_from
       OR COALESCE(NEW.valid_to, 'infinity'::date) > COALESCE(object_row.valid_to, 'infinity'::date) THEN
        RAISE EXCEPTION 'dimension_binding validity must be contained by its object'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS dimension_binding_semantics ON ontology.dimension_binding;
CREATE TRIGGER dimension_binding_semantics
BEFORE INSERT OR UPDATE ON ontology.dimension_binding
FOR EACH ROW EXECUTE FUNCTION ontology.validate_dimension_binding_semantics();

CREATE OR REPLACE FUNCTION ontology.validate_business_object_update_semantics()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, ontology
AS $$
BEGIN
    IF NEW.tenant_id <> OLD.tenant_id OR NEW.object_id <> OLD.object_id THEN
        RAISE EXCEPTION 'business_object update cannot change its identity'
            USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM ontology.object_link AS link
        WHERE link.tenant_id = OLD.tenant_id
          AND link.source_object_id = OLD.object_id
          AND (
              NEW.object_type <> 'campaign'
              OR link.valid_from < NEW.valid_from
              OR COALESCE(link.valid_to, 'infinity'::date)
                 > COALESCE(NEW.valid_to, 'infinity'::date)
          )
    ) OR EXISTS (
        SELECT 1
        FROM ontology.object_link AS link
        WHERE link.tenant_id = OLD.tenant_id
          AND link.target_object_id = OLD.object_id
          AND (
              (link.link_type = 'campaign_active_in_region' AND NEW.object_type <> 'region')
              OR (link.link_type = 'campaign_targets_product_category'
                  AND NEW.object_type <> 'product_category')
              OR link.valid_from < NEW.valid_from
              OR COALESCE(link.valid_to, 'infinity'::date)
                 > COALESCE(NEW.valid_to, 'infinity'::date)
          )
    ) OR EXISTS (
        SELECT 1
        FROM ontology.business_event AS event
        WHERE event.tenant_id = OLD.tenant_id
          AND event.campaign_id = OLD.object_id
          AND (
              NEW.object_type <> 'campaign'
              OR event.valid_from < NEW.valid_from
              OR COALESCE(event.valid_to, 'infinity'::date)
                 > COALESCE(NEW.valid_to, 'infinity'::date)
              OR (event.occurred_at AT TIME ZONE 'Asia/Shanghai')::date < NEW.valid_from
              OR (event.occurred_at AT TIME ZONE 'Asia/Shanghai')::date
                 > COALESCE(NEW.valid_to, 'infinity'::date)
          )
    ) OR EXISTS (
        SELECT 1
        FROM ontology.dimension_binding AS binding
        WHERE binding.tenant_id = OLD.tenant_id
          AND binding.object_id = OLD.object_id
          AND (
              NEW.object_type <> binding.object_type
              OR binding.valid_from < NEW.valid_from
              OR COALESCE(binding.valid_to, 'infinity'::date)
                 > COALESCE(NEW.valid_to, 'infinity'::date)
          )
    ) OR EXISTS (
        SELECT 1
        FROM ontology.campaign_review AS review
        WHERE review.tenant_id = OLD.tenant_id
          AND review.campaign_id = OLD.object_id
          AND NEW.object_type <> 'campaign'
    ) THEN
        RAISE EXCEPTION 'business_object update would invalidate dependent ontology rows'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

ALTER FUNCTION ontology.validate_business_object_update_semantics() OWNER TO analytics;
REVOKE ALL ON FUNCTION ontology.validate_business_object_update_semantics() FROM PUBLIC;

DROP TRIGGER IF EXISTS business_object_update_semantics ON ontology.business_object;
CREATE TRIGGER business_object_update_semantics
BEFORE UPDATE ON ontology.business_object
FOR EACH ROW EXECUTE FUNCTION ontology.validate_business_object_update_semantics();

ALTER TABLE ontology.business_object ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.object_link ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.business_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.dimension_binding ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.metric_reference ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.object_grant ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.campaign_review ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.change_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE ontology.change_audit ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS business_object_access ON ontology.business_object;
CREATE POLICY business_object_access ON ontology.business_object
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND (
            current_setting('ontology.role', true) = 'admin'
            OR (
                current_setting('ontology.role', true) = 'regional_manager'
                AND EXISTS (
                    SELECT 1
                    FROM ontology.object_grant AS grant_row
                    WHERE grant_row.tenant_id = business_object.tenant_id
                      AND grant_row.object_id = business_object.object_id
                      AND grant_row.region = current_setting('ontology.region', true)
                )
            )
        )
    );

DROP POLICY IF EXISTS object_grant_access ON ontology.object_grant;
CREATE POLICY object_grant_access ON ontology.object_grant
    FOR SELECT TO ontology_app
    USING (tenant_id = current_setting('ontology.tenant_id', true));

DROP POLICY IF EXISTS object_link_access ON ontology.object_link;
CREATE POLICY object_link_access ON ontology.object_link
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS source_object
            WHERE source_object.tenant_id = object_link.tenant_id
              AND source_object.object_id = object_link.source_object_id
        )
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS target_object
            WHERE target_object.tenant_id = object_link.tenant_id
              AND target_object.object_id = object_link.target_object_id
        )
    );

DROP POLICY IF EXISTS business_event_access ON ontology.business_event;
CREATE POLICY business_event_access ON ontology.business_event
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS campaign_object
            WHERE campaign_object.tenant_id = business_event.tenant_id
              AND campaign_object.object_id = business_event.campaign_id
        )
    );

DROP POLICY IF EXISTS dimension_binding_access ON ontology.dimension_binding;
CREATE POLICY dimension_binding_access ON ontology.dimension_binding
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS bound_object
            WHERE bound_object.tenant_id = dimension_binding.tenant_id
              AND bound_object.object_id = dimension_binding.object_id
        )
    );

DROP POLICY IF EXISTS metric_reference_access ON ontology.metric_reference;
CREATE POLICY metric_reference_access ON ontology.metric_reference
    FOR SELECT TO ontology_app
    USING (tenant_id = current_setting('ontology.tenant_id', true));

DROP POLICY IF EXISTS business_object_publish ON ontology.business_object;
CREATE POLICY business_object_publish ON ontology.business_object
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
        AND (
            current_setting('ontology.role', true) = 'admin'
            OR (
                current_setting('ontology.role', true) = 'regional_manager'
                AND EXISTS (
                    SELECT 1 FROM ontology.object_grant AS grant_row
                    WHERE grant_row.tenant_id = business_object.tenant_id
                      AND grant_row.object_id = business_object.object_id
                      AND grant_row.region = current_setting('ontology.region', true)
                )
            )
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS object_link_publish ON ontology.object_link;
CREATE POLICY object_link_publish ON ontology.object_link
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS source_object
            WHERE source_object.tenant_id = object_link.tenant_id
              AND source_object.object_id = object_link.source_object_id
        )
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS target_object
            WHERE target_object.tenant_id = object_link.tenant_id
              AND target_object.object_id = object_link.target_object_id
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS business_event_publish ON ontology.business_event;
CREATE POLICY business_event_publish ON ontology.business_event
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS campaign_object
            WHERE campaign_object.tenant_id = business_event.tenant_id
              AND campaign_object.object_id = business_event.campaign_id
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS dimension_binding_publish ON ontology.dimension_binding;
CREATE POLICY dimension_binding_publish ON ontology.dimension_binding
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS bound_object
            WHERE bound_object.tenant_id = dimension_binding.tenant_id
              AND bound_object.object_id = dimension_binding.object_id
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS metric_reference_publish ON ontology.metric_reference;
CREATE POLICY metric_reference_publish ON ontology.metric_reference
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND 'ontology:approve' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS change_request_select ON ontology.change_request;
CREATE POLICY change_request_select ON ontology.change_request
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND ontology.change_target_is_visible(target_kind, target_id)
        AND (
            created_by_subject = current_setting('ontology.subject', true)
            OR (
                status = 'pending_review'
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                reviewed_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    );

DROP POLICY IF EXISTS change_request_insert ON ontology.change_request;
CREATE POLICY change_request_insert ON ontology.change_request
    FOR INSERT TO ontology_app
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND created_by_subject = current_setting('ontology.subject', true)
        AND ontology.change_target_is_visible(target_kind, target_id)
        AND 'ontology:edit' = ANY (
            string_to_array(current_setting('ontology.scopes', true), ',')
        )
    );

DROP POLICY IF EXISTS change_request_update ON ontology.change_request;
CREATE POLICY change_request_update ON ontology.change_request
    FOR UPDATE TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND ontology.change_target_is_visible(target_kind, target_id)
        AND (
            (
                created_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:edit' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                status = 'pending_review'
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    )
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND ontology.change_target_is_visible(target_kind, target_id)
        AND (
            (
                created_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:edit' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
            OR (
                reviewed_by_subject = current_setting('ontology.subject', true)
                AND 'ontology:approve' = ANY (
                    string_to_array(current_setting('ontology.scopes', true), ',')
                )
            )
        )
    );

DROP POLICY IF EXISTS change_audit_select ON ontology.change_audit;
CREATE POLICY change_audit_select ON ontology.change_audit
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND ontology.change_target_is_visible(target_kind, target_id)
        AND EXISTS (
            SELECT 1 FROM ontology.change_request AS request
            WHERE request.tenant_id = change_audit.tenant_id
              AND request.change_id = change_audit.change_id
        )
    );

DROP POLICY IF EXISTS change_audit_insert ON ontology.change_audit;
CREATE POLICY change_audit_insert ON ontology.change_audit
    FOR INSERT TO ontology_app
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND actor_subject = current_setting('ontology.subject', true)
    );

DROP POLICY IF EXISTS campaign_review_select ON ontology.campaign_review;
CREATE POLICY campaign_review_select ON ontology.campaign_review
    FOR SELECT TO ontology_app
    USING (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND subject = current_setting('ontology.subject', true)
    );

DROP POLICY IF EXISTS campaign_review_insert ON ontology.campaign_review;
CREATE POLICY campaign_review_insert ON ontology.campaign_review
    FOR INSERT TO ontology_app
    WITH CHECK (
        tenant_id = current_setting('ontology.tenant_id', true)
        AND subject = current_setting('ontology.subject', true)
        AND EXISTS (
            SELECT 1 FROM ontology.business_object AS campaign_object
            WHERE campaign_object.tenant_id = campaign_review.tenant_id
              AND campaign_object.object_id = campaign_review.campaign_id
              AND campaign_object.object_type = 'campaign'
        )
    );

GRANT SELECT ON ontology.schema_version, ontology.business_object, ontology.object_link,
    ontology.business_event, ontology.dimension_binding, ontology.metric_reference,
    ontology.object_grant, ontology.campaign_review TO ontology_app;
GRANT INSERT ON ontology.campaign_review TO ontology_app;

REVOKE UPDATE ON ontology.business_object, ontology.object_link,
    ontology.business_event, ontology.dimension_binding,
    ontology.metric_reference FROM ontology_app;
GRANT UPDATE (name, valid_from, valid_to, version)
    ON ontology.business_object TO ontology_app;
GRANT UPDATE (
    link_type, source_object_id, target_object_id, valid_from, valid_to, version
) ON ontology.object_link TO ontology_app;
GRANT UPDATE (
    campaign_id, occurred_at, planned_end_on, actual_end_on, valid_from, valid_to, version
) ON ontology.business_event TO ontology_app;
GRANT UPDATE (
    object_id, object_type, cube_member_id, cube_filter_value, valid_from, valid_to, version
) ON ontology.dimension_binding TO ontology_app;
GRANT UPDATE (
    cube_member_id, display_name, owner, certification_status, valid_from, valid_to, version
) ON ontology.metric_reference TO ontology_app;

REVOKE ALL ON ontology.change_request, ontology.change_audit FROM ontology_app;
GRANT SELECT, INSERT ON ontology.change_request TO ontology_app;
GRANT UPDATE (
    proposed_payload, reason, source_run_id, source_evidence_id, status,
    reviewed_by_subject, review_reason, updated_at, submitted_at, reviewed_at, version
) ON ontology.change_request TO ontology_app;
GRANT SELECT, INSERT ON ontology.change_audit TO ontology_app;

INSERT INTO ontology.schema_version (version) VALUES (2) ON CONFLICT (version) DO NOTHING;
INSERT INTO ontology.schema_version (version) VALUES (3) ON CONFLICT (version) DO NOTHING;

INSERT INTO ontology.business_object
    (tenant_id, object_id, object_type, name, valid_from, valid_to)
VALUES
    ('tenant-a', 'region:cn-south', 'region', '华南', DATE '2020-01-01', NULL),
    ('tenant-a', 'region:cn-east', 'region', '华东', DATE '2020-01-01', NULL),
    ('tenant-a', 'product_category:apparel', 'product_category', '服饰', DATE '2020-01-01', NULL),
    ('tenant-a', 'campaign:summer-2026', 'campaign', '夏季促销', DATE '2026-07-01', DATE '2026-07-31'),
    ('tenant-b', 'region:tenant-b-north', 'region', '租户B华北', DATE '2020-01-01', NULL)
ON CONFLICT (tenant_id, object_id) DO NOTHING;

INSERT INTO ontology.object_link
    (tenant_id, link_id, link_type, source_object_id, target_object_id, valid_from, valid_to)
VALUES
    ('tenant-a', 'link:summer-2026-south', 'campaign_active_in_region',
        'campaign:summer-2026', 'region:cn-south', DATE '2026-07-01', DATE '2026-07-31'),
    ('tenant-a', 'link:summer-2026-apparel', 'campaign_targets_product_category',
        'campaign:summer-2026', 'product_category:apparel', DATE '2026-07-01', DATE '2026-07-31')
ON CONFLICT (tenant_id, link_id) DO NOTHING;

INSERT INTO ontology.business_event
    (tenant_id, event_id, event_type, campaign_id, occurred_at, planned_end_on, actual_end_on, valid_from, valid_to)
VALUES
    ('tenant-a', 'event:summer-2026-ended-early', 'campaign_ended_early', 'campaign:summer-2026',
        TIMESTAMPTZ '2026-07-20 12:00:00+08', DATE '2026-07-31', DATE '2026-07-20', DATE '2026-07-01', DATE '2026-07-31')
ON CONFLICT (tenant_id, event_id) DO NOTHING;

INSERT INTO ontology.dimension_binding
    (tenant_id, binding_id, object_id, object_type, cube_member_id, cube_filter_value, valid_from, valid_to)
VALUES
    ('tenant-a', 'binding:region-cn-south', 'region:cn-south', 'region', 'sales.region', '华南', DATE '2020-01-01', NULL),
    ('tenant-a', 'binding:category-apparel', 'product_category:apparel', 'product_category',
        'sales.product_category', '服饰', DATE '2020-01-01', NULL)
ON CONFLICT (tenant_id, binding_id) DO NOTHING;

INSERT INTO ontology.metric_reference
    (tenant_id, metric_id, cube_member_id, display_name, owner, certification_status, valid_from, valid_to)
VALUES
    ('tenant-a', 'metric:net-revenue', 'sales.net_revenue', '销售额', 'sales-analytics', 'certified', DATE '2026-01-01', NULL),
    ('tenant-b', 'metric:net-revenue', 'sales.net_revenue', '销售额', 'sales-analytics', 'certified', DATE '2026-01-01', NULL)
ON CONFLICT (tenant_id, metric_id) DO NOTHING;

INSERT INTO ontology.object_grant (tenant_id, object_id, region)
VALUES
    ('tenant-a', 'region:cn-south', '华南'),
    ('tenant-a', 'campaign:summer-2026', '华南')
ON CONFLICT (tenant_id, object_id, region) DO NOTHING;
