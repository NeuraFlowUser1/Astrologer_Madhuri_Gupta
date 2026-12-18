-- The staff side under format 3 (specification 04, S1, S5, S10-S12, S16; P2, chunk 03 part A):
-- details, list, cancel, move, close time, leave per astrologer and the staff time context answer
-- in their format 3 meaning; /api/booking-policy no longer hands the document to a public route;
-- the unused scheduling snapshot and refuse_format_3() are removed. Earlier migrations and saved
-- records stay unchanged; functions of 001-043 change only by CREATE OR REPLACE, each keeping its
-- signature, owner, grants and attributes, with v1 and v2 answers unchanged.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- A1b. Format 3 keeps both change modes with v2's meaning (spec S1, decision D3). Body of 039:11-14.
CREATE OR REPLACE FUNCTION appointment_system.appointment_change_mode(spec jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT CASE WHEN spec->'version' IN ('2'::jsonb,'3'::jsonb) AND spec->>'appointment_changes'='staff_discretion' THEN 'staff_discretion' ELSE 'legacy_notice' END
$$;

-- A1c. Booking details (body of 039:218-235). On format 3 a booking can be moved only while her
-- provider entry exists and is not archived, in both modes (D4: an archived astrologer's bookings
-- open and cancel but do not move; hidden ones, or her booking switch off, still move). A format 3
-- booking also says for whom it was made (D10).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_detail(p_session text, p_client text, p_origin text, p_claim uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb; mode text; active boolean;
BEGIN
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT booking.* INTO b FROM appointment_system.bookings booking JOIN appointment_system.slot_claims s ON s.booking_id=booking.id WHERE s.id=p_claim;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 spec:=appointment_system.current_business();mode:=appointment_system.appointment_change_mode(spec);
 active:=b.state='confirmed' AND (mode='staff_discretion' OR b.starts_at>clock_timestamp()) AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 RETURN jsonb_build_object('appointment_changes',mode,'code','ok','claim_id',p_claim,'revision',b.revision,'state',b.state,'name',b.full_name,
 'service',b.service_snapshot->>'name','reference',b.request_id,'starts_at',b.starts_at,'ends_at',b.ends_at,
 'can_cancel',active,
 'can_reschedule',active AND CASE WHEN spec->'version'='3'::jsonb
  THEN EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived')
  ELSE (mode='legacy_notice' OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id)) END,
 'policy_guidance',CASE WHEN b.payment_method='at_clinic' THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for) ELSE '{}'::jsonb END;
END $$;

-- A1d. Move (body of 039:84-164). On format 3 her own row is held FOR SHARE before her hours are read
-- (D5); an archived or missing provider answers resource_unavailable in both modes (D4); free starts
-- come from resource_schedule_starts, which reads her hours since 043 and, since session 3.1, her
-- own notice, window and gap (the capacity locks use her gap too). Lock order: the advisory pair,
-- intake_settings, the context, her row, the capacity window, the booking (S16, as checkout).
-- Cancel needs no body change: the change mode above is all a format 3 cancel reads (plan A1e).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;provider text;instant timestamptz;spec jsonb;local_start timestamp;offer record;new_end timestamptz;deadline timestamptz;late boolean;old_snapshot jsonb;snapshot jsonb;
 timing jsonb;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_start IS NULL OR NOT isfinite(p_start) OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 -- Her id (resource_id) cannot change (043's protect_booking_resource), so it is known before the booking row is read.
 SELECT s.booking_id,bk.context_id,bk.resource_id INTO booking,context,provider FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 -- Format 3 (D5): her row before her hours are read, after the context and before the capacity window, as checkout (S16).
 IF spec->'version'='3'::jsonb THEN PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE; END IF;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'reschedule' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision
  OR old.reason IS DISTINCT FROM p_reason OR old.new_starts_at IS DISTINCT FROM p_start THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','rescheduled','revision',old.revision,'starts_at',old.new_starts_at,'ends_at',old.new_ends_at);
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
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 IF b.state<>'confirmed' OR (policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL)
 THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 IF spec->'version'='3'::jsonb AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb AND policy_mode='staff_discretion' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'resources') r WHERE r->>'id'=b.resource_id) THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 IF p_start=b.starts_at THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 late:=policy_mode='legacy_notice' AND b.starts_at<instant+interval '12 hours';
 IF late AND (b.preparation->'_legacy_late_reschedule_used'='true'::jsonb OR EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND late_exception))
 THEN RETURN jsonb_build_object('code','late_reschedule_used');END IF;
 IF late AND b.original_starts_at IS NULL AND b.reschedule_deadline_at IS NULL
 THEN RETURN jsonb_build_object('code','original_time_review_required');END IF;
 deadline:=CASE WHEN policy_mode='legacy_notice' THEN coalesce(b.reschedule_deadline_at,CASE WHEN late THEN b.original_starts_at+interval '14 days' END) END;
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
 BEGIN
  UPDATE appointment_system.slot_claims SET starts_at=offer.occupied_start,ends_at=offer.occupied_end WHERE id=p_claim;
  UPDATE appointment_system.bookings SET starts_at=p_start,ends_at=new_end,revision=revision+1,
  hold_expires_at=CASE WHEN payment_method='online' THEN least(hold_expires_at,p_start) END,receipt_expires_at=greatest(receipt_expires_at,new_end+interval '24 hours'),reschedule_deadline_at=CASE WHEN policy_mode='staff_discretion' THEN b.reschedule_deadline_at ELSE deadline END WHERE id=b.id;
  INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,new_starts_at,new_ends_at,late_exception,change_policy_mode,change_policy_version,before_state,after_state)
  VALUES(p_operation,p_claim,b.id,'reschedule',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,
  CASE WHEN policy_mode='staff_discretion' THEN CASE WHEN b.payment_method='at_clinic' THEN 'no_payment_received' ELSE 'staff_decision' END WHEN late THEN 'late_reschedule_review' ELSE 'free_reschedule' END,p_start,new_end,late,policy_mode,policy_version,prior_state,jsonb_build_object('state','confirmed','starts_at',p_start,'ends_at',new_end,'revision',b.revision+1));
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot
 WHERE b.service_snapshot->>'meeting'='google_meet' ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,kind,role,b.revision+1,snapshot FROM(VALUES('sheet_booking','client_sheet'),('sheet_booking','agency_sheet'),('booking_calendar','calendar')) jobs(kind,role) WHERE kind<>'booking_calendar' OR b.service_snapshot->>'meeting'='google_meet';
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_ack',role,b.revision+1,jsonb_build_object('booking_id',b.id,'reference',b.request_id,
  'service',b.service_snapshot->>'name','starts_at',p_start,'ends_at',new_end,'amount_paise',b.amount_paise,'currency',b.currency,'change_kind','rescheduled') FROM(VALUES('customer'),('client')) roles(role) WHERE role<>'customer' OR b.email IS NOT NULL;
 EXCEPTION WHEN exclusion_violation THEN RETURN jsonb_build_object('code','time_already_reserved');END;
 RETURN jsonb_build_object('code','rescheduled','revision',b.revision+1,'starts_at',p_start,'ends_at',new_end);
