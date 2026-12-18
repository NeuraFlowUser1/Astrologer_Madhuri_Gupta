-- The booking panel's facts under format 3 (Project 005, priority 1 order 3, the booking panel and the switch;
-- plan session-2-3 §4.2, calls C2, C5, C7, C10, C18; interfaces §2). Four facts the website's booking panel
-- draws, each from the engine and none invented by the page:
--   1. her whole window of free times in one answer (C2): available_times_range and its format 3 entry,
--      one query that lists every day of the range exactly as the day answer lists one day (048), under the
--      day answer's own locks, admission and refusals; `GET /api/availability?service_id&from&days&questions`;
--   2. the receipt facts of a format 3 booking gain `service_id`, `paid_at`, `payment_reference` and
--      `cancelled_at` (booking_receipt_facts), so the receipt sheet and "View my booking" read them;
--   3. the lookup's list rows of a format 3 booking gain `service_id` (booking_details);
--   4. the read's `site.message_channels` (C5): for each visitor-facing kind, the channels the owner's
--      switches and grid turn on, whether or not they are connected. `site.channels` (what is really sent)
--      is unchanged.
-- Versions 1 and 2 are untouched: the day answer, its dispatcher and every v1/v2 entry are not re-made; every
-- new key exists only inside a `settings_version` 3 branch or the format 3 read; the range dispatcher answers
-- `service_unavailable` for any other document (versions 1/2 never send the range form). Earlier migrations and
-- saved records stay unchanged; functions of 001-055 change only by CREATE OR REPLACE, each body copied from
-- its latest copy with only the change named above it, keeping its signature, owner, grants and attributes.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- 1. Her whole window in one answer (C2). The format 3 entry: every check of the day answer's latest copy
-- (048:73, entry_available_times_v3) unchanged and in its order (control admission, the saved document, the
-- service, its promise, the number of questions, its terms), then the range's own bound: `p_days` from 1 to
-- her effective window (provider_timing's `horizon_days`), else `service_unavailable` (422, as the day
-- answer's refusals). Then ONE query: for each date of the range (consecutive, ascending from `p_from`) the
-- day answer's own aggregate over the same start-listing helper (provider_day_starts, 048) at the same
-- instant, so each day's `slots`, `taken` and `day` are exactly what the day answer says for that date at that
-- moment (a date before her today or past her window lists nothing: `off`, empty lists, C11). The helper is
-- STABLE, so the whole range reads one snapshot. `jit` is off, as for public_openings (048): the planner cannot
-- estimate the function scans and would spend longer compiling than the query takes. Reached only through
-- available_times_range, which has already taken the settings locks.
CREATE FUNCTION appointment_system.entry_available_times_range_v3(p_service text,p_from date,p_days integer,p_questions integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp SET jit TO off AS $$
DECLARE spec jsonb; service jsonb; promised jsonb; terms jsonb; instant timestamptz:=clock_timestamp(); horizon integer; listed jsonb;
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
 horizon:=(appointment_system.provider_timing(spec,service->>'provider_id')->>'horizon_days')::integer;
 IF p_from IS NULL OR p_days IS NULL OR horizon IS NULL OR p_days<1 OR p_days>horizon THEN
  RETURN jsonb_build_object('code','service_unavailable'); END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('date',listing.day,'day',listing.day_state,'slots',listing.slots,'taken',listing.taken)
   ORDER BY listing.day),'[]'::jsonb)
 INTO listed
 FROM (SELECT (p_from+k) AS day FROM generate_series(0,p_days-1) k) dates
 CROSS JOIN LATERAL (
  SELECT dates.day,
   coalesce(jsonb_agg(jsonb_build_object('starts_at',offer.starts_at,'ends_at',offer.ends_at)
    ORDER BY offer.starts_at) FILTER (WHERE offer.state='free'),'[]'::jsonb) AS slots,
   coalesce(jsonb_agg(offer.starts_at ORDER BY offer.starts_at) FILTER (WHERE offer.state='booked'),'[]'::jsonb) AS taken,
   CASE WHEN count(*)=0 OR bool_and(offer.state='closed') THEN 'off'
    WHEN bool_or(offer.state='free') THEN 'open'
    WHEN bool_and(offer.state IN ('closed','passed')) THEN 'passed'
    ELSE 'full' END AS day_state
  FROM appointment_system.provider_day_starts(spec,service->>'provider_id',(service->>'duration_minutes')::integer,dates.day,instant) offer
 ) listing;
 RETURN jsonb_build_object('settings_version',3,
  'service',jsonb_build_object('id',service->'id','provider_id',service->'provider_id','duration_minutes',service->'duration_minutes',
   'questions',p_questions,'amount_paise',terms->'amount_paise','timezone',spec->'timezone'),
  'promise',appointment_system.settings_digest(promised),'server_now',instant,'from',p_from,'days',listed);
