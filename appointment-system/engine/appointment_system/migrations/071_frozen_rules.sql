-- Chunk 03, lane F (its plan, section 7, P6;
-- build map 10 sections 7.3, 11 and 14 items 7 and 10): rules kept with each booking, and who asked. In one migration:
--   1. staff_appointment_actions.asked_by: who asked for a cancellation (`visitor`, `client`, `provider` or `support`),
--      nullable, given by the master only (plug_master_scope), stored on that cancel's own action row and never answered
--      (RD-49: no answer, email, message, record copy or screen carries it; kept and removed with the action records);
--   2. the change rule each booking follows is read from the booking's OWN saved policy document (bookings.policy_version,
--      the digest of the document it was booked under, never changed; booking_policies rows are only ever inserted), not
--      from the website's current one: entry_studio_appointment_cancel, entry_studio_appointment_reschedule,
--      studio_move_times and staff_appointment_answer read appointment_change_mode(<the booking's own document>) and
--      record that document's version as the action's change_policy_version. appointment_change_mode keeps reading
--      versions 1 to 3 (a reader of saved documents: a 1.x booking keeps its own rule after the move). Free times and the
--      move still follow the website's current hours, people and time zone (resource_schedule_starts is passed the current
--      document, as before). No new member, no snapshot change, no fallback, no backfill (J4);
--   3. studio_appointment_cancel (the wrapper, last made in 060) and entry_studio_appointment_cancel take the eighth
--      argument p_asked_by: the wrapper's is optional (DEFAULT NULL), so every seven-argument caller (the provider store,
--      entry_control_obligation_action) is unchanged (build map 10 section 14 item 10: the Store method keeps its arity);
--   4. the settings-document version 1/2 branches of these four functions removed (plan section 0; build map 10 section 0
--      rule 4): what the website does under a saved document of version 1 or 2. The arms that read rows frozen under
--      versions 1 and 2 stay (the cancel's facts_version 2 amount, the detail's facts_version 2 facts: permanent readers);
--   5. staff_appointment_answer: a version 1 booking's detail gains `resource_id` (its column; `default` for a moved
--      one-provider website, as facts version 2 already has), and a booking moved from 1.x shows the booking number the
--      move gave it (069's operator_number_open_bookings; build map 10 request M-5), never through booking_receipt_facts,
--      whose receipts stay byte-identical.
-- Unchanged: RD-60 (the master's moves are free of the late-change limits), RD-50 and RD-66 (clients mark "Didn't take
-- place" from the start to 30 days after it; the master at any time), "Didn't take place" sends nothing. Re-made functions
-- copy their running definitions (pg_get_functiondef on a database migrated to 070) with only the named changes. No timer,
-- schedule or request-limit scope is added. Lock order (unchanged): 83124/5, the caller check, 83124/4, then the rows.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- 1. Who asked. Existing rows (1.x cancels included) are NULL and pass the check.
ALTER TABLE appointment_system.staff_appointment_actions ADD COLUMN asked_by text,
 ADD CONSTRAINT staff_appointment_actions_asked_by_check
  CHECK (asked_by IS NULL OR asked_by IN ('visitor','client','provider','support'));
COMMENT ON COLUMN appointment_system.staff_appointment_actions.asked_by IS
 'Who asked for this cancellation, as the master said (071, plan chunk 03 section 7.2): stored only, never answered (RD-49).';

-- 2a. Re-made from the running definition (last text 068 4c). Changes: the eighth argument p_asked_by (one of the four
-- words; refused `invalid_change` otherwise; refused `not_allowed` unless the master, plug_master_scope; stored on the
-- cancel's action row; a replay with a different one is `request_conflict`); the change mode is the booking's own policy
-- document's, recorded with that document's version; the website-document version 1/2 arm (`NOT format3 AND
-- legacy_notice`) removed, so every cancel follows the format 3 rules (the website's current document was read for nothing
-- else; the wrapper already holds intake_settings FOR SHARE, locked_settings_version). The facts_version 2 amount stays.
DROP FUNCTION appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text);
DROP FUNCTION appointment_system.entry_studio_appointment_cancel(text,text,text,uuid,uuid,integer,text);
CREATE FUNCTION appointment_system.entry_studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_asked_by text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;instant timestamptz;guidance text;spec jsonb;snapshot jsonb;old_snapshot jsonb;scope jsonb;
 started boolean;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 OR (p_asked_by IS NOT NULL AND p_asked_by NOT IN ('visitor','client','provider','support')) THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 -- 071: only the master says who asked (RD-49; build map 10 section 7.3).
 IF p_asked_by IS NOT NULL AND NOT appointment_system.plug_master_scope(scope) THEN RETURN jsonb_build_object('code','not_allowed'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 -- 071 (P6): the booking's own saved policy document (its policy_version never changes).
 SELECT s.booking_id,bk.context_id,bk.policy_version,p.specification INTO booking,context,policy_version,spec FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id
  JOIN appointment_system.booking_policies p ON p.version=bk.policy_version WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'cancel' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision OR old.reason IS DISTINCT FROM p_reason
  OR old.asked_by IS DISTINCT FROM p_asked_by THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','cancelled','revision',old.revision,'policy_guidance',old.policy_guidance,
   'did_not_take_place',coalesce((SELECT cancelled_at>=old.starts_at FROM appointment_system.bookings WHERE id=old.booking_id),false));
 END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.state<>'confirmed' OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 IF b.starts_at>instant AND NOT appointment_system.plug_master_scope(scope) THEN
  RETURN jsonb_build_object('code','cancel_not_started'); END IF;
 IF b.starts_at+interval '30 days'<instant AND NOT appointment_system.plug_master_scope(scope) THEN
  RETURN jsonb_build_object('code','cancel_too_late'); END IF;
 started:=b.starts_at<=instant;
 guidance:=CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN policy_mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=instant+interval '24 hours' THEN 'full_refund_review' WHEN b.starts_at>=instant+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END;
 prior_state:=jsonb_build_object('state',b.state,'starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision);
 old_snapshot:=appointment_system.booking_snapshot(b.id);
 snapshot:=old_snapshot||jsonb_build_object('revision',b.revision+1,'state','cancelled','cancelled_at',instant)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('amount_due_paise',0) ELSE '{}'::jsonb END;
 INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,previous_revision,revision,starts_at,notice_seconds,policy_guidance,change_policy_mode,change_policy_version,before_state,after_state,asked_by)
 VALUES(p_operation,p_claim,b.id,'cancel',actor,p_reason,b.revision,b.revision+1,b.starts_at,floor(extract(epoch FROM b.starts_at-instant))::bigint,guidance,policy_mode,policy_version,prior_state,jsonb_build_object('state','cancelled','starts_at',b.starts_at,'ends_at',b.ends_at,'revision',b.revision+1),p_asked_by);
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
 IF b.payment_method='online' AND b.amount_paise>0
  AND EXISTS(SELECT 1 FROM appointment_system.accepted_payments WHERE booking_id=b.id)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o JOIN appointment_system.accepted_payments a
   ON a.booking_id=o.booking_id AND a.payment_id=o.payment_id AND a.merchant_id=o.merchant_id AND a.mode=o.mode
   WHERE o.booking_id=b.id AND o.status='refunded' AND o.amount_paise>0 AND o.refunded_paise=o.amount_paise) THEN
  INSERT INTO appointment_system.booking_refund_items(booking_id,operation_id,cause,amount_paise,currency)
  VALUES(b.id,p_operation,CASE WHEN started THEN 'did_not_take_place' ELSE 'cancelled' END,b.amount_paise,b.currency)
  ON CONFLICT(booking_id) DO NOTHING;
 END IF;
 PERFORM appointment_system.record_staff_access(scope,'cancelled',b.id,NULL,NULL,NULL);
 RETURN jsonb_build_object('code','cancelled','revision',b.revision+1,'policy_guidance',guidance,'did_not_take_place',started);
END $function$;
REVOKE ALL ON FUNCTION appointment_system.entry_studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text) FROM PUBLIC;

