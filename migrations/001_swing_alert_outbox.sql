-- Isolated Swing V10 alert outbox. Apply only to the dedicated test branch first.
CREATE TABLE IF NOT EXISTS public.swing_alert_outbox (
    event_key TEXT PRIMARY KEY,
    recommendation_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('TARGET','STOP')),
    bar_open_at TIMESTAMPTZ NOT NULL,
    bar_close_at TIMESTAMPTZ NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING','SENDING','SENT','UNKNOWN','FAILED')),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    telegram_message_id TEXT,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    send_started_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    CHECK (bar_close_at > bar_open_at)
);
CREATE INDEX IF NOT EXISTS idx_swing_alert_outbox_pending
    ON public.swing_alert_outbox (created_at)
    WHERE state='PENDING';
CREATE INDEX IF NOT EXISTS idx_swing_alert_outbox_recommendation
    ON public.swing_alert_outbox (recommendation_id, bar_close_at);
