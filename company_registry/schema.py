"""Versioned SQLite schema for persistent company discovery identity."""

SCHEMA_VERSION = 11

MIGRATION_1 = """
CREATE TABLE companies (
    company_id TEXT PRIMARY KEY
        CHECK (length(trim(company_id)) > 0),
    canonical_name TEXT,
    discovery_status TEXT NOT NULL DEFAULT 'LEGACY_UNKNOWN'
        CHECK (discovery_status IN ('LEGACY_UNKNOWN', 'OBSERVED')),
    first_seen_at TEXT,
    last_seen_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (first_seen_at IS NULL OR length(trim(first_seen_at)) > 0),
    CHECK (last_seen_at IS NULL OR length(trim(last_seen_at)) > 0),
    CHECK (discovery_status = 'LEGACY_UNKNOWN' OR first_seen_at IS NOT NULL)
);

CREATE TABLE branches (
    branch_id TEXT PRIMARY KEY
        CHECK (length(trim(branch_id)) > 0),
    company_id TEXT NOT NULL
        REFERENCES companies(company_id) ON DELETE CASCADE,
    display_name TEXT,
    google_maps_place_id TEXT UNIQUE,
    website_url TEXT,
    phone TEXT,
    address TEXT,
    discovery_status TEXT NOT NULL DEFAULT 'LEGACY_UNKNOWN'
        CHECK (discovery_status IN ('LEGACY_UNKNOWN', 'OBSERVED')),
    first_seen_at TEXT,
    last_seen_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (google_maps_place_id IS NULL OR length(trim(google_maps_place_id)) > 0),
    CHECK (first_seen_at IS NULL OR length(trim(first_seen_at)) > 0),
    CHECK (last_seen_at IS NULL OR length(trim(last_seen_at)) > 0),
    CHECK (discovery_status = 'LEGACY_UNKNOWN' OR first_seen_at IS NOT NULL)
);

CREATE TABLE company_identities (
    identity_id TEXT PRIMARY KEY
        CHECK (length(trim(identity_id)) > 0),
    company_id TEXT NOT NULL
        REFERENCES companies(company_id) ON DELETE CASCADE,
    identity_type TEXT NOT NULL CHECK (identity_type IN (
        'NAME', 'WEBSITE_DOMAIN', 'PHONE', 'EMAIL_DOMAIN',
        'REGISTRATION_NUMBER', 'OTHER'
    )),
    identity_value TEXT NOT NULL CHECK (length(trim(identity_value)) > 0),
    normalized_value TEXT NOT NULL CHECK (length(trim(normalized_value)) > 0),
    first_seen_at TEXT,
    last_seen_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (first_seen_at IS NULL OR length(trim(first_seen_at)) > 0),
    CHECK (last_seen_at IS NULL OR length(trim(last_seen_at)) > 0),
    UNIQUE (company_id, identity_type, normalized_value)
);

CREATE TABLE discovery_runs (
    run_id TEXT PRIMARY KEY
        CHECK (length(trim(run_id)) > 0),
    run_type TEXT NOT NULL
        CHECK (run_type IN ('SCRAPE', 'LEGACY_IMPORT', 'MANUAL')),
    status TEXT NOT NULL CHECK (status IN (
        'RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED', 'INTERRUPTED'
    )),
    started_at TEXT NOT NULL CHECK (length(trim(started_at)) > 0),
    finished_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    CHECK (finished_at IS NULL OR length(trim(finished_at)) > 0)
);

CREATE TABLE run_companies (
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    company_id TEXT NOT NULL
        REFERENCES companies(company_id) ON DELETE CASCADE,
    discovery_status TEXT NOT NULL CHECK (discovery_status IN (
        'NEW', 'KNOWN', 'UPDATED', 'LEGACY_UNKNOWN'
    )),
    observed_at TEXT NOT NULL CHECK (length(trim(observed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    PRIMARY KEY (run_id, company_id)
);

CREATE INDEX idx_branches_company_id ON branches(company_id);
CREATE INDEX idx_company_identities_company_id ON company_identities(company_id);
CREATE INDEX idx_company_identities_lookup
    ON company_identities(identity_type, normalized_value);
CREATE INDEX idx_run_companies_company_id ON run_companies(company_id);
CREATE INDEX idx_run_companies_status ON run_companies(run_id, discovery_status);

CREATE TRIGGER companies_first_seen_immutable
BEFORE UPDATE OF first_seen_at ON companies
WHEN NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'companies.first_seen_at is immutable');
END;

CREATE TRIGGER companies_discovery_status_immutable
BEFORE UPDATE OF discovery_status ON companies
WHEN NEW.discovery_status IS NOT OLD.discovery_status
BEGIN
    SELECT RAISE(ABORT, 'companies.discovery_status is immutable');
END;

CREATE TRIGGER branches_first_seen_immutable
BEFORE UPDATE OF first_seen_at ON branches
WHEN NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'branches.first_seen_at is immutable');
END;

CREATE TRIGGER company_identities_first_seen_immutable
BEFORE UPDATE OF first_seen_at ON company_identities
WHEN NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'company_identities.first_seen_at is immutable');
END;

CREATE TRIGGER legacy_company_cannot_be_new
BEFORE INSERT ON run_companies
WHEN NEW.discovery_status = 'NEW'
 AND (SELECT discovery_status FROM companies WHERE company_id = NEW.company_id)
     = 'LEGACY_UNKNOWN'
BEGIN
    SELECT RAISE(ABORT, 'LEGACY_UNKNOWN company cannot be classified as NEW');
END;

CREATE TRIGGER legacy_company_cannot_become_new
BEFORE UPDATE OF discovery_status ON run_companies
WHEN NEW.discovery_status = 'NEW'
 AND (SELECT discovery_status FROM companies WHERE company_id = NEW.company_id)
     = 'LEGACY_UNKNOWN'
BEGIN
    SELECT RAISE(ABORT, 'LEGACY_UNKNOWN company cannot be classified as NEW');
END;
"""

