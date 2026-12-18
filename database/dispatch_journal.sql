-- ============================================================
-- dispatch_journal.sql - 디스패치 저널 테이블 마이그레이션
--
-- [개요]
-- 기사 발행(dispatch) 이력을 기록하는 저널 테이블.
-- 어떤 기사가 언제, 어떤 워크플로우를 통해 발행되었는지 추적합니다.
--
-- [용도]
-- - 중복 발행 방지 (동일 뉴스 재처리 차단)
-- - 발행 이력 조회 및 통계
-- - 워크플로우 간 상태 공유 (A↔B↔M)
--
-- [안전장치]
-- - Additive migration: 기존 테이블/데이터 삭제 없음
-- - 사전 검증: 데이터베이스, 기존 테이블, 역할(role) 확인
-- - lock_timeout / statement_timeout 설정
-- ============================================================
-- Additive migration only. Run as trendhot_admin in trendhot_v3_dev.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
DO $preflight$
BEGIN
 IF current_database()<>'trendhot_v3_dev' THEN RAISE EXCEPTION 'WRONG_DATABASE'; END IF;
 IF to_regclass('trendhot_v3.telegram_updates') IS NULL OR to_regclass('public.pending_approvals') IS NULL THEN
  RAISE EXCEPTION 'EXISTING_APPROVAL_OR_INBOX_TABLE_MISSING'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='trendhot_v3_app') THEN RAISE EXCEPTION 'APP_ROLE_MISSING'; END IF;
 IF to_regclass('trendhot_v3.dispatch_jobs') IS NOT NULL OR to_regclass('trendhot_v3.dispatch_steps') IS NOT NULL THEN
  RAISE EXCEPTION 'DISPATCH_TABLE_ALREADY_EXISTS_DO_NOT_OVERWRITE'; END IF;
END;
$preflight$;
CREATE TABLE trendhot_v3.dispatch_jobs(
 job_key text PRIMARY KEY,
 kr_post_id bigint NOT NULL CHECK(kr_post_id>0),
 en_post_id bigint NOT NULL CHECK(en_post_id>0 AND en_post_id<>kr_post_id),
 bot_key text NOT NULL, update_id bigint NOT NULL,
 owner text NOT NULL CHECK(length(owner)>0),
 state text NOT NULL DEFAULT 'processing' CHECK(state IN('processing','succeeded','needs_review')),
 lease_until timestamptz NOT NULL,
 approved_snapshot jsonb,
 sns_payload jsonb,
 buffer1_not_before timestamptz,
 last_error text,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(kr_post_id,en_post_id),
 FOREIGN KEY(bot_key,update_id) REFERENCES trendhot_v3.telegram_updates(bot_key,update_id),
 CHECK(job_key=kr_post_id::text||':'||en_post_id::text),
 CHECK(approved_snapshot IS NULL OR jsonb_typeof(approved_snapshot)='object'),
 CHECK(sns_payload IS NULL OR jsonb_typeof(sns_payload)='object')
);
CREATE TABLE trendhot_v3.dispatch_steps(
 job_key text NOT NULL REFERENCES trendhot_v3.dispatch_jobs(job_key),
 step_key text NOT NULL CHECK(step_key IN('wp_kr','wp_en','buffer2_bluesky','buffer2_facebook','buffer1_x','buffer1_threads','buffer1_instagram')),
 state text NOT NULL DEFAULT 'sending' CHECK(state IN('sending','confirmed','needs_review')),
 owner text NOT NULL,
 request_payload jsonb NOT NULL,
 response_summary jsonb,
 external_id text,
 last_error text,
 attempted_at timestamptz NOT NULL DEFAULT now(),
 confirmed_at timestamptz,
 PRIMARY KEY(job_key,step_key),
 CHECK(jsonb_typeof(request_payload)='object'),
 CHECK(state<>'confirmed' OR external_id IS NOT NULL)
);
CREATE INDEX dispatch_jobs_review_idx ON trendhot_v3.dispatch_jobs(state,lease_until);
COMMENT ON TABLE trendhot_v3.dispatch_jobs IS 'TRENDHOT_DISPATCH_JOURNAL_V1';
COMMENT ON TABLE trendhot_v3.dispatch_steps IS 'TRENDHOT_DISPATCH_JOURNAL_V1';
GRANT USAGE ON SCHEMA trendhot_v3 TO trendhot_v3_app;
GRANT SELECT,INSERT,UPDATE ON trendhot_v3.dispatch_jobs,trendhot_v3.dispatch_steps TO trendhot_v3_app;
COMMIT;
SELECT 'DISPATCH_JOURNAL_READY' AS result,
 current_database() AS database_name,
 (has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_jobs','SELECT') AND
  has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_jobs','INSERT') AND
  has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_jobs','UPDATE')) AS app_jobs_access,
 (has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_steps','SELECT') AND
  has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_steps','INSERT') AND
  has_table_privilege('trendhot_v3_app','trendhot_v3.dispatch_steps','UPDATE')) AS app_steps_access,
 (SELECT enabled FROM trendhot_v3.telegram_poll_state WHERE bot_key='trendhot_main') AS polling_enabled;
