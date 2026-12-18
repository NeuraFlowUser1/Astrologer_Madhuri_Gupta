-- The room's plug, part 4 of 4: the website's own sign-ins go (contract `docs/room-plug.md` section 6, section 9.7, section 20, section 22; plan
-- section 13 and section 15; the build map's section 4.2 "064"). People sign in at the room, which reaches this website only through the
-- plug (061-063), so this file removes what the website's own sign-ins needed and keeps every record:
--   1. stored human passwords: every company password hash is emptied and its credential disabled, and 059's check is
--      re-made so a credential row holds neither a hash nor a set-up (no credential row is deleted; the company login
--      attempts and 029's recoveries reference them and are sign-in records kept at least a year);
--   2. every old-style session ends: company sessions, provider sessions not made by a lease, the studio's sessions;
--   3. six functions re-made from their running definitions (read with pg_get_functiondef on a target migrated to 063),
--      each with only the named change: the removal pass's two (the dropped tables out, the plug's rows in, removed
--      366 days after they end, contract section 20), the restore barrier (the dropped tables out; it also ends every lease,
--      expires 063's connect links, records the restore's time and shuts the plug), `resource_parent` (the studio's
--      branch out), `company_save_settings` (her sessions still end at her archiving, without 058's accounts) and the
--      message lane's claim (058's code and invitation rows are closed, never sent);
--   4. 058's provider sign-in, 059's two-step sign-in, the company password functions and the studio's Google sign-in
--      are dropped, then their mechanism tables (accounts, codes, invitations, password tries; second steps, recovery
--      codes, pending steps, set-up links). The sign-in records stay (provider_sign_in_events,
--      provider_security_events, company_account_events, company_login_attempts) and leave with the removal pass;
--   5. the company and provider logins keep exactly what the plug, the approval page and the publisher call, and the
--      studio's old staff login reaches nothing (the login and its role stay, so an installation declaring it upgrades);
--   6. two checks, either failing the migration: no function body names a dropped table or function (whole
--      identifiers, with or without the schema; one written exception), and each login reaches exactly its list.
-- Nothing here adds a timer, a schedule or a request-limit scope (the database-cost rule).
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. Stored human passwords (contract section 22).
-- =====================================================================================================
ALTER TABLE appointment_system.company_credentials DROP CONSTRAINT company_credentials_set_up_check;
UPDATE appointment_system.company_credentials SET password_hash=NULL,set_up_required=false,enabled=false,
 password_off_at=coalesce(password_off_at,clock_timestamp()),changed_at=clock_timestamp()
 WHERE password_hash IS NOT NULL OR set_up_required OR enabled;
ALTER TABLE appointment_system.company_credentials ADD CONSTRAINT company_credentials_set_up_check
 CHECK(password_hash IS NULL AND NOT set_up_required);

-- =====================================================================================================
-- 2. Every old-style session ends (a lease's own session row is left to its lease).
-- =====================================================================================================
UPDATE appointment_system.control_company_sessions s SET revoked_at=clock_timestamp()
 WHERE s.revoked_at IS NULL AND NOT EXISTS(SELECT 1 FROM appointment_system.plug_leases l
  WHERE l.ended_at IS NULL AND l.scope='owner' AND l.session_digest=s.token_hash);
UPDATE appointment_system.provider_sessions s SET revoked_at=clock_timestamp(),revoked_reason='removed'
 WHERE s.revoked_at IS NULL AND s.method<>'plug';
UPDATE appointment_system.studio_sessions SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL;

-- =====================================================================================================
-- 3. The re-made functions.
-- =====================================================================================================
-- privacy_trace_rows: from its running definition (060:837 (re-made from 055), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.privacy_trace_rows(p_cutoff timestamp with time zone)
 RETURNS TABLE(target uuid, day date, source text, key text, row_hash text)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 WITH limit_day AS (SELECT (p_cutoff AT TIME ZONE 'UTC')::date AS first_kept),
 rows AS (
  SELECT (e.received_at AT TIME ZONE 'UTC')::date d,'message_delivery_events' s,e.provider_request_id||'|'||e.status k,to_jsonb(e)::text body
   FROM appointment_system.message_delivery_events e
  UNION ALL SELECT (j.created_at AT TIME ZONE 'UTC')::date,'message_jobs',j.id::text,to_jsonb(j)::text
   FROM appointment_system.message_jobs j
   WHERE j.state='not_sent' OR (j.subject IN ('code','account') AND j.state IN ('sent','delivery_unknown','failed','suppressed'))
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'phone_code_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.phone_code_challenges c
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'phone_code_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.phone_code_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'phone_code_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.phone_code_actions a
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.booking_verification_challenges c
   WHERE NOT EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail m WHERE m.challenge_id=c.id AND m.state IN ('pending','processing'))
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.booking_verification_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'booking_verification_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.booking_verification_actions a
  UNION ALL SELECT (i.processed_at AT TIME ZONE 'UTC')::date,'provider_inbox',i.account_id||'|'||i.environment||'|'||i.event_id,to_jsonb(i)::text
   FROM appointment_system.provider_inbox i WHERE i.provider='resend' AND i.processed_at IS NOT NULL
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'provider_sign_in_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.provider_sign_in_events e
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'provider_security_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.provider_security_events e
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'provider_sessions',s.token_digest,to_jsonb(s)::text
   FROM appointment_system.provider_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_account_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.company_account_events e
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'company_security_events',e.attempt_id::text,to_jsonb(e)::text
   FROM appointment_system.company_security_events e
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'company_login_attempts',a.id::text,to_jsonb(a)::text
   FROM appointment_system.company_login_attempts a WHERE a.consumed_at IS NOT NULL OR a.expires_at<p_cutoff
  UNION ALL SELECT (greatest(s.expires_at,coalesce(s.revoked_at,s.expires_at)) AT TIME ZONE 'UTC')::date,'control_company_sessions',s.token_hash,to_jsonb(s)::text
   FROM appointment_system.control_company_sessions s WHERE s.revoked_at IS NOT NULL OR s.expires_at<p_cutoff
  UNION ALL SELECT (e.happened_at AT TIME ZONE 'UTC')::date,'staff_access_events',e.id::text,to_jsonb(e)::text
   FROM appointment_system.staff_access_events e
  UNION ALL SELECT (q.received_at AT TIME ZONE 'UTC')::date,'plug_requests',q.jti_digest,to_jsonb(q)::text
   FROM appointment_system.plug_requests q
  UNION ALL SELECT (coalesce(l.ended_at,least(l.ends_at,l.last_used_at+interval '30 minutes')) AT TIME ZONE 'UTC')::date,'plug_leases',l.id::text,to_jsonb(l)::text
   FROM appointment_system.plug_leases l WHERE l.ended_at IS NOT NULL OR least(l.ends_at,l.last_used_at+interval '30 minutes')<p_cutoff
  UNION ALL SELECT (o.signed_out_at AT TIME ZONE 'UTC')::date,'plug_sign_outs',o.sid,to_jsonb(o)::text
   FROM appointment_system.plug_sign_outs o
 )
 SELECT appointment_system.privacy_day_target('message-traces',r.d),r.d,r.s,r.k,encode(sha256(convert_to(r.body,'UTF8')),'hex')
 FROM rows r,limit_day l WHERE r.d<l.first_kept
$function$;

-- privacy_remove_day: from its running definition (060:902 (re-made from 055), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.privacy_remove_day(p_kind text, p_target uuid, p_cutoff timestamp with time zone)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE chosen record;removed integer:=0;changed integer;day_rows jsonb;
BEGIN
 SELECT coalesce(jsonb_agg(jsonb_build_object('source',g.source,'keys',g.keys)),'[]'::jsonb) INTO day_rows FROM
  (SELECT r.source,array_agg(r.key) keys FROM (SELECT * FROM appointment_system.privacy_change_rows(p_cutoff) WHERE p_kind='change_record'
    UNION ALL SELECT * FROM appointment_system.privacy_trace_rows(p_cutoff) WHERE p_kind='message_traces') r
   WHERE r.target=p_target GROUP BY r.source) g;
 FOR chosen IN SELECT x->>'source' source,ARRAY(SELECT jsonb_array_elements_text(x->'keys')) keys
  FROM jsonb_array_elements(day_rows) x ORDER BY x->>'source' LOOP
  CASE chosen.source
   WHEN 'company_configuration_actions' THEN DELETE FROM appointment_system.company_configuration_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_profile_actions' THEN DELETE FROM appointment_system.provider_profile_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_appointment_actions' THEN DELETE FROM appointment_system.staff_appointment_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'resource_closure_actions' THEN DELETE FROM appointment_system.resource_closure_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'studio_audit' THEN DELETE FROM appointment_system.studio_audit WHERE id::text=ANY(chosen.keys);
   WHEN 'receipt_recoveries' THEN DELETE FROM appointment_system.receipt_recoveries WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'message_packs' THEN DELETE FROM appointment_system.message_packs WHERE revision::text=ANY(chosen.keys);
   WHEN 'message_delivery_events' THEN DELETE FROM appointment_system.message_delivery_events WHERE provider_request_id||'|'||status=ANY(chosen.keys);
   WHEN 'message_jobs' THEN DELETE FROM appointment_system.message_jobs WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_challenges' THEN DELETE FROM appointment_system.phone_code_challenges WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_grants' THEN DELETE FROM appointment_system.phone_code_grants WHERE digest=ANY(chosen.keys);
   WHEN 'phone_code_actions' THEN DELETE FROM appointment_system.phone_code_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_reviews' THEN DELETE FROM appointment_system.staff_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_calendar_actions' THEN DELETE FROM appointment_system.staff_calendar_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'company_sheet_reviews' THEN DELETE FROM appointment_system.company_sheet_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'booking_verification_challenges' THEN PERFORM appointment_system.privacy_remove_email_code(chosen.keys::uuid[]);
   WHEN 'booking_verification_grants' THEN DELETE FROM appointment_system.booking_verification_grants WHERE digest=ANY(chosen.keys);
   WHEN 'booking_verification_actions' THEN DELETE FROM appointment_system.booking_verification_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_inbox' THEN DELETE FROM appointment_system.provider_inbox WHERE provider='resend' AND processed_at IS NOT NULL
    AND account_id||'|'||environment||'|'||event_id=ANY(chosen.keys);
   WHEN 'provider_sign_in_events' THEN DELETE FROM appointment_system.provider_sign_in_events WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_security_events' THEN DELETE FROM appointment_system.provider_security_events WHERE id::text=ANY(chosen.keys);
   WHEN 'provider_sessions' THEN DELETE FROM appointment_system.provider_sessions WHERE token_digest=ANY(chosen.keys);
   WHEN 'company_account_events' THEN DELETE FROM appointment_system.company_account_events WHERE id::text=ANY(chosen.keys);
   WHEN 'company_security_events' THEN DELETE FROM appointment_system.company_security_events WHERE attempt_id::text=ANY(chosen.keys);
   WHEN 'company_login_attempts' THEN DELETE FROM appointment_system.company_login_attempts WHERE id::text=ANY(chosen.keys);
   WHEN 'control_company_sessions' THEN DELETE FROM appointment_system.control_company_sessions WHERE token_hash=ANY(chosen.keys);
   WHEN 'staff_access_events' THEN DELETE FROM appointment_system.staff_access_events WHERE id::text=ANY(chosen.keys);
   WHEN 'plug_requests' THEN DELETE FROM appointment_system.plug_requests WHERE jti_digest=ANY(chosen.keys);
   WHEN 'plug_leases' THEN DELETE FROM appointment_system.plug_leases WHERE id::text=ANY(chosen.keys);
   WHEN 'plug_sign_outs' THEN DELETE FROM appointment_system.plug_sign_outs WHERE sid=ANY(chosen.keys);
  END CASE;
  GET DIAGNOSTICS changed=ROW_COUNT;removed:=removed+changed;
 END LOOP;
 RETURN removed;
END $function$;

-- control_restore_barrier: from its running definition (059:1198, read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.control_restore_barrier(p_operation uuid, p_external jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE previous appointment_system.control_restore_operations%ROWTYPE;current appointment_system.control_product_state%ROWTYPE;
 external_sequence bigint;result jsonb;archived jsonb;instant timestamptz:=clock_timestamp();fy text;copy_as_of timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL OR p_operation='00000000-0000-0000-0000-000000000000'
  OR p_external IS NULL OR jsonb_typeof(p_external) IS DISTINCT FROM 'object'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid recovery state'; END IF;
 IF (SELECT array_agg(n ORDER BY n) FROM jsonb_object_keys(p_external) n) IS DISTINCT FROM
   ARRAY['activation_epoch','enabled','environment','generation_sequence','installation_id','origin','project','restore_generation','revision','version']::text[]
  OR p_external->>'installation_id' IS DISTINCT FROM (SELECT installation_id::text FROM appointment_system.installation WHERE singleton)
  OR p_external->>'project' IS DISTINCT FROM appointment_system.installation_value('project_id')
  OR p_external->>'environment' IS DISTINCT FROM appointment_system.installation_value('environment')
  OR p_external->>'origin' IS DISTINCT FROM appointment_system.installation_value('origin')
  OR p_external->'version' IS DISTINCT FROM '1'::jsonb OR jsonb_typeof(p_external->'enabled') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_external->'generation_sequence') IS DISTINCT FROM 'string'
  OR jsonb_typeof(p_external->'revision') IS DISTINCT FROM 'string'
  OR coalesce(p_external->>'generation_sequence','')!~'^[1-9][0-9]{0,18}$'
  OR coalesce(p_external->>'revision','')!~'^[1-9][0-9]{0,18}$'
  OR coalesce(p_external->>'restore_generation','')!~'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
  OR coalesce(p_external->>'activation_epoch','')!~'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid recovery state'; END IF;
 IF (p_external->>'generation_sequence')::numeric>=9223372036854775807
  OR (p_external->>'revision')::numeric>9223372036854775807
  OR (p_external->>'restore_generation')::uuid='00000000-0000-0000-0000-000000000000'
  OR (p_external->>'activation_epoch')::uuid='00000000-0000-0000-0000-000000000000'
 THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='recovery sequence invalid'; END IF;
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO previous FROM appointment_system.control_restore_operations WHERE id=p_operation;
 IF FOUND THEN
  IF previous.external_snapshot IS DISTINCT FROM p_external OR previous.result_snapshot IS DISTINCT FROM appointment_system.control_snapshot()
  THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='recovery operation changed'; END IF;
  RETURN jsonb_build_object('operation_id',p_operation,'snapshot',previous.result_snapshot,'replayed',true);
 END IF;
 SELECT * INTO current FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='recovery state unavailable'; END IF;
 external_sequence:=(p_external->>'generation_sequence')::bigint;
 IF external_sequence<current.generation_sequence OR
  (external_sequence=current.generation_sequence AND p_external->>'restore_generation' IS DISTINCT FROM current.restore_generation::text)
 THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='external recovery generation is inconsistent'; END IF;
 archived:=appointment_system.control_snapshot();
 UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false,winning_operation=p_operation,
  restore_generation=gen_random_uuid(),generation_sequence=external_sequence+1,revision=1,activation_epoch=gen_random_uuid(),
  updated_at=instant,provenance='restore_reconciliation' WHERE singleton;
 result:=appointment_system.control_snapshot();
 -- 064: every lease ends with its session row and its links (contract section 22), and the plug stays shut until the operator
 -- reopens it; no room session that began before this instant opens a lease or makes a request here again.
 PERFORM appointment_system.plug_end_leases('restore',NULL);
 UPDATE appointment_system.plug_state SET shut=true,shut_at=instant,shut_by='restore',
  shut_reason='Restore reconciliation; check the room before reopening',restored_at=instant,changed_at=instant WHERE singleton;
 UPDATE appointment_system.control_company_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 DELETE FROM appointment_system.control_login_challenges;
 UPDATE appointment_system.company_login_attempts SET consumed_at=instant WHERE consumed_at IS NULL;
 UPDATE appointment_system.studio_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.google_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant,
  encrypted_grant=NULL,result='changed' WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_owner_links SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.google_resource_connect_links SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.google_resource_grants SET refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL;
 UPDATE appointment_system.checkout_contexts SET expires_at=least(expires_at,instant),verification_id=NULL;
 UPDATE appointment_system.booking_verification_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.booking_verification_challenges SET expires_at=least(expires_at,instant),code_ciphertext=NULL,grant_digest=NULL;
 UPDATE appointment_system.booking_verification_mail SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,
  code_ciphertext=NULL,last_error_code='restore_invalidated' WHERE state IN ('pending','processing','retry_wait','delivery_unknown');
 -- 055: no receipt number is issued twice after a restore.
 fy:=appointment_system.receipt_financial_year(instant);
 INSERT INTO appointment_system.receipt_counters(provider_id,financial_year,last_number)
  SELECT provider_id,fy,0 FROM appointment_system.provider_profiles ON CONFLICT DO NOTHING;
 WITH before AS (SELECT provider_id,last_number FROM appointment_system.receipt_counters WHERE financial_year=fy AND last_number<999999 FOR UPDATE),
 raised AS (UPDATE appointment_system.receipt_counters r SET last_number=least(b.last_number+100,999999) FROM before b
  WHERE r.provider_id=b.provider_id AND r.financial_year=fy RETURNING r.provider_id,b.last_number AS old_number,r.last_number AS new_number)
 INSERT INTO appointment_system.receipt_number_gaps(restore_operation,provider_id,financial_year,from_number,to_number,recorded_at)
  SELECT p_operation,provider_id,fy,old_number+1,new_number,instant FROM raised;
 -- 055: the visitor's phone code is never revived by a restore (E5), and no message is sent twice.
 UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL
  WHERE lane='verification_sms' AND state IN ('pending','held','processing');
 UPDATE appointment_system.message_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL
  WHERE lane<>'verification_sms' AND state='processing';
 -- 059: no sign-in from before a restore can be used again (plan section 4.3, C29).
 UPDATE appointment_system.provider_sessions SET revoked_at=instant,revoked_reason='restore' WHERE revoked_at IS NULL;
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
   last_error_code='restore_invalidated' WHERE subject='account' AND state IN ('pending','held');
 -- One event each side, naming the restore and the copy's newest sign-in record (interfaces section 16 D9); her security
 -- events count too (review RA-5: a disable, a number change or a removal is then dated by the copy as well).
 SELECT max(t) INTO copy_as_of FROM (SELECT max(happened_at) AS t FROM appointment_system.company_account_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.company_security_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.provider_sign_in_events
  UNION ALL SELECT max(happened_at) FROM appointment_system.provider_security_events) newest;
 -- 064: the two event writers went with the sign-ins; the two records are written here, as they wrote them.
 INSERT INTO appointment_system.company_account_events(subject,kind,detail)
  VALUES(NULL,'restore_confirm_again',jsonb_build_object('restore_operation',p_operation,'copy_as_of',copy_as_of));
 INSERT INTO appointment_system.provider_security_events(provider_id,kind,actor,detail)
  VALUES(NULL,'restore_confirm_again','restore',jsonb_build_object('restore_operation',p_operation,'copy_as_of',copy_as_of));
 UPDATE appointment_system.enquiries SET code_expires_at=least(code_expires_at,instant),code_digest=NULL,code_ciphertext=NULL;
 UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,message_ciphertext=NULL
  WHERE kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
 UPDATE appointment_system.enquiry_delivery_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL
  WHERE kind<>'verification' AND state='processing';
 UPDATE appointment_system.delivery_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL WHERE state='processing';
 UPDATE appointment_system.payment_orders SET state=CASE WHEN state='creating' THEN 'creation_unknown' ELSE state END,
  lease_token=NULL,lease_expires_at=NULL WHERE lease_token IS NOT NULL OR state='creating';
 UPDATE appointment_system.payment_cases SET financial_lease_token=NULL,financial_lease_until=NULL;
 UPDATE appointment_system.provider_inbox SET lease_token=NULL,lease_expires_at=NULL;
 UPDATE appointment_system.control_publications SET state='superseded',lease_token=NULL,lease_until=NULL
  WHERE state IN ('pending','attention');
 UPDATE appointment_system.control_command_progress SET state='superseded',updated_at=instant
  WHERE state IN ('accepted','publishing','published');
 UPDATE appointment_system.recovery_lanes SET latest_run=NULL,last_attempt_at=NULL,last_completed_at=NULL,
  active_until=NULL,outcome='unchecked',processed=0;
 UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL WHERE singleton;
 INSERT INTO appointment_system.control_restore_operations(id,external_snapshot,archived_snapshot,result_snapshot)
  VALUES(p_operation,p_external,archived,result);
 INSERT INTO appointment_system.control_operations(id,actor_subject,body_hash,expected_generation,expected_revision,target_enabled,reason,result_snapshot)
  VALUES(p_operation,'recovery-maintenance',encode(sha256(convert_to(p_external::text,'UTF8')),'hex'),
   current.restore_generation,current.revision,false,'Restore reconciliation; fresh company sign-in required',result);
 INSERT INTO appointment_system.control_command_progress(operation_id,state) VALUES(p_operation,'accepted');
 INSERT INTO appointment_system.control_publications(operation_id,snapshot) VALUES(p_operation,result);
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('operation_id',p_operation,'snapshot',result,'replayed',false);
END $function$;

-- studio_calendar_actor: from its running definition (060 (from 038), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_actor(p_session text, p_client text, p_origin text)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_origin=(appointment_system.installation_value('origin')||'/company/booking-support') THEN
  RETURN appointment_system.control_obligation_actor(p_session,p_client,p_origin);
 END IF;
 -- 064 (security review L3): the studio's own staff sessions are gone; only the owner's support area names
 -- an actor, for every login alike.
 RETURN NULL;
END $function$;

-- resource_parent: from its running definition (001:5560 (last re-made in 041), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.resource_parent(p_authority text, p_parent text, p_csrf text, p_signin_client text, p_resource text, p_fresh boolean)
 RETURNS bigint
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor jsonb;parent_revision bigint;
BEGIN
 IF p_parent IS NULL OR p_parent!~'^[a-f0-9]{64}$' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='resource parent rejected'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('google-resource-parent:'||p_parent,0));
 IF p_authority='company' THEN
  PERFORM appointment_system.require_registered_caller(ARRAY['company']);
  PERFORM appointment_system.control_authorize(p_parent,'service_controller',p_csrf,p_fresh);
  SELECT credential_revision INTO parent_revision FROM appointment_system.control_company_sessions WHERE token_hash=p_parent;
 ELSE RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='resource authority denied'; END IF;
 RETURN parent_revision;
END $function$;

-- company_save_settings: from its running definition (058 (from 041), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.company_save_settings(p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;config appointment_system.intake_settings%ROWTYPE;
 prior jsonb;digest text;result jsonb;clean_reason text;known text[];listed text[];archived text[];ended text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF octet_length(p_spec::text)>131072 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings too large'; END IF;
 IF NOT appointment_system.has_shown_provider(p_spec) AND appointment_system.settings_providers_valid(p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 IF p_csrf IS NULL OR p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- A private calendar map refuses format 3 until P2 (S12).
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 IF config.configuration_revision<>p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='settings changed'; END IF;
 SELECT specification INTO prior FROM appointment_system.booking_policies WHERE version=config.policy_version;
 PERFORM appointment_system.refuse_settings_removals(prior,p_spec);
 known:=appointment_system.settings_ids(prior,'providers');
 listed:=appointment_system.settings_ids(p_spec,'providers');
 IF prior->'version'='3'::jsonb THEN
  PERFORM appointment_system.refuse_provider_moves(prior,p_spec);
  PERFORM appointment_system.refuse_booked_service_moves(prior,p_spec);
  PERFORM appointment_system.refuse_new_incompleteness(prior,p_spec);
 ELSE
  -- The first format 3 document is set-up: her row cannot exist yet, so a provider may start
  -- active (S5) and only U6 applies (S7); after it, no save may make her incomplete.
  IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND ends_at>clock_timestamp()
   AND NOT resource_id=ANY(listed)) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider with active claims cannot be removed'; END IF;
 END IF;
 IF clean_reason IS NULL AND appointment_system.settings_reason_required(prior,p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='reason required'; END IF;
 digest:=appointment_system.settings_digest(p_spec);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_spec)
 ON CONFLICT(version) DO NOTHING;
 UPDATE appointment_system.intake_settings SET policy_version=digest,configuration_revision=configuration_revision+1 WHERE singleton;
 INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
 SELECT id,actor FROM unnest(listed) id WHERE NOT id=ANY(known);
 SELECT coalesce(array_agg(after->>'id'),ARRAY[]::text[]) INTO archived
 FROM jsonb_array_elements(prior->'providers') before JOIN jsonb_array_elements(p_spec->'providers') after ON before->>'id'=after->>'id'
 WHERE before->>'status'<>'archived' AND after->>'status'='archived';
 -- 064: her own sign-in is gone with 058's accounts; her sessions still end with her archiving, server-side, so
 -- un-archiving her revives nothing (the first statement of 058's ending of her access, the only one left).
 UPDATE appointment_system.provider_sessions SET revoked_at=clock_timestamp(),revoked_reason='archived'
 WHERE provider_id=ANY(archived) AND revoked_at IS NULL;
 result:=jsonb_build_object('saved',true,'revision',(config.configuration_revision+1)::text,'quote_version',digest,
  'upcoming_bookings',appointment_system.upcoming_bookings_of(archived));
 INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,
  configuration_revision,settings_digest,specification,reason,result,previous_settings_digest)
 VALUES(p_operation,actor,p_expected,config.configuration_revision+1,digest,p_spec,clean_reason,result,config.policy_version);
 -- S16, last: public_read_state after intake_settings and her rows (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

-- entry_claim_message_job: from its running definition (058 (from 053), read running at 063), with only the changes
-- marked "064" (or the dropped tables' lines taken out).
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_message_job(p_lane text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE candidate record; j appointment_system.message_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE;
 e appointment_system.enquiries%ROWTYPE; challenge record; destination text; closed text;
BEGIN
 IF p_lane IS NULL OR p_lane NOT IN ('verification_sms','messages') THEN RETURN NULL; END IF;
 IF p_lane='messages' THEN PERFORM appointment_system.queue_meet_waiting_notices(); END IF;
 FOR candidate IN SELECT id,booking_id FROM appointment_system.message_jobs
  WHERE lane=p_lane AND state IN ('pending','processing') AND next_attempt_at<=clock_timestamp()
   AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) ORDER BY next_attempt_at,id LIMIT 20 LOOP
  IF candidate.booking_id IS NOT NULL THEN
   SELECT * INTO b FROM appointment_system.bookings WHERE id=candidate.booking_id FOR SHARE SKIP LOCKED;
   IF NOT FOUND THEN CONTINUE; END IF;
  END IF;
  SELECT * INTO j FROM appointment_system.message_jobs WHERE id=candidate.id AND state IN ('pending','processing')
   AND next_attempt_at<=clock_timestamp() AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF j.state='processing' THEN
   UPDATE appointment_system.message_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL,
    last_error_code='message_lease_lost' WHERE id=j.id;
   CONTINUE;
  END IF;
  closed:=NULL; destination:=NULL;
  IF j.subject='booking' THEN
   IF j.kind<>'paymentReview' AND (b.revision<>j.revision OR (j.kind IN ('cancelled','cancelledTeacher') AND b.state<>'cancelled')
     OR (j.kind NOT IN ('cancelled','cancelledTeacher') AND b.state<>'confirmed')) THEN closed:='message_obsolete_revision';
   ELSIF j.kind IN ('booking','bookingTeacher','moved','movedTeacher') AND b.starts_at<=clock_timestamp() THEN closed:='message_deadline_passed';
   ELSIF j.recipient='visitor' THEN destination:=CASE WHEN b.phone ~ '^\+[1-9][0-9]{6,14}$' THEN b.phone END;
   ELSE destination:=appointment_system.message_her_phone(appointment_system.message_her_contact(b.resource_id)); END IF;
  ELSIF j.subject='interest' THEN
   SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=j.request_id;
   destination:=CASE WHEN j.recipient='visitor' THEN CASE WHEN e.payload->>'phone' ~ '^\+[1-9][0-9]{6,14}$' THEN e.payload->>'phone' END
    ELSE appointment_system.message_her_phone(appointment_system.message_her_contact(e.payload->>'teacher_id')) END;
  ELSIF j.subject='team' THEN
   destination:=lower(appointment_system.installation_value('owners.agency_email'));
   IF destination !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN destination:=NULL; END IF;
  ELSIF j.subject='code' AND j.event_key LIKE 'provider-challenge:%' THEN
   -- 064: her sign-in codes are gone with 058's challenges; one queued before it is never sent.
   closed:='message_code_expired';
  ELSIF j.subject='account' THEN
   -- 064: her invitations are gone with 058's accounts; one queued before it is never sent.
   closed:='message_invitation_ended';
  ELSE
   SELECT c.phone,c.expires_at,c.verified_at,c.generation INTO challenge FROM appointment_system.phone_code_challenges c
   WHERE c.id=substring(j.event_key FROM '^challenge:([0-9a-f-]{36}):')::uuid;
   IF NOT FOUND OR challenge.verified_at IS NOT NULL OR challenge.expires_at<=clock_timestamp() THEN closed:='message_code_expired';
   ELSIF substring(j.event_key FROM ':([0-9]+)$')::integer<challenge.generation THEN closed:='message_code_replaced';
   ELSIF challenge.phone ~ '^\+[1-9][0-9]{6,14}$' THEN destination:=challenge.phone; END IF;
  END IF;
  IF closed IS NOT NULL THEN
   UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code=closed,values_ciphertext=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  IF destination IS NULL THEN
   UPDATE appointment_system.message_jobs SET state='not_sent',not_sent_reason='no_destination',values_ciphertext=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  UPDATE appointment_system.message_jobs SET state='processing',lease_token=gen_random_uuid(),lease_expires_at=clock_timestamp()+interval '90 seconds',
   attempts=attempts+1,destination_digest=appointment_system.message_digest(destination) WHERE id=j.id RETURNING * INTO j;
  RETURN jsonb_build_object('id',j.id,'lease_token',j.lease_token,'subject',j.subject,'booking_id',j.booking_id,'request_id',j.request_id,
   'provider_id',j.provider_id,'revision',j.revision,'event_key',j.event_key,'kind',j.kind,'recipient',j.recipient,'channel',j.channel,
   'lane',j.lane,'language',j.language,'state',j.message_state,'template_keys',to_jsonb(j.template_keys),'pack_revision',j.pack_revision,
   'values_ciphertext',j.values_ciphertext,'redirected_hint',j.redirected,'attempts',j.attempts,'created_at',j.created_at,
   'snapshot',j.snapshot,'destination',destination);
 END LOOP;
 RETURN NULL;
END $function$;

-- =====================================================================================================
-- 4. The sign-ins' functions, then their mechanism tables.
-- =====================================================================================================
DROP FUNCTION appointment_system.company_invite_provider(text,text,uuid,text,text,text,text);
DROP FUNCTION appointment_system.company_provider_number_check(text,text,uuid,text,uuid,text);
DROP FUNCTION appointment_system.company_provider_number_start(text,text,uuid,text,text,text,text,text,text);
DROP FUNCTION appointment_system.company_provider_sign_in(text,text);
DROP FUNCTION appointment_system.company_remove_provider_account(text,text,uuid,text);
DROP FUNCTION appointment_system.company_save_provider_username(text,text,uuid,text,text);
DROP FUNCTION appointment_system.company_set_provider_sign_in(text,text,uuid,text,boolean);
DROP FUNCTION appointment_system.provider_account_open(appointment_system.provider_accounts);
DROP FUNCTION appointment_system.provider_code_check(uuid,text,uuid,text,text,text,text,text);
DROP FUNCTION appointment_system.provider_code_inputs(uuid,text,text,text);
DROP FUNCTION appointment_system.provider_code_key(text,uuid);
DROP FUNCTION appointment_system.provider_code_refusal(text,text,text,timestamp with time zone,boolean,boolean);
DROP FUNCTION appointment_system.provider_code_replay(uuid,text,text,text);
DROP FUNCTION appointment_system.provider_code_resend(uuid,text,uuid,text,text,text);
DROP FUNCTION appointment_system.provider_code_sendable(text,text);
DROP FUNCTION appointment_system.provider_code_start(uuid,text,text,text,text,text,text,text,text,text,text);
DROP FUNCTION appointment_system.provider_code_waiting(appointment_system.provider_code_challenges,uuid);
DROP FUNCTION appointment_system.provider_device_valid(text);
DROP FUNCTION appointment_system.provider_end_access(text,text);
DROP FUNCTION appointment_system.provider_hex(text);
DROP FUNCTION appointment_system.provider_invitation_code(uuid,text,text,text,text,text,text,text);
DROP FUNCTION appointment_system.provider_invitation_open(text,text,text);
DROP FUNCTION appointment_system.provider_issue_code(uuid,text,text,text,uuid,text,text,text,text,boolean,text,text,text,text);
DROP FUNCTION appointment_system.provider_new_session(text,text,text,text,boolean,bigint,text,text);
DROP FUNCTION appointment_system.provider_operation_replay(uuid,text);
DROP FUNCTION appointment_system.provider_owner_session(text,text);
DROP FUNCTION appointment_system.provider_password_begin(text,text,text);
DROP FUNCTION appointment_system.provider_password_context(text,text);
DROP FUNCTION appointment_system.provider_password_finish(uuid,bigint,boolean,text,text,text,text);
DROP FUNCTION appointment_system.provider_pause_running(timestamp with time zone);
DROP FUNCTION appointment_system.provider_public_facts(text);
DROP FUNCTION appointment_system.provider_record_operation(text,text,text,jsonb,uuid,text,jsonb);
DROP FUNCTION appointment_system.provider_record_security_event(text,text,text,jsonb);
DROP FUNCTION appointment_system.provider_session_ended(appointment_system.provider_sessions,boolean);
DROP FUNCTION appointment_system.provider_session_status(text);
DROP FUNCTION appointment_system.provider_set_password(text,text,uuid,text);
DROP FUNCTION appointment_system.provider_sign_in_record(text,text,text,text,text);
DROP FUNCTION appointment_system.provider_sign_out(text,text,boolean);
DROP FUNCTION appointment_system.provider_signed_in(appointment_system.provider_sessions,boolean);
DROP FUNCTION appointment_system.provider_way_capped(text,text,timestamp with time zone);
DROP FUNCTION appointment_system.queue_provider_code_sms(uuid,text);
DROP FUNCTION appointment_system.queue_provider_invitation(uuid,text,text);
DROP FUNCTION appointment_system.staff_code_daily_limit();
DROP FUNCTION appointment_system.company_account_end_others(text,text);
DROP FUNCTION appointment_system.company_account_end_session(text,text,uuid);
DROP FUNCTION appointment_system.company_account_event(text,text,jsonb,text,text);
DROP FUNCTION appointment_system.company_account_sessions(text);
DROP FUNCTION appointment_system.company_account_sign_ins(text);
DROP FUNCTION appointment_system.company_account_summary(text);
DROP FUNCTION appointment_system.company_argon2(text);
DROP FUNCTION appointment_system.company_codes_left(text);
DROP FUNCTION appointment_system.company_credential_begin(text,text,text,text);
DROP FUNCTION appointment_system.company_credential_finish(text,text,uuid,bigint,boolean,bigint,text,jsonb,text,text);
DROP FUNCTION appointment_system.company_device_ok(text);
DROP FUNCTION appointment_system.company_end_sessions(text,text,text);
DROP FUNCTION appointment_system.company_hex(text);
DROP FUNCTION appointment_system.company_identity_open(text);
DROP FUNCTION appointment_system.company_issue_set_up_link(text,text,text);
DROP FUNCTION appointment_system.company_login_begin(text,text,text);
DROP FUNCTION appointment_system.company_login_password(uuid,bigint,boolean,text,text,text);
DROP FUNCTION appointment_system.company_lookups(text);
DROP FUNCTION appointment_system.company_new_session(text,text,text,bigint,timestamp with time zone,text,text);
DROP FUNCTION appointment_system.company_password_wrong(text,text,text);
DROP FUNCTION appointment_system.company_pause(text,text,timestamp with time zone);
DROP FUNCTION appointment_system.company_record_team_recovery(text);
DROP FUNCTION appointment_system.company_recover_begin(text,text,text,text);
DROP FUNCTION appointment_system.company_recover_check(uuid,bigint,boolean,boolean,text);
DROP FUNCTION appointment_system.company_recover_password(text,text,text,text,text);
DROP FUNCTION appointment_system.company_recover_state(text);
DROP FUNCTION appointment_system.company_reset_second_step(text,text);
DROP FUNCTION appointment_system.company_sealed_key(text);
DROP FUNCTION appointment_system.company_second_step_begin(text,text,text);
DROP FUNCTION appointment_system.company_second_step_confirm(text,text,bigint,text,text);
DROP FUNCTION appointment_system.company_second_step_finish(text,text,bigint,text,boolean,text,text);
DROP FUNCTION appointment_system.company_second_step_pending(text,text);
DROP FUNCTION appointment_system.company_second_step_wrong(text,jsonb,text,text);
DROP FUNCTION appointment_system.company_session_touch(text);
DROP FUNCTION appointment_system.company_set_up_confirm(text,bigint,jsonb);
DROP FUNCTION appointment_system.company_set_up_finish(text,text,text,text,text);
DROP FUNCTION appointment_system.company_set_up_live(text);
DROP FUNCTION appointment_system.company_set_up_open(text,text);
DROP FUNCTION appointment_system.company_set_up_password(text,text);
DROP FUNCTION appointment_system.company_set_up_second_step(text,text);
DROP FUNCTION appointment_system.company_set_up_state(text);
DROP FUNCTION appointment_system.company_step_sane(bigint);
DROP FUNCTION appointment_system.company_step_try(uuid,text,bigint,text,boolean);
DROP FUNCTION appointment_system.company_store_codes(text,jsonb,boolean);
DROP FUNCTION appointment_system.control_session_end(text);
DROP FUNCTION appointment_system.entry_company_login_begin(text,text,text);
DROP FUNCTION appointment_system.entry_company_session_touch(text);
DROP FUNCTION appointment_system.provision_company_identity(text);
DROP FUNCTION appointment_system.provision_company_password(text,text);
DROP FUNCTION appointment_system.entry_consume_google_attempt(text,text,text,text,text);
DROP FUNCTION appointment_system.entry_finish_google_signin(text,text,text);
DROP FUNCTION appointment_system.entry_start_google_attempt(text,text,text,text,text,text,text,text);
DROP FUNCTION appointment_system.entry_studio_logout(text,text,text);
DROP FUNCTION appointment_system.entry_studio_session(text,text,text);
DROP FUNCTION appointment_system.staff_signin_consume(text,text,text,text,text);
DROP FUNCTION appointment_system.staff_signin_finish(text,text,text);
DROP FUNCTION appointment_system.staff_signin_start(text,text,text,text,text,text,text,text,text);
DROP FUNCTION appointment_system.studio_logout(text,text,text);
DROP FUNCTION appointment_system.studio_session(text,text,text);

DROP TABLE appointment_system.provider_code_actions;
DROP TABLE appointment_system.provider_code_challenges;
DROP TABLE appointment_system.provider_invitations;
DROP TABLE appointment_system.provider_password_attempts;
DROP TABLE appointment_system.provider_accounts;
DROP TABLE appointment_system.company_pending_second_steps;
DROP TABLE appointment_system.company_recovery_codes;
DROP TABLE appointment_system.company_set_up_links;
DROP TABLE appointment_system.company_second_steps;

-- =====================================================================================================
-- 5. The logins' reach (contract section 6; plan section 13): exactly what the plug, the approval page and the publisher call.
-- =====================================================================================================
REVOKE EXECUTE ON FUNCTION appointment_system.control_obligation_action(text,text,text,text,jsonb) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.control_publication_schedule() FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.start_resource_consent(text,text,text,text,uuid,text,text,text,text,uuid,text) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_close(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_detail(text,text,text,text) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_list(text,text,text,text,text) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_retry(text,text,text,uuid,text,integer,text) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_review(text,text,text,uuid,text,integer,text) FROM appointment_system_company_access;
REVOKE EXECUTE ON FUNCTION appointment_system.company_sheet_status(text) FROM appointment_system_company_access;
-- The old staff login (the studio's, security review L3): every function it could still run.
REVOKE EXECUTE ON FUNCTION appointment_system.begin_google_workbook_create(text,uuid,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.claim_google_resource_refresh(text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.claim_google_resource_refresh(text,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.claim_google_workbook_v2(text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.consume_request_limit(text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.consume_resource_consent(text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.control_admission(uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.finish_google_workbook(text,uuid,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.finish_resource_consent(text,text,text,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.record_operation_incident(uuid,text,text,text,integer) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.resource_connection_status(text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.stage_resource_consent(text,uuid,text,text,text,text,jsonb,timestamp with time zone) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.start_resource_consent(text,text,text,text,uuid,text,text,text,text,uuid,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_action_result(text,text,text,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_appointment_detail(text,text,text,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_booking_lookup(text,text,text,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_close(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_list(text,text,text,date,uuid) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_month(text,text,text,date) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_detail(text,text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_list(text,text,text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_refund_verified(text,text,text,uuid,text,integer,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_resource_reviewed(text,text,text,uuid,text,integer,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_retry(text,text,text,uuid,text,integer,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_inbox_review(text,text,text,uuid,text,integer,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_pending_result(text,text,text,uuid,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_resolve_time(text,text,text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.studio_time_context(text,text,text) FROM appointment_system_staff_access;
REVOKE EXECUTE ON FUNCTION appointment_system.validate_caller(uuid,text,text,integer) FROM appointment_system_staff_access;

-- =====================================================================================================
-- 6a. The `prosrc` check: no function body in the schema names a dropped table or function, as a whole identifier,
-- with or without the schema (and none of them exists). One written exception: `journal_provider_event` (049:459) reads a JSON member named
-- `provider_accounts` (the payment provider's accounts), which is not the dropped table.
-- =====================================================================================================
DO $check$
DECLARE dropped text[]:=ARRAY[
  'company_invite_provider','company_provider_number_check','company_provider_number_start','company_provider_sign_in','company_remove_provider_account','company_save_provider_username',
  'company_set_provider_sign_in','provider_account_open','provider_code_check','provider_code_inputs','provider_code_key','provider_code_refusal',
  'provider_code_replay','provider_code_resend','provider_code_sendable','provider_code_start','provider_code_waiting','provider_device_valid',
  'provider_end_access','provider_hex','provider_invitation_code','provider_invitation_open','provider_issue_code','provider_new_session',
  'provider_operation_replay','provider_owner_session','provider_password_begin','provider_password_context','provider_password_finish','provider_pause_running',
  'provider_public_facts','provider_record_operation','provider_record_security_event','provider_session_ended','provider_session_status','provider_set_password',
  'provider_sign_in_record','provider_sign_out','provider_signed_in','provider_way_capped','queue_provider_code_sms','queue_provider_invitation',
  'staff_code_daily_limit','company_account_end_others','company_account_end_session','company_account_event','company_account_sessions','company_account_sign_ins',
  'company_account_summary','company_argon2','company_codes_left','company_credential_begin','company_credential_finish','company_device_ok',
  'company_end_sessions','company_hex','company_identity_open','company_issue_set_up_link','company_login_begin','company_login_password',
  'company_lookups','company_new_session','company_password_wrong','company_pause','company_record_team_recovery','company_recover_begin',
  'company_recover_check','company_recover_password','company_recover_state','company_reset_second_step','company_sealed_key','company_second_step_begin',
  'company_second_step_confirm','company_second_step_finish','company_second_step_pending','company_second_step_wrong','company_session_touch','company_set_up_confirm',
  'company_set_up_finish','company_set_up_live','company_set_up_open','company_set_up_password','company_set_up_second_step','company_set_up_state',
  'company_step_sane','company_step_try','company_store_codes','control_session_end','entry_company_login_begin','entry_company_session_touch',
  'provision_company_identity','provision_company_password','entry_consume_google_attempt','entry_finish_google_signin','entry_start_google_attempt','entry_studio_logout',
  'entry_studio_session','staff_signin_consume','staff_signin_finish','staff_signin_start','studio_logout','studio_session',
  'provider_code_actions','provider_code_challenges','provider_invitations','provider_password_attempts','provider_accounts','company_pending_second_steps',
  'company_recovery_codes','company_set_up_links','company_second_steps',
  -- RD-48: the people, keys and proofs 061 and 062 no longer make (build map 09 section 2.3). The room's own shut (room map section 9.2),
  -- `plug_shut`, is only checked to be absent below: its name is also the refusal code `plug_shut`.
  'plug_people','plug_passkeys','plug_policy','plug_operations','plug_person_keys','plug_queue_alert','plug_key_put',
  'plug_key_drop','plug_person_drop','plug_operation_seen','plug_approver','plug_person_valid','plug_key_valid',
  'plug_approval_valid','plug_request_hash','plug_keys_list','plug_keys_add','plug_keys_remove','plug_people_add',
  'plug_people_remove','plug_operator_key_add','plug_operator_key_remove','plug_operator_reconcile','plug_operator_policy',
  'plug_operator_cool_off','plug_note_count','plug_key_usable','plug_note_refusal']::text[];
 found text;
BEGIN
 SELECT string_agg(p.oid::regprocedure::text||' names '||d,'; ' ORDER BY 1) INTO found
 FROM pg_proc p CROSS JOIN unnest(dropped) d
 WHERE p.pronamespace='appointment_system'::regnamespace
  AND p.prosrc ~ ('(^|[^A-Za-z0-9_$])(appointment_system\.)?'||d||'([^A-Za-z0-9_$]|$)')
  AND NOT (p.proname='journal_provider_event' AND d='provider_accounts');
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 prosrc check: '||found; END IF;
 IF EXISTS(SELECT 1 FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname=ANY(dropped))
  OR EXISTS(SELECT 1 FROM pg_class WHERE relnamespace='appointment_system'::regnamespace AND relname=ANY(dropped))
  OR EXISTS(SELECT 1 FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname='plug_shut') THEN
  RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 prosrc check: a dropped object remains'; END IF;
END $check$;

-- =====================================================================================================
-- 6b. The catalogue check of every login's reach (as 060's): the company and provider logins execute exactly their
-- lists, the old staff login nothing; no function of the schema is executable by PUBLIC.
-- =====================================================================================================
-- company login (61): authorize_resource_operation, begin_google_workbook_create, claim_google_resource_refresh, claim_google_resource_refresh, claim_google_workbook_v2, company_business_settings, company_provider_profile, company_save_business_settings, company_save_settings, company_sheet_recheck, connect_resource_link_context, consume_resource_consent, control_claim_probe, control_claim_publication, control_command_result, control_command, control_control_status, control_finish_publication, control_obligation_summary, control_probe_retry, control_record_probe, finish_google_resource_refresh, finish_google_workbook, finish_resource_consent, issue_resource_connect_link, issue_resource_owner_link, owner_resource_link_context, pending_resource_consents, plug_attempt_lease, plug_end_lease, plug_hello_facts, plug_open, plug_providers, plug_record, plug_settings, plug_sheet_status, plug_sign_out, read_operation_incidents, record_operation_incident, resource_connection_status, save_provider_profile, stage_resource_consent, start_connect_resource_consent, start_owner_resource_consent, studio_action_result, studio_appointment_cancel, studio_appointment_detail, studio_appointment_reschedule, studio_booking_by_number, studio_booking_lookup, studio_calendar_close_resource, studio_calendar_list, studio_calendar_month, studio_calendar_range, studio_calendar_reopen, studio_inbox_refund_verified, studio_inbox_resource_reviewed, studio_resolve_time, studio_support_change, studio_time_context, validate_caller
-- provider login (13): studio_action_result, studio_appointment_cancel, studio_appointment_detail, studio_appointment_reschedule, studio_booking_by_number, studio_calendar_close_resource, studio_calendar_list, studio_calendar_month, studio_calendar_range, studio_calendar_reopen, studio_resolve_time, studio_time_context, validate_caller
-- staff login (0): 
DO $check$
DECLARE expected jsonb:='{"company":["appointment_system.authorize_resource_operation(text,text,text,text)","appointment_system.begin_google_workbook_create(text,uuid,uuid)","appointment_system.claim_google_resource_refresh(text)","appointment_system.claim_google_resource_refresh(text,uuid)","appointment_system.claim_google_workbook_v2(text,text)","appointment_system.company_business_settings(text)","appointment_system.company_provider_profile(text,text)","appointment_system.company_save_business_settings(text,text,uuid,bigint,jsonb,text)","appointment_system.company_save_settings(text,text,uuid,bigint,jsonb,text)","appointment_system.company_sheet_recheck(text,text,uuid,text,text,uuid,bigint,text)","appointment_system.connect_resource_link_context(uuid,text)","appointment_system.consume_resource_consent(text,text,text)","appointment_system.control_claim_probe()","appointment_system.control_claim_publication()","appointment_system.control_command_result(text,uuid)","appointment_system.control_command(text,text,uuid,uuid,bigint,boolean,text,text)","appointment_system.control_control_status(text)","appointment_system.control_finish_publication(uuid,uuid,jsonb,text)","appointment_system.control_obligation_summary(text)","appointment_system.control_probe_retry(uuid,uuid,text)","appointment_system.control_record_probe(uuid,jsonb)","appointment_system.finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text)","appointment_system.finish_google_workbook(text,uuid,text)","appointment_system.finish_resource_consent(text,text,text,uuid)","appointment_system.issue_resource_connect_link(text,text,uuid,text,text,text,text)","appointment_system.issue_resource_owner_link(text,text,uuid,text,uuid,text,text,text)","appointment_system.owner_resource_link_context(uuid,text)","appointment_system.pending_resource_consents(text)","appointment_system.plug_attempt_lease(uuid)","appointment_system.plug_end_lease(uuid,text)","appointment_system.plug_hello_facts()","appointment_system.plug_open(text,uuid,text,text,text[],text,timestamp with time zone,timestamp with time zone,timestamp with time zone,text[],text,uuid,uuid,uuid,uuid,text,text,text,jsonb,text,text[],bigint)","appointment_system.plug_providers(text)","appointment_system.plug_record(text,text)","appointment_system.plug_settings(text)","appointment_system.plug_sheet_status(text,text[])","appointment_system.plug_sign_out(text,uuid,text,text,text,timestamp with time zone,text[],text[])","appointment_system.read_operation_incidents(text)","appointment_system.record_operation_incident(uuid,text,text,text,integer)","appointment_system.resource_connection_status(text,text,text)","appointment_system.save_provider_profile(text,text,uuid,text,bigint,jsonb,text)","appointment_system.stage_resource_consent(text,uuid,text,text,text,text,jsonb,timestamp with time zone)","appointment_system.start_connect_resource_consent(uuid,text,uuid,text,text,text,uuid,text)","appointment_system.start_owner_resource_consent(uuid,text,uuid,text,text,text,uuid,text)","appointment_system.studio_action_result(text,text,text,uuid)","appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text)","appointment_system.studio_appointment_detail(text,text,text,uuid)","appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone)","appointment_system.studio_booking_by_number(text,text,text,text)","appointment_system.studio_booking_lookup(text,text,text,uuid)","appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text)","appointment_system.studio_calendar_list(text,text,text,date,uuid)","appointment_system.studio_calendar_month(text,text,text,date)","appointment_system.studio_calendar_range(text,text,text,date,date)","appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text)","appointment_system.studio_inbox_refund_verified(text,text,text,uuid,text,integer,text)","appointment_system.studio_inbox_resource_reviewed(text,text,text,uuid,text,integer,text)","appointment_system.studio_resolve_time(text,text,text,text,text)","appointment_system.studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)","appointment_system.studio_time_context(text,text,text)","appointment_system.validate_caller(uuid,text,text,integer)"],"provider":["appointment_system.studio_action_result(text,text,text,uuid)","appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text)","appointment_system.studio_appointment_detail(text,text,text,uuid)","appointment_system.studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamp with time zone)","appointment_system.studio_booking_by_number(text,text,text,text)","appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text)","appointment_system.studio_calendar_list(text,text,text,date,uuid)","appointment_system.studio_calendar_month(text,text,text,date)","appointment_system.studio_calendar_range(text,text,text,date,date)","appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text)","appointment_system.studio_resolve_time(text,text,text,text,text)","appointment_system.studio_time_context(text,text,text)","appointment_system.validate_caller(uuid,text,text,integer)"],"staff":[]}'::jsonb; found text;
BEGIN
 SELECT string_agg(p.oid::regprocedure::text,', ' ORDER BY 1) INTO found FROM pg_proc p
  WHERE p.pronamespace='appointment_system'::regnamespace AND has_function_privilege('public',p.oid,'EXECUTE');
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 reach check: PUBLIC executes '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_company_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'company'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'company')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_company_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 reach check (company login): '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_provider_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'provider'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'provider')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_provider_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 reach check (provider login): '||found; END IF;
 SELECT string_agg(x,', ' ORDER BY x) INTO found FROM (
  (SELECT p.oid::regprocedure::text x FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_staff_access',p.oid,'EXECUTE')
   EXCEPT SELECT jsonb_array_elements_text(expected->'staff'))
  UNION ALL (SELECT jsonb_array_elements_text(expected->'staff')
   EXCEPT SELECT p.oid::regprocedure::text FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace
    AND has_function_privilege('appointment_system_staff_access',p.oid,'EXECUTE'))) d;
 IF found IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='064 reach check (staff login): '||found; END IF;
END $check$;
RESET ROLE;
