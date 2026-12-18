-- Her next free times and the day the booking panel draws (specification 04, S13, S14, S16, S19;
-- session 3.1, plan §4.5-§4.6, calls C5, C7, C11, C12). One start-listing helper lists a whole day
-- of her starts once and classes each; the format 3 free-times answer (re-made here, so this file
-- holds its latest copy; nobody edits it in 043 any more) and the next-openings answer both read
-- that one list, so neither keeps a second copy of the window algorithm. Earlier migrations and
-- saved records stay unchanged; functions of 001-047 change only by CREATE OR REPLACE, each keeping
-- its signature, owner, grants and attributes, with v1 and v2 answers unchanged.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- Every start of one day for her, for one length, each classed (plan §4.6). The shared algorithm runs
-- unchanged on her effective times (provider_timing) and her hours as "she stops at" (provider_windows)
-- with notice 0, the day's own local midnight as "now" and the day's local end as the deadline: the
-- deadline bypasses its window test and the zero notice keeps every start of the day (043's
-- schedule_starts_from_windows). Because that "now" is the day's own midnight, the algorithm's "not
-- before today" test no longer applies, so the day itself is checked here against the real instant:
-- a day before today (her calendar) or past her window (C11: today and the next N-1 days) lists
-- nothing, nor does a day without her hours. Each start is then classed against the real instant,
-- her own notice and her live claims (a held booking whose hold has run out is not counted, as the
-- free times always did), in this order:
--   booked  its consultation would overlap a booked consultation's own time (bookings.starts_at-ends_at,
--           gaps not counted), and it is still ahead of her notice;
--   closed  its occupied time (with the gaps) meets her own close time or leave (a claim with a reason);
--   passed  it has passed or is inside her notice;
--   gap     only a gap beside a booking closes it;
--   free    nothing closes it: exactly the starts the free times offered before this file.
-- STABLE, so inside one query of its caller it reads that query's one snapshot.
CREATE FUNCTION appointment_system.provider_day_starts(p_spec jsonb,p_provider text,p_duration integer,p_day date,p_instant timestamptz)
RETURNS TABLE(starts_at timestamptz,ends_at timestamptz,state text)
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 WITH her AS (
  SELECT timing,(p_instant AT TIME ZONE(p_spec->>'timezone'))::date AS today
  FROM (SELECT appointment_system.provider_timing(p_spec,p_provider) AS timing) effective),
 listed AS (
  SELECT her.timing,offer.* FROM her
  CROSS JOIN LATERAL appointment_system.schedule_starts_from_windows(her.timing||'{"notice_minutes":0}'::jsonb,
   appointment_system.provider_windows((SELECT r.hours FROM appointment_system.provider_profiles r WHERE r.provider_id=p_provider),p_duration),
   p_duration,p_day,p_day::timestamp AT TIME ZONE(p_spec->>'timezone'),(p_day+1)::timestamp AT TIME ZONE(p_spec->>'timezone')) offer
  WHERE p_day BETWEEN her.today AND her.today+(her.timing->>'horizon_days')::integer-1)
 SELECT listed.starts_at,listed.ends_at,CASE
  WHEN listed.starts_at>=p_instant+make_interval(mins=>(listed.timing->>'notice_minutes')::integer)
   AND EXISTS(SELECT 1 FROM appointment_system.slot_claims c JOIN appointment_system.bookings b ON b.id=c.booking_id
    WHERE c.released_at IS NULL AND c.resource_id=p_provider
     AND NOT coalesce(b.state='held' AND b.hold_expires_at<=p_instant,false)
     AND tstzrange(b.starts_at,b.ends_at,'[)') && tstzrange(listed.starts_at,listed.ends_at,'[)')) THEN 'booked'
  WHEN EXISTS(SELECT 1 FROM appointment_system.slot_claims c
    WHERE c.released_at IS NULL AND c.resource_id=p_provider AND c.closure_reason IS NOT NULL
     AND tstzrange(c.starts_at,c.ends_at,'[)') && tstzrange(listed.occupied_start,listed.occupied_end,'[)')) THEN 'closed'
  WHEN listed.starts_at<p_instant+make_interval(mins=>(listed.timing->>'notice_minutes')::integer) THEN 'passed'
  WHEN EXISTS(SELECT 1 FROM appointment_system.slot_claims c
    LEFT JOIN appointment_system.bookings b ON b.id=c.booking_id
    WHERE c.released_at IS NULL AND c.resource_id=p_provider
     AND NOT coalesce(b.state='held' AND b.hold_expires_at<=p_instant,false)
     AND tstzrange(c.starts_at,c.ends_at,'[)') && tstzrange(listed.occupied_start,listed.occupied_end,'[)')) THEN 'gap'
  ELSE 'free' END
 FROM listed
