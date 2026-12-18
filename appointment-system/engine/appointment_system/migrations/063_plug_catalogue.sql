-- The room's plug, part A of the catalogue (contract `docs/room-plug.md` section 15.2, section 17; build map P3). In one migration:
--   1. the closures for every role: studio_calendar_close_resource, studio_calendar_reopen and
--      entry_studio_calendar_reopen re-made from their running definitions on a database migrated 001-060 (read with
--      pg_get_functiondef; the last text copies are 044:246-292 and 001:6102-6108, 001:4193-4204), with only these
--      changes: the provider login may call them; the caller comes from staff_scope (060), whose owner and versions
--      1-2 answers are exactly the old actor's, so those callers answer byte-identically; in provider scope the
--      closure's provider is forced to her own (another provider or `*` answers `invalid_resource`, as an unknown
--      provider does) and a reopen takes only a closure of her own provider (any other answers `closure_not_found`);
--      section 5 then changes the close and the reopen again for format 3 (RD-50);
--   2. connect links: google_resource_connect_links (google_resource_owner_links without a booking reference: ten
--      minutes, once, dead with the session that issued it), issue_resource_connect_link,
--      connect_resource_link_context and start_connect_resource_consent; consume_resource_consent (001:1139) re-made so
--      a connect link's attempt counts as delegated, and resource_consent_current (001:5546) so a connect link's
--      expiry ends its attempt as an owner link's does; plug_lease_links_end (062) re-made so an ended lease's connect
--      links expire with its owner links;
--   3. the plug's read helpers: plug_hello_facts (no session), plug_providers, plug_sheet_status (company_sheet_status's
--      body limited to the record roles asked for, so a client's count and page hold only the client's copy, section 17) and
--      plug_attempt_lease (the lease that issued an answered attempt, so the callback can install it at once, section 15.2).
--   1b. entry_studio_action_result re-made (060:757) so the owner finds the result of an operation on any booking, paid
--      or not (end-to-end finding F2);
--   4. what a client role reads (security review M2, M3): plug_settings_projection, plug_settings (fees.read, website.read),
--      plug_settings_merge (the document a settings save would write, for plug_open and its Python twin), and
--      resource_connection_status re-made so the client identity never receives the agency copy;
--   5. time off over booked appointments and who may cancel (decisions RD-49, RD-50, RD-59, RD-60; build map 09 section 3,
--      contracts review M6-M8, S5, S14, S15). Format 3 only; versions 1 and 2 answer as before:
--      - closing time (studio_calendar_close_resource) closes every free part of the range at once, one closure action
--        with one claim per free gap; booked appointments inside stay as booked and come back in the answer (`booked`,
--        holds awaiting payment included); the action records the providers it covers (`providers`), and a provider
--        reopened from it (`reopened_providers`);
--      - a booking's time vacated inside a live closure (cancelled, expired or moved away) closes in the same
--        transaction (close_vacated_time, through the trigger zz_close_vacated_booking_time on slot_claims), and a move
--        says so (`old_time_closed`); reopening with any claim of an action reopens the whole action for that provider;
--      - the master (the team's company identity, plug_master_scope) cancels any time; a client cancels only at or after
--        the start (`cancel_not_started`); a cancellation at or after the start ("Didn't take place") is accepted in both
--        change modes and sends nothing to the visitor or the business on any channel (entry_studio_appointment_cancel
--        and format3_messages_booking re-made); a cancelled online-paid booking opens a refund item for the master
--        (booking_refund_items, RD-59);
--      - moves only before the start, for every role; the master's moves are free of the legacy late-change limits
--        (entry_studio_appointment_reschedule re-made);
--      - no change wording (RD-49): staff_booking_facts without `history`; the calendar reads without closure reasons
--        for anyone, each closure item with its action's id and whole range, and cancelled bookings listed with
--        `did_not_take_place` (entry_studio_calendar_list, studio_calendar_range); staff_appointment_answer re-made for
--        the new cancel and move rules.
-- No timer, schedule or request-limit scope is added. Every new function is SECURITY DEFINER with the fixed search
-- path, owned by appointment_system_owner, closed to PUBLIC at birth (060's default) and granted only as listed at the
-- end. Lock order (unchanged): 83124/5 shared, the caller check, 83124/4 shared, then the rows. Section 5 adds one
-- advisory lock per provider, 'closure-resource:'||provider, taken by the close (after its capacity window, providers
-- in id order), by a reopen (before its rows) and by the vacated-time closing (after the booking's own rows), always
-- before the closure action's row.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- =====================================================================================================
-- 1. Closures for every role (contract section 15.2 "Days off")
-- =====================================================================================================

-- Re-made from the running definition (last text 044:246-292). Changes: the caller list gains 'provider'; the actor is
-- staff_scope's (the owner's and the versions 1-2 studio's actor text is unchanged); in provider scope the target is
-- her own provider only, checked after the input checks and before the targets are read.
-- RD-50 (section 5, format 3 only; version 2 answers as before): for each target provider, every free part of the
-- range closes at once (one claim per free gap, under the provider's 'closure-resource:' lock taken in id order after
-- the capacity window and the expiry, so no hold or booking slips between the gaps and the claims); a part already
-- closed or booked stays as it is, so `time_already_reserved` is no longer an answer. The action keeps the whole range
-- and the providers it covers (a provider whose range is fully booked has no claim yet, but its vacated time closes
-- later, section 5). The answer adds `booked`: the bookings with a live claim inside the range (holds awaiting
-- payment included, with their `state`) that have not started, of every target provider (owner scope) or hers
-- (provider scope), with name and mobile; when the list is not empty the read is recorded (`ranged`). A replay
-- (`existing`) computes `booked` afresh, and `active` is true while some covered provider has not reopened it.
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
 IF spec->'version' NOT IN ('2'::jsonb,'3'::jsonb) OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 -- Her own provider only: `*` and another provider answer as an unknown provider does (contract section 15.2).
 IF scope->>'kind'='provider' AND p_resource IS DISTINCT FROM scope->>'provider_id' THEN
  RETURN jsonb_build_object('code','invalid_resource'); END IF;
 IF spec->'version'='3'::jsonb THEN
  -- Format 3 takes the operation lock first, so a saved operation is found before its targets are
  -- judged: a replay answers what was saved even after she was archived, as a move does (review R-1).
  PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
  SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'providers') r
  WHERE (p_resource='*' OR r->>'id'=p_resource) AND r->>'status'<>'archived';
  replay:=EXISTS(SELECT 1 FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation);
 ELSE
 SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'resources') r
 WHERE p_resource='*' OR r->>'id'=p_resource;
 END IF;
 IF coalesce(array_length(targets,1),0)=0 AND NOT replay THEN RETURN jsonb_build_object('code','invalid_resource'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.resource_closure_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.resource_selector IS DISTINCT FROM p_resource OR old.reason IS DISTINCT FROM p_reason OR old.starts_at IS DISTINCT FROM p_start OR old.ends_at IS DISTINCT FROM p_end THEN
   RETURN jsonb_build_object('code','request_conflict'); END IF;
  IF old.providers IS NOT NULL THEN
   RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,
    'active',EXISTS(SELECT 1 FROM unnest(old.providers) covered(provider) WHERE NOT covered.provider=ANY(old.reopened_providers)),
    'booked',appointment_system.closure_booked(scope,old.providers,old.starts_at,old.ends_at));
  END IF;
  RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,'active',NOT EXISTS(SELECT 1 FROM unnest(old.claim_ids) AS owned(claim_id) LEFT JOIN appointment_system.slot_claims c ON c.id=owned.claim_id WHERE c.id IS NULL OR c.released_at IS NOT NULL));
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_calendar_actions WHERE operation_id=p_operation) THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 PERFORM appointment_system.lock_capacity_window(p_start,p_end);
 PERFORM appointment_system.expire_relevant(p_start,p_end);
 IF spec->'version'='3'::jsonb THEN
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
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND resource_id=ANY(targets)
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(p_start,p_end,'[)')) THEN RETURN jsonb_build_object('code','time_already_reserved'); END IF;
 BEGIN
  FOREACH target IN ARRAY targets LOOP
   claim:=gen_random_uuid();ids:=array_append(ids,claim);
   INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(claim,p_reason,p_start,p_end,target);
  END LOOP;
  INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids)
   VALUES(p_operation,actor,p_resource,p_reason,p_start,p_end,ids);
 EXCEPTION WHEN exclusion_violation THEN RETURN jsonb_build_object('code','time_already_reserved'); END;
 RETURN jsonb_build_object('code','closed','claim_ids',ids,'active',true);
END $function$;