END $$;

-- A1f. List (body of 038:734-762). On format 3 every item names its astrologer too: a booking by the
-- name frozen in its snapshot, a closure by her name in the document's first language.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE result jsonb; from_time timestamptz; to_time timestamptz; actor text;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_day IS NULL OR NOT isfinite(p_day) OR p_day<(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date-31
    OR p_day>(clock_timestamp() AT TIME ZONE (appointment_system.current_business()->>'timezone'))::date+366 THEN
   RETURN jsonb_build_object('code','invalid_calendar_date'); END IF;
 from_time:=p_day::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 to_time:=(p_day+1)::timestamp AT TIME ZONE (appointment_system.current_business()->>'timezone');
 WITH page AS (
  SELECT s.id,s.booking_id,s.resource_id,coalesce(b.starts_at,s.starts_at) AS starts_at,coalesce(b.ends_at,s.ends_at) AS ends_at,s.closure_reason,b.full_name,b.state,b.service_snapshot
  FROM appointment_system.slot_claims s LEFT JOIN appointment_system.bookings b ON b.id=s.booking_id
  WHERE s.released_at IS NULL AND (s.booking_id IS NULL OR b.state='confirmed') AND coalesce(b.starts_at,s.starts_at)<to_time AND coalesce(b.ends_at,s.ends_at)>from_time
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
 RETURN result;
END $$;

-- A1g. Close time for everyone (bodies of 038:764-784 and 038:1185-1228): on format 3, as on v2, time
-- is closed per astrologer, with '*' meaning every astrologer (D6); the plain close would close
-- 'default' and is refused.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_calendar_close(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE actor text; result jsonb; active boolean;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
   OR p_end<=p_start OR p_end-p_start>interval '31 days'
   OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF appointment_system.current_business()->'version' IN ('2'::jsonb,'3'::jsonb) THEN RETURN jsonb_build_object('code','upgrade_required'); END IF;
 result:=appointment_system.close_calendar(p_operation,actor,p_reason,p_start,p_end);
 IF result ? 'claim_id' THEN
   SELECT released_at IS NULL INTO active FROM appointment_system.slot_claims WHERE id=(result->>'claim_id')::uuid;
   result:=result||jsonb_build_object('active',active);
 END IF;
 RETURN result;
END $$;

CREATE OR REPLACE FUNCTION appointment_system.close_calendar(p_operation uuid, p_actor text, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE old appointment_system.staff_calendar_actions%ROWTYPE; claim uuid;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(83124,4);
    PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
    IF appointment_system.current_business()->'version' IN ('2'::jsonb,'3'::jsonb) THEN RETURN jsonb_build_object('code','upgrade_required');END IF;
    IF p_operation IS NULL THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('staff-calendar-operation:'||p_operation::text,0));
    SELECT * INTO old FROM appointment_system.staff_calendar_actions WHERE operation_id=p_operation;
    IF FOUND THEN
        IF old.action <> 'close' OR old.actor IS DISTINCT FROM p_actor
           OR old.reason IS DISTINCT FROM p_reason OR old.starts_at IS DISTINCT FROM p_start
           OR old.ends_at IS DISTINCT FROM p_end THEN
            RETURN jsonb_build_object('code','request_conflict');
        END IF;
        RETURN jsonb_build_object('code','existing','claim_id',old.claim_id);
    END IF;
    IF p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
       OR p_end <= p_start OR p_end <= clock_timestamp() OR p_end-p_start>interval '366 days'
       OR coalesce(length(btrim(p_actor)),0) NOT BETWEEN 1 AND 200
       OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 1 AND 500 THEN
        RETURN jsonb_build_object('code','invalid_closure');
    END IF;
    PERFORM appointment_system.lock_capacity_window(p_start,p_end);
    PERFORM appointment_system.expire_relevant(p_start,p_end);
    IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL
        AND tstzrange(starts_at,ends_at,'[)') && tstzrange(p_start,p_end,'[)')) THEN
        RETURN jsonb_build_object('code','time_already_reserved');
    END IF;
    claim := gen_random_uuid();
    BEGIN
        INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at)
          VALUES(claim,p_reason,p_start,p_end);
        INSERT INTO appointment_system.staff_calendar_actions(operation_id,claim_id,action,actor,reason,starts_at,ends_at)
          VALUES(p_operation,claim,'close',p_actor,p_reason,p_start,p_end);
    EXCEPTION WHEN exclusion_violation THEN
        RETURN jsonb_build_object('code','time_already_reserved');
    END;
    RETURN jsonb_build_object('code','closed','claim_id',claim);
