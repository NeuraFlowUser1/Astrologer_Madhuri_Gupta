-- Booking a time under format 3 (specification 04, S6, S10, S12, S16, S18; P2 first part): free
-- times from her own row, checkout against the promise instead of the whole-document quote, and
-- every booking switch refused here when it is off. The read stays defined in 042. Earlier
-- migrations and saved records stay unchanged; functions of 001-042 change only by CREATE OR
-- REPLACE, each keeping its signature, owner, grants and attributes.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- "For whom" (decision D6): the visitor books for herself or, with permission, for someone else.
-- Every format 3 booking says which; nothing changes it afterwards (protect_booking_resource below).
ALTER TABLE appointment_system.bookings
 ADD COLUMN booking_for text CONSTRAINT bookings_booking_for_check CHECK(booking_for IN ('self','other')),
 ADD CONSTRAINT bookings_booking_for_required
  CHECK(service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb OR booking_for IS NOT NULL);

CREATE OR REPLACE FUNCTION appointment_system.protect_booking_resource() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NEW.resource_id IS DISTINCT FROM OLD.resource_id OR NEW.payment_method IS DISTINCT FROM OLD.payment_method)
 THEN RAISE EXCEPTION 'immutable booking capacity and payment method' USING ERRCODE='23514'; END IF;
 IF TG_OP='UPDATE' AND NEW.booking_for IS DISTINCT FROM OLD.booking_for
 THEN RAISE EXCEPTION 'immutable booking person' USING ERRCODE='23514'; END IF;
 IF NEW.resource_id IS DISTINCT FROM coalesce(NEW.service_snapshot->>'resource_id','default')
 THEN RAISE EXCEPTION 'booking resource mismatch' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;

-- One window algorithm (decision D8): the body of 038's resource_schedule_starts, over any list of
-- weekly windows in v2's shape (S10: her conversation hours have exactly that shape).
CREATE FUNCTION appointment_system.schedule_starts_from_windows(p_spec jsonb,p_windows jsonb,p_duration integer,p_day date,p_now timestamptz,p_deadline timestamptz DEFAULT NULL)
RETURNS TABLE(starts_at timestamptz,ends_at timestamptz,occupied_start timestamptz,occupied_end timestamptz)
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 RETURN QUERY WITH windows AS (
  SELECT p_day+(w->>'start')::time opening,p_day+(w->>'end')::time+make_interval(mins=>(w->>'start_grace_minutes')::integer) last_start,w
  FROM jsonb_array_elements(coalesce(p_windows,'[]'::jsonb)) w
  WHERE (w->>'weekday')::integer=extract(isodow FROM p_day)::integer-1
 ), local_starts AS (
  SELECT generate_series(opening,last_start,make_interval(mins=>(p_spec->>'slot_step_minutes')::integer)) local_start FROM windows
  UNION SELECT p_day+extra::time FROM windows CROSS JOIN LATERAL jsonb_array_elements_text(w->'extra_starts') extra
 ), converted AS (SELECT local_start,local_start AT TIME ZONE(p_spec->>'timezone') utc_start FROM local_starts)
 SELECT utc_start,utc_start+make_interval(mins=>p_duration),
 utc_start-make_interval(mins=>(p_spec->>'buffer_before_minutes')::integer),
 utc_start+make_interval(mins=>p_duration+(p_spec->>'buffer_after_minutes')::integer)
 FROM converted WHERE p_duration BETWEEN 5 AND 480 AND p_duration%5=0
 AND p_day>=(p_now AT TIME ZONE(p_spec->>'timezone'))::date
 AND(p_deadline IS NOT NULL OR p_day<=(p_now AT TIME ZONE(p_spec->>'timezone'))::date+(p_spec->>'horizon_days')::integer)
 AND utc_start>=p_now+make_interval(mins=>(p_spec->>'notice_minutes')::integer)
 AND(p_deadline IS NULL OR utc_start<=p_deadline)
 AND utc_start AT TIME ZONE(p_spec->>'timezone')=local_start
 AND(utc_start+make_interval(mins=>p_duration)) AT TIME ZONE(p_spec->>'timezone')=local_start+make_interval(mins=>p_duration)
 ORDER BY utc_start;