-- Re-made from the running definition (last text 001:6102-6108). Only change: the caller list gains 'provider'.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_reopen(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']); RETURN appointment_system.entry_studio_calendar_reopen(p_session, p_client, p_origin, p_operation, p_claim, p_reason); END $function$;

-- Re-made from the running definition (last text 001:4193-4204). Changes: the caller comes from staff_scope (the
-- owner's and the versions 1-2 studio's actor text is unchanged; the old body asked the actor twice, once is enough
-- because staff_scope is read in the same transaction); a reason with a control character is refused, as the close
-- path refuses it (security review L9); in provider scope the claim must be a closure of her own provider, otherwise
-- it answers as a missing closure.
-- RD-50 D-3 (section 5): reopening with any claim of a closure action that records its providers reopens the whole
-- action for that claim's provider: the claim through reopen_calendar (its answer, its record and its replay are
-- unchanged), then the action's other live claims of that provider, and the provider is marked reopened, so its
-- vacated time no longer closes under this action. Time it frees that another live closure of that provider covers
-- stays closed under that closure (close_vacated_time). The provider's 'closure-resource:' lock and the closure rows
-- it may write (in close_vacated_time's order) are taken before the claim's row (reopen_calendar), so two reopens of
-- one action never wait on each other's claims, and a reopen and a vacated-time closing never wait on each other's
-- closure rows in opposite orders.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_reopen(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; actor text; c appointment_system.slot_claims%ROWTYPE; action uuid; answer jsonb; freed tstzmultirange;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 actor:=scope->>'actor';
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_claim IS NULL OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 IF scope->>'kind'='provider' AND NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims
   WHERE id=p_claim AND booking_id IS NULL AND resource_id=scope->>'provider_id') THEN
  RETURN jsonb_build_object('code','closure_not_found'); END IF;
 SELECT * INTO c FROM appointment_system.slot_claims WHERE id=p_claim AND booking_id IS NULL;
 IF FOUND THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('closure-resource:'||c.resource_id,0));
  SELECT operation_id INTO action FROM appointment_system.resource_closure_actions
  WHERE p_claim=ANY(claim_ids) AND providers IS NOT NULL ORDER BY operation_id LIMIT 1;
  -- Every closure row this reopen may write (its own, and any other of this provider that could take back freed
  -- time) in close_vacated_time's order, before the claim: a closure covering several providers is shared with
  -- their own locks, so its row is always taken in (created_at, operation_id) order.
  PERFORM 1 FROM appointment_system.resource_closure_actions r
  WHERE r.operation_id=action OR (r.providers IS NOT NULL AND c.resource_id=ANY(r.providers)
   AND tstzrange(r.starts_at,r.ends_at,'[)')&&coalesce((SELECT tstzrange(a.starts_at,a.ends_at,'[)')
    FROM appointment_system.resource_closure_actions a WHERE a.operation_id=action),tstzrange(c.starts_at,c.ends_at,'[)')))
  ORDER BY r.created_at,r.operation_id FOR UPDATE;
 END IF;
 answer:=appointment_system.reopen_calendar(p_operation,p_claim,actor,p_reason);
 IF answer->>'code'='reopened' THEN
  freed:=tstzmultirange(tstzrange(c.starts_at,c.ends_at,'[)'));
  IF action IS NOT NULL THEN
   UPDATE appointment_system.resource_closure_actions SET reopened_providers=reopened_providers||c.resource_id
   WHERE operation_id=action AND NOT c.resource_id=ANY(reopened_providers);
   WITH released AS (UPDATE appointment_system.slot_claims SET released_at=clock_timestamp()
     WHERE id=ANY((SELECT claim_ids FROM appointment_system.resource_closure_actions WHERE operation_id=action)::uuid[])
      AND resource_id=c.resource_id AND booking_id IS NULL AND released_at IS NULL RETURNING starts_at,ends_at)
   SELECT freed+coalesce(range_agg(tstzrange(starts_at,ends_at,'[)')),'{}'::tstzmultirange) INTO freed FROM released;
  END IF;
  PERFORM appointment_system.close_vacated_time(c.resource_id,freed);
 END IF;
 RETURN answer;
END $function$;

-- Re-made from the running definition (last text 060:757-799). Only change: the owner's company actor finds the result
-- of its operation on any booking, paid or not (the old support area's "paid bookings only" rule is gone with that
-- area; RD-21, contract section 15.1); client staff still find only their own operations on their own provider's bookings.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_action_result(p_session text, p_client text, p_origin text, p_operation uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE principal_actor text; appointment appointment_system.staff_appointment_actions%ROWTYPE;
 recovery appointment_system.receipt_recoveries%ROWTYPE;review appointment_system.staff_reviews%ROWTYPE;
 target uuid;reference uuid;matches integer;result jsonb;scope jsonb;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 principal_actor:=scope->>'actor';
 IF p_operation IS NULL THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 SELECT * INTO appointment FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation AND staff_appointment_actions.actor=principal_actor;
 SELECT * INTO recovery FROM appointment_system.receipt_recoveries WHERE operation_id=p_operation AND receipt_recoveries.actor=principal_actor;
 SELECT * INTO review FROM appointment_system.staff_reviews WHERE operation_id=p_operation AND staff_reviews.actor=principal_actor;
 matches:=(CASE WHEN appointment.operation_id IS NOT NULL THEN 1 ELSE 0 END)
  +(CASE WHEN recovery.operation_id IS NOT NULL THEN 1 ELSE 0 END)+(CASE WHEN review.operation_id IS NOT NULL THEN 1 ELSE 0 END);
 IF matches=0 THEN RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
 IF matches<>1 THEN RETURN jsonb_build_object('code','operation_conflict','operation_id',p_operation);END IF;
 IF appointment.operation_id IS NOT NULL THEN
  target:=appointment.booking_id;
  result:=jsonb_build_object('code',CASE WHEN appointment.action='cancel' THEN 'cancelled' ELSE 'rescheduled' END,
   'revision',appointment.revision,'operation_id',p_operation,'starts_at',appointment.new_starts_at,'ends_at',appointment.new_ends_at);
 ELSIF recovery.operation_id IS NOT NULL THEN
  SELECT id INTO target FROM appointment_system.bookings WHERE request_id=recovery.request_id;
  result:=jsonb_build_object('code',CASE WHEN recovery.action='contact_correction' THEN 'contact_corrected' ELSE 'operation_retired' END,
   'revision',recovery.revision,'operation_id',p_operation,'reference',recovery.request_id);
 ELSE
  IF review.item_key NOT LIKE 'payment:%' OR review.action NOT IN('verified_refund','resource_reviewed') THEN
   RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
  SELECT booking_id INTO target FROM appointment_system.payment_cases WHERE id=substring(review.item_key FROM 9)::uuid;
  result:=jsonb_build_object('code',CASE WHEN review.action='verified_refund' THEN 'refund_verified' ELSE 'resource_reviewed' END,
   'revision',review.revision,'operation_id',p_operation);
 END IF;
 IF scope->>'kind'='provider' AND NOT EXISTS(SELECT 1 FROM appointment_system.bookings WHERE id=target AND appointment_system.staff_sees(scope,resource_id)) THEN
  RETURN jsonb_build_object('code','operation_not_found','operation_id',p_operation);END IF;
 SELECT request_id INTO reference FROM appointment_system.bookings WHERE id=target;
 RETURN result||jsonb_build_object('reference',reference);
END $function$;

-- =====================================================================================================
-- 2. Connect links (contract section 15.2 `google.connect_link`)
-- =====================================================================================================