$$;

-- Free times under format 3 (plan 2c), with the day the panel draws (session 3.1, plan §4.6, C7).
-- Reached only through available_times, which has already taken the settings locks, so the plain
-- joins here never meet a save half-way. The body of 043's copy with every check unchanged; the free
-- times now come from the start-listing helper, and `slots`, `taken` and `day` come from one query
-- over its one list, so the three always agree:
--   taken  her starts that day, for this length, that a booked consultation's own time covers and
--          that are still ahead of her notice (a start closed only by a gap or her leave is not one);
--          the same JSON value as each slot's starts_at; it says a time is booked, never by whom (S14);
--   day    "off": no start that day for her (her day off, before today, past her window) or every
--          start meets her own close time; "open": at least one free start; "passed": no free start
--          and every start she did not close has passed or is inside her notice; "full": no free start
--          and something else, a booking or the gap beside one, closes the rest. "full" is never said
--          of a day closed only by days off, leave or time (chunk 32 I4).
CREATE OR REPLACE FUNCTION appointment_system.entry_available_times_v3(p_service text,p_day date,p_questions integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE spec jsonb; service jsonb; promised jsonb; terms jsonb; instant timestamptz:=clock_timestamp(); slots jsonb; taken jsonb; day_state text;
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
   ORDER BY offer.starts_at) FILTER (WHERE offer.state='free'),'[]'::jsonb),
  coalesce(jsonb_agg(offer.starts_at ORDER BY offer.starts_at) FILTER (WHERE offer.state='booked'),'[]'::jsonb),
  CASE WHEN count(*)=0 OR bool_and(offer.state='closed') THEN 'off'
   WHEN bool_or(offer.state='free') THEN 'open'
   WHEN bool_and(offer.state IN ('closed','passed')) THEN 'passed'
   ELSE 'full' END
 INTO slots,taken,day_state
 FROM appointment_system.provider_day_starts(spec,service->>'provider_id',(service->>'duration_minutes')::integer,p_day,instant) offer;
 RETURN jsonb_build_object('settings_version',3,
  'service',jsonb_build_object('id',service->'id','provider_id',service->'provider_id','duration_minutes',service->'duration_minutes',
   'questions',p_questions,'amount_paise',terms->'amount_paise','timezone',spec->'timezone'),
  'promise',appointment_system.settings_digest(promised),'date',p_day,'server_now',instant,'slots',slots,
  'taken',taken,'day',day_state);
END $$;