-- 2b. The wrapper, re-made from its running definition (last text 060), with only the optional eighth argument passed on.
CREATE FUNCTION appointment_system.studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_asked_by text DEFAULT NULL)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company','provider']);
 PERFORM appointment_system.locked_settings_version();
 RETURN appointment_system.entry_studio_appointment_cancel(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason, p_asked_by);
END $function$;
REVOKE ALL ON FUNCTION appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text)
 TO appointment_system_company_access,appointment_system_provider_access;

-- 3. Re-made from the running definition (last text 063 5f). Changes: the change mode (the late limits, the guidance, the
-- deadline) is the booking's own policy document's, recorded with that document's version (the redundant second reading
-- of the mode from the website's document removed); the website's current document still gives the hours, the people,
-- her gap and the time zone; the website-document version 1/2 branches removed (`format3`: the provider-row lock, her
-- timing, the started test, the master's freedom, the people check and the closed-time answer are format 3's always;
-- the version 2 `resources` check goes).
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;provider text;instant timestamptz;spec jsonb;own jsonb;local_start timestamp;offer record;new_end timestamptz;deadline timestamptz;late boolean;old_snapshot jsonb;snapshot jsonb;
 timing jsonb;scope jsonb;unlimited boolean;old_claim tstzrange;closed boolean:=false;
