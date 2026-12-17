BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $preflight$
BEGIN
  IF current_database() <> 'trendhot_v3_dev' THEN
    RAISE EXCEPTION 'Wrong database: %', current_database();
  END IF;
  IF to_regnamespace('trendhot_v3') IS NULL THEN
    RAISE EXCEPTION 'Missing schema: trendhot_v3';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trendhot_v3_app') THEN
    RAISE EXCEPTION 'Missing role: trendhot_v3_app';
  END IF;
END;
$preflight$;

CREATE TABLE trendhot_v3.telegram_poll_state (
  bot_key text PRIMARY KEY CHECK (length(bot_key) BETWEEN 1 AND 80),
  enabled boolean NOT NULL DEFAULT false,
  next_offset bigint NOT NULL DEFAULT 0 CHECK (next_offset >= 0),
  poll_owner text,
  poll_lease_until timestamptz,
  last_polled_at timestamptz,
  last_error text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((poll_owner IS NULL) = (poll_lease_until IS NULL))
);

CREATE TABLE trendhot_v3.telegram_updates (
  bot_key text NOT NULL
    REFERENCES trendhot_v3.telegram_poll_state(bot_key),
  update_id bigint NOT NULL CHECK (update_id >= 0),
  update_type text NOT NULL
    CHECK (update_type IN ('callback_query', 'message', 'other')),
  payload jsonb NOT NULL,
  state text NOT NULL DEFAULT 'received'
    CHECK (state IN (
      'received', 'processing', 'succeeded',
      'ignored', 'failed', 'needs_review'
    )),
  claim_owner text,
  claimed_at timestamptz,
  lease_until timestamptz,
  attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  received_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  processed_at timestamptz,
  error_message text,
  PRIMARY KEY (bot_key, update_id),
  CHECK (jsonb_typeof(payload) = 'object'),
  CHECK (
    payload ? 'update_id'
    AND payload->'update_id' = to_jsonb(update_id)
  ),
  CHECK (
    state <> 'processing'
    OR (
      claim_owner IS NOT NULL
      AND claimed_at IS NOT NULL
      AND lease_until IS NOT NULL
    )
  )
);

CREATE INDEX telegram_updates_queue_idx
  ON trendhot_v3.telegram_updates (bot_key, state, update_id);

CREATE INDEX telegram_updates_processing_lease_idx
  ON trendhot_v3.telegram_updates (bot_key, lease_until)
  WHERE state = 'processing';

COMMENT ON TABLE trendhot_v3.telegram_poll_state
  IS 'TRENDHOT_TELEGRAM_INBOX_V1';
COMMENT ON TABLE trendhot_v3.telegram_updates
  IS 'TRENDHOT_TELEGRAM_INBOX_V1';

GRANT USAGE ON SCHEMA trendhot_v3 TO trendhot_v3_app;
GRANT SELECT, INSERT, UPDATE
  ON trendhot_v3.telegram_poll_state, trendhot_v3.telegram_updates
  TO trendhot_v3_app;

INSERT INTO trendhot_v3.telegram_poll_state (bot_key, enabled)
VALUES ('trendhot_main', false);

COMMIT;

SELECT
  'STEP4_TABLES_READY' AS result,
  to_regclass('trendhot_v3.telegram_poll_state') IS NOT NULL
    AS poll_state_exists,
  to_regclass('trendhot_v3.telegram_updates') IS NOT NULL
    AS updates_exists,
  has_table_privilege(
    'trendhot_v3_app', 'trendhot_v3.telegram_updates', 'SELECT'
  ) AS app_can_read,
  has_table_privilege(
    'trendhot_v3_app', 'trendhot_v3.telegram_updates', 'INSERT'
  ) AS app_can_insert,
  has_table_privilege(
    'trendhot_v3_app', 'trendhot_v3.telegram_updates', 'UPDATE'
  ) AS app_can_update;