MIGRATION_2 = """
CREATE TABLE historical_source_records (
    source_record_id TEXT PRIMARY KEY
        CHECK (length(trim(source_record_id)) > 0),
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    source_path TEXT NOT NULL CHECK (length(trim(source_path)) > 0),
    source_kind TEXT NOT NULL CHECK (source_kind IN (
        'GOOGLE_MAPS', 'GOOGLE_SEARCH', 'LEAD_EXPORT', 'DAILY_EXPORT',
        'ENRICHMENT', 'OUTREACH', 'OTHER'
    )),
    source_row_number INTEGER NOT NULL CHECK (source_row_number > 1),
    source_content_hash TEXT NOT NULL
        CHECK (length(source_content_hash) = 64),
    resolution_status TEXT NOT NULL CHECK (resolution_status IN (
        'IMPORTED', 'AMBIGUOUS', 'QUARANTINED'
    )),
    company_id TEXT REFERENCES companies(company_id) ON DELETE RESTRICT,
    branch_id TEXT REFERENCES branches(branch_id) ON DELETE RESTRICT,
    observed_at TEXT,
    reason TEXT,
    raw_record_json TEXT NOT NULL CHECK (length(trim(raw_record_json)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    CHECK (observed_at IS NULL OR length(trim(observed_at)) > 0),
    CHECK (
        (resolution_status = 'IMPORTED'
         AND company_id IS NOT NULL AND branch_id IS NOT NULL)
        OR
        (resolution_status != 'IMPORTED'
         AND company_id IS NULL AND branch_id IS NULL)
    ),
    UNIQUE (source_path, source_row_number, source_content_hash)
);

CREATE INDEX idx_historical_source_records_run
    ON historical_source_records(run_id);
CREATE INDEX idx_historical_source_records_resolution
    ON historical_source_records(resolution_status);
CREATE INDEX idx_historical_source_records_company
    ON historical_source_records(company_id);
CREATE INDEX idx_historical_source_records_branch
    ON historical_source_records(branch_id);
"""

MIGRATION_3 = """
CREATE TABLE branch_identities (
    branch_identity_id TEXT PRIMARY KEY
        CHECK (length(trim(branch_identity_id)) > 0),
    branch_id TEXT NOT NULL
        REFERENCES branches(branch_id) ON DELETE CASCADE,
    identity_type TEXT NOT NULL CHECK (identity_type IN (
        'GOOGLE_MAPS_PLACE_ID', 'NAME', 'PHONE', 'ADDRESS'
    )),
    identity_value TEXT NOT NULL CHECK (length(trim(identity_value)) > 0),
    normalized_value TEXT NOT NULL CHECK (length(trim(normalized_value)) > 0),
    first_seen_at TEXT,
    last_seen_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (first_seen_at IS NULL OR length(trim(first_seen_at)) > 0),
    CHECK (last_seen_at IS NULL OR length(trim(last_seen_at)) > 0),
    UNIQUE (branch_id, identity_type, normalized_value)
);

CREATE INDEX idx_branch_identities_branch_id
    ON branch_identities(branch_id);
CREATE INDEX idx_branch_identities_lookup
    ON branch_identities(identity_type, normalized_value);
CREATE UNIQUE INDEX idx_branch_place_identity_unique
    ON branch_identities(normalized_value)
    WHERE identity_type = 'GOOGLE_MAPS_PLACE_ID';

CREATE TABLE discovery_observations (
    observation_id TEXT PRIMARY KEY
        CHECK (length(trim(observation_id)) > 0),
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    source_system TEXT NOT NULL CHECK (length(trim(source_system)) > 0),
    source_record_key TEXT NOT NULL CHECK (length(trim(source_record_key)) > 0),
    payload_hash TEXT NOT NULL CHECK (length(payload_hash) = 64),
    raw_payload_json TEXT NOT NULL CHECK (length(trim(raw_payload_json)) > 0),
    normalized_evidence_json TEXT NOT NULL
        CHECK (length(trim(normalized_evidence_json)) > 0),
    classification TEXT NOT NULL CHECK (classification IN (
        'NEW', 'KNOWN', 'UPDATED', 'LEGACY_UNKNOWN',
        'AMBIGUOUS', 'QUARANTINED'
    )),
    resolution_action TEXT NOT NULL CHECK (resolution_action IN (
        'CREATE_COMPANY', 'CREATE_BRANCH', 'UPDATE_ENTITY',
        'ADD_PLACE_ALIAS', 'MATCH_ONLY', 'NONE'
    )),
    company_id TEXT REFERENCES companies(company_id) ON DELETE RESTRICT,
    branch_id TEXT REFERENCES branches(branch_id) ON DELETE RESTRICT,
    candidate_company_ids_json TEXT NOT NULL,
    candidate_branch_ids_json TEXT NOT NULL,
    matched_evidence_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    requires_review INTEGER NOT NULL CHECK (requires_review IN (0, 1)),
    resolution_reason TEXT NOT NULL CHECK (length(trim(resolution_reason)) > 0),
    resolver_version TEXT NOT NULL CHECK (length(trim(resolver_version)) > 0),
    observed_at TEXT NOT NULL CHECK (length(trim(observed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    CHECK (
        (classification IN ('AMBIGUOUS', 'QUARANTINED')
         AND company_id IS NULL AND branch_id IS NULL
         AND resolution_action = 'NONE' AND requires_review = 1)
        OR
        (classification NOT IN ('AMBIGUOUS', 'QUARANTINED')
         AND company_id IS NOT NULL)
    ),
    CHECK (classification != 'NEW' OR resolution_action = 'CREATE_COMPANY'),
    CHECK (branch_id IS NULL OR company_id IS NOT NULL),
    UNIQUE (source_system, source_record_key, payload_hash)
);

CREATE INDEX idx_discovery_observations_run_classification
    ON discovery_observations(run_id, classification);
CREATE INDEX idx_discovery_observations_company
    ON discovery_observations(company_id);
CREATE INDEX idx_discovery_observations_branch
    ON discovery_observations(branch_id);

CREATE TABLE resolution_reviews (
    review_id TEXT PRIMARY KEY CHECK (length(trim(review_id)) > 0),
    observation_id TEXT NOT NULL
        REFERENCES discovery_observations(observation_id) ON DELETE RESTRICT,
    previous_classification TEXT NOT NULL CHECK (previous_classification IN (
        'NEW', 'KNOWN', 'UPDATED', 'LEGACY_UNKNOWN',
        'AMBIGUOUS', 'QUARANTINED'
    )),
    decided_classification TEXT NOT NULL CHECK (decided_classification IN (
        'NEW', 'KNOWN', 'UPDATED', 'LEGACY_UNKNOWN',
        'AMBIGUOUS', 'QUARANTINED'
    )),
    company_id TEXT REFERENCES companies(company_id) ON DELETE RESTRICT,
    branch_id TEXT REFERENCES branches(branch_id) ON DELETE RESTRICT,
    reviewer TEXT NOT NULL CHECK (length(trim(reviewer)) > 0),
    decision_reason TEXT NOT NULL CHECK (length(trim(decision_reason)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    CHECK (branch_id IS NULL OR company_id IS NOT NULL)
);

CREATE INDEX idx_resolution_reviews_observation
    ON resolution_reviews(observation_id);

CREATE TRIGGER branches_discovery_status_immutable
BEFORE UPDATE OF discovery_status ON branches
WHEN NEW.discovery_status IS NOT OLD.discovery_status
BEGIN
    SELECT RAISE(ABORT, 'branches.discovery_status is immutable');
END;

CREATE TRIGGER branch_identities_first_seen_immutable
BEFORE UPDATE OF first_seen_at ON branch_identities
WHEN NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'branch_identities.first_seen_at is immutable');
END;
"""

