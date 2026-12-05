-- Explicit migration for Intraday only. Not applied automatically.
CREATE TABLE IF NOT EXISTS intraday_jobs (
 id UUID PRIMARY KEY, reference_code TEXT NOT NULL UNIQUE, job_type TEXT NOT NULL,
 status TEXT NOT NULL CHECK (status IN ('queued','running','retry','succeeded','failed','cancelled')),
 payload JSONB NOT NULL, result JSONB, error TEXT, idempotency_key TEXT UNIQUE,
 priority INTEGER NOT NULL DEFAULT 0, progress_current INTEGER NOT NULL DEFAULT 0 CHECK (progress_current >= 0),
 progress_total INTEGER CHECK (progress_total IS NULL OR progress_total >= 0), progress_message TEXT,
 attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0), max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
 available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), lease_owner TEXT, lease_token UUID, lease_expires_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), completed_at TIMESTAMPTZ,
 CHECK (progress_total IS NULL OR progress_current <= progress_total)
);
CREATE INDEX IF NOT EXISTS intraday_jobs_claim_idx ON intraday_jobs (priority DESC, available_at, created_at) WHERE status IN ('queued','retry','running');
CREATE TABLE IF NOT EXISTS intraday_job_events (
 id BIGSERIAL PRIMARY KEY, job_id UUID NOT NULL REFERENCES intraday_jobs(id) ON DELETE CASCADE,
 event_type TEXT NOT NULL, progress_current INTEGER, progress_total INTEGER, detail TEXT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS intraday_job_events_job_idx ON intraday_job_events (job_id, id);
CREATE TABLE IF NOT EXISTS intraday_notification_outbox (
 id UUID PRIMARY KEY, job_id UUID NOT NULL REFERENCES intraday_jobs(id) ON DELETE CASCADE,
 recipient_id TEXT NOT NULL, notification_kind TEXT NOT NULL, message_text TEXT NOT NULL,
 state TEXT NOT NULL CHECK (state IN ('queued','sending','retry','sent','failed')),
 attempts INTEGER NOT NULL DEFAULT 0, available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 lease_token UUID, lease_expires_at TIMESTAMPTZ, last_error TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 delivered_at TIMESTAMPTZ, UNIQUE (job_id, recipient_id, notification_kind)
);
CREATE INDEX IF NOT EXISTS intraday_notification_outbox_claim_idx ON intraday_notification_outbox (available_at, created_at) WHERE state IN ('queued','retry','sending');
