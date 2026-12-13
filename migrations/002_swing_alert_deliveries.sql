-- Add safe same-bar ambiguity classification and per-recipient delivery tracking.
ALTER TABLE public.swing_alert_outbox
    DROP CONSTRAINT IF EXISTS swing_alert_outbox_event_type_check;
ALTER TABLE public.swing_alert_outbox
    ADD CONSTRAINT swing_alert_outbox_event_type_check
    CHECK (event_type IN ('TARGET','STOP','AMBIGUOUS'));

-- At most one terminal closeout event for a recommendation.
CREATE UNIQUE INDEX IF NOT EXISTS uq_swing_alert_outbox_recommendation_terminal
    ON public.swing_alert_outbox (recommendation_id);

-- Delivery is tracked independently for every Telegram recipient.
CREATE TABLE IF NOT EXISTS public.swing_alert_deliveries (
    event_key TEXT NOT NULL REFERENCES public.swing_alert_outbox(event_key) ON DELETE CASCADE,
    chat_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING','SENDING','SENT','UNKNOWN','FAILED')),
    telegram_message_id TEXT,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    send_started_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    PRIMARY KEY (event_key, chat_id)
);
CREATE INDEX IF NOT EXISTS idx_swing_alert_deliveries_pending
    ON public.swing_alert_deliveries (created_at)
    WHERE state='PENDING';

-- Durable per-recommendation scan watermark. The scanner replays one-bar overlap
-- so a delayed provider candle is not silently skipped; outbox uniqueness deduplicates hits.
CREATE TABLE IF NOT EXISTS public.swing_closeout_scan_state (
    recommendation_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    last_bar_close_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