MIGRATION_4 = """
CREATE TABLE discovery_run_decisions (
    decision_id TEXT PRIMARY KEY
        CHECK (length(trim(decision_id)) > 0),
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    observation_id TEXT NOT NULL
        REFERENCES discovery_observations(observation_id) ON DELETE RESTRICT,
    classification TEXT NOT NULL CHECK (classification IN (
        'NEW', 'KNOWN', 'UPDATED', 'LEGACY_UNKNOWN',
        'AMBIGUOUS', 'QUARANTINED'
    )),
    resolution_action TEXT NOT NULL CHECK (resolution_action IN (
        'CREATE_COMPANY', 'CREATE_BRANCH', 'UPDATE_ENTITY',
        'ADD_PLACE_ALIAS', 'MATCH_ONLY', 'NONE'
    )),
    company_id TEXT REFERENCES companies(company_id) ON DELETE RESTRICT,
    branch_id TEXT REFERENCES branches(branch_id) ON DELETE RESTRICT,
    candidate_company_ids_json TEXT NOT NULL,
    candidate_branch_ids_json TEXT NOT NULL,
    matched_evidence_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    requires_review INTEGER NOT NULL CHECK (requires_review IN (0, 1)),
    resolution_reason TEXT NOT NULL CHECK (length(trim(resolution_reason)) > 0),
    resolver_version TEXT NOT NULL CHECK (length(trim(resolver_version)) > 0),
    observed_at TEXT NOT NULL CHECK (length(trim(observed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    CHECK (
        (classification IN ('AMBIGUOUS', 'QUARANTINED')
         AND company_id IS NULL AND branch_id IS NULL
         AND resolution_action = 'NONE' AND requires_review = 1)
        OR
        (classification NOT IN ('AMBIGUOUS', 'QUARANTINED')
         AND company_id IS NOT NULL)
    ),
    CHECK (classification != 'NEW' OR resolution_action = 'CREATE_COMPANY'),
    CHECK (branch_id IS NULL OR company_id IS NOT NULL),
    UNIQUE (run_id, observation_id)
);

CREATE INDEX idx_discovery_run_decisions_run_classification
    ON discovery_run_decisions(run_id, classification);
CREATE INDEX idx_discovery_run_decisions_company
    ON discovery_run_decisions(company_id);
CREATE INDEX idx_discovery_run_decisions_branch
    ON discovery_run_decisions(branch_id);
"""