-- The next openings (plan §4.5, C5, C12): for every astrologer the read lists as bookable
-- (public_read_bookable itself, readiness included) and only those, her first three free starts for
-- her shortest enabled service, by exactly the free-times rule (the helper above: her hours as she
-- stops, her own notice, window and gap, every live claim on her time), on the document's time zone,
-- from the server's own clock, looking at most her own window ahead (C11) and stopping at three; an
-- empty list when nothing in her window is free. `revision` is the read's stored revision
-- (public_read_state), read in the same query as everything else. Its pattern is public_read()'s
-- (S19): the caller check first (the read's capability; it waits on the shared maintenance barrier
-- 83124/5), then one query, so the answer is built from one fresh snapshot taken after that wait,
-- which the STABLE helpers it calls share; VOLATILE on purpose, like the read. It takes no row lock
-- and never waits for or blocks a save or a checkout (checkout re-checks every time). A saved
-- document that is not format 3, or no stored revision, fails closed; the entry answers 503.
-- Cost: the walk goes day by day and stops for her at three free starts or at the end of her window,
-- so at most (bookable astrologers) x (her window's days) day listings, each one row of her hours and
-- a few claim lookups per start; 5 x 21 for this website. A far larger installation (50 astrologers
-- with year-long windows, none of them free) could reach the light entry's 3-second limit (503).
-- `jit` is off for it: the planner cannot estimate a recursive walk over function scans and would
-- otherwise spend about 0.4 s compiling a query that runs in about 10 ms (measured on PostgreSQL 16).
CREATE FUNCTION appointment_system.public_openings() RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp SET jit TO off AS $$
DECLARE answer jsonb; instant timestamptz;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['public_read']);
 instant:=clock_timestamp();
 WITH RECURSIVE saved AS (
  SELECT p.specification AS spec,c.enabled AS switch,st.revision,(instant AT TIME ZONE(p.specification->>'timezone'))::date AS today
  FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
  CROSS JOIN appointment_system.control_product_state c CROSS JOIN appointment_system.public_read_state st
  WHERE s.singleton AND c.singleton AND st.singleton AND p.specification->'version'='3'::jsonb AND st.revision IS NOT NULL),
 bookable AS (
  SELECT entry.item->>'id' AS provider,
   (SELECT min((offered.service->>'duration_minutes')::integer) FROM jsonb_array_elements(saved.spec->'services') offered(service)
    WHERE offered.service->'provider_id'=entry.item->'id' AND offered.service->'enabled'='true'::jsonb) AS duration,
   saved.today+(appointment_system.provider_timing(saved.spec,entry.item->>'id')->>'horizon_days')::integer-1 AS last_day
  FROM saved CROSS JOIN LATERAL jsonb_array_elements(saved.spec->'providers') entry(item)
  LEFT JOIN appointment_system.provider_profiles r ON r.provider_id=entry.item->>'id'
  WHERE appointment_system.public_read_bookable(saved.spec,saved.switch,entry.item,r.hours)),
 walk(provider,day,found) AS (
  SELECT bookable.provider,saved.today-1,'[]'::jsonb FROM bookable CROSS JOIN saved
  UNION ALL
  SELECT walk.provider,walk.day+1,walk.found||(SELECT coalesce(jsonb_agg(jsonb_build_object(
     'date',to_char(offer.starts_at AT TIME ZONE(saved.spec->>'timezone'),'YYYY-MM-DD'),
     'time',to_char(offer.starts_at AT TIME ZONE(saved.spec->>'timezone'),'HH24:MI')) ORDER BY offer.starts_at),'[]'::jsonb)
    FROM appointment_system.provider_day_starts(saved.spec,walk.provider,bookable.duration,walk.day+1,instant) offer
    WHERE offer.state='free')
  FROM walk JOIN bookable ON bookable.provider=walk.provider CROSS JOIN saved
  WHERE jsonb_array_length(walk.found)<3 AND walk.day+1<=bookable.last_day)
 SELECT jsonb_build_object('contract',1,'revision',saved.revision,'providers',coalesce((
   SELECT jsonb_object_agg(bookable.provider,(SELECT coalesce(jsonb_agg(opening ORDER BY k),'[]'::jsonb)
    FROM jsonb_array_elements((SELECT walk.found FROM walk WHERE walk.provider=bookable.provider ORDER BY walk.day DESC LIMIT 1))
     WITH ORDINALITY listed(opening,k) WHERE k<=3)) FROM bookable),'{}'::jsonb))
 INTO answer FROM saved;
 IF answer IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN answer;
END $$;

REVOKE ALL ON FUNCTION appointment_system.provider_day_starts(jsonb,text,integer,date,timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.entry_available_times_v3(text,date,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION appointment_system.public_openings() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION appointment_system.public_openings() TO appointment_system_public_read_access;
RESET ROLE;