END
$$;

-- A1h. Leave per astrologer (body of 041:867-908), in 043's lock pattern: the shared maintenance
-- barrier first (redundant with the caller check's own, kept explicit), the caller check, then the
-- settings locks. On format 3 the targets are the astrologers who are not archived: '*' all of them,
-- a draft included, so time can be closed before she goes live (D6); a saved operation still replays.
CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close_resource(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone, p_resource text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE actor text;spec jsonb;targets text[];target text;ids uuid[]:=ARRAY[]::uuid[];claim uuid;old appointment_system.resource_closure_actions%ROWTYPE;replay boolean:=false;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 IF spec->'version' NOT IN ('2'::jsonb,'3'::jsonb) OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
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
  RETURN jsonb_build_object('code','existing','claim_ids',old.claim_ids,'active',NOT EXISTS(SELECT 1 FROM unnest(old.claim_ids) AS owned(claim_id) LEFT JOIN appointment_system.slot_claims c ON c.id=owned.claim_id WHERE c.id IS NULL OR c.released_at IS NOT NULL));
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.staff_calendar_actions WHERE operation_id=p_operation) THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 PERFORM appointment_system.lock_capacity_window(p_start,p_end);
 PERFORM appointment_system.expire_relevant(p_start,p_end);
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
END $$;

-- A1i. Staff time context (body of 041:853-865), in 043's lock pattern. On format 3 it lists the
-- astrologers who are not archived, by id as on v2, with her name in the document's first language
-- (D7). studio_resolve_time (022) and the owner's support area reach format 3 through it.
CREATE OR REPLACE FUNCTION appointment_system.studio_time_context(p_session text, p_client text, p_origin text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE zone text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN
  RETURN jsonb_build_object('code','access_unavailable');END IF;
 zone:=appointment_system.current_business()->>'timezone';
 RETURN jsonb_build_object('code','ok','timezone',zone,'today',(clock_timestamp() AT TIME ZONE zone)::date)||CASE WHEN appointment_system.current_business()->'version'='2'::jsonb THEN jsonb_build_object('policy_version',2,'resources',(SELECT jsonb_agg(jsonb_build_object('id',r->>'id','name',r->>'name') ORDER BY r->>'id') FROM jsonb_array_elements(appointment_system.current_business()->'resources') r))
  WHEN appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('policy_version',3,'resources',coalesce((SELECT jsonb_agg(jsonb_build_object('id',r->>'id','name',r#>>ARRAY['names',appointment_system.current_business()->'languages'->>0]) ORDER BY r->>'id') FROM jsonb_array_elements(appointment_system.current_business()->'providers') r WHERE r->>'status'<>'archived'),'[]'::jsonb)) ELSE '{}'::jsonb END;
END $$;

-- A1a. The five staff wrappers of 041:823-851 in 043's pattern (D2): the shared maintenance barrier
-- first (redundant with the caller check's own shared 83124/5, migration 030; kept explicit, as in
-- 043), the caller check, then the settings locks of locked_settings_version() instead of
-- refuse_format_3(), then the same entry. A save in flight is waited for; no wrapper waits for 5
-- while holding 4, and the entries' own FOR SHARE joins never meet a save half-way.
CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_cancel(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason);
END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_detail(p_session text, p_client text, p_origin text, p_claim uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_detail(p_session, p_client, p_origin, p_claim);
END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_reschedule(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason, p_start);
END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_calendar_close(p_session, p_client, p_origin, p_operation, p_reason, p_start, p_end);
END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_calendar_list(p_session, p_client, p_origin, p_day, p_after);
END $$;

-- A1j. /api/booking-policy under format 3 (D8): only what a format 3 booking module needs from it and
-- gets nowhere else. No document and no quote_version; required_contacts and booking_verification are
-- exactly the inputs of verification_policy, so the hash still binds them. Reached only through
-- public_policy, which has taken the settings locks; the flag row is read FOR SHARE alone and the
-- document in a separate statement, as 043's entries, so even a direct call never meets a save
-- half-way. Not granted to anyone.
CREATE FUNCTION appointment_system.entry_public_policy_v3() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.intake_settings%ROWTYPE; spec jsonb;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('settings_version',3,'server_now',clock_timestamp(),'schedule_browsing_open',saved.schedule_browsing_open,
  'booking_verification_policy_hash',appointment_system.verification_policy(spec),
  'required_contacts',spec->'required_contacts','booking_verification',spec->'booking_verification');
END $$;

-- public_policy (001) in 043's pattern: format 3 gets the narrow answer above; v1 and v2 keep
-- entry_public_policy, whose locked join now always finds its row (it had no lock before it, 041).
-- entry_public_policy itself still refuses format 3, so no path hands out a format 3 document.
CREATE OR REPLACE FUNCTION appointment_system.public_policy() RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN RETURN appointment_system.entry_public_policy_v3(); END IF;
 RETURN appointment_system.entry_public_policy();
END $$;

-- A1k. Removals (D9, factory rule 8.5). The scheduling snapshot handed the whole document and every
-- live claim to the web role and had no caller; refuse_format_3() has none once the wrappers above
-- are re-made. refuse_format_3_enquiry() stays for the email-code enquiry entries (041).
DROP FUNCTION appointment_system.api_scheduling_snapshot(timestamp with time zone,timestamp with time zone);
DROP FUNCTION appointment_system.entry_api_scheduling_snapshot(timestamp with time zone,timestamp with time zone);
DROP FUNCTION appointment_system.refuse_format_3();

REVOKE ALL ON FUNCTION appointment_system.entry_public_policy_v3() FROM PUBLIC;
RESET ROLE;