MIGRATION_5 = """
CREATE TABLE qualification_assessments (
    assessment_id TEXT PRIMARY KEY
        CHECK (length(trim(assessment_id)) > 0),
    decision_id TEXT NOT NULL
        REFERENCES discovery_run_decisions(decision_id) ON DELETE CASCADE,
    company_id TEXT NOT NULL
        REFERENCES companies(company_id) ON DELETE RESTRICT,
    policy_version TEXT NOT NULL
        CHECK (length(trim(policy_version)) > 0),
    evidence_hash TEXT NOT NULL CHECK (length(evidence_hash) = 64),
    evidence_json TEXT NOT NULL CHECK (length(trim(evidence_json)) > 0),
    employment_relevance TEXT NOT NULL CHECK (employment_relevance IN (
        'TARGET', 'POSSIBLE', 'NOISE', 'UNKNOWN'
    )),
    mission_relevance TEXT NOT NULL CHECK (mission_relevance IN (
        'TARGET', 'POSSIBLE', 'NOISE', 'UNKNOWN'
    )),
    employment_eligibility TEXT NOT NULL CHECK (employment_eligibility IN (
        'ELIGIBLE', 'REVIEW', 'EXCLUDED'
    )),
    mission_eligibility TEXT NOT NULL CHECK (mission_eligibility IN (
        'ELIGIBLE', 'REVIEW', 'EXCLUDED'
    )),
    employment_reasons_json TEXT NOT NULL
        CHECK (length(trim(employment_reasons_json)) > 0),
    mission_reasons_json TEXT NOT NULL
        CHECK (length(trim(mission_reasons_json)) > 0),
    assessed_at TEXT NOT NULL CHECK (length(trim(assessed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    UNIQUE (decision_id, policy_version)
);

CREATE INDEX idx_qualification_assessments_company
    ON qualification_assessments(company_id);
CREATE INDEX idx_qualification_assessments_employment
    ON qualification_assessments(employment_eligibility, company_id);
CREATE INDEX idx_qualification_assessments_mission
    ON qualification_assessments(mission_eligibility, company_id);
"""

MIGRATION_6 = """
CREATE TABLE discovery_runs_v6 (
    run_id TEXT PRIMARY KEY
        CHECK (length(trim(run_id)) > 0),
    run_type TEXT NOT NULL
        CHECK (run_type IN ('SCRAPE', 'LEGACY_IMPORT', 'MANUAL')),
    status TEXT NOT NULL CHECK (status IN (
        'RUNNING', 'FINALIZING', 'SUCCESS', 'PARTIAL', 'FAILED', 'INTERRUPTED'
    )),
    started_at TEXT NOT NULL CHECK (length(trim(started_at)) > 0),
    finished_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    new_company_limit INTEGER CHECK (
        new_company_limit IS NULL OR new_company_limit >= 1
    ),
    run_config_hash TEXT CHECK (
        run_config_hash IS NULL OR length(run_config_hash) = 64
    ),
    lease_owner TEXT CHECK (
        lease_owner IS NULL OR length(trim(lease_owner)) > 0
    ),
    lease_expires_at TEXT CHECK (
        lease_expires_at IS NULL OR length(trim(lease_expires_at)) > 0
    ),
    heartbeat_at TEXT CHECK (
        heartbeat_at IS NULL OR length(trim(heartbeat_at)) > 0
    ),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        CHECK (length(trim(updated_at)) > 0),
    CHECK (finished_at IS NULL OR length(trim(finished_at)) > 0),
    CHECK (
        (lease_owner IS NULL AND lease_expires_at IS NULL)
        OR (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
    )
);

INSERT INTO discovery_runs_v6
    (run_id, run_type, status, started_at, finished_at, created_at, updated_at)
SELECT run_id, run_type, status, started_at, finished_at, created_at,
       COALESCE(finished_at, created_at)
  FROM discovery_runs;

DROP TABLE discovery_runs;
ALTER TABLE discovery_runs_v6 RENAME TO discovery_runs;
"""

MIGRATION_7 = """
ALTER TABLE discovery_runs ADD COLUMN max_new_per_query INTEGER
    CHECK (max_new_per_query IS NULL OR max_new_per_query >= 1);

CREATE TABLE discovery_run_queries (
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    query_index INTEGER NOT NULL CHECK (query_index >= 0),
    query_text TEXT NOT NULL CHECK (length(trim(query_text)) > 0),
    committed_new_count INTEGER NOT NULL DEFAULT 0
        CHECK (committed_new_count >= 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    PRIMARY KEY (run_id, query_index)
);

CREATE INDEX idx_discovery_run_queries_run_count
    ON discovery_run_queries(run_id, committed_new_count);
"""