END $$;

-- The range dispatcher, as available_times (043:411): the shared maintenance barrier (83124/5), the caller
-- check (web only), then locked_settings_version() (shared 83124/5 and 83124/4, intake_settings FOR SHARE,
-- the saved version read in a separate statement), so a save in flight is waited for and its document is
-- then seen. Format 3 answers through its entry; any other document answers `service_unavailable` after the
-- same control admission (the big switch off still answers 404 booking_disabled, as the day answer does).
-- A new signature, so available_times and its v1/v2 path stay exactly as they are.
CREATE FUNCTION appointment_system.available_times_range(p_service text,p_from date,p_days integer,p_questions integer DEFAULT 1) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog','appointment_system','pg_temp' AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF appointment_system.locked_settings_version()='3'::jsonb THEN
  RETURN appointment_system.entry_available_times_range_v3(p_service,p_from,p_days,p_questions); END IF;
 PERFORM appointment_system.control_admission(NULL);
 RETURN jsonb_build_object('code','service_unavailable');
END $$;

-- 2. The receipt facts (body of 052:352-409, the latest copy): a format 3 booking's also carry the service it
-- is for, when and under which reference its online payment was accepted (the accepted payment's observation
-- time and Razorpay payment id, as the messages' `paid_at` (053:391) and booking_snapshot's
-- `payment_reference`; both null for a direct booking and while no payment is accepted), and when it was
-- cancelled (null unless cancelled). All four always together, inside the format 3 branch only.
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
 )||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') ELSE '{}'::jsonb END
 ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',b.booking_number,
   'receipt_number',b.receipt_number,'seller',b.service_snapshot->'seller',
   'service_id',b.service_id,
   'paid_at',(SELECT o.observed_at FROM appointment_system.accepted_payments a
    JOIN appointment_system.payment_observations o ON o.id=a.observation_id WHERE a.booking_id=b.id),
   'payment_reference',(SELECT a.payment_id FROM appointment_system.accepted_payments a WHERE a.booking_id=b.id),
   'cancelled_at',b.cancelled_at) ELSE '{}'::jsonb END FROM (SELECT (p_booking).*) b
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

