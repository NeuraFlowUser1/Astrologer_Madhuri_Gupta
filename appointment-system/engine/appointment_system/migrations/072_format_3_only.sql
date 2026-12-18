-- Chunk 03, lane V (its plan, section 8; build
-- map 10 sections 7.1, 7.5 and 11; the survey `E/survey-v12.md` section 3): the running engine serves settings documents of
-- format 3 only. Eleven functions re-made, each from its running definition (pg_get_functiondef on a database migrated to
-- 071) with only its version 1/2 branch removed and a comment naming its source:
--   1. available_times (043:411), public_policy (044:401) and reserve_configured_checkout (043:423), the visitors' three
--      dispatchers: their version 1/2 arms (entry_available_times, entry_public_policy, entry_reserve_configured_checkout,
--      all dropped by 073) are gone. A saved document that is not format 3 (only a 1.x database between the move's steps 5
--      and 6, with booking off) first meets booking's own admission, as those entries did, so a 1.x website's page answers
--      exactly as before while booking is off (plan section 8.4, the move window); then the gate's answer (plan J11):
--      `service_unavailable` for times (as available_times_range, 056), the existing 503 for the policy (the format 3
--      entry's own refusal) and `upgrade_required` for a checkout. The checkout keeps its entry's first checks (the
--      context, then booking's admission, then the admitted request) and ends the admission rejected, as before;
--   2. resource_schedule_starts (043:87): the version 1 arm (schedule_starts, dropped by 073) and the version 2 arm (the
--      `resources` windows) are gone; a document that is not format 3 is refused. Every caller passes the website's
--      current document (071 keeps that for the move and its picker: only the change rule is read per booking);
--   3. entry_studio_calendar_list (063:668) and studio_calendar_close_resource (068:713), the staff calendar's list and
--      closure: their version 1/2 arms are gone; a saved document that is not format 3 answers `upgrade_required` and
--      `invalid_closure` (as a version 1 document already did). The closure's replay of a saved operation is unchanged;
--   4. staff_actor (060:151): the 1.x Google studio sessions (versions 1 and 2 only) name no actor any more; the booking
--      support area's arm is unchanged;
--   5. entry_verify_enquiry (066:120): the general contact message's two emails follow the format 3 document only (G5); a
--      document that is not format 3 is refused before the visitor's code is judged, so the code is kept;
--   6. configure_installation (066:560) and configure_resource_calendars (065:1502), the set-up's operator tools: a
--      settings document that is not format 3 is refused (`settings version not supported here`); configure_installation
--      calls 069's public_read_size_guard() right before refresh_public_read() (build map 10 request M-1);
--   7. company_save_settings_body (066:175): the one-way save (the first format 3 document over a saved version 1 or 2
--      document, the `ELSE` of `IF prior->'version'='3'`, first written 041:575-581) is the operator's alone, the move's
--      step 6; the company session on an unconverted database is refused (plan section 8.1). It calls
--      public_read_size_guard() right before refresh_public_read() (request M-1).
-- Kept (plan section 8.2): everything the move's step 6 calls on an unconverted database (validate_business and its
-- version 2 and 1 arms, resource_calendar_map_valid's version 2 arm, settings_default_allowed, configure_installation_checks,
-- operator_replace_installation, current_business and the rest of survey section 4), and every reader of rows frozen under
-- versions 1 and 2 (survey section 6). Grants are unchanged (CREATE OR REPLACE keeps them). No timer, schedule or
-- request-limit scope is added. Lock order (unchanged): 83124/5, the caller check, 83124/4, then the rows.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. The visitors' dispatchers (043:411, 044:401, 043:423).
-- =====================================================================================================
-- From 043:411: the version 1/2 arm (entry_available_times) is gone.
CREATE OR REPLACE FUNCTION appointment_system.available_times(p_service text, p_day date, p_questions integer DEFAULT 1)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN
  RETURN appointment_system.entry_available_times_v3(p_service,p_day,p_questions); END IF;
 -- 072: versions 1 and 2 retired. Booking's admission first (off during a move), then the gate (as 056's range).
 PERFORM appointment_system.control_admission(NULL);
 RETURN jsonb_build_object('code','service_unavailable');
END $function$;