MIGRATION_8 = """
ALTER TABLE discovery_run_queries ADD COLUMN query_status TEXT NOT NULL
    DEFAULT 'PENDING' CHECK (query_status IN (
        'PENDING', 'RUNNING', 'COMPLETED', 'NO_RESULTS',
        'VERIFICATION_ABORTED', 'CONSENT_ABORTED', 'NETWORK_INTERRUPTED',
        'SEARCH_TIMEOUT', 'FAILED', 'INTERRUPTED'
    ));
ALTER TABLE discovery_run_queries ADD COLUMN attempt_count INTEGER NOT NULL
    DEFAULT 0 CHECK (attempt_count >= 0);
ALTER TABLE discovery_run_queries ADD COLUMN last_started_at TEXT
    CHECK (last_started_at IS NULL OR length(trim(last_started_at)) > 0);
ALTER TABLE discovery_run_queries ADD COLUMN last_finished_at TEXT
    CHECK (last_finished_at IS NULL OR length(trim(last_finished_at)) > 0);

CREATE UNIQUE INDEX idx_discovery_run_decisions_run_decision
    ON discovery_run_decisions(run_id, decision_id);

CREATE TABLE discovery_run_query_decisions (
    run_id TEXT NOT NULL,
    query_index INTEGER NOT NULL,
    decision_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    PRIMARY KEY (run_id, query_index, decision_id),
    FOREIGN KEY (run_id, query_index)
        REFERENCES discovery_run_queries(run_id, query_index) ON DELETE CASCADE,
    FOREIGN KEY (run_id, decision_id)
        REFERENCES discovery_run_decisions(run_id, decision_id) ON DELETE CASCADE
);

CREATE INDEX idx_discovery_run_query_decisions_query
    ON discovery_run_query_decisions(run_id, query_index);

CREATE TABLE discovery_run_query_results (
    run_id TEXT NOT NULL,
    query_index INTEGER NOT NULL,
    result_key TEXT NOT NULL CHECK (length(result_key) = 64),
    detail_inspected INTEGER NOT NULL DEFAULT 0
        CHECK (detail_inspected IN (0, 1)),
    duplicate_observed INTEGER NOT NULL DEFAULT 0
        CHECK (duplicate_observed IN (0, 1)),
    rejected_observed INTEGER NOT NULL DEFAULT 0
        CHECK (rejected_observed IN (0, 1)),
    outcome TEXT CHECK (outcome IS NULL OR outcome IN (
        'NEW', 'KNOWN', 'DUPLICATE', 'UPDATED', 'BRANCH', 'REVIEW',
        'REJECTED', 'GLOBAL_LIMIT', 'QUERY_LIMIT'
    )),
    rejection_reason TEXT,
    first_discovered_at TEXT NOT NULL
        CHECK (length(trim(first_discovered_at)) > 0),
    last_observed_at TEXT NOT NULL
        CHECK (length(trim(last_observed_at)) > 0),
    PRIMARY KEY (run_id, query_index, result_key),
    FOREIGN KEY (run_id, query_index)
        REFERENCES discovery_run_queries(run_id, query_index) ON DELETE CASCADE,
    CHECK (rejection_reason IS NULL OR length(trim(rejection_reason)) > 0)
);

CREATE INDEX idx_discovery_run_query_results_query
    ON discovery_run_query_results(run_id, query_index, detail_inspected, outcome);
"""

MIGRATION_9 = """
CREATE TABLE discovery_run_metadata (
    run_id TEXT PRIMARY KEY
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    source_system TEXT NOT NULL CHECK (length(trim(source_system)) > 0),
    provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
    operation TEXT NOT NULL CHECK (operation IN (
        'COMPANY_DISCOVERY', 'WEBSITE_CONTACT_ENRICHMENT',
        'GOOGLE_EMAIL_FALLBACK'
    )),
    configuration_json TEXT NOT NULL
        CHECK (length(trim(configuration_json)) > 0),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    classifier_version TEXT NOT NULL
        CHECK (length(trim(classifier_version)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0)
);

CREATE TABLE discovery_run_authorizations (
    authorization_event_id TEXT PRIMARY KEY
        CHECK (length(trim(authorization_event_id)) > 0),
    run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL CHECK (event_type IN ('START', 'RESUME', 'RECOVER')),
    authorization_id TEXT NOT NULL CHECK (length(trim(authorization_id)) > 0),
    document_hash TEXT NOT NULL CHECK (length(document_hash) = 64),
    scope_hash TEXT NOT NULL CHECK (length(scope_hash) = 64),
    approval_reference TEXT NOT NULL
        CHECK (length(trim(approval_reference)) > 0),
    policy_reference TEXT NOT NULL CHECK (length(trim(policy_reference)) > 0),
    issued_at TEXT NOT NULL CHECK (length(trim(issued_at)) > 0),
    expires_at TEXT NOT NULL CHECK (length(trim(expires_at)) > 0),
    recorded_at TEXT NOT NULL CHECK (length(trim(recorded_at)) > 0)
);

CREATE INDEX idx_discovery_run_authorizations_run
    ON discovery_run_authorizations(run_id, recorded_at);

CREATE TABLE discovery_result_classifications (
    classification_id TEXT PRIMARY KEY
        CHECK (length(trim(classification_id)) > 0),
    run_id TEXT NOT NULL,
    query_index INTEGER NOT NULL,
    result_key TEXT NOT NULL CHECK (length(result_key) = 64),
    classifier_version TEXT NOT NULL
        CHECK (length(trim(classifier_version)) > 0),
    decision TEXT NOT NULL CHECK (decision IN ('ACCEPT', 'REVIEW', 'REJECT')),
    reason_codes_json TEXT NOT NULL
        CHECK (length(trim(reason_codes_json)) BETWEEN 1 AND 2048),
    evidence_json TEXT NOT NULL
        CHECK (length(trim(evidence_json)) BETWEEN 1 AND 4096),
    evidence_hash TEXT NOT NULL CHECK (length(evidence_hash) = 64),
    classified_at TEXT NOT NULL CHECK (length(trim(classified_at)) > 0),
    FOREIGN KEY (run_id, query_index, result_key)
        REFERENCES discovery_run_query_results(run_id, query_index, result_key)
        ON DELETE CASCADE,
    UNIQUE (run_id, query_index, result_key, classifier_version)
);

CREATE INDEX idx_discovery_result_classifications_query
    ON discovery_result_classifications(run_id, query_index, decision);

CREATE TRIGGER discovery_run_metadata_immutable_update
BEFORE UPDATE ON discovery_run_metadata
BEGIN
    SELECT RAISE(ABORT, 'discovery_run_metadata is immutable');
END;

CREATE TRIGGER discovery_run_metadata_immutable_delete
BEFORE DELETE ON discovery_run_metadata
BEGIN
    SELECT RAISE(ABORT, 'discovery_run_metadata is immutable');
END;

CREATE TRIGGER discovery_run_authorizations_append_only_update
BEFORE UPDATE ON discovery_run_authorizations
BEGIN
    SELECT RAISE(ABORT, 'discovery_run_authorizations is append-only');
END;

CREATE TRIGGER discovery_run_authorizations_append_only_delete
BEFORE DELETE ON discovery_run_authorizations
BEGIN
    SELECT RAISE(ABORT, 'discovery_run_authorizations is append-only');
END;

CREATE TRIGGER discovery_result_classifications_immutable_update
BEFORE UPDATE ON discovery_result_classifications
BEGIN
    SELECT RAISE(ABORT, 'discovery_result_classifications is immutable');
END;

CREATE TRIGGER discovery_result_classifications_immutable_delete
BEFORE DELETE ON discovery_result_classifications
BEGIN
    SELECT RAISE(ABORT, 'discovery_result_classifications is immutable');
END;
"""