END $$;

-- Format 3 hours (session 3.1, C1): a window {start, end} of her `hours` means "she works from
-- start and stops at end", so a start is offered only when start + length <= end + grace. This
-- turns her windows into the shape schedule_starts_from_windows reads (there end + grace is the last
-- start), computed in minutes so nothing wraps past midnight: each end moves back by the length; a
-- window whose new last start (end - length + grace) is before its start is dropped; an extra start
-- stays only when extra + length <= end + grace. start, weekday and grace are kept, except that a
-- new end before 00:00 is written as 00:00 with the grace carrying the same last start. NULL, a
-- non-array or a missing or negative length give [].
CREATE FUNCTION appointment_system.provider_windows(p_hours jsonb,p_duration integer) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(jsonb_agg(w.item
   ||jsonb_build_object('end',lpad((greatest(w.closing-p_duration,0)/60)::text,2,'0')||':'||lpad((greatest(w.closing-p_duration,0)%60)::text,2,'0'))
   ||CASE WHEN w.closing-p_duration<0 THEN jsonb_build_object('start_grace_minutes',w.closing-p_duration+w.grace) ELSE '{}'::jsonb END
   ||CASE WHEN w.item ? 'extra_starts' THEN jsonb_build_object('extra_starts',coalesce((SELECT jsonb_agg(extra.value ORDER BY extra.position)
     FROM jsonb_array_elements(w.item->'extra_starts') WITH ORDINALITY extra(value,position)
     WHERE extract(epoch FROM (extra.value#>>'{}')::time)::integer/60+p_duration<=w.closing+w.grace),'[]'::jsonb)) ELSE '{}'::jsonb END
  ORDER BY w.position),'[]'::jsonb)
 FROM (SELECT entry.item,entry.position,
   extract(epoch FROM (entry.item->>'start')::time)::integer/60 AS opening,
   extract(epoch FROM (entry.item->>'end')::time)::integer/60 AS closing,
   coalesce((entry.item->>'start_grace_minutes')::integer,0) AS grace
  FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_hours)='array' AND p_duration>=0 THEN p_hours ELSE '[]'::jsonb END)
   WITH ORDINALITY entry(item,position)) w
 WHERE w.closing-p_duration+w.grace>=w.opening
$$;

-- v1 unchanged; v2 the windows of the resource; v3 her own row (S10), so with no row or no hours
-- she has no times. Her row is read in the caller's transaction: checkout holds it FOR SHARE first.
-- Format 3 (session 3.1): her effective notice, window and gap (provider_timing, D-100/D-103), her
-- hours as "she stops at" (provider_windows, C1), and a window of N days meaning today and the next
-- N-1 days (C11: the shared algorithm keeps a day while day <= today + horizon, so it gets N-1).
CREATE OR REPLACE FUNCTION appointment_system.resource_schedule_starts(p_spec jsonb,p_resource text,p_duration integer,p_day date,p_now timestamptz,p_deadline timestamptz DEFAULT NULL)
RETURNS TABLE(starts_at timestamptz,ends_at timestamptz,occupied_start timestamptz,occupied_end timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE timing jsonb;
BEGIN
 IF p_spec->'version'='1'::jsonb THEN
  IF p_resource='default' THEN RETURN QUERY SELECT * FROM appointment_system.schedule_starts(p_spec,p_duration,p_day,p_now,p_deadline);END IF;
  RETURN;
 END IF;
 IF p_spec->'version'='3'::jsonb THEN
  timing:=appointment_system.provider_timing(p_spec,p_resource);
  RETURN QUERY SELECT * FROM appointment_system.schedule_starts_from_windows(
   timing||jsonb_build_object('horizon_days',(timing->>'horizon_days')::integer-1),
   appointment_system.provider_windows((SELECT r.hours FROM appointment_system.provider_profiles r WHERE r.provider_id=p_resource),p_duration),
   p_duration,p_day,p_now,p_deadline);
  RETURN;
 END IF;
 RETURN QUERY SELECT * FROM appointment_system.schedule_starts_from_windows(p_spec,
  (SELECT coalesce(jsonb_agg(w),'[]'::jsonb) FROM jsonb_array_elements(p_spec->'resources') r
   CROSS JOIN LATERAL jsonb_array_elements(r->'weekly_windows') w WHERE r->>'id'=p_resource),p_duration,p_day,p_now,p_deadline);
END $$;

-- What a format 3 booking freezes in `service_snapshot` (plan 2b). It keeps facts_version 2
-- (decision D3), so the receipt, the lookup, emails and Google jobs read it as they read v2, with
-- the names in the document's first language until P7. `resource_id` is the provider (S6). NULL
-- when the number of questions does not fit the service, as service_quote is for v1/v2.
CREATE FUNCTION appointment_system.booking_terms_v3(p_spec jsonb,p_service jsonb,p_questions integer,p_promise jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('id',p_service->'id','provider_id',p_service->'provider_id','names',p_service->'names',
  'enabled',p_service->'enabled','duration_minutes',p_service->'duration_minutes','pricing',p_service->'pricing',
  'required_preparation',appointment_system.public_read_preparation(p_spec,p_service),
  'name',p_service#>ARRAY['names',words.language],'resource_id',p_service->'provider_id',
  'resource_name',provider.item#>ARRAY['names',words.language],'provider_names',provider.item->'names',
  'facts_version',2,'settings_version',3,
  'meeting',p_spec->'meeting','meeting_platform',CASE WHEN p_spec->>'meeting'='google_meet' THEN 'Google Meet'
   WHEN p_spec->>'meeting'='in_person' THEN p_spec#>>'{location,name}' ELSE 'Arrange directly' END,
  'location',p_spec->'location','display_duration',p_spec->'display_duration',
  'amount_paise',(p_service#>>'{pricing,amount_paise}')::bigint*CASE WHEN p_service#>>'{pricing,kind}'='per_question' THEN p_questions ELSE 1 END,
  'questions',p_questions,'currency','INR','promise',p_promise,'promise_digest',appointment_system.settings_digest(p_promise))
 FROM (SELECT p_spec->'languages'->>0 AS language) words
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(p_spec->'providers') entry(item)
  WHERE entry.item->'id'=p_service->'provider_id') provider ON true
 WHERE p_promise IS NOT NULL AND p_questions BETWEEN 1 AND (p_service#>>'{pricing,maximum_questions}')::integer
  AND (p_service#>>'{pricing,kind}' IS DISTINCT FROM 'fixed' OR p_questions=1)
$$;

-- Free times under format 3 (plan 2c). Reached only through available_times, which has already
-- taken the settings locks, so the plain joins here never meet a save half-way.
CREATE FUNCTION appointment_system.entry_available_times_v3(p_service text,p_day date,p_questions integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb; service jsonb; promised jsonb; terms jsonb; instant timestamptz:=clock_timestamp(); slots jsonb;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT p.specification INTO spec FROM appointment_system.intake_settings s
 JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT item INTO service FROM jsonb_array_elements(spec->'services') item WHERE item->>'id'=p_service;
 IF service IS NULL THEN RETURN jsonb_build_object('code','service_unavailable'); END IF;
 -- NULL while her booking, her switches, the site's payment, the service or her hours say no.
 promised:=appointment_system.booking_promise(service->>'provider_id',p_service);
 IF promised IS NULL THEN RETURN jsonb_build_object('code','service_unavailable'); END IF;
 IF NOT appointment_system.bounded_integer(to_jsonb(p_questions),1,10) THEN RETURN jsonb_build_object('code','service_unavailable'); END IF;
 terms:=appointment_system.booking_terms_v3(spec,service,p_questions,promised);
 IF terms IS NULL THEN RETURN jsonb_build_object('code','service_unavailable'); END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('starts_at',offer.starts_at,'ends_at',offer.ends_at)
  ORDER BY offer.starts_at),'[]'::jsonb) INTO slots
 FROM appointment_system.resource_schedule_starts(spec,service->>'provider_id',(service->>'duration_minutes')::integer,p_day,instant) offer
 WHERE NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c
  LEFT JOIN appointment_system.bookings b ON b.id=c.booking_id
  WHERE c.released_at IS NULL AND c.resource_id=service->>'provider_id'
   AND NOT coalesce(b.state='held' AND b.hold_expires_at<=instant,false)
   AND tstzrange(c.starts_at,c.ends_at,'[)') && tstzrange(offer.occupied_start,offer.occupied_end,'[)'));
 RETURN jsonb_build_object('settings_version',3,
  'service',jsonb_build_object('id',service->'id','provider_id',service->'provider_id','duration_minutes',service->'duration_minutes',
   'questions',p_questions,'amount_paise',terms->'amount_paise','timezone',spec->'timezone'),
  'promise',appointment_system.settings_digest(promised),'date',p_day,'server_now',instant,'slots',slots);
END $$;

-- 038's details rules for a format 3 request (plan 2d step 10): name; email optional under
-- normalization version 3 while email verification is off; phone by `required_contacts`; birth
-- date, time and place; notes; then every field the service requires (`p_required`, already
-- without the birth fields while the site does not ask for them). NULL when all is well.
-- The v1/v2 copy in 038 goes with the v1/v2 branches at P8 (S12).
CREATE FUNCTION appointment_system.checkout_details_reason(p_spec jsonb,p_input jsonb,p_required jsonb,p_instant timestamptz) RETURNS text
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE birth_day date;
BEGIN
 IF jsonb_typeof(p_input->'full_name') IS DISTINCT FROM 'string'
  OR coalesce(length(btrim(p_input->>'full_name')),0) NOT BETWEEN 2 AND 100
  OR p_input->>'full_name' ~ '[[:cntrl:]]'
  OR coalesce(p_input->'normalization_version','2'::jsonb) NOT IN ('1'::jsonb,'2'::jsonb,'3'::jsonb)
  OR (CASE WHEN p_input->>'email' IS NULL THEN
      p_input->'normalization_version' IS DISTINCT FROM '3'::jsonb
      OR p_spec#>'{booking_verification,email}' IS DISTINCT FROM 'false'::jsonb
      OR p_input->>'verification_grant' IS NOT NULL
     ELSE jsonb_typeof(p_input->'email') IS DISTINCT FROM 'string'
      OR p_input->>'email' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
      OR length(p_input->>'email') NOT BETWEEN 3 AND 254 END)
  OR (p_spec->'required_contacts' @> '["phone"]'::jsonb AND coalesce(p_input->>'phone','') !~ '^\+[1-9][0-9]{6,14}$')
  OR (coalesce(p_input->>'phone','')<>'' AND p_input->>'phone' !~ '^\+[1-9][0-9]{6,14}$')
 THEN RETURN 'invalid_details'; END IF;
 IF p_input->>'birth_date' IS NOT NULL THEN
  IF jsonb_typeof(p_input->'birth_date') IS DISTINCT FROM 'string' OR p_input->>'birth_date' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN
   RETURN 'invalid_details'; END IF;
  BEGIN
   birth_day:=(p_input->>'birth_date')::date;
   IF to_char(birth_day,'YYYY-MM-DD')<>p_input->>'birth_date' OR birth_day>(p_instant AT TIME ZONE(p_spec->>'timezone'))::date THEN
    RETURN 'invalid_details'; END IF;
  EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN RETURN 'invalid_details'; END;
 END IF;
 IF (p_input->'birth_time' IS NOT NULL AND jsonb_typeof(p_input->'birth_time') IS DISTINCT FROM 'string')
  OR coalesce(p_input->>'birth_time','') !~ '^(|([01][0-9]|2[0-3]):[0-5][0-9])$'
  OR (p_input->'birth_place' IS NOT NULL AND jsonb_typeof(p_input->'birth_place') IS DISTINCT FROM 'string')
  OR coalesce(length(p_input->>'birth_place'),0)>200
  OR (p_input->'notes' IS NOT NULL AND jsonb_typeof(p_input->'notes') IS DISTINCT FROM 'string')
  OR coalesce(length(p_input->>'notes'),0)>4000 THEN RETURN 'invalid_details'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements_text(p_required) field WHERE coalesce(length(btrim(p_input->>field)),0)=0) THEN
  RETURN 'preparation_required'; END IF;
 RETURN NULL;
END $_$;

-- Checkout under format 3 (plan 2d, S18). The promise replaces the whole-document quote: only a
-- change to what this service promises refuses it, never another provider's fee or her own
-- profile save. Every refusal marks the admission rejected and answers a code, as 038 does; a
-- changed promise also answers the current promise and its hash, so the page redraws and
-- resubmits with that hash and a new request id without another read (decision D1).
-- Lock order (S16): the advisory pair, intake_settings FOR SHARE, the context, her row FOR SHARE,
-- then the capacity window, as 038.
CREATE FUNCTION appointment_system.entry_reserve_checkout_v3(p_context uuid,p_request uuid,p_receipt text,p_fingerprint text,p_input jsonb,p_expected jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE;
 settings appointment_system.intake_settings%ROWTYPE; spec jsonb; service jsonb; provider text; promised jsonb; terms jsonb;
 instant timestamptz:=clock_timestamp(); starts timestamptz; local_day date; offer record; identifier uuid; existing_id uuid;
 reason text; answer jsonb; quantity integer; whom text; preparation jsonb;
 grant_row appointment_system.booking_verification_grants%ROWTYPE;
BEGIN
 -- 1. Locks and context. The wrapper already holds these; taking them again is harmless.
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO settings FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=settings.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT * INTO ctx FROM appointment_system.checkout_contexts WHERE id=p_context FOR UPDATE;
 IF NOT FOUND OR ctx.expires_at<=instant THEN RETURN jsonb_build_object('code','context_expired'); END IF;
 PERFORM appointment_system.control_admission(ctx.activation_epoch);
 -- 2. The admission row, as 038.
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
 -- 3. The request's shape: a page from before the move to format 3 is told to refresh.
 IF p_input ? 'quote_version' OR p_input ? 'payment_method' THEN reason:='upgrade_required';
 ELSIF jsonb_typeof(p_input->'promise') IS DISTINCT FROM 'string' OR p_input->>'promise' !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_input->'booking_for') IS DISTINCT FROM 'string' OR p_input->>'booking_for' NOT IN ('self','other')
  OR NOT appointment_system.bounded_integer(p_input->'normalization_version',3,3) THEN reason:='invalid_details';
 END IF;
 -- 4. The service, then her row (S16: intake_settings, then her row, as her profile save).
 IF reason IS NULL THEN
  SELECT item INTO service FROM jsonb_array_elements(spec->'services') item WHERE item->>'id'=p_input->>'service_id';
  IF service IS NULL THEN reason:='service_unavailable';
  ELSE
   provider:=service->>'provider_id';
   PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE;
  END IF;
 END IF;
 -- 5. The promise (S18). NULL covers every switch: hers, the site's payment, the service, her hours.
 IF reason IS NULL THEN
  promised:=appointment_system.booking_promise(provider,service->>'id');
  IF promised IS NULL THEN reason:='service_unavailable';
  ELSIF appointment_system.settings_digest(promised) IS DISTINCT FROM p_input->>'promise' THEN
   reason:='promise_changed';
   answer:=jsonb_build_object('code',reason,'promise',promised,'promise_digest',appointment_system.settings_digest(promised));
  END IF;
 END IF;
 -- 6. The payment account: the installation's one account until chunk 06 (decision D2). A promise
 -- exists only with the online route, so no other method can reach this point yet.
 IF reason IS NULL AND (settings.public_open IS NOT TRUE OR p_expected IS NULL OR p_expected IS DISTINCT FROM
  jsonb_build_object('merchant_id',settings.merchant_id,'mode',settings.payment_mode,'credential_version',settings.credential_version))
 THEN reason:='payment_not_configured'; END IF;
 -- 7. The site's options (S3, decision D4).
 IF reason IS NULL THEN
  whom:=p_input->>'booking_for';
  IF whom='other' AND spec#>'{site,booking_for_someone_else}' IS DISTINCT FROM 'true'::jsonb THEN reason:='option_unavailable';
  ELSIF (whom='other' AND p_input->'declaration' IS DISTINCT FROM 'true'::jsonb) OR (whom='self' AND p_input ? 'declaration') THEN
   reason:='invalid_details';
  ELSIF spec#>'{site,birth_details}' IS DISTINCT FROM 'true'::jsonb AND EXISTS(SELECT 1 FROM unnest(ARRAY['birth_date','birth_time','birth_place']) field
   WHERE coalesce(length(p_input->>field),0)>0) THEN reason:='option_unavailable';
  END IF;
 END IF;
 -- 8. The terms. The guard comes before any cast, so a bad value never raises past the admission.
 IF reason IS NULL THEN
  IF NOT appointment_system.bounded_integer(coalesce(p_input->'questions','1'::jsonb),1,10) THEN reason:='invalid_details';
  ELSE
   quantity:=coalesce((p_input->>'questions')::integer,1);
   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised);
   IF terms IS NULL THEN reason:='invalid_details'; END IF;
  END IF;
 END IF;
 -- 9. The time, from her own hours.
 IF reason IS NULL THEN
  IF coalesce(p_input->>'starts_at','') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' THEN reason:='invalid_time';
  ELSE
   BEGIN
    starts:=(p_input->>'starts_at')::timestamptz;
    local_day:=(starts AT TIME ZONE(spec->>'timezone'))::date;
   -- An unknown zone name (22023) is a bad time too, so it is refused, never raised past the admission.
   EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow OR invalid_time_zone_displacement_value
    OR invalid_parameter_value THEN reason:='invalid_time'; END;
  END IF;
 END IF;
 IF reason IS NULL THEN
  SELECT * INTO offer FROM appointment_system.resource_schedule_starts(spec,provider,(service->>'duration_minutes')::integer,local_day,instant)
  WHERE starts_at=starts;
  IF NOT FOUND OR NOT isfinite(starts) THEN reason:='time_unavailable'; END IF;
 END IF;
 -- 10. The visitor's details, against what this service requires now.
 IF reason IS NULL THEN
  reason:=appointment_system.checkout_details_reason(spec,p_input,terms->'required_preparation',instant);
  preparation:=jsonb_build_object('birth_date',p_input->'birth_date','birth_time',p_input->'birth_time',
   'birth_place',p_input->'birth_place','notes',p_input->'notes');
 END IF;
 -- 11. Email verification, as 038 (generic; off for Project 005).
 IF reason IS NULL AND spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
  WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
   AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
   AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN reason:='verification_required'; END IF;
 END IF;
 IF reason IS NOT NULL THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN coalesce(answer,jsonb_build_object('code',reason));
 END IF;
 -- 12. Capacity, as 038, on her own claims.
 PERFORM appointment_system.lock_capacity_window(offer.occupied_start,offer.occupied_end);
 instant:=clock_timestamp();
 -- Her own notice (session 3.1, D-100): the same effective value the offer above was found with.
 IF offer.starts_at<instant+make_interval(mins=>(appointment_system.provider_timing(spec,provider)->>'notice_minutes')::integer) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 IF spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
   WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
    AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
    AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','verification_required');
  END IF;
 END IF;
 PERFORM appointment_system.expire_relevant(offer.occupied_start,offer.occupied_end);
 IF ctx.active_checkout_id IS NOT NULL THEN
  -- Clear only this context's pointer after proving the old order is resolved.
  IF EXISTS(SELECT 1 FROM appointment_system.payment_orders WHERE booking_id=ctx.active_checkout_id AND resolved_at IS NOT NULL)
  THEN UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL WHERE id=p_context;
  ELSE
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','checkout_in_progress');
  END IF;
 END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND resource_id=provider
  AND tstzrange(starts_at,ends_at,'[)')&&tstzrange(offer.occupied_start,offer.occupied_end,'[)'))
 THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 -- 13. The held booking, its claim and its order on the installation's account (decision D2).
 identifier:=gen_random_uuid();
 BEGIN
  INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,
   amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,email,phone,preparation,
   hold_expires_at,receipt_expires_at,created_at,original_starts_at,activation_epoch,receipt_format,receipt_key_id,
   resource_id,payment_method,booking_for)
  VALUES(identifier,p_request,p_context,'held',service->>'id',settings.policy_version,terms,
   (terms->>'amount_paise')::bigint,'INR',offer.starts_at,offer.ends_at,spec->>'timezone',
   p_input->>'full_name',p_input->>'email',nullif(p_input->>'phone',''),preparation,
   least(offer.starts_at,instant+interval '10 minutes'),offer.ends_at+interval '24 hours',instant,
   offer.starts_at,ctx.activation_epoch,'v1',p_input#>>'{_receipt,key_id}',provider,'online',whom);
  -- The occupied range carries the website's gap before and her own gap after (session 3.1): a
  -- later change of her gap leaves this booking's claim as it was booked.
  INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id)
  VALUES(gen_random_uuid(),identifier,offer.occupied_start,offer.occupied_end,provider);
  INSERT INTO appointment_system.payment_orders(booking_id,merchant_id,mode,credential_version)
  VALUES(identifier,settings.merchant_id,settings.payment_mode,settings.credential_version);
  IF grant_row.digest IS NOT NULL THEN
   UPDATE appointment_system.booking_verification_grants SET consumed_request=p_request
   WHERE digest=grant_row.digest AND consumed_request IS NULL AND expires_at>clock_timestamp() AND revoked_at IS NULL;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='40001',MESSAGE='verification changed'; END IF;
  END IF;
  UPDATE appointment_system.checkout_contexts SET active_checkout_id=identifier WHERE id=p_context;
  UPDATE appointment_system.checkout_admissions SET outcome='committed' WHERE request_id=p_request;
 EXCEPTION WHEN exclusion_violation THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END;
 RETURN jsonb_build_object('code','reserved','booking_id',identifier);