-- From 044:401: the version 1/2 arm (entry_public_policy) is gone.
CREATE OR REPLACE FUNCTION appointment_system.public_policy()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN RETURN appointment_system.entry_public_policy_v3(); END IF;
 -- 072: versions 1 and 2 retired. Booking's admission first (off during a move), then the format 3 entry's own refusal.
 PERFORM appointment_system.control_admission(NULL);
 RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here';
END $function$;

-- From 043:423: the version 1/2 arm (entry_reserve_configured_checkout) is gone.
CREATE OR REPLACE FUNCTION appointment_system.reserve_configured_checkout(p_context uuid, p_request uuid, p_receipt text, p_fingerprint text, p_input jsonb, p_expected jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE; existing_id uuid;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN
  RETURN appointment_system.entry_reserve_checkout_v3(p_context,p_request,p_receipt,p_fingerprint,p_input,p_expected); END IF;
 -- 072: versions 1 and 2 retired. What their entry did first is kept (038:275, lines 14-26): the context, booking's own
 -- admission (off during a move) and the admitted request; then, in place of every version 1/2 arm, an older page is
 -- told to refresh and its admission ends rejected, as each refused request's does.
 SELECT * INTO ctx FROM appointment_system.checkout_contexts WHERE id=p_context FOR UPDATE;
 IF NOT FOUND OR ctx.expires_at<=clock_timestamp() THEN RETURN jsonb_build_object('code','context_expired'); END IF;
 PERFORM appointment_system.control_admission(ctx.activation_epoch);
 SELECT * INTO admission FROM appointment_system.checkout_admissions WHERE request_id=p_request AND context_id=p_context;
 IF NOT FOUND OR admission.receipt_digest IS DISTINCT FROM p_receipt
  OR admission.request_fingerprint IS DISTINCT FROM p_fingerprint
  OR p_input->>'request_id' IS DISTINCT FROM p_request::text
  OR appointment_system.settings_digest(p_input) IS DISTINCT FROM p_fingerprint
 THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 IF admission.outcome='committed' THEN
  SELECT id INTO existing_id FROM appointment_system.bookings WHERE request_id=p_request;
  RETURN jsonb_build_object('code','existing','booking_id',existing_id);
 END IF;
 IF admission.outcome<>'pending' THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
 RETURN jsonb_build_object('code','upgrade_required');
END $function$;

-- =====================================================================================================
-- 2. The free starts (043:87).
-- =====================================================================================================
-- From 043:87: the version 1 arm (schedule_starts, lines 9-12) and the version 2 arm (lines 21-23) are gone.
CREATE OR REPLACE FUNCTION appointment_system.resource_schedule_starts(p_spec jsonb, p_resource text, p_duration integer, p_day date, p_now timestamp with time zone, p_deadline timestamp with time zone DEFAULT NULL::timestamp with time zone)
 RETURNS TABLE(starts_at timestamp with time zone, ends_at timestamp with time zone, occupied_start timestamp with time zone, occupied_end timestamp with time zone)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE timing jsonb;
BEGIN
 -- 072: format 3 only. Every caller passes the website's current document; one that is not format 3 has no hours.
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 timing:=appointment_system.provider_timing(p_spec,p_resource);
 RETURN QUERY SELECT * FROM appointment_system.schedule_starts_from_windows(
  timing||jsonb_build_object('horizon_days',(timing->>'horizon_days')::integer-1),
  appointment_system.provider_windows((SELECT r.hours FROM appointment_system.provider_profiles r WHERE r.provider_id=p_resource),p_duration),
  p_duration,p_day,p_now,p_deadline);
 RETURN;
END $function$;

-- =====================================================================================================
-- 3. The staff calendar's list and closure (063:668, 068:713).
-- =====================================================================================================
-- From 063:668: the version 1/2 arm (lines 28-45) is gone.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE result jsonb; from_time timestamptz; to_time timestamptz; scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_day IS NULL OR NOT isfinite(p_day) OR p_day<(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date-31
    OR p_day>(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date+366 THEN
   RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 from_time:=p_day::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 to_time:=(p_day+1)::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 -- 072: versions 1 and 2 retired.
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN
  RETURN jsonb_build_object('code','upgrade_required'); END IF;
 WITH page AS (
  SELECT s.id FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE appointment_system.plug_calendar_listed(s.released_at,s.booking_id,b.state)
    AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
    AND appointment_system.staff_sees(scope,s.resource_id)
    AND (p_after IS NULL OR s.id>p_after) ORDER BY s.id LIMIT 51
 ), shown AS (SELECT * FROM page ORDER BY id LIMIT 50)
 SELECT jsonb_build_object('code','ok','day',p_day,'timezone',(appointment_system.current_business()->>'timezone'),
   'items',coalesce((SELECT jsonb_agg(appointment_system.plug_calendar_item(id) ORDER BY id) FROM shown),'[]'::jsonb),
   'next_cursor',CASE WHEN (SELECT count(*) FROM page)>50 THEN (SELECT id FROM shown ORDER BY id DESC LIMIT 1) ELSE NULL END)
 INTO result;
 PERFORM appointment_system.record_staff_access(scope,'listed',NULL,p_day,p_day,jsonb_array_length(result->'items'));
 RETURN result;
END $function$;

-- From 068:713: version 2 is no longer accepted (line 18), and its arms (the `resources` targets, lines 33-36; the
-- unsplit closure, lines 79-89) are gone. The replay of a saved operation (lines 39-54) is unchanged: it reads that
-- operation's own row, whatever document it was made under.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close_resource(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone, p_resource text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;scope jsonb;spec jsonb;targets text[];target text;ids uuid[]:=ARRAY[]::uuid[];claim uuid;old appointment_system.resource_closure_actions%ROWTYPE;replay boolean:=false;
 part tstzrange;booked jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 -- 072: format 3 only (versions 1 and 2 retired).
 IF spec->'version' IS DISTINCT FROM '3'::jsonb OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 -- Her own provider only: `*` and another provider answer as an unknown provider does (contract section 15.2).
 IF scope->>'kind'='provider' AND p_resource IS DISTINCT FROM scope->>'provider_id' THEN
  RETURN jsonb_build_object('code','invalid_resource'); END IF;
 -- Format 3 takes the operation lock first, so a saved operation is found before its targets are
 -- judged: a replay answers what was saved even after she was archived, as a move does (review R-1).
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'providers') r
 WHERE (p_resource='*' OR r->>'id'=p_resource) AND r->>'status'<>'archived';
 replay:=EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation);
 IF coalesce(array_length(targets,1),0)=0 AND NOT replay THEN RETURN jsonb_build_object('code','invalid_resource'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.resource_selector IS DISTINCT FROM p_resource OR old.reason IS DISTINCT FROM p_reason OR old.starts_at IS DISTINCT FROM p_start OR old.ends_at IS DISTINCT FROM p_end THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  IF old.providers IS NOT NULL THEN
   booked:=appointment_system.closure_booked(scope,old.providers,old.starts_at,old.ends_at);
   IF jsonb_array_length(booked)>0 THEN
    PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,(old.starts_at AT TIME ZONE (spec->>'timezone'))::date,
     ((old.ends_at-interval '1 microsecond') AT TIME ZONE (spec->>'timezone'))::date,jsonb_array_length(booked));
   END IF;
   RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,
    'active',EXISTS(SELECT 1 FROM unnest(old.providers) covered(provider) WHERE NOT covered.provider=ANY(old.reopened_providers)),
    'booked',booked);
  END IF;
  RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,'active',NOT EXISTS(SELECT 1 FROM unnest(old.claim_ids) AS owned(claim_id) LEFT JOIN appointment_system.slot_claims c ON c.id=owned.claim_id WHERE c.id IS NULL OR c.released_at IS NOT NULL));
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_calendar_actions WHERE operation_id=p_operation) THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 PERFORM appointment_system.lock_capacity_window(p_start,p_end);
 PERFORM appointment_system.expire_relevant(p_start,p_end);
 -- RD-50: the free parts only, provider by provider in id order (targets is sorted), each under its provider's lock.
 FOREACH target IN ARRAY targets LOOP
  PERFORM pg_advisory_xact_lock(hashtextextended('closure-resource:'||target,0));
  FOR part IN SELECT free.part FROM unnest(tstzmultirange(tstzrange(p_start,p_end,'[)'))
    -coalesce((SELECT range_agg(tstzrange(c.starts_at,c.ends_at,'[)')) FROM appointment_system.slot_claims c
      WHERE c.resource_id=target AND c.released_at IS NULL AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(p_start,p_end,'[)')),
     '{}'::tstzmultirange)) AS free(part) ORDER BY lower(free.part) LOOP
   claim:=gen_random_uuid();ids:=array_append(ids,claim);
   INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(claim,p_reason,lower(part),upper(part),target);
  END LOOP;
 END LOOP;
 INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids,providers)
  VALUES(p_operation,actor,p_resource,p_reason,p_start,p_end,ids,targets);
 booked:=appointment_system.closure_booked(scope,targets,p_start,p_end);
 IF jsonb_array_length(booked)>0 THEN
  PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,(p_start AT TIME ZONE (spec->>'timezone'))::date,
   ((p_end-interval '1 microsecond') AT TIME ZONE (spec->>'timezone'))::date,jsonb_array_length(booked));
 END IF;
 RETURN jsonb_build_object('code','closed','claim_ids',ids,'active',true,'booked',booked);