MIGRATION_10 = """
CREATE TABLE contact_enrichment_runs (
    enrichment_run_id TEXT PRIMARY KEY
        CHECK (length(trim(enrichment_run_id)) > 0),
    source_discovery_run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
    operation TEXT NOT NULL CHECK (operation IN (
        'WEBSITE_CONTACT_ENRICHMENT', 'GOOGLE_EMAIL_FALLBACK'
    )),
    status TEXT NOT NULL CHECK (status IN (
        'RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED', 'INTERRUPTED'
    )),
    configuration_json TEXT NOT NULL
        CHECK (length(trim(configuration_json)) BETWEEN 2 AND 8192),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    input_cohort_digest TEXT NOT NULL CHECK (length(input_cohort_digest) = 64),
    authorization_id TEXT NOT NULL CHECK (length(trim(authorization_id)) > 0),
    authorization_document_hash TEXT NOT NULL
        CHECK (length(authorization_document_hash) = 64),
    authorization_scope_hash TEXT NOT NULL
        CHECK (length(authorization_scope_hash) = 64),
    approval_reference TEXT NOT NULL CHECK (length(trim(approval_reference)) > 0),
    policy_reference TEXT NOT NULL CHECK (length(trim(policy_reference)) > 0),
    authorization_issued_at TEXT NOT NULL
        CHECK (length(trim(authorization_issued_at)) > 0),
    authorization_expires_at TEXT NOT NULL
        CHECK (length(trim(authorization_expires_at)) > 0),
    started_at TEXT NOT NULL CHECK (length(trim(started_at)) > 0),
    finished_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (finished_at IS NULL OR length(trim(finished_at)) > 0),
    CHECK (
        (status = 'RUNNING' AND finished_at IS NULL)
        OR (status != 'RUNNING' AND finished_at IS NOT NULL)
    )
);

CREATE INDEX idx_contact_enrichment_runs_source
    ON contact_enrichment_runs(source_discovery_run_id, operation, status);

CREATE TABLE contact_observations (
    observation_id TEXT PRIMARY KEY
        CHECK (length(trim(observation_id)) > 0),
    enrichment_run_id TEXT NOT NULL
        REFERENCES contact_enrichment_runs(enrichment_run_id) ON DELETE RESTRICT,
    source_discovery_run_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN (
        'DIRECT_WEBSITE', 'GOOGLE_EMAIL_FALLBACK'
    )),
    source_url TEXT NOT NULL CHECK (length(trim(source_url)) BETWEEN 1 AND 2048),
    source_domain TEXT NOT NULL CHECK (length(trim(source_domain)) BETWEEN 1 AND 253),
    normalized_contact_value TEXT NOT NULL
        CHECK (length(trim(normalized_contact_value)) BETWEEN 3 AND 320),
    classification TEXT NOT NULL
        CHECK (classification IN ('ACCEPT', 'REVIEW', 'REJECT')),
    reason_codes_json TEXT NOT NULL
        CHECK (length(trim(reason_codes_json)) BETWEEN 2 AND 2048),
    evidence_hash TEXT NOT NULL CHECK (length(evidence_hash) = 64),
    observed_at TEXT NOT NULL CHECK (length(trim(observed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    FOREIGN KEY (source_discovery_run_id, company_id)
        REFERENCES run_companies(run_id, company_id) ON DELETE RESTRICT,
    UNIQUE (
        enrichment_run_id, company_id, method, source_url,
        normalized_contact_value
    )
);

CREATE INDEX idx_contact_observations_company
    ON contact_observations(company_id, classification, observed_at);
CREATE INDEX idx_contact_observations_run
    ON contact_observations(enrichment_run_id, classification, observed_at);

CREATE TRIGGER contact_enrichment_runs_identity_immutable
BEFORE UPDATE ON contact_enrichment_runs
WHEN NEW.enrichment_run_id IS NOT OLD.enrichment_run_id
  OR NEW.source_discovery_run_id IS NOT OLD.source_discovery_run_id
  OR NEW.provider IS NOT OLD.provider
  OR NEW.operation IS NOT OLD.operation
  OR NEW.configuration_json IS NOT OLD.configuration_json
  OR NEW.configuration_hash IS NOT OLD.configuration_hash
  OR NEW.input_cohort_digest IS NOT OLD.input_cohort_digest
  OR NEW.authorization_id IS NOT OLD.authorization_id
  OR NEW.authorization_document_hash IS NOT OLD.authorization_document_hash
  OR NEW.authorization_scope_hash IS NOT OLD.authorization_scope_hash
  OR NEW.approval_reference IS NOT OLD.approval_reference
  OR NEW.policy_reference IS NOT OLD.policy_reference
  OR NEW.authorization_issued_at IS NOT OLD.authorization_issued_at
  OR NEW.authorization_expires_at IS NOT OLD.authorization_expires_at
  OR NEW.started_at IS NOT OLD.started_at
  OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'contact_enrichment_runs provenance is immutable');
END;

CREATE TRIGGER contact_enrichment_runs_no_delete
BEFORE DELETE ON contact_enrichment_runs
BEGIN
    SELECT RAISE(ABORT, 'contact_enrichment_runs are audit evidence');
END;

CREATE TRIGGER contact_observations_validate_run
BEFORE INSERT ON contact_observations
WHEN NOT EXISTS (
        SELECT 1 FROM contact_enrichment_runs AS enrichment
         WHERE enrichment.enrichment_run_id = NEW.enrichment_run_id
           AND enrichment.source_discovery_run_id = NEW.source_discovery_run_id
           AND enrichment.status = 'RUNNING'
           AND (
                (enrichment.operation = 'WEBSITE_CONTACT_ENRICHMENT'
                 AND NEW.method = 'DIRECT_WEBSITE')
                OR
                (enrichment.operation = 'GOOGLE_EMAIL_FALLBACK'
                 AND NEW.method = 'GOOGLE_EMAIL_FALLBACK')
           )
    )
BEGIN
    SELECT RAISE(ABORT, 'contact observation does not match active enrichment run');
END;

CREATE TRIGGER contact_observations_immutable_update
BEFORE UPDATE ON contact_observations
BEGIN
    SELECT RAISE(ABORT, 'contact_observations are append-only');
END;

CREATE TRIGGER contact_observations_immutable_delete
BEFORE DELETE ON contact_observations
BEGIN
    SELECT RAISE(ABORT, 'contact_observations are append-only');
END;
"""