END $_$;

-- Who answers for each saved version (plan 2e). refuse_format_3's locks in its order, then the
-- version in a separate statement: a save in flight is waited for, and then its document is seen.
CREATE FUNCTION appointment_system.locked_settings_version() RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT policy_version INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 RETURN (SELECT specification->'version' FROM appointment_system.booking_policies WHERE version=saved);
END $$;

-- The shared maintenance barrier (83124/5) is redundant with the caller check's own shared 83124/5
-- (migration 030 rewrote it); it is kept explicit, as in booking_details (038) and provision_login (042).
-- During a v2 to v3 save the call waits and answers in the v3 shape; a v2-shaped request then gets
-- upgrade_required. v3 never goes back (S12).
CREATE OR REPLACE FUNCTION appointment_system.available_times(p_service text, p_day date, p_questions integer DEFAULT 1) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN
  RETURN appointment_system.entry_available_times_v3(p_service,p_day,p_questions); END IF;
 RETURN appointment_system.entry_available_times(p_service,p_day,p_questions);
END $$;

CREATE OR REPLACE FUNCTION appointment_system.reserve_configured_checkout(p_context uuid, p_request uuid, p_receipt text, p_fingerprint text, p_input jsonb, p_expected jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN
  RETURN appointment_system.entry_reserve_checkout_v3(p_context,p_request,p_receipt,p_fingerprint,p_input,p_expected); END IF;
 RETURN appointment_system.entry_reserve_configured_checkout(p_context,p_request,p_receipt,p_fingerprint,p_input,p_expected);
END $$;

-- The checkout context for every version (plan 2f): whether booking is admitted and the schedule
-- may be browsed, without handing any document to the public route (S12's entry_public_policy row).
-- The flag is read FOR SHARE alone and the policy in a separate statement, so a save in flight is
-- waited for and never reads as "closed".
CREATE FUNCTION appointment_system.entry_booking_browsing_open() RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.intake_settings%ROWTYPE;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 RETURN coalesce(saved.schedule_browsing_open AND EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=saved.policy_version),false);
END $$;

CREATE FUNCTION appointment_system.booking_browsing_open() RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 RETURN appointment_system.entry_booking_browsing_open();
END $$;

DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('schedule_starts_from_windows','provider_windows','booking_terms_v3','entry_available_times_v3','checkout_details_reason','entry_reserve_checkout_v3',
  'locked_settings_version','entry_booking_browsing_open','booking_browsing_open') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.booking_browsing_open() TO appointment_system_web_access;
RESET ROLE;