-- 3. "View my booking" (body of 052:508-568, the latest copy): a format 3 row of the list also carries the
-- service it is for, beside its number. Nothing else changes; the detail inherits item 2.
CREATE OR REPLACE FUNCTION appointment_system.booking_details(p_name text,p_phone text,p_epoch uuid,p_reference uuid,
 p_as_of timestamptz,p_bucket integer,p_start timestamptz,p_last uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE instant timestamptz:=clock_timestamp();ordering_at timestamptz:=coalesce(p_as_of,instant);
 normalized text;result jsonb;named boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 IF p_epoch IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='lookup admission unavailable'; END IF;
 PERFORM appointment_system.control_admission(p_epoch);
 normalized:=appointment_system.booking_lookup_name(p_name);
 IF p_name IS NULL OR length(p_name) NOT BETWEEN 2 AND 100 OR normalized IS NULL OR length(normalized) NOT BETWEEN 2 AND 100
  OR p_phone IS NULL OR p_phone !~ '^\+[1-9][0-9]{6,14}$' THEN
  RETURN jsonb_build_object('code','invalid_name'); END IF;
 IF (p_as_of IS NULL AND (p_bucket IS NOT NULL OR p_start IS NOT NULL OR p_last IS NOT NULL))
  OR (p_as_of IS NOT NULL AND (p_bucket IS NULL OR p_start IS NULL OR p_last IS NULL
    OR NOT isfinite(p_as_of) OR NOT isfinite(p_start) OR p_as_of>instant OR p_as_of<instant-interval '24 hours'
    OR p_bucket NOT IN (0,1) OR p_last='00000000-0000-0000-0000-000000000000'::uuid
    OR (p_bucket=0 AND p_start<p_as_of) OR (p_bucket=1 AND p_start>=p_as_of)))
  OR (p_reference IS NOT NULL AND p_as_of IS NOT NULL) THEN
  RETURN jsonb_build_object('code','invalid_cursor'); END IF;
 named:=EXISTS(SELECT 1 FROM appointment_system.bookings o WHERE o.phone=p_phone AND o.service_snapshot->'settings_version'='3'::jsonb
  AND (appointment_system.booking_lookup_name(o.full_name)=normalized
   OR appointment_system.booking_lookup_name(o.preparation#>>'{person2,name}')=normalized));
 IF p_reference IS NOT NULL THEN
  -- The matched row and STABLE fact helper share one read snapshot. No global
  -- reference lookup, receipt secret, contact value or action is returned.
  WITH matched AS MATERIALIZED (
   SELECT b FROM appointment_system.bookings b WHERE b.phone=p_phone
    AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.request_id=p_reference
  ) SELECT appointment_system.booking_receipt_facts(m.b,instant) INTO result FROM matched m;
  RETURN jsonb_build_object('server_now',instant,'booking',result);
 END IF;
 -- Two bounded index ranges. At most 42 candidates reach the merge; at most
 -- 21 leave SQL. Freeze the time boundary, not the underlying booking records.
 WITH future AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,b.service_id,0 AS bucket FROM appointment_system.bookings b
  WHERE (p_bucket IS NULL OR p_bucket=0) AND b.phone=p_phone
   AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.starts_at>=ordering_at
   AND (p_bucket IS NULL OR (b.starts_at,b.request_id)>(p_start,p_last))
  ORDER BY b.starts_at,b.request_id LIMIT 21
 ), past AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,b.service_id,1 AS bucket FROM appointment_system.bookings b
  WHERE b.phone=p_phone AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.starts_at<ordering_at
   AND (p_bucket IS NULL OR p_bucket=0 OR (b.starts_at,b.request_id)<(p_start,p_last))
  ORDER BY b.starts_at DESC,b.request_id DESC LIMIT 21
 ), page AS MATERIALIZED (
  SELECT * FROM (SELECT * FROM future UNION ALL SELECT * FROM past) candidates
  ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
   CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC LIMIT 21
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('request_id',request_id,'booking_revision',revision,
    'service_name',service_name,'starts_at',starts_at,'ends_at',ends_at,'timezone',practice_timezone,'bucket',bucket,
    'appointment_state',CASE WHEN state='held' AND hold_expires_at<=instant THEN 'expired' ELSE state END)||CASE WHEN service_snapshot->'facts_version'='2'::jsonb THEN jsonb_build_object('facts_version',2,'resource_id',resource_id,'resource_name',service_snapshot->>'resource_name','display_duration',service_snapshot->'display_duration') ELSE '{}'::jsonb END
    ||CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',booking_number,'service_id',service_id) ELSE '{}'::jsonb END
   ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
    CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC),'[]'::jsonb)
  INTO result FROM page;
 RETURN jsonb_build_object('server_now',instant,'as_of',ordering_at,'items',result);
END $$;

-- 4. The channels the owner's switches and grid turn on for one visitor-facing kind (C5), in the order
-- whatsapp, sms, email: what public_read_channels (053:1037) tests, without the connection, the pack, the
-- registration or the mail allowance. The website's finished words ("by WhatsApp and SMS") follow these, so
-- they change with the owner's switches and never with what happens to be connected (D-122).
CREATE FUNCTION appointment_system.public_read_message_channels(p_spec jsonb,p_kind text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT to_jsonb(array_remove(ARRAY[
  CASE WHEN p_spec#>'{messages,channels,whatsapp}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'whatsapp']='true'::jsonb
   THEN 'whatsapp' END,
  CASE WHEN p_spec#>'{messages,channels,sms}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'sms']='true'::jsonb
   THEN 'sms' END,
  CASE WHEN p_spec#>'{messages,channels,email}'='true'::jsonb AND p_spec#>ARRAY['messages','grid',p_kind,'email']='true'::jsonb
   THEN 'email' END],NULL::text))
$$;

-- The read's body (body of 053:2044-2076, the latest copy): `site.message_channels` beside `site.channels`,
-- for the same three kinds. Every channel of `channels[k]` is in `message_channels[k]` by construction.
CREATE OR REPLACE FUNCTION appointment_system.public_read_body(p_spec jsonb, p_switch boolean, p_profiles jsonb, p_email boolean)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 WITH listed AS (
  SELECT item AS provider,n,p_profiles->(item->>'id') AS profile
  FROM jsonb_array_elements(p_spec->'providers') WITH ORDINALITY a(item,n)
  WHERE item->>'status'='active' AND item->'shown'='true'::jsonb),
 offered AS (
  SELECT item AS offer,n,(SELECT coalesce(jsonb_agg(teacher->'provider_id' ORDER BY m),'[]'::jsonb)
    FROM jsonb_array_elements(item->'teachers') WITH ORDINALITY b(teacher,m)
    WHERE appointment_system.public_read_teacher_listed(p_spec,item,teacher)) AS teachers
  FROM jsonb_array_elements(p_spec->'offers') WITH ORDINALITY a(item,n)
  WHERE p_spec#>'{site,offers}'='true'::jsonb AND item->'enabled'='true'::jsonb)
 SELECT jsonb_build_object('contract',1,
  'site',jsonb_build_object('booking',p_switch,'online_payment',p_spec#>'{site,online_payment}','offers',p_spec#>'{site,offers}',
   'enquiry',p_spec#>'{site,enquiry}','booking_for_someone_else',p_spec#>'{site,booking_for_someone_else}',
   'birth_details',p_spec#>'{site,birth_details}','languages',p_spec->'languages','provider_word',p_spec->'provider_word',
   'offer_word',p_spec->'offer_word','timezone',p_spec->'timezone','horizon_days',p_spec->'horizon_days',
   'notice_minutes',p_spec->'notice_minutes','meeting',p_spec->'meeting','location',p_spec->'location',
   'display_duration',p_spec->'display_duration',
   'phone_code',coalesce(p_spec#>'{booking_verification,sms}'='true'::jsonb,false),
   'channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_channels(p_spec,'booking_confirmation',p_email),
    'booking_changed',appointment_system.public_read_channels(p_spec,'booking_changed',p_email),
    'enquiry_received',appointment_system.public_read_channels(p_spec,'enquiry_received',p_email)),
   'message_channels',jsonb_build_object('booking_confirmation',appointment_system.public_read_message_channels(p_spec,'booking_confirmation'),
    'booking_changed',appointment_system.public_read_message_channels(p_spec,'booking_changed'),
    'enquiry_received',appointment_system.public_read_message_channels(p_spec,'enquiry_received'))),
  'providers',coalesce((SELECT jsonb_agg(appointment_system.public_read_provider(p_spec,p_switch,listed.provider,listed.profile,
    (SELECT coalesce(jsonb_agg(offered.offer->'id' ORDER BY offered.n),'[]'::jsonb) FROM offered
     WHERE offered.teachers @> jsonb_build_array(listed.provider->'id'))) ORDER BY listed.n) FROM listed),'[]'::jsonb),
  'offers',coalesce((SELECT jsonb_agg(jsonb_build_object('id',offer->'id','names',offer->'names','teachers',teachers) ORDER BY n)
    FROM offered WHERE teachers<>'[]'::jsonb),'[]'::jsonb))
$function$;

-- 5. Grants: the new functions are the owner's only, except the range dispatcher (web, as available_times).
-- The re-made functions keep theirs (CREATE OR REPLACE).
REVOKE ALL ON FUNCTION appointment_system.entry_available_times_range_v3(text,date,integer,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.available_times_range(text,date,integer,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.public_read_message_channels(jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.available_times_range(text,date,integer,integer) TO appointment_system_web_access;

-- S16: the read now carries `site.message_channels`, so it is recomputed last. Without a saved format 3
-- document nothing is stored.
SELECT appointment_system.refresh_public_read();
RESET ROLE;