-- As google_resource_owner_links (001:7139-7153), without a booking reference. Kept with the owner links' rules: no
-- personal detail (the reason is the team's own words), read by the backup only.
CREATE TABLE appointment_system.google_resource_connect_links(
 id uuid PRIMARY KEY,
 parent_digest text NOT NULL CHECK(parent_digest ~ '^[a-f0-9]{64}$'),
 resource text NOT NULL REFERENCES appointment_system.google_resources(resource),
 resource_revision bigint NOT NULL,
 reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 5 AND 300),
 access_digest text NOT NULL CHECK(access_digest ~ '^[a-f0-9]{64}$'),
 body_hash text NOT NULL CHECK(body_hash ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '10 minutes',
 attempt_id uuid UNIQUE REFERENCES appointment_system.google_resource_attempts(id));
CREATE INDEX google_resource_connect_links_expiry ON appointment_system.google_resource_connect_links(expires_at);
REVOKE ALL ON TABLE appointment_system.google_resource_connect_links FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.google_resource_connect_links TO appointment_system_backup_access;

-- The issuing session must be alive, fresh and carry the CSRF hash (resource_parent, as the owner link). Any resource
-- the engine declares; the agency copy never for the client company identity (second layer of contract section 17). The same
-- id with the same session, body and access answers the saved link; anything else is a changed operation.
CREATE FUNCTION appointment_system.issue_resource_connect_link(p_parent text,p_csrf text,p_id uuid,p_resource text,p_reason text,p_access text,p_hash text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE old appointment_system.google_resource_connect_links%ROWTYPE;g appointment_system.google_resources%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.resource_parent('company',p_parent,p_csrf,'',coalesce(p_resource,''),true);
 IF p_id IS NULL OR p_id='00000000-0000-0000-0000-000000000000' OR p_resource IS NULL
  OR p_access IS NULL OR p_access!~'^[a-f0-9]{64}$' OR p_hash IS NULL OR p_hash!~'^[a-f0-9]{64}$'
  OR p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 5 AND 300 OR p_reason ~ '[[:cntrl:]]'
 THEN RETURN NULL; END IF;
 IF p_resource='agency_sheet' AND EXISTS(SELECT 1 FROM appointment_system.control_company_sessions
   WHERE token_hash=p_parent AND subject='plug-client') THEN RETURN NULL; END IF;
 SELECT * INTO g FROM appointment_system.google_resources WHERE resource=p_resource FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO old FROM appointment_system.google_resource_connect_links WHERE id=p_id FOR UPDATE;
 IF FOUND THEN
  IF old.parent_digest<>p_parent OR old.body_hash<>p_hash OR old.access_digest<>p_access
  THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='connect link changed'; END IF;
  RETURN jsonb_build_object('id',old.id,'expires_at',old.expires_at);
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.google_resource_owner_links WHERE id=p_id) THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='connect link changed'; END IF;
 INSERT INTO appointment_system.google_resource_connect_links(id,parent_digest,resource,resource_revision,reason,access_digest,body_hash)
 VALUES(p_id,p_parent,p_resource,g.revision,btrim(p_reason),p_access,p_hash) RETURNING * INTO old;
 RETURN jsonb_build_object('id',old.id,'expires_at',old.expires_at);
END $$;

-- What the approval page needs to start Google's consent, or NULL: the link unused and unexpired, the issuing session
-- still alive and fresh (resource_parent), and the resource unchanged since the link was made.
CREATE FUNCTION appointment_system.connect_resource_link_context(p_id uuid,p_access text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE link appointment_system.google_resource_connect_links%ROWTYPE;g appointment_system.google_resources%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO link FROM appointment_system.google_resource_connect_links WHERE id=p_id AND access_digest=p_access;
 IF NOT FOUND OR link.expires_at<=clock_timestamp() OR link.attempt_id IS NOT NULL THEN RETURN NULL; END IF;
 PERFORM appointment_system.resource_parent('company',link.parent_digest,NULL,'',link.resource,true);
 SELECT * INTO g FROM appointment_system.google_resources WHERE resource=link.resource AND revision=link.resource_revision FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('resource',g.resource,'client_id',g.active_client,'owner_email',g.owner_email);
END $$;

-- As start_owner_resource_consent (001:5980-5993): the attempt belongs to the issuing session and the link is used.
CREATE FUNCTION appointment_system.start_connect_resource_consent(p_link uuid,p_access text,p_id uuid,p_state text,p_browser text,p_attempt text,p_grant uuid,p_client text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE context jsonb;link appointment_system.google_resource_connect_links%ROWTYPE;saved jsonb;
BEGIN
 context:=appointment_system.connect_resource_link_context(p_link,p_access);
 IF context IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO link FROM appointment_system.google_resource_connect_links WHERE id=p_link AND attempt_id IS NULL FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 saved:=appointment_system.start_resource_consent('company',link.parent_digest,NULL,'',p_id,link.resource,p_state,p_browser,p_attempt,p_grant,p_client);
 IF saved IS NULL THEN RETURN NULL; END IF;
 UPDATE appointment_system.google_resource_connect_links SET attempt_id=p_id WHERE id=p_link;
 RETURN saved;
END $$;

-- Re-made from the running definition (last text 062, section 2a, which invites a later file to add its own link
-- table). Only change: an ended lease's connect links expire with its owner links and attempts (contract section 9.5).
CREATE OR REPLACE FUNCTION appointment_system.plug_lease_links_end(p_digest text)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE v_now timestamptz:=clock_timestamp();
BEGIN
 UPDATE appointment_system.google_resource_owner_links SET expires_at=v_now
 WHERE parent_digest=p_digest AND expires_at>v_now;
 UPDATE appointment_system.google_resource_connect_links SET expires_at=v_now
 WHERE parent_digest=p_digest AND expires_at>v_now;
 UPDATE appointment_system.google_resource_attempts SET expires_at=v_now
 WHERE authority='company' AND parent_digest=p_digest AND finished_at IS NULL AND expires_at>v_now;
END $function$;

-- Re-made from the running definition (last text 001:1139-1154). Changes: an attempt started from a connect link is
-- delegated too, so its callback returns to the approval page; and an answer that comes back once the attempt is no
-- longer current (its link's ten minutes or the attempt's own have passed, or the issuing session has ended or lost
-- its freshness, contract section 15.2) is recorded as failed (consumed, finished, `failed`) and answered
-- `{id, expired: true}`, so the approval page shows its failure words. An unknown state, another browser or a replay
-- still answers NULL and marks nothing.
CREATE OR REPLACE FUNCTION appointment_system.consume_resource_consent(p_authority text, p_state text, p_browser text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE a appointment_system.google_resource_attempts%ROWTYPE;current boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE state_digest=p_state AND authority=p_authority;
 IF NOT FOUND OR a.browser_digest IS DISTINCT FROM p_browser OR a.consumed_at IS NOT NULL THEN RETURN NULL; END IF;
 BEGIN
  current:=appointment_system.resource_consent_current(a);
 EXCEPTION WHEN SQLSTATE 'P0401' THEN current:=false;
 END;
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE id=a.id AND consumed_at IS NULL FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF NOT current THEN
  UPDATE appointment_system.google_resource_attempts SET consumed_at=clock_timestamp(),
   finished_at=coalesce(finished_at,clock_timestamp()),result=coalesce(result,'failed') WHERE id=a.id;
  RETURN jsonb_build_object('id',a.id,'expired',true);
 END IF;
 UPDATE appointment_system.google_resource_attempts SET consumed_at=clock_timestamp() WHERE id=a.id;
 RETURN jsonb_build_object('id',a.id,'grant_id',a.grant_id,'resource',a.resource,'client_id',a.client_id,'owner_email',a.owner_email,
  'previous_subject',a.previous_subject,'delegated',EXISTS(SELECT 1 FROM appointment_system.google_resource_owner_links WHERE attempt_id=a.id)
   OR EXISTS(SELECT 1 FROM appointment_system.google_resource_connect_links WHERE attempt_id=a.id),'encrypted_attempt',a.encrypted_attempt,'server_now',clock_timestamp());
END $function$;

-- Re-made from the running definition (last text 001:5546-5557). Only change: a connect link past its ten minutes ends
-- its attempt, as an expired owner link does.
CREATE OR REPLACE FUNCTION appointment_system.resource_consent_current(p_attempt appointment_system.google_resource_attempts)
 RETURNS boolean
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE current_revision bigint;current_generation uuid;resource_revision bigint;
BEGIN
 IF EXISTS(SELECT 1 FROM appointment_system.google_resource_owner_links l WHERE l.attempt_id=p_attempt.id AND (l.expires_at<=clock_timestamp() OR NOT appointment_system.control_repair_obligation(l.reference,CASE WHEN l.resource='agency_sheet' THEN 'agency' ELSE 'client' END,CASE WHEN l.resource='calendar' THEN 'calendar' ELSE 'records' END))) THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.google_resource_connect_links l WHERE l.attempt_id=p_attempt.id AND l.expires_at<=clock_timestamp()) THEN RETURN false; END IF;
 IF p_attempt.expires_at<=clock_timestamp() OR p_attempt.finished_at IS NOT NULL THEN RETURN false; END IF;
 current_revision:=appointment_system.resource_parent(p_attempt.authority,p_attempt.parent_digest,NULL,p_attempt.signin_client,p_attempt.resource,true);
 SELECT restore_generation INTO current_generation FROM appointment_system.control_product_state WHERE singleton;
 SELECT revision INTO resource_revision FROM appointment_system.google_resources WHERE resource=p_attempt.resource FOR UPDATE;
 RETURN current_revision IS NOT DISTINCT FROM p_attempt.parent_revision AND current_generation=p_attempt.restore_generation
  AND resource_revision=p_attempt.resource_revision;
END $function$;

-- =====================================================================================================
-- 3. The plug's read helpers
-- =====================================================================================================

-- `plug.hello`'s facts (contract section 15.2): the settings format, the provider word (format 3) and whether booking is on
-- for visitors (control_product_state.enabled, the admission the public pages follow). No session: plug_open has
-- already checked registration, shut, single use and limits for the request.
CREATE FUNCTION appointment_system.plug_hello_facts() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb; format integer;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 spec:=appointment_system.current_business();
 format:=CASE WHEN spec->'version' IN ('2'::jsonb,'3'::jsonb) THEN (spec->>'version')::integer ELSE 1 END;
 RETURN jsonb_build_object('format',format,'provider_word',CASE WHEN format=3 THEN spec->'provider_word' END,
  'booking_enabled',(SELECT enabled FROM appointment_system.control_product_state WHERE singleton));
END $$;

-- `hours.read` (contract section 15.2): the saved document's providers (id, names, status, shown) with each one's profile
-- state (its revision and when it last changed, or null) and Google calendar state (null when no calendar is declared
-- for her; connected and reconnect_required computed exactly as resource_connection_status computes them). Format 3
-- only; the session must be the company's service controller, as company_business_settings asks.
CREATE FUNCTION appointment_system.plug_providers(p_session text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.control_authorize(p_session,'service_controller');
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('providers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',p->>'id','names',p->'names',
   'status',p->>'status','shown',p->'shown',
   'profile',(SELECT jsonb_build_object('revision',f.revision::text,'updated_at',f.updated_at)
     FROM appointment_system.provider_profiles f WHERE f.provider_id=p->>'id'),
   'calendar',(SELECT jsonb_build_object('resource',r.resource,'connected',g.id IS NOT NULL AND g.revoked_at IS NULL,
     'reconnect_required',coalesce(g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=clock_timestamp(),false))
     FROM appointment_system.google_resources r LEFT JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
     WHERE r.resource='calendar_'||(p->>'id'))) ORDER BY ordinality)
  FROM jsonb_array_elements(spec->'providers') WITH ORDINALITY AS listed(p,ordinality)),'[]'::jsonb));
END $$;