BEGIN
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 actor:=scope->>'actor';
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_start IS NULL OR NOT isfinite(p_start) OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 -- Her id (resource_id) cannot change (043's protect_booking_resource), so it is known before the booking row is read.
 -- 071 (P6): so is the booking's own saved policy document (its policy_version never changes).
 SELECT s.booking_id,bk.context_id,bk.resource_id,bk.policy_version,p.specification INTO booking,context,provider,policy_version,own FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id
  JOIN appointment_system.booking_policies p ON p.version=bk.policy_version WHERE s.id=p_claim
  AND appointment_system.staff_sees(scope,bk.resource_id);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 SELECT p.specification INTO spec FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','time_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(own);
 unlimited:=appointment_system.plug_master_scope(scope);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 -- Format 3 (D5): her row before her hours are read, after the context and before the capacity window, as checkout (S16).
 PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE;
 IF appointment_system.staff_scope(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'reschedule' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision
  OR old.reason IS DISTINCT FROM p_reason OR old.new_starts_at IS DISTINCT FROM p_start THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','rescheduled','revision',old.revision,'starts_at',old.new_starts_at,'ends_at',old.new_ends_at,
   'old_time_closed',coalesce(old.after_state->'old_time_closed','false'::jsonb));
 END IF;

 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking;
 -- Format 3 (session 3.1, D-100/D-103): her own gap after, the same effective value her starts below
 -- are found with (resource_schedule_starts).
 timing:=appointment_system.provider_timing(spec,provider);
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
 IF b.state<>'confirmed' OR b.starts_at<=instant OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL)
 THEN RETURN jsonb_build_object('code','appointment_unavailable');END IF;
 IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN RETURN jsonb_build_object('code','resource_unavailable'); END IF;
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
  closed:=EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE booking_id IS NULL AND released_at IS NULL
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
 RETURN jsonb_build_object('code','rescheduled','revision',b.revision+1,'starts_at',p_start,'ends_at',new_end,'old_time_closed',closed);
END $function$;

