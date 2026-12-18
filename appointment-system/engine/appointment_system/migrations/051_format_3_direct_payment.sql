-- Pay her at the consultation: the stored method `direct` through every reader (session 3.2 of Project 005,
-- plan 4.12 and 4.14-4.16; spec S5, S12, S13; decisions D-96, D-129 (5); calls C20, C22, C25-C27).
-- A direct booking is confirmed at once with no hold, no order and nothing paid online (checkout's direct
-- branch, 050). Version 2's pay-at-the-clinic (`at_clinic`) keeps its behaviour, codes and words exactly:
-- every body below is the latest copy of its source with `payment_method='at_clinic'` read through
-- paid_outside(), and `direct` given its own neutral code only where a stored code names the clinic.
-- Earlier migrations and saved records stay unchanged; functions change only by CREATE OR REPLACE,
-- each keeping its signature, owner, grants and attributes.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- C25: one helper for every reader of a booking paid outside the website (at the clinic or to her directly).
CREATE FUNCTION appointment_system.paid_outside(p_method text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT p_method IN ('at_clinic','direct')
$$;

-- The stored method (038:8, spec S12): `direct` joins; like `at_clinic` it has no hold and is only ever
-- confirmed or cancelled (038:14-16, the clinic's arm unchanged); it exists only under format 3, whose
-- frozen terms say so (043's booking_terms_v3: `settings_version` 3). The method never changes (043:17-26).
ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_payment_method_check;
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_payment_method_check
 CHECK(payment_method IN ('online','at_clinic','direct'));
ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_payment_hold;
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_payment_hold CHECK
 ((payment_method='online' AND hold_expires_at IS NOT NULL) OR
  (payment_method='at_clinic' AND hold_expires_at IS NULL AND state IN ('confirmed','cancelled')) OR
  (payment_method='direct' AND hold_expires_at IS NULL AND state IN ('confirmed','cancelled')));
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_direct_format_3
 CHECK(payment_method<>'direct' OR coalesce(service_snapshot->'settings_version'='3'::jsonb,false));

-- The support change's codes (038:1230-1235): a contact correction on a direct booking stores
-- staff_confirmed_direct_booking under the clinic's own conditions (no payment id, no historical
-- operation, a contact correction only). The other three arms unchanged.
ALTER TABLE appointment_system.receipt_recoveries DROP CONSTRAINT receipt_recoveries_verification_method_check;
ALTER TABLE appointment_system.receipt_recoveries ADD CONSTRAINT receipt_recoveries_verification_method_check CHECK(
 (verification_method='existing_phone_callback' AND verified_payment_id IS NOT NULL AND historical_operation_id IS NULL) OR
 (verification_method='staff_confirmed_clinic_booking' AND verified_payment_id IS NULL AND historical_operation_id IS NULL AND action='contact_correction') OR
 (verification_method='staff_confirmed_direct_booking' AND verified_payment_id IS NULL AND historical_operation_id IS NULL AND action='contact_correction') OR
 (verification_method='retained_staff_operation' AND verified_payment_id IS NULL AND historical_operation_id=operation_id
  AND historical_operation_id IS NOT NULL AND previous_email IS NULL AND previous_phone IS NULL AND new_email IS NULL AND new_phone IS NULL));

-- Her payment route (C22; latest copy moves from 042:37-40). Online needs the site's and her own switch;
-- otherwise she is paid at the consultation (`direct`); never null, so public_read_bookable's route test
-- (042:71) no longer closes anyone and her readiness (public_read_provider_ready, 050) is the one gate:
-- for `direct` it asks public_read_direct_ready, which answers false until the messages session builds
-- the visitor's phone-code lane (plan 4.17). It reads no table, so it stays IMMUTABLE.
-- Not refreshed: under 050's readiness a provider on the direct route reads closed before and after this
-- change (payment null, rule talk), and an online provider's answer is unchanged, so the read cannot change.
CREATE OR REPLACE FUNCTION appointment_system.public_read_payment(p_spec jsonb,p_provider jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_spec#>'{site,online_payment}'='true'::jsonb AND p_provider#>'{payment,online}'='true'::jsonb THEN 'online' ELSE 'direct' END
$$;

-- A1. The booking snapshot (body of 038:569-583): the amount due at the consultation, as at the clinic.
CREATE OR REPLACE FUNCTION appointment_system.booking_snapshot(p_booking uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object(
 'facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name',
 'payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,
 'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration') ELSE '{}'::jsonb END || jsonb_build_object('id',id,'request_id',request_id,'revision',revision,'state',state,
  'service_snapshot',service_snapshot,'starts_at',starts_at,'ends_at',ends_at,'practice_timezone',practice_timezone,
  'calendar_protocol',calendar_protocol,'policy_version',policy_version,'service_id',service_id,'verification_policy_revision',(SELECT appointment_system.verification_policy(specification) FROM appointment_system.booking_policies WHERE version=b.policy_version),'meet_url',(SELECT meet_url FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready'),'payment_identity',(SELECT jsonb_build_object('merchant_id',merchant_id,'mode',mode,'credential_version',credential_version,'provider_order_id',provider_order_id) FROM appointment_system.payment_orders WHERE booking_id=b.id),'created_at',created_at,'cancelled_at',cancelled_at,'original_starts_at',original_starts_at,'full_name',full_name,'email',email,'phone',phone,
  'amount_paise',amount_paise,'currency',currency,'preparation',preparation,
  'questions',coalesce((service_snapshot->>'questions')::integer,1),
  'payment_reference',(SELECT a.payment_id FROM appointment_system.accepted_payments a WHERE a.booking_id=b.id))
 FROM appointment_system.bookings b WHERE id=p_booking
$$;

-- A2. The receipt facts (body of 038:585-640): order not_required and the amount due as at the clinic; the
-- payment state due_to_provider beside due_at_clinic; and, for a direct booking only, her note as frozen
-- at checkout (spec S5, plan 4.15; the key is absent for every other booking).
CREATE OR REPLACE FUNCTION appointment_system.booking_receipt_facts(p_booking appointment_system.bookings,p_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object(
 'facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name',
 'payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,
 'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration') ELSE '{}'::jsonb END || jsonb_build_object(
  'request_id',b.request_id,'booking_revision',b.revision,'meeting_mode',b.service_snapshot->>'meeting',
'state',b.state,'order_state',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'not_required' ELSE p.state END,'attempted_at',p.attempted_at,
        'provider_order_id',p.provider_order_id,'resolution',p.resolution,'resolved_at',p.resolved_at,
        'hold_expires_at',b.hold_expires_at,'service_name',b.service_snapshot->>'name',
        'amount_paise',b.amount_paise,'currency',b.currency,'starts_at',b.starts_at,'ends_at',b.ends_at,
        'practice_timezone',b.practice_timezone,
        'payment_state',CASE WHEN b.payment_method='at_clinic' THEN 'due_at_clinic' WHEN b.payment_method='direct' THEN 'due_to_provider'
          WHEN EXISTS(SELECT 1 FROM appointment_system.payment_cases WHERE booking_id=b.id AND resolved_at IS NULL) THEN 'needs_attention'
          WHEN amounts.captured_paise>0 AND amounts.refunded_paise>=amounts.captured_paise THEN 'refunded'
          WHEN amounts.refunded_paise>0 THEN 'partially_refunded'
          WHEN EXISTS(SELECT 1 FROM appointment_system.accepted_payments WHERE booking_id=b.id) THEN 'captured'
          WHEN EXISTS(SELECT 1 FROM appointment_system.payment_observations WHERE booking_id=b.id AND status='captured' AND captured) THEN 'captured'
          WHEN EXISTS(SELECT 1 FROM (
            SELECT DISTINCT ON (merchant_id,mode,payment_id) status
            FROM appointment_system.payment_observations WHERE booking_id=b.id
            ORDER BY merchant_id,mode,payment_id,observed_at DESC,
              CASE status WHEN 'refunded' THEN 5 WHEN 'captured' THEN 4
                WHEN 'failed' THEN 3 WHEN 'authorized' THEN 2 ELSE 1 END DESC,id DESC
          ) latest WHERE status IN ('created','authorized')) THEN 'pending'
          WHEN EXISTS(SELECT 1 FROM appointment_system.payment_observations WHERE booking_id=b.id AND status='failed') THEN 'failed_observed'
          ELSE 'unobserved' END,
        'captured_paise',coalesce(amounts.captured_paise,0),'refunded_paise',coalesce(amounts.refunded_paise,0),
        'payment_checked_at',(SELECT max(observed_at) FROM appointment_system.payment_observations WHERE booking_id=b.id),
        'meeting_state',CASE
          WHEN b.state='cancelled' THEN 'cancelled' WHEN b.service_snapshot->>'meeting' IN ('internal','in_person') THEN 'not_created'
          WHEN EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE booking_id=b.id AND booking_revision=b.revision
                       AND kind='booking_calendar' AND state='needs_review') THEN 'needs_attention'
          WHEN b.state='confirmed' AND EXISTS(SELECT 1 FROM appointment_system.meeting_events WHERE booking_id=b.id
                       AND booking_revision=b.revision AND state='ready') THEN 'ready'
          WHEN b.state='confirmed' THEN 'preparing' ELSE 'not_created' END,
        'meet_url',CASE WHEN b.state='confirmed' THEN (SELECT meet_url FROM appointment_system.meeting_events
          WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready') ELSE NULL END,
        'acknowledgement_state',CASE WHEN b.email IS NULL THEN 'not_requested' ELSE coalesce((SELECT appointment_system.email_delivery_state(id) FROM appointment_system.delivery_jobs WHERE booking_id=b.id
           AND booking_revision=b.revision AND kind='booking_ack' AND recipient_role='customer'),'not_queued') END,
        'meeting_email_state',CASE WHEN b.email IS NULL THEN 'not_requested' ELSE coalesce((SELECT appointment_system.email_delivery_state(id) FROM appointment_system.delivery_jobs WHERE booking_id=b.id
           AND booking_revision=b.revision AND kind='booking_details' AND recipient_role='customer'),'not_queued') END
 )||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') ELSE '{}'::jsonb END FROM (SELECT (p_booking).*) b
 LEFT JOIN appointment_system.payment_orders p ON p.booking_id=b.id

      LEFT JOIN LATERAL (
        SELECT accepted.amount_paise AS captured_paise,coalesce(max(o.refunded_paise),0) AS refunded_paise
        FROM appointment_system.accepted_payments a
        JOIN appointment_system.payment_observations accepted ON accepted.id=a.observation_id
        JOIN appointment_system.payment_observations o ON o.booking_id=a.booking_id AND o.merchant_id=a.merchant_id
          AND o.mode=a.mode AND o.payment_id=a.payment_id
        WHERE a.booking_id=b.id
        GROUP BY accepted.amount_paise
      ) amounts ON true

$$;

-- A3. The email claim (body of 038:876-931): the amount due as at the clinic; a direct booking's message
-- facts also carry her frozen note, so the confirmation can show it (plan 4.14; never a payment detail).
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_email_delivery() RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; candidate record; link text;
BEGIN
 FOR candidate IN SELECT id,booking_id FROM appointment_system.delivery_jobs
   WHERE appointment_system.is_email_job(kind,recipient_role) AND state IN ('pending','retry_wait','delivery_unknown','processing')
   AND next_attempt_at<=clock_timestamp() AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp())
   ORDER BY next_attempt_at,id LIMIT 20 LOOP
  SELECT * INTO b FROM appointment_system.bookings WHERE id=candidate.booking_id FOR SHARE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=candidate.id
    AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
    AND(lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  IF j.provider_id IS NOT NULL THEN
    UPDATE appointment_system.delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF j.kind<>'payment_review' AND (j.booking_revision<>b.revision OR
    (j.kind='booking_cancelled' AND b.state<>'cancelled') OR (j.kind<>'booking_cancelled' AND b.state<>'confirmed')) THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
      last_error_code='email_obsolete_revision',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
    CONTINUE;
  END IF;
  IF coalesce(j.send_deadline_at,CASE WHEN j.kind IN ('booking_ack','booking_details') THEN b.starts_at ELSE clock_timestamp()+interval '24 hours' END)<=clock_timestamp() THEN
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN first_attempt_at IS NULL THEN 'suppressed' ELSE 'needs_review' END,
     last_error_code='email_deadline_passed',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE;
  END IF;
  IF j.kind IN ('booking_details','booking_receipt') AND b.service_snapshot->>'meeting'='google_meet' THEN
    SELECT meet_url INTO link FROM appointment_system.meeting_events WHERE booking_id=b.id AND booking_revision=b.revision AND state='ready';
    IF link IS NULL THEN
      IF j.kind='booking_receipt' AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE booking_id=b.id
       AND booking_revision=b.revision AND kind='booking_calendar' AND state='needs_review') THEN
       UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='email_meeting_unavailable',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
      ELSE
       UPDATE appointment_system.delivery_jobs SET next_attempt_at=least(clock_timestamp()+interval '30 seconds',coalesce(send_deadline_at,b.starts_at)) WHERE id=j.id;
      END IF;
      CONTINUE;
    END IF;
  END IF;
  IF j.attempts>=20 THEN UPDATE appointment_system.delivery_jobs SET state='needs_review',last_error_code='job_attempt_limit',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE; END IF;
  UPDATE appointment_system.delivery_jobs SET state='processing',lease_token=gen_random_uuid(),
    lease_expires_at=clock_timestamp()+interval '90 seconds',attempts=attempts+1,
    send_deadline_at=coalesce(send_deadline_at,CASE WHEN kind IN ('booking_ack','booking_details') THEN b.starts_at
      ELSE clock_timestamp()+interval '24 hours' END),
    destination=coalesce(destination,CASE WHEN recipient_role='customer' THEN b.email WHEN recipient_role='resource' THEN appointment_system.installation_value('resource_notifications.'||b.resource_id) WHEN recipient_role='agency' THEN appointment_system.installation_value('owners.agency_email') ELSE appointment_system.installation_value('owners.client_email') END),
    payload=CASE WHEN message_snapshot IS NULL AND first_attempt_at IS NULL THEN coalesce(payload,'{}'::jsonb)||jsonb_build_object('booking_id',b.id,'reference',b.request_id,'service',b.service_snapshot->>'name',
      'starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,'practice_timezone',b.practice_timezone,'meeting',b.service_snapshot->>'meeting',
      'meet_url',CASE WHEN kind IN ('booking_details','booking_receipt') THEN link ELSE NULL END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration')||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') ELSE '{}'::jsonb END ELSE '{}'::jsonb END ELSE payload END
    WHERE id=j.id RETURNING * INTO j;
  RETURN to_jsonb(j);
 END LOOP;
 RETURN NULL;
END $$;

-- A4. The staff contact correction (body of 038:1237-1294): a booking paid outside the website takes no
-- payment id; a direct booking stores its own code, staff_confirmed_direct_booking, beside the clinic's.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_support_change(p_session text, p_client text, p_origin text, p_operation uuid, p_reference uuid, p_revision integer, p_action text, p_reason text, p_payment text, p_email text, p_phone text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE actor text;prior appointment_system.receipt_recoveries%ROWTYPE;b appointment_system.bookings%ROWTYPE;context uuid;instant timestamptz;old_snapshot jsonb;snapshot jsonb;new_revision integer; frozen_email_required boolean;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL OR actor LIKE 'agency:%' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 IF p_operation IS NULL OR p_reference IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR p_action IS NULL OR p_action<>'contact_correction' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]'
 OR (p_payment IS NOT NULL AND p_payment !~ '^pay_[A-Za-z0-9]{1,64}$')
 OR (p_action='contact_correction' AND((p_email IS NOT NULL AND (length(p_email) NOT BETWEEN 3 AND 254 OR p_email ~ '[[:cntrl:]]' OR p_email !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$')) OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$')) THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 SELECT context_id INTO context FROM appointment_system.bookings WHERE request_id=p_reference;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_reference FOR UPDATE;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO prior FROM appointment_system.receipt_recoveries WHERE operation_id=p_operation;
 IF FOUND THEN
  IF prior.request_id<>p_reference OR prior.actor<>actor OR prior.action<>p_action OR prior.reason<>p_reason OR prior.previous_revision<>p_revision OR prior.verified_payment_id IS DISTINCT FROM p_payment
  OR prior.new_email IS DISTINCT FROM p_email OR prior.new_phone IS DISTINCT FROM p_phone THEN RETURN jsonb_build_object('code','request_conflict');END IF;
  RETURN jsonb_build_object('code','contact_corrected','revision',prior.revision,'operation_id',p_operation,'reference',prior.request_id);
 END IF;
 IF p_action='contact_correction' THEN
  SELECT (specification#>>'{booking_verification,email}')::boolean INTO frozen_email_required
   FROM appointment_system.booking_policies WHERE version=b.policy_version;
  IF frozen_email_required IS NULL OR (frozen_email_required AND p_email IS NULL) THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 END IF;
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed');END IF;
 instant:=clock_timestamp();
 IF b.state='held' OR (appointment_system.paid_outside(b.payment_method) AND p_payment IS NOT NULL) OR (b.payment_method='online' AND (p_payment IS NULL OR NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o JOIN appointment_system.payment_orders p ON p.booking_id=o.booking_id
 WHERE o.booking_id=b.id AND o.payment_id=p_payment AND o.merchant_id=p.merchant_id AND o.mode=p.mode AND o.provider_order_id=p.provider_order_id
 AND o.currency=b.currency AND o.amount_paise>0 AND(o.captured OR o.refunded_paise>0)))) THEN RETURN jsonb_build_object('code','support_verification_unavailable');END IF;
 IF (SELECT count(*) FROM appointment_system.receipt_recoveries WHERE request_id=b.request_id AND created_at>instant-interval '1 hour')>=3 THEN RETURN jsonb_build_object('code','support_wait');END IF;
 IF p_action='contact_correction' AND(b.state<>'confirmed' OR b.starts_at<=instant OR (b.email IS NOT DISTINCT FROM p_email AND b.phone IS NOT DISTINCT FROM p_phone)) THEN RETURN jsonb_build_object('code','invalid_change');END IF;
 new_revision:=b.revision+CASE WHEN p_action='contact_correction' THEN 1 ELSE 0 END;
 UPDATE appointment_system.receipt_recoveries SET superseded_at=instant WHERE request_id=b.request_id AND superseded_at IS NULL;
 INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,previous_revision,revision,previous_email,previous_phone,new_email,new_phone,verification_method)
 VALUES(p_operation,b.request_id,p_action,actor,p_reason,p_payment,b.revision,new_revision,CASE WHEN p_action='contact_correction' THEN b.email END,CASE WHEN p_action='contact_correction' THEN b.phone END,p_email,p_phone,CASE WHEN b.payment_method='at_clinic' THEN 'staff_confirmed_clinic_booking' WHEN b.payment_method='direct' THEN 'staff_confirmed_direct_booking' ELSE 'existing_phone_callback' END) RETURNING * INTO prior;
 -- Contact correction revokes the old receipt; lookup reads the corrected phone.
 -- No replacement receipt secret or customer code is issued.
 UPDATE appointment_system.bookings SET receipt_revoked_at=instant WHERE id=b.id;
 IF p_action='contact_correction' THEN
  old_snapshot:=appointment_system.booking_snapshot(b.id);
  UPDATE appointment_system.bookings SET email=p_email,phone=p_phone,revision=new_revision WHERE id=b.id;
  snapshot:=appointment_system.booking_snapshot(b.id);
  IF b.service_snapshot->>'meeting'='google_meet' THEN
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  VALUES(gen_random_uuid(),b.id,'booking_cancelled','calendar',b.revision,old_snapshot) ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  END IF;
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,kind,role,new_revision,snapshot FROM(VALUES('sheet_booking','client_sheet'),('sheet_booking','agency_sheet'),('booking_calendar','calendar'))jobs(kind,role) WHERE kind<>'booking_calendar' OR b.service_snapshot->>'meeting'='google_meet';
  INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
  SELECT gen_random_uuid(),b.id,'booking_ack',role,new_revision,jsonb_build_object('booking_id',b.id,'reference',b.request_id,'service',b.service_snapshot->>'name','starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,'change_kind','contact_corrected') FROM(VALUES('customer'),('client'))roles(role) WHERE role<>'customer' OR p_email IS NOT NULL;
 END IF;
 RETURN jsonb_build_object('code','contact_corrected','revision',new_revision,'operation_id',p_operation,'reference',b.request_id);
EXCEPTION WHEN unique_violation THEN RETURN jsonb_build_object('code','request_conflict');
END $_$;

-- A5. The staff lookup (body of 038:1419-1437): the amount due as at the clinic.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_booking_lookup(p_session text, p_client text, p_origin text, p_reference uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE b appointment_system.bookings%ROWTYPE;result jsonb;
BEGIN
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL OR appointment_system.studio_calendar_actor(p_session,p_client,p_origin) LIKE 'agency:%' THEN RETURN jsonb_build_object('code','access_unavailable');END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE request_id=p_reference;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','booking_unavailable');END IF;
 SELECT jsonb_build_object('code','ok','reference',b.request_id,'revision',b.revision,'state',b.state,'name',b.full_name,'email',b.email,'phone',b.phone,'contact_email_required',(SELECT (specification#>>'{booking_verification,email}')::boolean FROM appointment_system.booking_policies WHERE version=b.policy_version),
 'service',b.service_snapshot->>'name','starts_at',b.starts_at,'ends_at',b.ends_at,'amount_paise',b.amount_paise,'currency',b.currency,
 'claim_id',(SELECT id FROM appointment_system.slot_claims WHERE booking_id=b.id),
 'unresolved_payments',(SELECT count(*) FROM appointment_system.payment_cases WHERE booking_id=b.id AND resolved_at IS NULL),
 'payments',coalesce((SELECT jsonb_agg(x ORDER BY x.observed_at DESC,x.id DESC) FROM (SELECT id,payment_id,status,amount_paise,refunded_paise,currency,captured,observed_at FROM appointment_system.payment_observations WHERE booking_id=b.id ORDER BY observed_at DESC,id DESC LIMIT 20)x),'[]'::jsonb)) INTO result;
 RETURN result||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object(
  'facts_version',2,'resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name',
  'payment_method',b.payment_method,'amount_due_paise',CASE WHEN appointment_system.paid_outside(b.payment_method) AND b.state='confirmed' THEN b.amount_paise ELSE 0 END,
  'location',b.service_snapshot->'location','display_duration',b.service_snapshot->'display_duration') ELSE '{}'::jsonb END;
END $$;

-- A6. The staff cancel (body of 039:166-216): no payment received, never a refund review.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE policy_mode text; policy_version text; prior_state jsonb; result_state jsonb; actor text;old appointment_system.staff_appointment_actions%ROWTYPE;b appointment_system.bookings%ROWTYPE;
 booking uuid;context uuid;instant timestamptz;guidance text;spec jsonb;snapshot jsonb;old_snapshot jsonb;
BEGIN
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 IF p_operation IS NULL OR p_claim IS NULL OR p_revision IS NULL OR p_revision<1 OR p_revision>=2147483647
 OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_change'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('staff-appointment-operation:'||p_operation::text,0));
 SELECT s.booking_id,bk.context_id INTO booking,context FROM appointment_system.slot_claims s JOIN appointment_system.bookings bk ON bk.id=s.booking_id WHERE s.id=p_claim;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 SELECT p.specification,s.policy_version INTO spec,policy_version FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
 policy_mode:=appointment_system.appointment_change_mode(spec);
 PERFORM 1 FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 SELECT * INTO old FROM appointment_system.staff_appointment_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.action<>'cancel' OR old.actor IS DISTINCT FROM actor OR old.claim_id IS DISTINCT FROM p_claim OR old.previous_revision IS DISTINCT FROM p_revision OR old.reason IS DISTINCT FROM p_reason THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
  RETURN jsonb_build_object('code','cancelled','revision',old.revision,'policy_guidance',old.policy_guidance);
 END IF;
 SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR UPDATE;
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 instant:=clock_timestamp();
 IF b.revision<>p_revision THEN RETURN jsonb_build_object('code','revision_changed'); END IF;
 IF b.state<>'confirmed' OR (policy_mode='legacy_notice' AND b.starts_at<=instant) OR NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE id=p_claim AND released_at IS NULL) THEN RETURN jsonb_build_object('code','appointment_unavailable'); END IF;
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
 WHERE b.service_snapshot->>'meeting'='google_meet'
 ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
 SELECT gen_random_uuid(),b.id,'sheet_booking',role,b.revision+1,snapshot FROM (VALUES('client_sheet'),('agency_sheet')) roles(role);
 INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
 SELECT gen_random_uuid(),b.id,'booking_cancelled',role,b.revision+1 FROM (VALUES('customer'),('client')) roles(role) WHERE role<>'customer' OR b.email IS NOT NULL;
 RETURN jsonb_build_object('code','cancelled','revision',b.revision+1,'policy_guidance',guidance);
END $$;

-- A7. The staff details (body of 044:21-41): no payment received, never a refund review.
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
 'policy_guidance',CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' WHEN mode='staff_discretion' THEN 'staff_decision' WHEN EXISTS(SELECT 1 FROM appointment_system.staff_appointment_actions WHERE booking_id=b.id AND action='reschedule') THEN 'staff_review' WHEN b.starts_at>=clock_timestamp()+interval '24 hours' THEN 'full_refund_review'
 WHEN b.starts_at>=clock_timestamp()+interval '12 hours' THEN 'staff_review' ELSE 'late_reschedule_review' END)||CASE WHEN b.service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('resource_id',b.resource_id,'resource_name',b.service_snapshot->>'resource_name','payment_method',b.payment_method) ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_for',b.booking_for) ELSE '{}'::jsonb END;
END $$;

-- A8. The staff move (body of 044:49-137): no payment received; a move keeps no hold (unchanged: only
-- an online booking's hold is moved).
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
  CASE WHEN policy_mode='staff_discretion' THEN CASE WHEN appointment_system.paid_outside(b.payment_method) THEN 'no_payment_received' ELSE 'staff_decision' END WHEN late THEN 'late_reschedule_review' ELSE 'free_reschedule' END,p_start,new_end,late,policy_mode,policy_version,prior_state,jsonb_build_object('state','confirmed','starts_at',p_start,'ends_at',new_end,'revision',b.revision+1));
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

REVOKE ALL ON FUNCTION appointment_system.paid_outside(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.public_read_payment(jsonb,jsonb) FROM PUBLIC;
RESET ROLE;