-- `website.read`'s `connections.records` (contract section 15.2, section 17): company_sheet_status's body (the running definition, last text in 001) with
-- the record roles limited to p_roles, in both the count and the page. A session of the client company identity
-- always gets the client's copy only, whatever it asks (second layer of section 17).
CREATE FUNCTION appointment_system.plug_sheet_status(p_session text,p_roles text[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE result jsonb;total bigint;principal text;roles text[];
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_session,'service_controller');
 IF p_roles IS NULL OR cardinality(p_roles)=0 OR NOT p_roles<@ARRAY['client','agency'] THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid record roles'; END IF;
 roles:=CASE WHEN principal='plug-client' THEN ARRAY['client'] ELSE p_roles END;
 SELECT count(*) INTO total FROM appointment_system.sheet_current_records
 WHERE role=ANY(roles) AND (attention OR last_error_code IS NOT NULL OR due_at<clock_timestamp()-interval '30 minutes');
 SELECT coalesce(jsonb_agg(row),'[]'::jsonb) INTO result FROM (
  SELECT r.role,r.record_kind,r.record_id,r.sequence::text,coalesce(b.request_id,e.request_id)::text reference,
   r.last_error_code,r.attention,r.verified_at,r.due_at,r.lease_until>clock_timestamp() busy
  FROM appointment_system.sheet_current_records r
  LEFT JOIN appointment_system.bookings b ON b.id=r.booking_id LEFT JOIN appointment_system.enquiries e ON e.request_id=r.enquiry_id
  WHERE r.role=ANY(roles) AND (r.attention OR r.last_error_code IS NOT NULL OR r.due_at<clock_timestamp()-interval '30 minutes')
  ORDER BY r.attention DESC,r.due_at,r.role,r.record_kind,r.record_id LIMIT 50)row;
 RETURN jsonb_build_object('records',result,'total',total,'limited',total>50);
END $$;

-- The callback's lookup (contract section 15.2): for an attempt Google has just answered (consumed, staged, not finished),
-- the alive owner-scope lease whose session issued it, so the website can make that session's digests again from
-- the lease's own row (plug_leases.lease_secrets_for) and install the permission at once. NULL otherwise. The answer
-- never leaves the website.
CREATE FUNCTION appointment_system.plug_attempt_lease(p_attempt uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 RETURN (SELECT jsonb_build_object('sid',l.sid,'sub',l.sub::text,'role',l.role,'provider_id',l.provider_id,'scope',l.scope,
   'session_digest',l.session_digest)
  FROM appointment_system.google_resource_attempts a JOIN appointment_system.plug_leases l ON l.session_digest=a.parent_digest
  WHERE a.id=p_attempt AND a.authority='company' AND a.consumed_at IS NOT NULL AND a.result='pending' AND a.finished_at IS NULL
   AND l.scope='owner' AND l.ended_at IS NULL AND l.ends_at>clock_timestamp());
END $$;

-- =====================================================================================================
-- 4. What a client role reads, in the database too (security review M2, M3, L5; contract section 7, section 17)
-- =====================================================================================================

-- The members of a format 3 document a client role can be shown: everything a client screen draws (the settings,
-- providers and switches screens, contract section 7) and the names that label them. Never: sellers' details, payment
-- notes and methods, cancellation rules, self-service switches, message language, message wording and limits
-- (`messages` other than `channels`), offers, the email budget. `plug_actions.py` keeps the same lists
-- (`owner_operations.CLIENT_TOP`, `CLIENT_PROVIDER`, `CLIENT_SERVICE`) and narrows them further to the key's own
-- screens; a test proves the two layers equal.
CREATE FUNCTION appointment_system.plug_settings_projection(p_doc jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(p_doc)
   WHERE key IN ('version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes','notice_minutes',
    'horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification','required_contacts'))
  ||CASE WHEN jsonb_typeof(p_doc->'messages')='object' AND p_doc->'messages' ? 'channels'
   THEN jsonb_build_object('messages',jsonb_build_object('channels',p_doc#>'{messages,channels}')) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'providers')='array' THEN jsonb_build_object('providers',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item) WHERE key IN ('id','names','status','shown','timing'))
    ORDER BY place),'[]'::jsonb) FROM jsonb_array_elements(p_doc->'providers') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'services')='array' THEN jsonb_build_object('services',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item)
     WHERE key IN ('id','provider_id','names','enabled','duration_minutes','pricing')) ORDER BY place),'[]'::jsonb)
    FROM jsonb_array_elements(p_doc->'services') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
$$;