MIGRATION_11 = """
CREATE TABLE website_verification_runs (
    verification_run_id TEXT PRIMARY KEY
        CHECK (length(trim(verification_run_id)) > 0),
    source_discovery_run_id TEXT NOT NULL
        REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    provider TEXT NOT NULL CHECK (provider = 'OFFICIAL_WEBSITE'),
    operation TEXT NOT NULL CHECK (operation = 'WEBSITE_VERIFICATION'),
    status TEXT NOT NULL CHECK (status IN (
        'RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED', 'INTERRUPTED'
    )),
    configuration_json TEXT NOT NULL
        CHECK (length(trim(configuration_json)) BETWEEN 2 AND 8192),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    input_cohort_digest TEXT NOT NULL CHECK (length(input_cohort_digest) = 64),
    maximum_candidates INTEGER NOT NULL CHECK (maximum_candidates >= 1),
    evidence_version TEXT NOT NULL CHECK (length(trim(evidence_version)) > 0),
    classifier_version TEXT NOT NULL CHECK (length(trim(classifier_version)) > 0),
    authorization_id TEXT NOT NULL CHECK (length(trim(authorization_id)) > 0),
    authorization_document_hash TEXT NOT NULL
        CHECK (length(authorization_document_hash) = 64),
    authorization_scope_hash TEXT NOT NULL
        CHECK (length(authorization_scope_hash) = 64),
    approval_reference TEXT NOT NULL CHECK (length(trim(approval_reference)) > 0),
    policy_reference TEXT NOT NULL CHECK (length(trim(policy_reference)) > 0),
    authorization_issued_at TEXT NOT NULL
        CHECK (length(trim(authorization_issued_at)) > 0),
    authorization_expires_at TEXT NOT NULL
        CHECK (length(trim(authorization_expires_at)) > 0),
    started_at TEXT NOT NULL CHECK (length(trim(started_at)) > 0),
    finished_at TEXT,
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0),
    CHECK (finished_at IS NULL OR length(trim(finished_at)) > 0),
    CHECK (
        (status = 'RUNNING' AND finished_at IS NULL)
        OR (status != 'RUNNING' AND finished_at IS NOT NULL)
    )
);

CREATE INDEX idx_website_verification_runs_source
    ON website_verification_runs(source_discovery_run_id, status);

CREATE TABLE website_verification_candidates (
    verification_run_id TEXT NOT NULL
        REFERENCES website_verification_runs(verification_run_id) ON DELETE RESTRICT,
    source_discovery_run_id TEXT NOT NULL,
    query_index INTEGER NOT NULL CHECK (query_index >= 0),
    result_key TEXT NOT NULL CHECK (length(result_key) = 64),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    PRIMARY KEY (verification_run_id, query_index, result_key),
    FOREIGN KEY (source_discovery_run_id, query_index, result_key)
        REFERENCES discovery_run_query_results(run_id, query_index, result_key)
        ON DELETE RESTRICT
);

CREATE TABLE website_verification_observations (
    observation_id TEXT PRIMARY KEY CHECK (length(trim(observation_id)) > 0),
    verification_run_id TEXT NOT NULL,
    source_discovery_run_id TEXT NOT NULL,
    query_index INTEGER NOT NULL CHECK (query_index >= 0),
    result_key TEXT NOT NULL CHECK (length(result_key) = 64),
    source_url TEXT NOT NULL CHECK (length(trim(source_url)) BETWEEN 1 AND 1200),
    normalized_domain TEXT NOT NULL
        CHECK (length(trim(normalized_domain)) BETWEEN 1 AND 253),
    evidence_version TEXT NOT NULL CHECK (length(trim(evidence_version)) > 0),
    classifier_version TEXT NOT NULL CHECK (length(trim(classifier_version)) > 0),
    decision TEXT NOT NULL CHECK (decision IN ('ACCEPT', 'REVIEW', 'REJECT')),
    reason_codes_json TEXT NOT NULL
        CHECK (length(trim(reason_codes_json)) BETWEEN 2 AND 2048),
    evidence_json TEXT NOT NULL
        CHECK (length(trim(evidence_json)) BETWEEN 2 AND 262144),
    evidence_hash TEXT NOT NULL CHECK (length(evidence_hash) = 64),
    observation_hash TEXT NOT NULL CHECK (length(observation_hash) = 64),
    observed_at TEXT NOT NULL CHECK (length(trim(observed_at)) > 0),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    FOREIGN KEY (verification_run_id, query_index, result_key)
        REFERENCES website_verification_candidates(
            verification_run_id, query_index, result_key
        ) ON DELETE RESTRICT,
    UNIQUE (verification_run_id, query_index, result_key)
);

CREATE TRIGGER website_verification_candidates_validate_run
BEFORE INSERT ON website_verification_candidates
WHEN NOT EXISTS (
    SELECT 1 FROM website_verification_runs AS verification
     WHERE verification.verification_run_id = NEW.verification_run_id
       AND verification.source_discovery_run_id = NEW.source_discovery_run_id
       AND verification.status = 'RUNNING'
)
BEGIN
    SELECT RAISE(ABORT, 'website verification candidate does not match active run');
END;

CREATE INDEX idx_website_verification_observations_source
    ON website_verification_observations(
        source_discovery_run_id, query_index, decision
    );

CREATE TRIGGER website_verification_runs_provenance_immutable
BEFORE UPDATE ON website_verification_runs
WHEN NEW.verification_run_id IS NOT OLD.verification_run_id
  OR NEW.source_discovery_run_id IS NOT OLD.source_discovery_run_id
  OR NEW.provider IS NOT OLD.provider
  OR NEW.operation IS NOT OLD.operation
  OR NEW.configuration_json IS NOT OLD.configuration_json
  OR NEW.configuration_hash IS NOT OLD.configuration_hash
  OR NEW.input_cohort_digest IS NOT OLD.input_cohort_digest
  OR NEW.maximum_candidates IS NOT OLD.maximum_candidates
  OR NEW.evidence_version IS NOT OLD.evidence_version
  OR NEW.classifier_version IS NOT OLD.classifier_version
  OR NEW.authorization_id IS NOT OLD.authorization_id
  OR NEW.authorization_document_hash IS NOT OLD.authorization_document_hash
  OR NEW.authorization_scope_hash IS NOT OLD.authorization_scope_hash
  OR NEW.approval_reference IS NOT OLD.approval_reference
  OR NEW.policy_reference IS NOT OLD.policy_reference
  OR NEW.authorization_issued_at IS NOT OLD.authorization_issued_at
  OR NEW.authorization_expires_at IS NOT OLD.authorization_expires_at
  OR NEW.started_at IS NOT OLD.started_at
  OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'website_verification_runs provenance is immutable');
END;

CREATE TRIGGER website_verification_runs_no_delete
BEFORE DELETE ON website_verification_runs
BEGIN
    SELECT RAISE(ABORT, 'website_verification_runs are audit evidence');
END;

CREATE TRIGGER website_verification_candidates_immutable_update
BEFORE UPDATE ON website_verification_candidates
BEGIN
    SELECT RAISE(ABORT, 'website_verification_candidates are immutable');
END;

CREATE TRIGGER website_verification_candidates_immutable_delete
BEFORE DELETE ON website_verification_candidates
BEGIN
    SELECT RAISE(ABORT, 'website_verification_candidates are immutable');
END;

CREATE TRIGGER website_verification_observations_validate_run
BEFORE INSERT ON website_verification_observations
WHEN NOT EXISTS (
    SELECT 1 FROM website_verification_runs AS verification
     WHERE verification.verification_run_id = NEW.verification_run_id
       AND verification.source_discovery_run_id = NEW.source_discovery_run_id
       AND verification.status = 'RUNNING'
       AND verification.evidence_version = NEW.evidence_version
       AND verification.classifier_version = NEW.classifier_version
)
BEGIN
    SELECT RAISE(ABORT, 'website verification observation does not match active run');
END;

CREATE TRIGGER website_verification_observations_immutable_update
BEFORE UPDATE ON website_verification_observations
BEGIN
    SELECT RAISE(ABORT, 'website_verification_observations are append-only');
END;

CREATE TRIGGER website_verification_observations_immutable_delete
BEFORE DELETE ON website_verification_observations
BEGIN
    SELECT RAISE(ABORT, 'website_verification_observations are append-only');
END;
"""

MIGRATIONS = (
    (1, MIGRATION_1),
    (2, MIGRATION_2),
    (3, MIGRATION_3),
    (4, MIGRATION_4),
    (5, MIGRATION_5),
    (6, MIGRATION_6),
    (7, MIGRATION_7),
    (8, MIGRATION_8),
    (9, MIGRATION_9),
    (10, MIGRATION_10),
    (11, MIGRATION_11),
)