END $function$;

-- =====================================================================================================
-- 4. The staff actor (060:151).
-- =====================================================================================================
-- From 060:151: the 1.x Google studio sessions (lines 17-25, read for versions 1 and 2 only) are gone; under every
-- document no studio session is an actor (as format 3 already had it, plan C9). The booking support arm is unchanged.
CREATE OR REPLACE FUNCTION appointment_system.staff_actor(p_session text, p_client text, p_origin text, p_capability text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE principal text;
BEGIN
 IF p_capability IS NULL OR p_capability NOT IN ('booking','enquiry') THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_origin=(appointment_system.installation_value('origin')||'/company/booking-support') THEN
  principal:=appointment_system.control_obligation_actor(p_session,p_client,p_origin);
  IF principal IS NULL THEN RETURN NULL; END IF;
  RETURN jsonb_build_object('role','client','actor',principal);
 END IF;
 -- 072: no Google studio session of any role is an actor (see studio_calendar_actor); versions 1 and 2 retired.
 RETURN NULL;
END $function$;

-- =====================================================================================================
-- 5. The general contact message's check (066:120).
-- =====================================================================================================
-- From 066:120: the version 1/2 arm (both emails always, lines 34-40) is gone. A document that is not format 3 is
-- refused before the code is judged (a received enquiry still answers its view).
CREATE OR REPLACE FUNCTION appointment_system.entry_verify_enquiry(p_id uuid, p_receipt text, p_generation integer, p_digest text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE e appointment_system.enquiries%ROWTYPE;
 spec jsonb; acknowledged boolean; noticed boolean;
BEGIN
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE;
 IF NOT FOUND OR e.receipt_digest IS DISTINCT FROM p_receipt OR e.receipt_expires_at<=clock_timestamp() THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 -- Retrying the original enquiry's completed request never consumes another code.
 IF e.verified_at IS NOT NULL THEN RETURN appointment_system.enquiry_view(p_id,p_receipt); END IF;
 -- 072: versions 1 and 2 retired; refused before the code is judged, so the visitor's code is kept.
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF p_generation IS DISTINCT FROM e.generation THEN RETURN jsonb_build_object('code','verification_changed'); END IF;
 IF e.attempts>=5 THEN RETURN jsonb_build_object('code','verification_limit'); END IF;
 IF e.code_expires_at<=clock_timestamp() OR e.code_digest IS NULL THEN
   UPDATE appointment_system.enquiries SET code_digest=NULL,code_ciphertext=NULL WHERE request_id=p_id;
   UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
     WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
   RETURN jsonb_build_object('code','verification_expired'); END IF;
 IF p_digest IS NULL OR p_digest IS DISTINCT FROM e.code_digest THEN
   UPDATE appointment_system.enquiries SET attempts=attempts+1,
     code_digest=CASE WHEN attempts>=4 THEN NULL ELSE code_digest END,
     code_ciphertext=CASE WHEN attempts>=4 THEN NULL ELSE code_ciphertext END WHERE request_id=p_id;
   IF e.attempts>=4 THEN
     UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
       WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
   END IF;
   RETURN jsonb_build_object('code',CASE WHEN e.attempts>=4 THEN 'verification_limit' ELSE 'verification_incorrect' END);
 END IF;
 UPDATE appointment_system.enquiries SET verified_at=clock_timestamp(),code_digest=NULL,code_ciphertext=NULL WHERE request_id=p_id;
 UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL
   WHERE request_id=p_id AND kind='verification' AND state IN ('pending','processing','delivery_unknown','retry_wait');
 -- 066: the two emails follow the document's enquiry lines (G5).
 acknowledged:=appointment_system.public_read_channels(spec,'enquiry_received',appointment_system.public_read_email_ready(spec)) ? 'email';
 noticed:=spec#>'{messages,channels,email}'='true'::jsonb AND spec#>'{messages,grid,enquiry_new,email}'='true'::jsonb
  AND appointment_system.public_read_email_ready(spec);
 INSERT INTO appointment_system.enquiry_delivery_jobs(request_id,kind,generation,deadline_at)
 SELECT p_id,k,0,clock_timestamp()+interval '24 hours' FROM unnest(ARRAY['acknowledgement','practice_notice','client_sheet','agency_sheet']) k
 WHERE (k<>'acknowledgement' OR acknowledged) AND (k<>'practice_notice' OR noticed);
 RETURN appointment_system.enquiry_view(p_id,p_receipt);
END $function$;

-- =====================================================================================================
-- 6. The set-up's operator tools (066:560, 065:1502).
-- =====================================================================================================
-- From 066:560: a business document that is not format 3 is refused whatever is saved (line 15 refused it only over a
-- saved format 3 document), so the rows step (line 26) needs no version test; the guard right before the read's refresh
-- (build map 10 request M-1).
CREATE OR REPLACE FUNCTION appointment_system.configure_installation(p_manifest jsonb, p_business jsonb, p_enabled boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE identifier uuid; old appointment_system.installation%ROWTYPE; digest text;
BEGIN
 -- 066: the checks (5a).
 identifier:=appointment_system.configure_installation_checks(p_manifest,p_business,p_enabled);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO old FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF FOUND AND (old.installation_id IS DISTINCT FROM identifier
  OR old.specification IS DISTINCT FROM p_manifest)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation identity cannot be replaced'; END IF;
 -- 072: format 3 only (versions 1 and 2 retired).
 IF p_business->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 INSERT INTO appointment_system.installation(installation_id,project_id,environment,specification)
 VALUES(identifier,p_manifest->>'project_id',p_manifest->>'environment',p_manifest)
 ON CONFLICT(singleton) DO NOTHING;
 digest:=appointment_system.settings_digest(p_business);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_business)
 ON CONFLICT(version) DO NOTHING;
 INSERT INTO appointment_system.intake_settings(policy_version,public_open,schedule_browsing_open)
 VALUES(digest,false,true) ON CONFLICT(singleton) DO NOTHING;
 -- Only the document that became current owns rows; a repeat run keeps what she saved.
 IF (SELECT policy_version FROM appointment_system.intake_settings WHERE singleton)=digest THEN
  INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
  SELECT item->>'id','installation' FROM jsonb_array_elements(p_business->'providers') item
  ON CONFLICT(provider_id) DO NOTHING;
 END IF;
 -- Bootstrap respects a pre-existing switch and never reactivates a restored installation.
 INSERT INTO appointment_system.control_product_state
  (singleton,project,environment,origin,enabled,requested_enabled,restore_generation,generation_sequence,revision,activation_epoch,updated_at,provenance)
 VALUES(true,p_manifest->>'project_id',p_manifest->>'environment',p_manifest->>'origin',
  p_enabled,p_enabled,gen_random_uuid(),1,1,gen_random_uuid(),clock_timestamp(),'existing_service') ON CONFLICT(singleton) DO NOTHING;
 -- 069's hook (build map 10 section 7.1): the read stays within its limit, or nothing is saved.
 PERFORM appointment_system.public_read_size_guard();
 -- S16, last (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',identifier,'policy_version',digest);
END $function$;

-- From 065:1502: a saved document that is not format 3 is refused (an operator tool); so the new-provider rule
-- (line 22) needs no version test. resource_calendar_map_valid keeps its version 2 arm for the move's step 6 alone.
CREATE OR REPLACE FUNCTION appointment_system.configure_resource_calendars(p_expected text, p_calendars jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE saved appointment_system.installation%ROWTYPE; product appointment_system.control_product_state%ROWTYPE;
 next_spec jsonb; old_calendars jsonb; digest text;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required';END IF;
 IF p_expected IS NULL OR p_expected !~ '^[a-f0-9]{64}$' THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='expected installation digest required';END IF;
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO saved FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation is missing';END IF;
 SELECT * INTO product FROM appointment_system.control_product_state WHERE singleton FOR UPDATE;
 IF NOT FOUND OR product.enabled OR product.requested_enabled THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='booking must be closed';END IF;
 IF appointment_system.settings_digest(saved.specification) IS DISTINCT FROM p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='installation changed';END IF;
 -- 072: format 3 only (versions 1 and 2 retired).
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 next_spec:=saved.specification||jsonb_build_object('resource_calendars',p_calendars);
 old_calendars:=coalesce(saved.specification->'resource_calendars','{}'::jsonb);
 IF NOT appointment_system.resource_calendar_map_valid(next_spec,appointment_system.current_business())
  OR EXISTS(SELECT 1 FROM jsonb_each(old_calendars) old WHERE old.value IS DISTINCT FROM p_calendars->old.key)
  OR EXISTS(SELECT 1 FROM jsonb_each(p_calendars) added
   WHERE NOT old_calendars ? added.key AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.current_business()->'providers') p
    WHERE p->>'id'=added.key AND p->>'status' IN ('active','draft'))) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar mappings must match existing resources and preserve saved owners';END IF;
 UPDATE appointment_system.installation SET specification=next_spec WHERE singleton;
 -- Seed the existing durable lane for confirmed records when a map is first added.
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'booking_calendar','calendar',b.revision,appointment_system.booking_snapshot(b.id)
 FROM appointment_system.bookings b WHERE b.state='confirmed' AND b.service_snapshot->>'meeting'='in_person'
  AND p_calendars ? b.resource_id
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 digest:=appointment_system.settings_digest(next_spec);
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',saved.installation_id,'profile_digest',digest,'resource_calendars',p_calendars);
END $function$;

-- =====================================================================================================
-- 7. The settings save's body (066:175).
-- =====================================================================================================
-- From 066:175: the one-way save (the `ELSE` of `IF prior->'version'='3'`, lines 55-61) runs for the operator alone
-- (plan section 8.1); line 13's refusal of a new document that is not format 3 stays for every principal. The guard
-- right before the read's refresh (request M-1).
CREATE OR REPLACE FUNCTION appointment_system.company_save_settings_body(p_principal text, p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;config appointment_system.intake_settings%ROWTYPE;
 prior jsonb;digest text;result jsonb;clean_reason text;known text[];listed text[];archived text[];ended text;
BEGIN
 -- 066: the company session (no principal) or the operator (no session, no CSRF value); nothing else.
 IF p_principal IS NOT NULL AND (p_principal<>'operator' OR p_session IS NOT NULL OR p_csrf IS NOT NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF octet_length(p_spec::text)>131072 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings too large'; END IF;
 IF NOT appointment_system.has_shown_provider(p_spec) AND appointment_system.settings_providers_valid(p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 -- 066: the CSRF value is required of the company session only.
 IF (p_principal IS NULL AND p_csrf IS NULL) OR p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- 066: the private calendar map names listed providers, never `default` (resource_calendar_map_valid, 065).
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 -- 066: the operator, or the company session's identity (never named like the operator).
 IF p_principal IS NULL THEN
  actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
  IF actor='operator' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE='company session required'; END IF;
 ELSE actor:=p_principal; END IF;
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 -- 066: the second authorization is the company session's only.
 IF p_principal IS NULL THEN
  PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 END IF;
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
  -- 072 (plan section 8.1): the one-way save over a saved version 1 or 2 document is the operator's alone (the move's
  -- step 6); the company session on an unconverted database is refused.
  IF p_principal IS DISTINCT FROM 'operator' THEN
   RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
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
 -- 069's hook (build map 10 section 7.1): the read stays within its limit, or nothing is saved.
 PERFORM appointment_system.public_read_size_guard();
 -- S16, last: public_read_state after intake_settings and her rows (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $function$;

RESET ROLE;