-- `fees.read` and `website.read` (contract section 15.2): company_business_settings's answer (its running definition, last text 041), the
-- document limited by plug_settings_projection for a session of the client company identity. The master's identity
-- reads the whole document.
CREATE FUNCTION appointment_system.plug_settings(p_session text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE principal text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 principal:=appointment_system.control_authorize(p_session,'service_controller');
 RETURN (SELECT jsonb_build_object('revision',s.configuration_revision::text,'quote_version',s.policy_version,
  'settings',CASE WHEN principal='plug-client' THEN appointment_system.plug_settings_projection(p.specification) ELSE p.specification END)
  FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton);
END $$;

-- `fees.save` and `website.save`'s settings part (contract section 7): the document a save would write. A client role sends what it was shown (or the
-- whole document): each member it may be shown is taken from what it sent, everything else from the saved document,
-- and providers and services are matched by `id` in the order sent (an unknown id is a new item, an id left out is
-- removed: both changes only the master may make). The master's document is taken whole. Either way the email
-- membership of `required_contacts` follows `booking_verification.email`, as `settings.canonical_business_contacts`
-- writes it, so both layers compare the document the engine would save. `plug_open` calls it with the saved
-- document; `owner_operations.merge_settings` is its Python twin (same vectors in the tests).
CREATE FUNCTION appointment_system.plug_settings_merge(p_saved jsonb,p_sent jsonb,p_whole boolean) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE merged jsonb;name text;list text;keys text[];items jsonb;item jsonb;base jsonb;
BEGIN
 IF jsonb_typeof(p_sent) IS DISTINCT FROM 'object' THEN RETURN p_sent; END IF;
 IF p_whole OR jsonb_typeof(p_saved) IS DISTINCT FROM 'object' THEN merged:=p_sent;
 ELSE
  merged:=p_saved;
  FOREACH name IN ARRAY ARRAY['version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes',
   'notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification',
   'required_contacts'] LOOP
   IF p_sent ? name THEN merged:=jsonb_set(merged,ARRAY[name],p_sent->name,true); END IF;
  END LOOP;
  IF jsonb_typeof(p_sent->'messages')='object' AND p_sent->'messages' ? 'channels' AND jsonb_typeof(merged->'messages')='object' THEN
   merged:=jsonb_set(merged,'{messages,channels}',p_sent#>'{messages,channels}',true); END IF;
  FOR list,keys IN SELECT * FROM (VALUES('providers',ARRAY['id','names','status','shown','timing']),
   ('services',ARRAY['id','provider_id','names','enabled','duration_minutes','pricing'])) lists(list,keys) LOOP
   IF jsonb_typeof(p_sent->list)='array' THEN
    items:='[]'::jsonb;
    FOR item IN SELECT value FROM jsonb_array_elements(p_sent->list) WITH ORDINALITY AS sent(value,place) ORDER BY place LOOP
     IF jsonb_typeof(item)<>'object' THEN items:=items||jsonb_build_array(item); CONTINUE; END IF;
     base:=NULL;
     IF jsonb_typeof(p_saved->list)='array' THEN
      SELECT saved.value INTO base FROM jsonb_array_elements(p_saved->list) WITH ORDINALITY AS saved(value,place)
      WHERE jsonb_typeof(saved.value)='object' AND saved.value->'id'=item->'id' ORDER BY saved.place LIMIT 1;
     END IF;
     SELECT coalesce(base,'{}'::jsonb)||coalesce(jsonb_object_agg(key,value),'{}'::jsonb) INTO base
     FROM jsonb_each(item) WHERE key=ANY(keys);
     items:=items||jsonb_build_array(base);
    END LOOP;
    merged:=jsonb_set(merged,ARRAY[list],items,true);
   END IF;
  END LOOP;
 END IF;
 IF jsonb_typeof(merged#>'{booking_verification,email}')='boolean' AND jsonb_typeof(merged->'required_contacts')='array' THEN
  merged:=jsonb_set(merged,'{required_contacts}',CASE WHEN (merged#>>'{booking_verification,email}')::boolean
    THEN '["email"]'::jsonb ELSE '[]'::jsonb END
   ||coalesce((SELECT jsonb_agg(contact ORDER BY place) FROM jsonb_array_elements(merged->'required_contacts')
    WITH ORDINALITY AS contacts(contact,place) WHERE contact<>'"email"'::jsonb),'[]'::jsonb));
 END IF;
 RETURN merged;
END $$;

-- Re-made from the running definition (last text 046:118-136). Only change: a session of the client company identity
-- never receives the agency copy's item (its connection state and spreadsheet id): contract section 17's second layer,
-- under the Python filter `plug_filters.strip_agency`.
CREATE OR REPLACE FUNCTION appointment_system.resource_connection_status(p_authority text, p_parent text, p_signin_client text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE client boolean;
BEGIN
 PERFORM appointment_system.resource_parent(p_authority,p_parent,NULL,p_signin_client,'client_sheet',false);
 client:=p_authority='company' AND EXISTS(SELECT 1 FROM appointment_system.control_company_sessions
  WHERE token_hash=p_parent AND subject='plug-client');
 RETURN (SELECT coalesce(jsonb_agg(jsonb_build_object('resource',r.resource,'connected',g.id IS NOT NULL AND g.revoked_at IS NULL,
  'reconnect_required',coalesce(g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=clock_timestamp(),false),
  'spreadsheet_id',CASE WHEN w.subject=g.subject AND w.client_id=g.client_id AND w.state='ready' THEN w.spreadsheet_id ELSE NULL END)
  ||CASE WHEN r.resource ~ '^calendar_' AND appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('provider_id',substr(r.resource,10),
   'names',(SELECT p->'names' FROM jsonb_array_elements(appointment_system.current_business()->'providers') p WHERE p->>'id'=substr(r.resource,10))) ELSE '{}'::jsonb END
  ORDER BY r.resource),'[]'::jsonb) FROM appointment_system.google_resources r
  LEFT JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  LEFT JOIN appointment_system.google_workbooks w ON w.role=CASE WHEN r.resource='agency_sheet' THEN 'agency' WHEN r.resource='client_sheet' THEN 'client' ELSE '' END
  WHERE (p_authority='company' OR r.resource IN ('calendar','client_sheet')) AND NOT (client AND r.resource='agency_sheet'));
END $function$;

-- One item of the calendar reads on format 3 (RD-49, RD-50; contracts review S5), the same members for every item:
-- `id` (the claim), `kind` (`appointment` or `closure`), `starts_at`, `ends_at` (the booking's times, or the closed
-- part's), `name`, `service`, `state`, `did_not_take_place` (an appointment cancelled at or after its start; null for
-- a closure), `closure_id`, `closure_starts_at`, `closure_ends_at` (a closure's action and its whole range, so the room
-- shows one closed time with one "Open again" although the close keeps one claim per free gap; for an older single
-- closure its own operation and range; null for an appointment), `resource_id` and `resource_name`. No closure reason
-- for anyone: the room sends a standard reason (room map section 1 rule 4).
CREATE FUNCTION appointment_system.plug_calendar_item(p_claim uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('id',s.id,'kind',CASE WHEN s.booking_id IS NULL THEN 'closure' ELSE 'appointment' END,
  'starts_at',coalesce(b.starts_at,s.starts_at),'ends_at',coalesce(b.ends_at,s.ends_at),
  'name',b.full_name,'service',b.service_snapshot->>'name','state',b.state,
  'did_not_take_place',CASE WHEN s.booking_id IS NOT NULL THEN coalesce(b.state='cancelled' AND b.cancelled_at>=b.starts_at,false) END,
  'closure_id',CASE WHEN s.booking_id IS NULL THEN coalesce(a.operation_id,l.operation_id) END,
  'closure_starts_at',CASE WHEN s.booking_id IS NULL THEN coalesce(a.starts_at,s.starts_at) END,
  'closure_ends_at',CASE WHEN s.booking_id IS NULL THEN coalesce(a.ends_at,s.ends_at) END,
  'resource_id',s.resource_id,
  'resource_name',coalesce(b.service_snapshot->>'resource_name',(SELECT r#>>ARRAY['names',d.spec->'languages'->>0]
    FROM jsonb_array_elements(d.spec->'providers') r WHERE r->>'id'=s.resource_id)))
 FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
 CROSS JOIN (SELECT appointment_system.current_business() AS spec) d
 LEFT JOIN LATERAL (SELECT r.operation_id,r.starts_at,r.ends_at FROM appointment_system.resource_closure_actions r
   WHERE s.booking_id IS NULL AND s.id=ANY(r.claim_ids) ORDER BY r.operation_id LIMIT 1) a ON true
 LEFT JOIN LATERAL (SELECT c.operation_id FROM appointment_system.staff_calendar_actions c
   WHERE s.booking_id IS NULL AND c.claim_id=s.id AND c.action='close' ORDER BY c.operation_id LIMIT 1) l ON true
 WHERE s.id=p_claim
$$;

-- Whether a claim is listed by the format 3 calendar reads: a live closure, a confirmed booking's live claim, or a
-- cancelled booking's claim (RD-50: the room's list shows "Cancelled" and "Didn't take place").
CREATE FUNCTION appointment_system.plug_calendar_listed(p_released timestamptz,p_booking uuid,p_state text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce((p_booking IS NULL AND p_released IS NULL) OR (p_booking IS NOT NULL AND p_released IS NULL AND p_state='confirmed')
  OR (p_booking IS NOT NULL AND p_state='cancelled'),false)
$$;

-- Re-made from the running definition (last text 060:338-374). Versions 1 and 2: that body, unchanged (the team's
-- closure reasons filter of 063's earlier text is gone with RD-49). Format 3: the items of plug_calendar_item, listed
-- by plug_calendar_listed (cancelled bookings too), paged by claim id as before; the access record as before.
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
 IF appointment_system.current_business()->'version'='3'::jsonb THEN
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
 ELSE
 WITH page AS (
  SELECT s.id,s.booking_id,s.resource_id,coalesce(b.starts_at,s.starts_at) AS starts_at,coalesce(b.ends_at,s.ends_at) AS ends_at,s.closure_reason,b.full_name,b.state,b.service_snapshot
  FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE s.released_at IS NULL AND (s.booking_id IS NULL OR b.state='confirmed') AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
    AND appointment_system.staff_sees(scope,s.resource_id)
    AND (p_after IS NULL OR s.id>p_after) ORDER BY s.id LIMIT 51
 ), shown AS (SELECT * FROM page ORDER BY id LIMIT 50)
 SELECT jsonb_build_object('code','ok','day',p_day,'timezone',(appointment_system.current_business()->>'timezone'),
   'items',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'kind',CASE WHEN booking_id IS NULL THEN 'closure' ELSE 'appointment' END,
      'starts_at',starts_at,'ends_at',ends_at,'reason',CASE WHEN booking_id IS NULL THEN closure_reason ELSE NULL END,
      'name',CASE WHEN booking_id IS NOT NULL THEN full_name ELSE NULL END,
      'service',CASE WHEN booking_id IS NOT NULL THEN service_snapshot->>'name' ELSE NULL END,
      'state',CASE WHEN booking_id IS NOT NULL THEN state ELSE NULL END)||CASE WHEN appointment_system.current_business()->'version'='2'::jsonb THEN jsonb_build_object('resource_id',resource_id,'resource_name',coalesce(service_snapshot->>'resource_name',(SELECT r->>'name' FROM jsonb_array_elements(appointment_system.current_business()->'resources') r WHERE r->>'id'=resource_id)))
      WHEN appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('resource_id',resource_id,'resource_name',coalesce(service_snapshot->>'resource_name',(SELECT r#>>ARRAY['names',appointment_system.current_business()->'languages'->>0] FROM jsonb_array_elements(appointment_system.current_business()->'providers') r WHERE r->>'id'=resource_id))) ELSE '{}'::jsonb END ORDER BY id) FROM shown),'[]'::jsonb),
   'next_cursor',CASE WHEN (SELECT count(*) FROM page)>50 THEN (SELECT id FROM shown ORDER BY id DESC LIMIT 1) ELSE NULL END)
 INTO result;
 END IF;
 PERFORM appointment_system.record_staff_access(scope,'listed',NULL,p_day,p_day,jsonb_array_length(result->'items'));
 RETURN result;
END $function$;

-- Re-made from the running definition (last text 060:376-413; format 3 only). Changes: the items of
-- plug_calendar_item, listed by plug_calendar_listed (cancelled bookings too), ordered by time as before; the 300-item
-- page, `truncated` and the access record as before.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_range(p_session text, p_client text, p_origin text, p_from date, p_to date)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb; zone text; today date; from_time timestamptz; to_time timestamptz; result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF appointment_system.current_business()->'version' IS DISTINCT FROM '3'::jsonb THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 zone:=appointment_system.current_business()->>'timezone';
 today:=(clock_timestamp() AT TIME ZONE zone)::date;
 IF p_from IS NULL OR p_to IS NULL OR NOT isfinite(p_from) OR NOT isfinite(p_to) OR p_to<p_from OR p_to-p_from>30
  OR p_from<today-31 OR p_to>today+366 THEN RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 from_time:=p_from::timestamp AT TIME ZONE zone;
 to_time:=(p_to+1)::timestamp AT TIME ZONE zone;
 WITH page AS (
  SELECT s.id,coalesce(b.starts_at,s.starts_at) AS starts_at
  FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE appointment_system.plug_calendar_listed(s.released_at,s.booking_id,b.state)
   AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
   AND appointment_system.staff_sees(scope,s.resource_id)
  ORDER BY coalesce(b.starts_at,s.starts_at),s.id LIMIT 301
 ), shown AS (SELECT * FROM page ORDER BY starts_at,id LIMIT 300)
 SELECT jsonb_build_object('code','ok','from',p_from,'to',p_to,'timezone',zone,
   'items',coalesce((SELECT jsonb_agg(appointment_system.plug_calendar_item(id) ORDER BY starts_at,id) FROM shown),'[]'::jsonb),
   'truncated',(SELECT count(*) FROM page)>300)
 INTO result;
 PERFORM appointment_system.record_staff_access(scope,'ranged',NULL,p_from,p_to,jsonb_array_length(result->'items'));
 RETURN result;
END $function$;

-- =====================================================================================================
-- 5. Time off over booked appointments and who may cancel (RD-49, RD-50, RD-59, RD-60; build map 09 section 3)
-- =====================================================================================================

-- 5a. A closure action remembers the providers it covers (every format 3 close from this file on; NULL for a closure
-- made before it and on version 2, which keep the old rules) and the providers reopened from it. A provider stays
-- under a live closure while it is covered and not reopened, whether or not the action holds a claim of it yet (a
-- range that was fully booked has none until a booking leaves it). No personal detail; removed with its action.
ALTER TABLE appointment_system.resource_closure_actions ADD COLUMN providers text[],
 ADD COLUMN reopened_providers text[] NOT NULL DEFAULT '{}'::text[],
 ADD CONSTRAINT resource_closure_actions_providers CHECK(providers IS NULL OR (cardinality(providers)>=1
  AND array_position(providers,NULL) IS NULL)),
 ADD CONSTRAINT resource_closure_actions_reopened CHECK(reopened_providers<@coalesce(providers,'{}'::text[]));
CREATE INDEX resource_closure_actions_claims ON appointment_system.resource_closure_actions USING gin(claim_ids);
CREATE INDEX resource_closure_actions_providers ON appointment_system.resource_closure_actions USING gin(providers)
 WHERE providers IS NOT NULL;

-- 5b. The master's refund items (RD-59): a cancelled format 3 booking paid online, with an accepted payment and no
-- full refund observed, opens one item in the cancel's transaction, for the master's Payments "To do". The master
-- closes it with `refund_made` or `no_refund` (part B's `payments.done`, 068, writes the three closing columns). No
-- personal detail: the booking, the cancel's operation, why (`cancelled` before the start by the master, or
-- `did_not_take_place`), the booked amount. Read by the backup; removed by the year-long pass (068 adds it there).
CREATE TABLE appointment_system.booking_refund_items(
 booking_id uuid PRIMARY KEY,
 operation_id uuid NOT NULL UNIQUE,
 cause text NOT NULL CHECK(cause IN ('cancelled','did_not_take_place')),
 amount_paise bigint NOT NULL CHECK(amount_paise>0),
 currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
 opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 outcome text CHECK(outcome IN ('refund_made','no_refund')),
 closed_at timestamptz,
 closed_by text CHECK(length(closed_by) BETWEEN 3 AND 200 AND closed_by !~ '[[:cntrl:]]'),
 CONSTRAINT booking_refund_items_closed CHECK((outcome IS NULL)=(closed_at IS NULL) AND (outcome IS NULL)=(closed_by IS NULL)));
CREATE INDEX booking_refund_items_open ON appointment_system.booking_refund_items(opened_at) WHERE outcome IS NULL;
REVOKE ALL ON TABLE appointment_system.booking_refund_items FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.booking_refund_items TO appointment_system_backup_access;

-- 5c. The master is the owner scope of the team's company identity (062's plug_provision_identities: a lease of role
-- `master` acts as `plug-team`); every other caller is a client (the client company identity, or her provider scope).
CREATE FUNCTION appointment_system.plug_master_scope(p_scope jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(p_scope->>'kind'='owner' AND p_scope->>'actor'='company:'||encode(sha256(convert_to('plug-team','UTF8')),'hex'),false)
$$;

-- 5d. The close's `booked` list (D-1, contracts review S15): every booking with a live claim of the given providers
-- that the scope sees, whose time overlaps the range and that has not started (those are the people to call), holds
-- awaiting payment included with their `state`; ordered by time.
CREATE FUNCTION appointment_system.closure_booked(p_scope jsonb,p_providers text[],p_start timestamptz,p_end timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('booking_id',b.id,'claim_id',c.id,'reference',b.request_id,
   'provider_id',b.resource_id,'starts_at',b.starts_at,'ends_at',b.ends_at,'name',b.full_name,'mobile',b.phone,
   'state',b.state) ORDER BY b.starts_at,b.id),'[]'::jsonb)
 FROM appointment_system.slot_claims c JOIN appointment_system.bookings b ON b.id=c.booking_id
 WHERE c.released_at IS NULL AND b.resource_id=ANY(p_providers) AND appointment_system.staff_sees(p_scope,b.resource_id)
  AND b.state IN ('held','payment_review','confirmed') AND b.starts_at<p_end AND b.ends_at>p_start
  AND b.starts_at>clock_timestamp()
$$;

-- 5e. Time a booking leaves inside a live closure closes again (D-2, contracts review M8): of the given parts of one
-- provider's time, the parts not yet past that a live closure action of that provider covers and that no live claim
-- holds become claims of that action (the oldest action first, so overlapping closures never claim one part twice).
-- Answers how many claims it made. Owner only: the trigger below and the reopen call it.
CREATE FUNCTION appointment_system.close_vacated_time(p_provider text,p_parts tstzmultirange) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE parts tstzmultirange; a record; free tstzmultirange; part tstzrange; claim uuid; ids uuid[]; made integer:=0;
BEGIN
 IF p_provider IS NULL OR p_parts IS NULL THEN RETURN 0; END IF;
 parts:=p_parts*tstzmultirange(tstzrange(clock_timestamp(),NULL,'[)'));
 IF isempty(parts) THEN RETURN 0; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('closure-resource:'||p_provider,0));
 FOR a IN SELECT operation_id,starts_at,ends_at,reason FROM appointment_system.resource_closure_actions
   WHERE providers IS NOT NULL AND p_provider=ANY(providers) AND NOT p_provider=ANY(reopened_providers)
    AND tstzmultirange(tstzrange(starts_at,ends_at,'[)'))&&parts
   ORDER BY created_at,operation_id FOR UPDATE LOOP
  SELECT (parts*tstzmultirange(tstzrange(a.starts_at,a.ends_at,'[)')))
   -coalesce(range_agg(tstzrange(c.starts_at,c.ends_at,'[)')),'{}'::tstzmultirange) INTO free
  FROM appointment_system.slot_claims c WHERE c.resource_id=p_provider AND c.released_at IS NULL
   AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(a.starts_at,a.ends_at,'[)');
  ids:=ARRAY[]::uuid[];
  FOR part IN SELECT f.part FROM unnest(free) AS f(part) ORDER BY lower(f.part) LOOP
   claim:=gen_random_uuid();ids:=array_append(ids,claim);
   INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(claim,a.reason,lower(part),upper(part),p_provider);
  END LOOP;
  IF cardinality(ids)>0 THEN
   UPDATE appointment_system.resource_closure_actions SET claim_ids=claim_ids||ids WHERE operation_id=a.operation_id;
   made:=made+cardinality(ids);
  END IF;
 END LOOP;
 RETURN made;
END $$;

-- 5f. The trigger of D-2: a booking's live claim that is released (cancelled, expired) or whose times change (a move
-- updates the claim in place, 060's reschedule) gives its vacated time to close_vacated_time, in the same transaction.
-- Never for a closure claim (a reopen releases those) or a claim already released.
CREATE FUNCTION appointment_system.close_vacated_booking_time() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF OLD.booking_id IS NULL OR OLD.released_at IS NOT NULL THEN RETURN NULL; END IF;
 IF NEW.released_at IS NOT NULL THEN
  PERFORM appointment_system.close_vacated_time(OLD.resource_id,tstzmultirange(tstzrange(OLD.starts_at,OLD.ends_at,'[)')));
 ELSIF NEW.starts_at IS DISTINCT FROM OLD.starts_at OR NEW.ends_at IS DISTINCT FROM OLD.ends_at THEN
  PERFORM appointment_system.close_vacated_time(OLD.resource_id,tstzmultirange(tstzrange(OLD.starts_at,OLD.ends_at,'[)'))
   -tstzmultirange(tstzrange(NEW.starts_at,NEW.ends_at,'[)')));
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER zz_close_vacated_booking_time AFTER UPDATE OF released_at,starts_at,ends_at ON appointment_system.slot_claims
 FOR EACH ROW WHEN (OLD.booking_id IS NOT NULL AND OLD.released_at IS NULL)
 EXECUTE FUNCTION appointment_system.close_vacated_booking_time();

-- 5g. Re-made from the running definition (last text 060:688-750; chain 001:3988 -> 036:553 -> 038:522 -> 039:166 ->
-- 051:275 -> 060:688). Versions 1 and 2: unchanged. Format 3 (RD-50 D-4, D-5; RD-59; RD-60; contracts review M6, M7):
-- - the master (plug_master_scope) cancels any time; a client before the start answers `cancel_not_started`, checked
--   after the revision and the booking's state, so a replay, a changed revision or a gone booking answer as before;
-- - a cancellation at or after the start is accepted in both change modes (060 refused it under `legacy_notice` for
--   everyone);
-- - at or after the start ("Didn't take place") no `booking_cancelled` job is written for the visitor, the business
--   or the Meet calendar (its attendee); the record copies (`sheet_booking`) still follow the state, as does the
--   in-person calendar copy (040's own trigger: no attendee, sendUpdates none); format3_messages_booking (5k) sends no
--   WhatsApp or SMS for it;
-- - a booking paid online with an accepted payment and no full refund observed opens a refund item (5b);
-- - the answer (and its replay) adds `did_not_take_place`.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;instant timestamptz;guidance text;spec jsonb;snapshot jsonb;old_snapshot jsonb;scope jsonb;
 format3 boolean;started boolean;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 SELECT s.booking_id,bk.context_id INTO booking,context FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 format3:=spec->'version'='3'::jsonb;
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'cancel' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision OR old.reason IS DISTINCT FROM p_reason THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','cancelled','revision',old.revision,'policy_guidance',old.policy_guidance)
   ||CASE WHEN format3 THEN jsonb_build_object('did_not_take_place',coalesce((SELECT cancelled_at>=old.starts_at
     FROM appointment_system.bookings WHERE id=old.booking_id),false)) ELSE '{}'::jsonb END;
 END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.state<>'confirmed' OR (NOT format3 AND policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 IF format3 AND b.starts_at>instant AND NOT appointment_system.plug_master_scope(scope) THEN
  RETURN jsonb_build_object('code','cancel_not_started'); END IF;
 started:=format3 AND b.starts_at<=instant;
 guidance:=CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN policy_mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=instant+interval '24 hours' THEN 'full_refund_review' WHEN b.starts_at>=instant+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END;
 prior_state:=jsonb_build_object('state',b.state,'starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision);
 old_snapshot:=appointment_system.booking_snapshot(b.id);
 snapshot:=old_snapshot||jsonb_build_object('revision',b.revision+1,'state','cancelled','cancelled_at',instant)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('amount_due_paise',0) ELSE '{}'::jsonb END;
 INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,change_policy_mode,change_policy_version,before_state,after_state)
 VALUES(p_operation,p_claim,b.id,'cancel',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,guidance,policy_mode,policy_version,prior_state,jsonb_build_object('state','cancelled','starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision+1));
 UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=instant,revision=revision+1 WHERE id=b.id;
 UPDATE appointment_system.slot_claims SET released_at=instant WHERE id=p_claim;
 -- Never erase accepted evidence or revoke an in-flight completion lease.
 UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='appointment_cancelled'
 WHERE booking_id=b.id AND booking_revision=b.revision AND kind IN ('booking_ack','booking_details','booking_calendar')
 AND state IN ('pending','retry_wait') AND first_attempt_at IS NULL AND payload IS NULL AND provider_id IS NULL AND lease_token IS NULL;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot
 WHERE b.service_snapshot->>'meeting'='google_meet' AND NOT started
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'sheet_booking',role,b.revision+1,snapshot FROM (VALUES('client_sheet'),('agency_sheet')) roles(role);
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
 SELECT gen_random_uuid(),b.id,'booking_cancelled',role,b.revision+1 FROM (VALUES('customer'),('client')) roles(role) WHERE (role<>'customer' OR b.email IS NOT NULL) AND NOT started;
 IF format3 AND b.payment_method='online' AND b.amount_paise>0
  AND EXISTS(SELECT 1 FROM appointment_system.accepted_payments WHERE booking_id=b.id)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o JOIN appointment_system.accepted_payments a
   ON a.booking_id=o.booking_id AND a.payment_id=o.payment_id AND a.merchant_id=o.merchant_id AND a.mode=o.mode
   WHERE o.booking_id=b.id AND o.status='refunded' AND o.amount_paise>0 AND o.refunded_paise=o.amount_paise) THEN
  INSERT INTO appointment_system.booking_refund_items(booking_id,operation_id,cause,amount_paise,currency)
  VALUES(b.id,p_operation,CASE WHEN started THEN 'did_not_take_place' ELSE 'cancelled' END,b.amount_paise,b.currency)
  ON CONFLICT(booking_id) DO NOTHING;
 END IF;
 PERFORM appointment_system.record_staff_access(scope,'cancelled',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','cancelled','revision',b.revision+1,'policy_guidance',guidance)
  ||CASE WHEN format3 THEN jsonb_build_object('did_not_take_place',started) ELSE '{}'::jsonb END;
END $function$;

-- 5h. Re-made from the running definition (last text 060:576-660; chain 001:4051 -> 010:2 -> 036:600 -> 038:445 ->
-- 039:84 -> 044:49 -> 051:352 -> 060:576). Versions 1 and 2: unchanged. Format 3 (RD-50 D-6, RD-60, contracts review
-- M7, M8):
-- - every role moves only before the start, in both change modes (060 let `staff_discretion` move a started one);
-- - the master's moves are free of the legacy late-change limits (one late move, the original-time review, the 14-day
--   deadline): no deadline is passed to resource_schedule_starts, the booking's saved deadline stays as it was, and
--   the move is recorded `free_reschedule`; a client's moves keep them (their codes pass through the plug);
-- - the answer (and its replay) adds `old_time_closed`: true when the time the booking left was closed again because a
--   live closure covers it (5e, 5f), so the room offers no Undo (moving back would be refused); kept in the action's
--   `after_state` for the replay.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;provider text;instant timestamptz;spec jsonb;local_start timestamp;offer record;new_end timestamptz;deadline timestamptz;late boolean;old_snapshot jsonb;snapshot jsonb;
 timing jsonb;scope jsonb;format3 boolean;unlimited boolean;old_claim tstzrange;closed boolean:=false;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_start IS NULL OR NOT isfinite(p_start) OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 -- Her id (resource_id) cannot change (043's protect_booking_resource), so it is known before the booking row is read.
 SELECT s.booking_id,bk.context_id,bk.resource_id INTO booking,context,provider FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 format3:=spec->'version'='3'::jsonb;
 unlimited:=format3 AND appointment_system.plug_master_scope(scope);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 -- Format 3 (D5): her row before her hours are read, after the context and before the capacity window, as checkout (S16).
 IF spec->'version'='3'::jsonb THEN PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE; END IF;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'reschedule' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision
  OR old.reason IS DISTINCT FROM p_reason OR old.new_starts_at IS DISTINCT FROM p_start THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','rescheduled','revision',old.revision,'starts_at',old.new_starts_at,'ends_at',old.new_ends_at)
   ||CASE WHEN format3 THEN jsonb_build_object('old_time_closed',coalesce(old.after_state->'old_time_closed','false'::jsonb)) ELSE '{}'::jsonb END;
 END IF;

 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking;
 -- Format 3 (session 3.1, D-100/D-103): her own gap after, the same effective value her starts below
 -- are found with (resource_schedule_starts); v1 and v2 read the document as before.
 timing:=CASE WHEN spec->'version'='3'::jsonb THEN appointment_system.provider_timing(spec,provider) ELSE spec END;
 PERFORM appointment_system.lock_capacity_window(
  p_start-make_interval(mins=>(timing->>'buffer_before_minutes')::integer),
  p_start+(b.ends_at-b.starts_at)+make_interval(mins=>(timing->>'buffer_after_minutes')::integer),
  (SELECT starts_at FROM appointment_system.slot_claims WHERE id=p_claim),
  (SELECT ends_at FROM appointment_system.slot_claims WHERE id=p_claim));

 PERFORM appointment_system.lock_move_capacity(booking,
  p_start-make_interval(mins=>(timing->>'buffer_before_minutes')::integer),
  p_start+(b.ends_at-b.starts_at)+make_interval(mins=>(timing->>'buffer_after_minutes')::integer));
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 IF b.state<>'confirmed' OR ((policy_mode='legacy_notice' OR format3) AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL)
 THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 IF spec->'version'='3'::jsonb AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb AND policy_mode='staff_discretion' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id) THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF p_start=b.starts_at THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 late:=policy_mode='legacy_notice' AND b.starts_at<instant+interval '12 hours' AND NOT unlimited;
 IF late AND (b.preparation->'_legacy_late_reschedule_used'='true'::jsonb OR EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND late_exception))
 THEN RETURN jsonb_build_object('code','late_reschedule_used');END IF;
 IF late AND b.original_starts_at IS NULL AND b.reschedule_deadline_at IS NULL
 THEN RETURN jsonb_build_object('code','original_time_review_required');END IF;
 deadline:=CASE WHEN policy_mode='legacy_notice' AND NOT unlimited THEN coalesce(b.reschedule_deadline_at,CASE WHEN late THEN b.original_starts_at+interval '14 days' END) END;
 SELECT * INTO offer FROM appointment_system.resource_schedule_starts(spec,b.resource_id,
  (extract(epoch FROM b.ends_at-b.starts_at)/60)::integer,
  (p_start AT TIME ZONE (spec->>'timezone'))::date,instant,deadline) s WHERE s.starts_at=p_start;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 new_end:=offer.ends_at;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id<>p_claim AND released_at IS NULL AND resource_id=b.resource_id
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(offer.occupied_start,offer.occupied_end,'[)'))
 THEN RETURN jsonb_build_object('code','time_already_reserved'); END IF;
 prior_state:=jsonb_build_object('state',b.state,'starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision);
 old_snapshot:=appointment_system.booking_snapshot(b.id);
 snapshot:=old_snapshot||jsonb_build_object('revision',b.revision+1,'starts_at',p_start,'ends_at',new_end);
 SELECT tstzrange(starts_at,ends_at,'[)') INTO old_claim FROM appointment_system.slot_claims WHERE id=p_claim;
 BEGIN
  UPDATE appointment_system.slot_claims SET starts_at=offer.occupied_start,ends_at=offer.occupied_end WHERE id=p_claim;
  -- The trigger zz_close_vacated_booking_time has closed whatever of the old time a live closure covers: no closure
  -- claim could overlap the old time while the booking held it, so any that does now was made just now.
  closed:=format3 AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE booking_id IS NULL AND released_at IS NULL
   AND resource_id=b.resource_id AND tstzrange(starts_at,ends_at,'[)')&&old_claim);
  UPDATE appointment_system.bookings SET starts_at=p_start,ends_at=new_end,revision=revision+1,
  hold_expires_at=CASE WHEN payment_method='online' THEN least(hold_expires_at,p_start) END,receipt_expires_at=greatest(receipt_expires_at,new_end+interval '24 hours'),reschedule_deadline_at=CASE WHEN policy_mode='staff_discretion' OR unlimited THEN b.reschedule_deadline_at ELSE deadline END WHERE id=b.id;
  INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,new_starts_at,new_ends_at,late_exception,change_policy_mode,change_policy_version,before_state,after_state)
  VALUES(p_operation,p_claim,b.id,'reschedule',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,
  CASE WHEN policy_mode='staff_discretion' THEN CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' ELSE 'staff_decision' END WHEN late THEN 'late_reschedule_review' ELSE 'free_reschedule' END,p_start,new_end,late,policy_mode,policy_version,prior_state,jsonb_build_object('state','confirmed','starts_at',p_start,'ends_at',new_end,'revision',b.revision+1)
   ||CASE WHEN closed THEN jsonb_build_object('old_time_closed',true) ELSE '{}'::jsonb END);
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot
 WHERE b.service_snapshot->>'meeting'='google_meet' ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,kind,role,b.revision+1,snapshot FROM(VALUES('sheet_booking','client_sheet'),('sheet_booking','agency_sheet'),('booking_calendar','calendar')) jobs(kind,role) WHERE kind<>'booking_calendar' OR b.service_snapshot->>'meeting'='google_meet';
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_ack',role,b.revision+1,jsonb_build_object('booking_id',b.id,'reference',b.request_id,
  'service',b.service_snapshot->>'name','starts_at',p_start,'ends_at',new_end,'amount_paise',b.amount_paise,'currency',b.currency,'change_kind','rescheduled') FROM(VALUES('customer'),('client')) roles(role) WHERE role<>'customer' OR b.email IS NOT NULL;
 EXCEPTION WHEN exclusion_violation THEN RETURN jsonb_build_object('code','time_already_reserved');END;
 PERFORM appointment_system.record_staff_access(scope,'moved',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','rescheduled','revision',b.revision+1,'starts_at',p_start,'ends_at',new_end)
  ||CASE WHEN format3 THEN jsonb_build_object('old_time_closed',closed) ELSE '{}'::jsonb END;
END $function$;

-- 5i. Re-made from the running definition (last text 060:451-479). Only change (RD-49, build map 09 section 4 W4): no
-- `history` (who changed what stays in the website's own action records, read by the agent when the owner asks);
-- `did_not_take_place` added (a cancellation at or after the start). The receipt, contact, people, question and
-- language are unchanged; `p_scope` is kept in the signature (its callers pass it) and no longer read.
CREATE OR REPLACE FUNCTION appointment_system.staff_booking_facts(p_booking appointment_system.bookings, p_scope jsonb, p_at timestamp with time zone)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object(
  'receipt',appointment_system.booking_receipt_facts(p_booking,p_at),
  'contact',jsonb_build_object('name',b.full_name,'mobile',b.phone,'email',b.email),
  'people',jsonb_build_array(jsonb_build_object('name',b.full_name,
    'birth_date',nullif(b.preparation->>'birth_date',''),'birth_time',nullif(b.preparation->>'birth_time',''),
    'birth_place',nullif(b.preparation->>'birth_place','')))
   ||CASE WHEN jsonb_typeof(b.preparation->'person2')='object' THEN jsonb_build_array(jsonb_build_object(
    'name',coalesce(b.preparation#>>'{person2,name}',''),'birth_date',nullif(b.preparation#>>'{person2,birth_date}',''),
    'birth_time',nullif(b.preparation#>>'{person2,birth_time}',''),'birth_place',nullif(b.preparation#>>'{person2,birth_place}','')))
    ELSE '[]'::jsonb END,
  'question',CASE WHEN coalesce(btrim(b.preparation->>'notes'),'')='' THEN NULL ELSE b.preparation->>'notes' END,
  'language',b.language,
  'did_not_take_place',coalesce(b.state='cancelled' AND b.cancelled_at>=b.starts_at,false))
 FROM (SELECT (p_booking).*) b
$function$;

-- 5j. Re-made from the running definition (last text 060:481-504). Versions 1 and 2: unchanged. Format 3 (RD-50, RD-60):
-- `can_cancel` for the master while the booking is confirmed with a live claim, for a client only at or after the
-- start (the cancel answers `cancel_not_started` before it); `can_reschedule` only before the start, for every role and
-- in both change modes, while her provider is not archived.
CREATE OR REPLACE FUNCTION appointment_system.staff_appointment_answer(p_scope jsonb, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb; mode text; active boolean; live boolean;
BEGIN
 SELECT booking.* INTO b FROM appointment_system.bookings booking JOIN appointment_system.slot_claims s ON s.booking_id=booking.id
 WHERE s.id=p_claim AND appointment_system.staff_sees(p_scope,s.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 spec:=appointment_system.current_business();mode:=appointment_system.appointment_change_mode(spec);
 active:=b.state='confirmed' AND (mode='staff_discretion' OR b.starts_at>clock_timestamp()) AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 live:=b.state='confirmed' AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 RETURN jsonb_build_object('appointment_changes',mode,'code','ok','claim_id',p_claim,'revision',b.revision,'state',b.state,'name',b.full_name,
 'service',b.service_snapshot->>'name','reference',b.request_id,'starts_at',b.starts_at,'ends_at',b.ends_at,
 'can_cancel',CASE WHEN spec->'version'='3'::jsonb
  THEN live AND (appointment_system.plug_master_scope(p_scope) OR b.starts_at<=clock_timestamp()) ELSE active END,
 'can_reschedule',CASE WHEN spec->'version'='3'::jsonb
  THEN live AND b.starts_at>clock_timestamp() AND EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived')
  ELSE active AND (mode='legacy_notice' OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id)) END,
 'policy_guidance',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for)
   ||appointment_system.staff_booking_facts(b,p_scope,clock_timestamp()) ELSE '{}'::jsonb END;
END $function$;

-- 5k. Re-made from the running definition (last text 053:727-755, the trigger function of zz_format3_messages_booking).
-- Only change (RD-50 D-5, RD-60, contracts review M6): a confirmed -> cancelled change at or after the start ("Didn't
-- take place") queues nothing, on WhatsApp or SMS, for the visitor or for her; the held rows of earlier revisions are
-- still suppressed as before.
CREATE OR REPLACE FUNCTION appointment_system.format3_messages_booking()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 IF NEW.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb THEN RETURN NULL; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state='confirmed' THEN PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,''); END IF;
  RETURN NULL;
 END IF;
 IF NEW.revision>OLD.revision OR (OLD.state='confirmed' AND NEW.state<>'confirmed') THEN
  UPDATE appointment_system.message_jobs SET state='suppressed',last_error_code='message_obsolete_revision'
  WHERE subject='booking' AND booking_id=NEW.id AND state='held' AND (revision<NEW.revision OR NEW.state<>'confirmed');
  UPDATE appointment_system.delivery_jobs SET state='suppressed',last_error_code='email_obsolete_revision'
  WHERE booking_id=NEW.id AND kind='booking_ack' AND state='pending' AND next_attempt_at='infinity'
   AND first_attempt_at IS NULL AND lease_token IS NULL AND (booking_revision<NEW.revision OR NEW.state<>'confirmed');
 END IF;
 IF OLD.state IN ('held','payment_review','expired') AND NEW.state='confirmed' THEN
  PERFORM appointment_system.queue_format3_booking(NEW.id,'confirmed',NULL,'');
 ELSIF OLD.state='confirmed' AND NEW.state='cancelled' THEN
  IF NEW.cancelled_at IS NULL OR NEW.cancelled_at<NEW.starts_at THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'cancelled',NULL,'');
  END IF;
 ELSIF OLD.state='confirmed' AND NEW.state='confirmed' AND NEW.revision>OLD.revision THEN
  IF NEW.starts_at IS DISTINCT FROM OLD.starts_at OR NEW.ends_at IS DISTINCT FROM OLD.ends_at THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'moved',jsonb_build_object('starts_at',OLD.starts_at,'ends_at',OLD.ends_at,
    'revision',OLD.revision,'ical_uid',(SELECT ical_uid FROM appointment_system.meeting_events WHERE booking_id=OLD.id AND booking_revision=OLD.revision)),'');
  ELSIF NEW.phone IS DISTINCT FROM OLD.phone OR NEW.email IS DISTINCT FROM OLD.email THEN
   PERFORM appointment_system.queue_format3_booking(NEW.id,'contact_corrected',NULL,'');
  END IF;
 END IF;
 RETURN NULL;
END $function$;

-- =====================================================================================================
-- Grants (closed to PUBLIC at birth; each listed explicitly so the catalogue check reads them here)
-- =====================================================================================================
REVOKE ALL ON FUNCTION appointment_system.issue_resource_connect_link(text,text,uuid,text,text,text,text),
 appointment_system.connect_resource_link_context(uuid,text),
 appointment_system.start_connect_resource_consent(uuid,text,uuid,text,text,text,uuid,text),
 appointment_system.plug_hello_facts(),
 appointment_system.plug_providers(text),
 appointment_system.plug_sheet_status(text,text[]),
 appointment_system.plug_attempt_lease(uuid),
 appointment_system.plug_settings(text),
 appointment_system.plug_settings_projection(jsonb),
 appointment_system.plug_settings_merge(jsonb,jsonb,boolean),
 appointment_system.plug_calendar_item(uuid),
 appointment_system.plug_calendar_listed(timestamp with time zone,uuid,text),
 appointment_system.plug_master_scope(jsonb),
 appointment_system.closure_booked(jsonb,text[],timestamp with time zone,timestamp with time zone),
 appointment_system.close_vacated_time(text,tstzmultirange),
 appointment_system.close_vacated_booking_time() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.issue_resource_connect_link(text,text,uuid,text,text,text,text),
 appointment_system.connect_resource_link_context(uuid,text),
 appointment_system.start_connect_resource_consent(uuid,text,uuid,text,text,text,uuid,text),
 appointment_system.plug_hello_facts(),
 appointment_system.plug_providers(text),
 appointment_system.plug_sheet_status(text,text[]),
 appointment_system.plug_attempt_lease(uuid),
 appointment_system.plug_settings(text) TO appointment_system_company_access;
GRANT EXECUTE ON FUNCTION appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone,text),
 appointment_system.studio_calendar_reopen(text,text,text,uuid,uuid,text) TO appointment_system_provider_access;
RESET ROLE;