-- 4. Re-made from the running definition (last text 068 4b). Changes: the change mode (the late limits and the deadline)
-- is the booking's own policy document's; the website's current document still gives the hours, the people and the time
-- zone (resource_schedule_starts); the website-document version gate removed (only format 3 websites remain).
CREATE OR REPLACE FUNCTION appointment_system.studio_move_times(p_session text, p_client text, p_origin text, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE scope jsonb;spec jsonb;own jsonb;b appointment_system.bookings%ROWTYPE;instant timestamptz;policy_mode text;unlimited boolean;
 late boolean;deadline timestamptz;today date;duration integer;times jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['company','provider']);
 PERFORM appointment_system.locked_settings_version();
 scope:=appointment_system.staff_scope(p_session,p_client,p_origin);
 IF scope IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_claim IS NULL THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 -- 071 (P6): the booking's own saved policy document must be there to read its change rule.
 SELECT bk.* INTO b FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id
 WHERE s.id=p_claim AND appointment_system.staff_sees(scope,bk.resource_id)
  AND EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=bk.policy_version);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT p.specification INTO own FROM appointment_system.booking_policies p WHERE p.version=b.policy_version;
 SELECT p.specification INTO spec FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p
  ON p.version=s.policy_version WHERE s.singleton;
 policy_mode:=appointment_system.appointment_change_mode(own);
 unlimited:=appointment_system.plug_master_scope(scope);
 instant:=clock_timestamp();
 IF b.state<>'confirmed' OR b.starts_at<=instant
  OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN
  RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived') THEN
  RETURN jsonb_build_object('code','resource_unavailable'); END IF;
 late:=policy_mode='legacy_notice' AND b.starts_at<instant+interval '12 hours' AND NOT unlimited;
 IF late AND (b.preparation->'_legacy_late_reschedule_used'='true'::jsonb OR EXISTS(SELECT 1
  FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND late_exception)) THEN
  RETURN jsonb_build_object('code','late_reschedule_used'); END IF;
 IF late AND b.original_starts_at IS NULL AND b.reschedule_deadline_at IS NULL THEN
  RETURN jsonb_build_object('code','original_time_review_required'); END IF;
 deadline:=CASE WHEN policy_mode='legacy_notice' AND NOT unlimited THEN coalesce(b.reschedule_deadline_at,
  CASE WHEN late THEN b.original_starts_at+interval '14 days' END) END;
 today:=(instant AT TIME ZONE (spec->>'timezone'))::date;
 duration:=(extract(epoch FROM b.ends_at-b.starts_at)/60)::integer;
 SELECT coalesce(jsonb_agg(jsonb_build_object('starts_at',o.starts_at,'ends_at',o.ends_at) ORDER BY o.starts_at),'[]'::jsonb) INTO times
 FROM generate_series(0,13) n CROSS JOIN LATERAL appointment_system.resource_schedule_starts(spec,b.resource_id,duration,
  today+n,instant,deadline) o
 WHERE o.starts_at<>b.starts_at AND NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c
  LEFT JOIN appointment_system.bookings h ON h.id=c.booking_id
  WHERE c.id<>p_claim AND c.released_at IS NULL AND c.resource_id=b.resource_id
   AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(o.occupied_start,o.occupied_end,'[)')
   AND NOT (h.state IS NOT DISTINCT FROM 'held' AND h.hold_expires_at<=instant));
 RETURN jsonb_build_object('code','ok','claim_id',p_claim,'provider_id',b.resource_id,'revision',b.revision,
  'starts_at',b.starts_at,'times',times);
END $function$;

-- 5. Re-made from the running definition (last text 068 4e). Changes: `appointment_changes` and the guidance follow the
-- booking's own policy document; `can_cancel` and `can_reschedule` are format 3's always (the website-document version
-- 1/2 arms removed; the website's current document still names who is archived); a booking without facts version 2 (a
-- version 1 booking) gains `resource_id`; a booking whose snapshot is not format 3 shows the booking number the move gave
-- it (069), never through booking_receipt_facts. The facts_version 2 facts stay (a permanent reader of 1.x rows too).
CREATE OR REPLACE FUNCTION appointment_system.staff_appointment_answer(p_scope jsonb, p_claim uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE b appointment_system.bookings%ROWTYPE; spec jsonb; mode text; live boolean;
BEGIN
 SELECT booking.* INTO b FROM appointment_system.bookings booking JOIN appointment_system.slot_claims s ON s.booking_id=booking.id
 WHERE s.id=p_claim AND appointment_system.staff_sees(p_scope,s.resource_id)
  AND EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=booking.policy_version);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 spec:=appointment_system.current_business();
 mode:=appointment_system.appointment_change_mode((SELECT p.specification FROM appointment_system.booking_policies p WHERE p.version=b.policy_version));
 live:=b.state='confirmed' AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL);
 RETURN jsonb_build_object('appointment_changes',mode,'code','ok','claim_id',p_claim,'revision',b.revision,'state',b.state,'name',b.full_name,
 'service',b.service_snapshot->>'name','reference',b.request_id,'starts_at',b.starts_at,'ends_at',b.ends_at,
 'can_cancel',live AND (appointment_system.plug_master_scope(p_scope) OR (b.starts_at<=clock_timestamp()
   AND b.starts_at+interval '30 days'>=clock_timestamp())),
 'can_reschedule',live AND b.starts_at>clock_timestamp() AND EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') r WHERE r->>'id'=b.resource_id AND r->>'status'<>'archived'),
 'policy_guidance',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE jsonb_build_object('resource_id',b.resource_id) END
 ||CASE WHEN b.booking_number IS NOT NULL AND NOT coalesce(b.service_snapshot->'settings_version'='3'::jsonb,false) THEN jsonb_build_object('booking_number',b.booking_number) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for)
   ||appointment_system.staff_booking_facts(b,p_scope,clock_timestamp()) ELSE '{}'::jsonb END;
END $function$;

RESET ROLE;
