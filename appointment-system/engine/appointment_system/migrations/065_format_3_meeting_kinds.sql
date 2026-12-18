-- 065: format 3 meeting kinds per service and what they need (chunk 02, lane G1; contract docs/format-3-gains.md
-- sections 2, 3, 5, 8, 12, 13, 15; build map 09 sections 5, 9, 11, 15). Version 2.0, development and testing.
--
--   G1  services[].meetings (google_meet, phone, in_person) and services[].location: the settings rules in both layers
--       (validate_business_v3, settings_service_valid; settings.py), readiness per kind (meeting_ready), the public
--       read listing each service's kinds and whether each is bookable now, the promise carrying a service's kinds,
--       the checkout's chosen `meeting` (meeting_required 422, invalid_request 422, meeting_unavailable 409,
--       promise_changed 409) written into the frozen snapshot's existing `meeting` member with the location used, the
--       receipt facts (phone behaves as internal), and the messages' state (`meeting`: meet, phone, visit). A message
--       pack must hold the words of every kind any service offers (formats.<language>.forms.meetingMeet,
--       meetingPhone, meetingVisit); a pack missing one is refused and the refusal names the line.
--   G1b a format 3 in_person booking with a provider that resource_calendars maps queues 040's private copy (the
--       existing triggers do it); resource_calendar_map_valid never admits `default`, and a new map entry names an
--       active or draft provider.
--   G3  direct_per_phone (1-10, absent 2), read only through direct_open_limit by the direct checkout and the contact
--       correction's direct lock.
--   G7  a converted one-provider website's provider `default` uses the website's own `calendar` resource:
--       provider_calendar_resource and calendar_provider wherever format 3 builds or tests a provider calendar name
--       (readiness, the Meet lane's finish, plug_providers, the connection status, the expiry marking, consent and
--       refresh, the gathered due work, plug_open's client-owner link: build map request P9). plug_open also carries
--       lane B's request B1 (site.retry's item key checked again, room map section 9.6 rule 4).
--   W-R1 (ruling, build map 09 section 15): the format 3 booking policy carries `read`, the public read's own body.
--   Hooks (frozen, gains section 13): direct_open_limit, provider_calendar_resource, calendar_provider (final), and
--       settings_catalogue_valid, public_catalogue_members (re-made once by 067).
--
-- Every re-made function comes from its running definition with only the change its comment names. Versions 1 and 2
-- and a format 3 document without the new members answer exactly as before. Plain ASCII (RD-34).

SET LOCAL ROLE appointment_system_owner;

-- =====================================================================================================
-- 1. Hooks (gains section 13; SECURITY DEFINER, owner-owned, closed to PUBLIC, granted to no login)
-- =====================================================================================================

-- G3: open direct bookings per phone (rule E3): the document's direct_per_phone (1-10), else 2.
CREATE FUNCTION appointment_system.direct_open_limit(p_spec jsonb) RETURNS integer
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.bounded_integer(p_spec->'direct_per_phone',1,10)
  THEN (p_spec->>'direct_per_phone')::integer ELSE 2 END
$$;

-- G7: a provider's calendar resource: the website's own `calendar` for the legacy provider `default` (a converted
-- one-provider website), `calendar_<id>` for every other provider.
CREATE FUNCTION appointment_system.provider_calendar_resource(p_provider text) RETURNS text
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_provider='default' THEN 'calendar' ELSE 'calendar_'||p_provider END
$$;

-- G7: the provider a calendar resource belongs to: the id of `calendar_<id>`; `default` for `calendar` only while the
-- saved format 3 document lists `default`; NULL otherwise.
CREATE FUNCTION appointment_system.calendar_provider(p_resource text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_resource ~ '^calendar_[a-z0-9][a-z0-9-]{0,79}$' THEN substr(p_resource,10)
  WHEN p_resource='calendar' AND EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN saved.doc->'version'='3'::jsonb
    AND jsonb_typeof(saved.doc->'providers')='array' THEN saved.doc->'providers' ELSE '[]'::jsonb END) p WHERE p->'id'='"default"'::jsonb)
  THEN 'default' END
 FROM (SELECT appointment_system.current_business() AS doc) saved
$$;

-- G9's members (lane G3 re-makes it in 067): here a document is valid only while it carries neither.
CREATE FUNCTION appointment_system.settings_catalogue_valid(p_spec jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(NOT (p_spec ? 'site_catalogue' OR p_spec ? 'reviews'),false)
$$;

-- G9's members in the public read (lane G3 re-makes it in 067): here nothing.
CREATE FUNCTION appointment_system.public_catalogue_members(p_spec jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT '{}'::jsonb
$$;

-- =====================================================================================================
-- 2. G1's helpers (owner-owned, closed to PUBLIC)
-- =====================================================================================================

-- The kinds a service offers, in its order: its own `meetings`, else the website's `meeting` alone.
CREATE FUNCTION appointment_system.service_meetings(p_spec jsonb,p_service jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_service->'meetings')='array' THEN p_service->'meetings' ELSE jsonb_build_array(p_spec->'meeting') END
$$;

-- Whether one kind can be booked with this provider now: google_meet needs her calendar grant current (her own
-- calendar, or the website's for `default`, G7); phone, in_person and internal need nothing more than a provider needs.
CREATE FUNCTION appointment_system.meeting_ready(p_provider text,p_kind text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT p_kind IS DISTINCT FROM 'google_meet' OR EXISTS(SELECT 1 FROM appointment_system.google_resources r
  JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  WHERE r.resource=appointment_system.provider_calendar_resource(p_provider) AND g.revoked_at IS NULL
   AND (g.last_error_code IS NULL OR g.last_error_code='google_request_failed'))
$$;

-- A place, as the website's `location` is judged today (name, address, map link).
CREATE FUNCTION appointment_system.meeting_location_valid(p_location jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT appointment_system.exact_keys(p_location,ARRAY['name','address','maps_url'])
  AND appointment_system.bounded_text(p_location->'name',1,150)
  AND appointment_system.bounded_text(p_location->'address',1,500)
  AND appointment_system.map_address_valid(p_location->'maps_url')
$$;

-- The meeting part of a booking's terms for one kind: the kind (the frozen snapshot's one `meeting` value), its label,
-- and for a visit the service's own place, else the website's; no place for any other kind.
CREATE FUNCTION appointment_system.service_meeting_terms(p_spec jsonb,p_service jsonb,p_kind text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('meeting',to_jsonb(p_kind),
  'meeting_platform',CASE p_kind WHEN 'google_meet' THEN to_jsonb('Google Meet'::text) WHEN 'in_person' THEN to_jsonb(chosen.place->>'name')
   WHEN 'phone' THEN to_jsonb('Phone call'::text) ELSE to_jsonb('Arrange directly'::text) END,
  'location',CASE WHEN p_kind='in_person' THEN chosen.place ELSE 'null'::jsonb END)
 FROM (SELECT CASE WHEN jsonb_typeof(p_service->'location')='object' THEN p_service->'location' ELSE p_spec->'location' END AS place) chosen
$$;

-- The pack line a kind's words live in (formats.<language>.forms.<line>).
CREATE FUNCTION appointment_system.meeting_words_line(p_kind text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE p_kind WHEN 'google_meet' THEN 'meetingMeet' WHEN 'phone' THEN 'meetingPhone' WHEN 'in_person' THEN 'meetingVisit' END
$$;

-- The first line of words a pack lacks for the kinds the document's services list (every service, enabled or not),
-- named `formats.<language>.forms.<line>`, kinds in the order google_meet, phone, in_person and languages in the
-- pack's order; NULL when none is missing. Python twin: message_pack.meeting_words_missing (shared vectors).
CREATE FUNCTION appointment_system.message_pack_meeting_words(p_pack jsonb,p_spec jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT 'formats.'||(l.language#>>'{}')||'.forms.'||appointment_system.meeting_words_line(k.kind)
 FROM (VALUES ('google_meet',1),('phone',2),('in_person',3)) k(kind,n)
 CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(p_pack->'languages')='array' THEN p_pack->'languages' ELSE '[]'::jsonb END)
  WITH ORDINALITY l(language,m)
 WHERE EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_spec->'services')='array' THEN p_spec->'services' ELSE '[]'::jsonb END) s
   WHERE jsonb_typeof(s->'meetings')='array' AND s->'meetings' @> jsonb_build_array(k.kind))
  AND NOT coalesce(jsonb_typeof(p_pack#>ARRAY['formats',l.language#>>'{}','forms',appointment_system.meeting_words_line(k.kind)])='string'
   AND length(p_pack#>>ARRAY['formats',l.language#>>'{}','forms',appointment_system.meeting_words_line(k.kind)])>0,false)
 ORDER BY k.n,l.m LIMIT 1
$$;

-- A pack is saved only with every offered kind's words (configure_message_pack writes the one row; a restore loads
-- rows before its triggers exist).
CREATE FUNCTION appointment_system.refuse_pack_without_meeting_words() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE missing text;
BEGIN
 missing:=appointment_system.message_pack_meeting_words(NEW.pack,appointment_system.current_business());
 IF missing IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='message pack missing '||missing; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER message_packs_meeting_words BEFORE INSERT ON appointment_system.message_packs
FOR EACH ROW EXECUTE FUNCTION appointment_system.refuse_pack_without_meeting_words();

-- =====================================================================================================
-- 3. The settings (G1, G3, G9's hook): both layers judge alike (settings.py; tests/fixtures/format-3-gains/)
-- =====================================================================================================
-- G1: a service may carry `meetings` (1-3 unique kinds of google_meet, phone, in_person) and `location` (a place as
-- the website's); whether the place fits the kinds is judged by validate_business_v3, which knows the website's meeting.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 052:205.
CREATE OR REPLACE FUNCTION appointment_system.settings_service_valid(p_item jsonb, p_providers text[], p_languages text[])
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 IF NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item)='object' THEN p_item-'meetings'-'location' END,ARRAY['id','provider_id','enabled','names','duration_minutes','pricing','required_preparation'])
  OR NOT appointment_system.settings_id(p_item->'id')
  OR jsonb_typeof(p_item->'provider_id') IS DISTINCT FROM 'string' OR NOT p_item->>'provider_id'=ANY(p_providers)
  OR NOT appointment_system.language_words(p_item->'names',p_languages,80)
  OR jsonb_typeof(p_item->'enabled') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.bounded_integer(p_item->'duration_minutes',5,480)
  OR (p_item->>'duration_minutes')::integer%5<>0
  OR NOT appointment_system.exact_keys(p_item->'pricing',ARRAY['kind','amount_paise','maximum_questions'])
  OR jsonb_typeof(p_item#>'{pricing,kind}') IS DISTINCT FROM 'string'
  OR p_item#>>'{pricing,kind}' NOT IN ('fixed','per_question')
  OR NOT appointment_system.bounded_integer(p_item#>'{pricing,amount_paise}',1,2147483647)
  OR NOT appointment_system.bounded_integer(p_item#>'{pricing,maximum_questions}',1,10)
  OR (p_item#>>'{pricing,amount_paise}')::bigint*(p_item#>>'{pricing,maximum_questions}')::bigint>2147483647
  OR (p_item#>>'{pricing,kind}'='fixed' AND p_item#>'{pricing,maximum_questions}'<>'1'::jsonb)
  OR jsonb_typeof(p_item->'required_preparation') IS DISTINCT FROM 'array'
  OR (p_item ? 'meetings' AND NOT CASE WHEN jsonb_typeof(p_item->'meetings')='array' THEN
    jsonb_array_length(p_item->'meetings') BETWEEN 1 AND 3
    AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_item->'meetings') k
     WHERE jsonb_typeof(k) IS DISTINCT FROM 'string' OR k#>>'{}' NOT IN ('google_meet','phone','in_person'))
    AND (SELECT count(DISTINCT k) FROM jsonb_array_elements(p_item->'meetings') k)=jsonb_array_length(p_item->'meetings')
   ELSE false END)
  OR (p_item ? 'location' AND NOT appointment_system.meeting_location_valid(p_item->'location'))
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_item->'required_preparation') field
   WHERE jsonb_typeof(field)<>'string' OR field#>>'{}' NOT IN ('birth_date','birth_time','birth_place','notes','second_person'))
  AND (SELECT count(*)=count(DISTINCT field) FROM jsonb_array_elements(p_item->'required_preparation') field);
END $function$;
-- G1: the website's `location` is allowed when its meeting is in_person or any service's `meetings` lists in_person
-- (still required when the meeting is in_person, refused otherwise, gains section 2 [CR-S12]); a service offering
-- in_person needs its own place or the website's; a place on a service that does not offer in_person is refused; a
-- service offering phone needs `phone` in required_contacts. G3: optional `direct_per_phone`, 1-10. G9: optional
-- `site_catalogue` and `reviews`, judged by the hook settings_catalogue_valid (067).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 054:670.
CREATE OR REPLACE FUNCTION appointment_system.validate_business_v3(p_spec jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE item jsonb; languages text[]; visits boolean; kinds jsonb; providers text[]:=ARRAY[]::text[]; seen text[]:=ARRAY[]::text[];
BEGIN
 IF octet_length(p_spec::text)>131072 OR NOT appointment_system.bounded_integer(p_spec->'version',3,3)
  OR NOT appointment_system.exact_keys(p_spec-'appointment_changes'-'direct_per_phone'-'site_catalogue'-'reviews',ARRAY['version','timezone','languages','provider_word','offer_word',
   'slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','meeting','location',
   'display_duration','booking_verification','required_contacts','email_budget','site','messages','providers','services','offers'])
  OR NOT appointment_system.no_control_characters(p_spec)
  OR (p_spec ? 'direct_per_phone' AND NOT appointment_system.bounded_integer(p_spec->'direct_per_phone',1,10))
  OR NOT appointment_system.settings_catalogue_valid(p_spec)
  OR (p_spec ? 'appointment_changes' AND (jsonb_typeof(p_spec->'appointment_changes') IS DISTINCT FROM 'string'
      OR p_spec->>'appointment_changes' NOT IN ('legacy_notice','staff_discretion')))
  OR jsonb_typeof(p_spec->'timezone') IS DISTINCT FROM 'string'
  OR NOT appointment_system.bounded_integer(p_spec->'slot_step_minutes',5,120)
  OR (p_spec->>'slot_step_minutes')::integer%5<>0
  OR NOT appointment_system.bounded_integer(p_spec->'notice_minutes',0,10080)
  OR NOT appointment_system.bounded_integer(p_spec->'horizon_days',1,365)
  OR NOT appointment_system.bounded_integer(p_spec->'buffer_before_minutes',0,120)
  OR NOT appointment_system.bounded_integer(p_spec->'buffer_after_minutes',0,120)
  OR jsonb_typeof(p_spec->'display_duration') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_spec->'meeting') IS DISTINCT FROM 'string'
  OR p_spec->>'meeting' NOT IN ('internal','google_meet','in_person')
  OR NOT appointment_system.exact_keys(p_spec->'booking_verification',ARRAY['email','sms'])
  OR jsonb_typeof(p_spec#>'{booking_verification,email}') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(p_spec#>'{booking_verification,sms}') IS DISTINCT FROM 'boolean'
  OR p_spec->'required_contacts' NOT IN ('[]'::jsonb,'["phone"]'::jsonb,'["email"]'::jsonb,'["email","phone"]'::jsonb,'["phone","email"]'::jsonb)
  OR (p_spec->'required_contacts' @> '["email"]'::jsonb) IS DISTINCT FROM (p_spec#>'{booking_verification,email}'='true'::jsonb)
  OR NOT appointment_system.exact_keys(p_spec->'email_budget',ARRAY['daily','rolling','verification_daily','verification_rolling'])
  OR p_spec->'languages' NOT IN ('["hi"]'::jsonb,'["en"]'::jsonb,'["hi","en"]'::jsonb,'["en","hi"]'::jsonb)
  OR NOT appointment_system.switches_valid(p_spec->'site',ARRAY['online_payment','offers','enquiry','booking_for_someone_else','birth_details'])
  OR NOT appointment_system.exact_keys(p_spec->'messages',ARRAY['channels','grid','team_copy','daily_limit','code_daily_limit'])
  OR NOT appointment_system.switches_valid(p_spec#>'{messages,channels}',ARRAY['whatsapp','sms','email'])
  OR NOT appointment_system.exact_keys(p_spec#>'{messages,grid}',ARRAY['booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received'])
  OR jsonb_typeof(p_spec#>'{messages,team_copy}') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.bounded_integer(p_spec#>'{messages,daily_limit}',1,5000)
  OR NOT appointment_system.bounded_integer(p_spec#>'{messages,code_daily_limit}',1,5000)
  OR jsonb_typeof(p_spec->'providers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'providers') NOT BETWEEN 1 AND 50
  OR jsonb_typeof(p_spec->'services') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'services') NOT BETWEEN 1 AND 200
  OR jsonb_typeof(p_spec->'offers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'offers')>50
 THEN RETURN false; END IF;
 visits:=EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'services') s
  WHERE jsonb_typeof(s->'meetings')='array' AND s->'meetings' @> '["in_person"]'::jsonb);
 IF p_spec->>'meeting'='in_person' OR (visits AND p_spec->'location'<>'null'::jsonb) THEN
  IF NOT appointment_system.meeting_location_valid(p_spec->'location') THEN RETURN false; END IF;
 ELSIF p_spec->'location'<>'null'::jsonb THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_each(p_spec->'email_budget') budget WHERE NOT appointment_system.bounded_integer(budget.value,0,100000))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_spec#>'{messages,grid}') kind WHERE NOT appointment_system.switches_valid(kind.value,ARRAY['whatsapp','sms','email']))
 THEN RETURN false; END IF;
 IF (p_spec#>>'{email_budget,daily}')::integer>(p_spec#>>'{email_budget,rolling}')::integer
  OR (p_spec#>>'{email_budget,verification_daily}')::integer>(p_spec#>>'{email_budget,daily}')::integer
  OR (p_spec#>>'{email_budget,verification_rolling}')::integer>(p_spec#>>'{email_budget,rolling}')::integer
  OR (p_spec#>>'{email_budget,verification_daily}')::integer>(p_spec#>>'{email_budget,verification_rolling}')::integer
 THEN RETURN false; END IF;
 SELECT array_agg(value) INTO languages FROM jsonb_array_elements_text(p_spec->'languages');
 IF NOT appointment_system.language_words(p_spec->'provider_word',languages,40)
  OR NOT appointment_system.language_words(p_spec->'offer_word',languages,40) THEN RETURN false; END IF;
 IF NOT appointment_system.settings_providers_valid(p_spec) OR NOT appointment_system.has_shown_provider(p_spec) THEN RETURN false; END IF;
 SELECT array_agg(entry.value->>'id') INTO providers FROM jsonb_array_elements(p_spec->'providers') entry;
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'services') LOOP
  IF NOT appointment_system.settings_service_valid(item,providers,languages) OR item->>'id'=ANY(seen) THEN RETURN false; END IF;
  kinds:=appointment_system.service_meetings(p_spec,item);
  IF (item ? 'location' AND NOT kinds @> '["in_person"]'::jsonb)
   OR (kinds @> '["in_person"]'::jsonb AND NOT item ? 'location' AND p_spec->'location'='null'::jsonb)
   OR (kinds @> '["phone"]'::jsonb AND NOT p_spec->'required_contacts' @> '["phone"]'::jsonb) THEN RETURN false; END IF;
  seen:=array_append(seen,item->>'id');
 END LOOP;
 seen:=ARRAY[]::text[];
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'offers') LOOP
  IF NOT appointment_system.settings_offer_valid(item,providers,languages) OR item->>'id'=ANY(seen) THEN RETURN false; END IF;
  seen:=array_append(seen,item->>'id');
 END LOOP;
 RETURN EXISTS(SELECT 1 FROM pg_timezone_names WHERE name=p_spec->>'timezone');
END $function$;

-- =====================================================================================================
-- 4. Readiness per kind and the public read (G1, G7, G9's hook)
-- =====================================================================================================
-- G1, G7: her calendar part is per kind: she is ready while one of her enabled services has a kind that is bookable now
-- (meeting_ready: google_meet needs her calendar grant through provider_calendar_resource). Her payment part is unchanged.
-- A document without `meetings` answers as before inside public_read_bookable (which also needs an enabled service).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 054:344.
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider_ready(p_spec jsonb, p_provider text)
 RETURNS boolean
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'services') s
  CROSS JOIN LATERAL jsonb_array_elements_text(appointment_system.service_meetings(p_spec,s)) k(kind)
  WHERE s->>'provider_id'=p_provider AND s->'enabled'='true'::jsonb AND appointment_system.meeting_ready(p_provider,k.kind))
  AND coalesce((SELECT CASE appointment_system.public_read_payment(p_spec,entry.item)
    WHEN 'online' THEN EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
     WHERE a.provider_id=p_provider AND a.state='active' AND a.credential_version IS NOT NULL AND a.problem IS NULL
      AND (a.mode='test' OR appointment_system.installation_value('environment')='production'))
    WHEN 'direct' THEN true
    ELSE false END
   FROM jsonb_array_elements(p_spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider),false)
$function$;
-- G1: a service is promised while one of its kinds is bookable now, and a service carrying `meetings` promises its kinds
-- (so a page that read other kinds answers promise_changed at checkout). A service without `meetings` is unchanged.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 054 (public_read_promise).
CREATE OR REPLACE FUNCTION appointment_system.public_read_promise(p_spec jsonb, p_switch boolean, p_provider jsonb, p_hours jsonb, p_service jsonb)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_hours)
   AND p_service->'provider_id'=p_provider->'id' AND p_service->'enabled'='true'::jsonb
   AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(appointment_system.service_meetings(p_spec,p_service)) k(kind)
    WHERE appointment_system.meeting_ready(p_provider->>'id',k.kind)) THEN
  jsonb_build_object('provider_id',p_provider->'id','service_id',p_service->'id',
   'payment',appointment_system.public_read_payment(p_spec,p_provider),
   'amount_paise',p_service#>'{pricing,amount_paise}','maximum_questions',p_service#>'{pricing,maximum_questions}',
   'pricing_kind',p_service#>'{pricing,kind}','duration_minutes',p_service->'duration_minutes',
   'cancellation',appointment_system.public_read_cancellation(p_spec,p_provider))
  ||CASE WHEN appointment_system.public_read_payment(p_spec,p_provider)='direct'
   THEN jsonb_build_object('phone_code',p_spec#>'{booking_verification,sms}'='true'::jsonb) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_service->'meetings')='array' THEN jsonb_build_object('meetings',p_service->'meetings') ELSE '{}'::jsonb END END
$function$;
-- G1: a service carrying `meetings` lists each kind with whether it is bookable now (the service promised and the kind
-- ready), in the document's order; a service carrying its own `location` serves it beside its kinds. A service without
-- either member is unchanged (byte-identical answers).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 056 (public_read_provider).
CREATE OR REPLACE FUNCTION appointment_system.public_read_provider(p_spec jsonb, p_switch boolean, p_provider jsonb, p_profile jsonb, p_offers jsonb)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('id',p_provider->'id','names',p_provider->'names',
  'booking',route.bookable,
  'timing',jsonb_build_object('notice_minutes',route.timing->'notice_minutes','horizon_days',route.timing->'horizon_days'),
  'hours',coalesce((SELECT jsonb_agg(jsonb_build_object('weekday',w->'weekday','start',w->'start','end',w->'end')
    ORDER BY w->'weekday',w->>'start',w->>'end') FROM jsonb_array_elements(p_profile->'hours') w),'[]'::jsonb),
  'payment',route.payment,'direct_note',CASE WHEN route.payment='direct' THEN p_provider#>'{payment,direct_note}' END,
  'cancellation',CASE WHEN route.bookable THEN appointment_system.public_read_cancellation(p_spec,p_provider)
   ELSE '{"rule":"talk","hours":null}'::jsonb END,
  'services',coalesce((SELECT jsonb_agg(jsonb_build_object('id',service->'id','names',service->'names',
     'duration_minutes',service->'duration_minutes','pricing',service->'pricing',
     'preparation',appointment_system.public_read_preparation(p_spec,service),
     'promise',CASE WHEN promise IS NOT NULL THEN appointment_system.settings_digest(promise) END)
    ||CASE WHEN jsonb_typeof(service->'meetings')='array' THEN jsonb_build_object('meetings',(SELECT jsonb_agg(jsonb_build_object('kind',k.kind,
      'bookable',promise IS NOT NULL AND appointment_system.meeting_ready(p_provider->>'id',k.kind#>>'{}')) ORDER BY k.n)
      FROM jsonb_array_elements(service->'meetings') WITH ORDINALITY k(kind,n))) ELSE '{}'::jsonb END
    ||CASE WHEN jsonb_typeof(service->'location')='object' THEN jsonb_build_object('location',service->'location') ELSE '{}'::jsonb END ORDER BY m)
    FROM jsonb_array_elements(p_spec->'services') WITH ORDINALITY b(service,m)
    CROSS JOIN LATERAL (SELECT appointment_system.public_read_promise(p_spec,p_switch,p_provider,p_profile->'hours',service) AS promise) terms
    WHERE service->'provider_id'=p_provider->'id' AND service->'enabled'='true'::jsonb),'[]'::jsonb),
  'contact',jsonb_build_object(
   'whatsapp',CASE WHEN p_profile#>'{contact,whatsapp,shown}'='true'::jsonb THEN p_profile#>'{contact,whatsapp,value}' END,
   'phone',CASE WHEN p_profile#>'{contact,phone,shown}'='true'::jsonb THEN p_profile#>'{contact,phone,value}' END,
   'phone_2',CASE WHEN p_profile#>'{contact,phone,shown}'='true'::jsonb AND jsonb_typeof(p_profile#>'{contact,phone,value}')='string'
    THEN p_profile#>'{contact,phone,second}' END,
   'email',CASE WHEN p_profile#>'{contact,email,shown}'='true'::jsonb THEN p_profile#>'{contact,email,value}' END,
   'map',CASE WHEN p_profile#>'{contact,map,shown}'='true'::jsonb THEN jsonb_build_object('kind',p_profile#>'{contact,map,kind}',
    'label',p_profile#>'{contact,map,label}','url',p_profile#>'{contact,map,url}') END),
  'contact_hours',coalesce(p_profile->'contact_hours','[]'::jsonb),
  'answering_phone',coalesce(p_profile->'answering_phone','false'::jsonb),
  'offers',p_offers)
 FROM (SELECT bookable,CASE WHEN bookable THEN appointment_system.public_read_payment(p_spec,p_provider) END AS payment,
   appointment_system.provider_timing(p_spec,p_provider->>'id') AS timing
  FROM (SELECT appointment_system.public_read_bookable(p_spec,p_switch,p_provider,p_profile->'hours') AS bookable) effective) route
$function$;
-- G9's hook: the read merges public_catalogue_members (here nothing; lane G3 re-makes the hook in 067).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 056:241.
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
  ||appointment_system.public_catalogue_members(p_spec)
$function$;
-- Ruling W-R1 (build map 09 section 15): the format 3 booking policy also carries `read`, exactly the body the public read
-- serves (public_read_document with its revision, as public_read() answers and /api/public-read sends it): one source, so
-- a booking page drawn by the browser takes its services from here and never calls the read (spec S18).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 044:384.
CREATE OR REPLACE FUNCTION appointment_system.entry_public_policy_v3()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE saved appointment_system.intake_settings%ROWTYPE; spec jsonb;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('settings_version',3,'server_now',clock_timestamp(),'schedule_browsing_open',saved.schedule_browsing_open,
  'booking_verification_policy_hash',appointment_system.verification_policy(spec),
  'required_contacts',spec->'required_contacts','booking_verification',spec->'booking_verification')
  ||(SELECT jsonb_build_object('read',r.body||jsonb_build_object('revision',appointment_system.settings_digest(r.body)))
     FROM (SELECT appointment_system.public_read_document() AS body) r);
END $function$;

-- =====================================================================================================
-- 5. The checkout and the booking's facts (G1, G3)
-- =====================================================================================================
-- G1: the meeting part of the terms comes from service_meeting_terms for the service's first kind (the checkout
-- replaces it with the chosen kind); for a service without `meetings` that is the website's meeting, its label and
-- the website's place exactly as before.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 052:234.
CREATE OR REPLACE FUNCTION appointment_system.booking_terms_v3(p_spec jsonb, p_service jsonb, p_questions integer, p_promise jsonb)
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('id',p_service->'id','provider_id',p_service->'provider_id','names',p_service->'names',
  'enabled',p_service->'enabled','duration_minutes',p_service->'duration_minutes','pricing',p_service->'pricing',
  'required_preparation',appointment_system.public_read_preparation(p_spec,p_service),
  'name',p_service#>ARRAY['names',words.language],'resource_id',p_service->'provider_id',
  'resource_name',provider.item#>ARRAY['names',words.language],'provider_names',provider.item->'names',
  'facts_version',2,'settings_version',3,
  'display_duration',p_spec->'display_duration',
  'amount_paise',(p_service#>>'{pricing,amount_paise}')::bigint*CASE WHEN p_service#>>'{pricing,kind}'='per_question' THEN p_questions ELSE 1 END,
  'questions',p_questions,'currency','INR','promise',p_promise,'promise_digest',appointment_system.settings_digest(p_promise),
  'seller',provider.item->'seller','message_language',provider.item->'message_language')
  ||appointment_system.service_meeting_terms(p_spec,p_service,appointment_system.service_meetings(p_spec,p_service)->>0)
 FROM (SELECT p_spec->'languages'->>0 AS language) words
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(p_spec->'providers') entry(item)
  WHERE entry.item->'id'=p_service->'provider_id') provider ON true
 WHERE p_promise IS NOT NULL AND p_questions BETWEEN 1 AND (p_service#>>'{pricing,maximum_questions}')::integer
  AND (p_service#>>'{pricing,kind}' IS DISTINCT FROM 'fixed' OR p_questions=1)
  AND jsonb_typeof(provider.item->'seller')='object' AND jsonb_typeof(provider.item->'message_language')='string'
$function$;
-- G1: the body's `meeting` chooses the kind: required when the service offers more than one (meeting_required), refused
-- when the service offers one or the kind is not one it offers (invalid_request), refused when that kind is not
-- bookable now (meeting_unavailable); the promise (step 5) carries the service's kinds, so a page that read other
-- kinds answers promise_changed. The chosen kind and the place used go into the frozen terms (the snapshot's one
-- `meeting` value and its `location`). G3: the open direct bookings per number are counted against
-- direct_open_limit(spec) instead of 2.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 054:393.
CREATE OR REPLACE FUNCTION appointment_system.entry_reserve_checkout_v3(p_context uuid, p_request uuid, p_receipt text, p_fingerprint text, p_input jsonb, p_expected jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE ctx appointment_system.checkout_contexts%ROWTYPE; admission appointment_system.checkout_admissions%ROWTYPE;
 settings appointment_system.intake_settings%ROWTYPE; spec jsonb; service jsonb; provider text; promised jsonb; terms jsonb;
 instant timestamptz:=clock_timestamp(); starts timestamptz; local_day date; offer record; identifier uuid; existing_id uuid;
 reason text; answer jsonb; quantity integer; whom text; preparation jsonb;
 grant_row appointment_system.booking_verification_grants%ROWTYPE;
 her_account appointment_system.provider_payment_accounts%ROWTYPE; her_route text; her_note jsonb; visitor_phone text; listed boolean;
 phone_check text; phone_row appointment_system.phone_code_grants%ROWTYPE; number text; kinds jsonb; chosen text;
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
  OR appointment_system.settings_digest(p_input-'turnstile') IS DISTINCT FROM p_fingerprint
 THEN RETURN jsonb_build_object('code','request_conflict'); END IF;
 IF admission.outcome='committed' THEN
  SELECT id INTO existing_id FROM appointment_system.bookings WHERE request_id=p_request;
  RETURN jsonb_build_object('code','existing','booking_id',existing_id);
 END IF;
 IF admission.outcome<>'pending' THEN RETURN jsonb_build_object('code','request_rejected'); END IF;
 -- 3. The request's shape: a page from before the move to format 3 is told to refresh. The page's
 -- language (session 3.4) is one of the document's.
 IF p_input ? 'quote_version' OR p_input ? 'payment_method' THEN reason:='upgrade_required';
 ELSIF jsonb_typeof(p_input->'promise') IS DISTINCT FROM 'string' OR p_input->>'promise' !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_input->'booking_for') IS DISTINCT FROM 'string' OR p_input->>'booking_for' NOT IN ('self','other')
  OR NOT appointment_system.bounded_integer(p_input->'normalization_version',3,3)
  OR appointment_system.booking_language(spec,p_input) IS NULL
 THEN reason:='invalid_details';
 ELSIF p_input ? 'meeting' AND (jsonb_typeof(p_input->'meeting') IS DISTINCT FROM 'string'
  OR p_input->>'meeting' NOT IN ('google_meet','phone','in_person')) THEN reason:='invalid_request';
 END IF;
 -- 4. The service, then her row, then her current account row (S16: intake_settings, then her row,
 -- as her profile save; S18: from P3 her account row FOR SHARE, so neither a mark nor a connection
 -- changes it before her booking is made). She has at most one waiting or active row (049).
 IF reason IS NULL THEN
  SELECT item INTO service FROM jsonb_array_elements(spec->'services') item WHERE item->>'id'=p_input->>'service_id';
  IF service IS NULL THEN reason:='service_unavailable';
  ELSE
   provider:=service->>'provider_id';
   PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE;
   SELECT * INTO her_account FROM appointment_system.provider_payment_accounts
   WHERE provider_id=provider AND state IN ('waiting','active') FOR SHARE;
  END IF;
 END IF;
 -- 5. The promise (S18). NULL covers every switch: hers, the site's payment, the service, her hours.
 -- A direct promise carries the owner's code switch (054), so a flip answers promise_changed here.
 IF reason IS NULL THEN
  promised:=appointment_system.booking_promise(provider,service->>'id');
  IF promised IS NULL THEN reason:='service_unavailable';
  ELSIF appointment_system.settings_digest(promised) IS DISTINCT FROM p_input->>'promise' THEN
   reason:='promise_changed';
   answer:=jsonb_build_object('code',reason,'promise',promised,'promise_digest',appointment_system.settings_digest(promised));
  END IF;
 END IF;
 -- 5b. The meeting kind (G1): the service's kinds (its `meetings`, else the website's meeting). Several: the body
 -- names one of them; one: the body names none. The chosen kind must be bookable now (her calendar for a Meet).
 IF reason IS NULL THEN
  kinds:=appointment_system.service_meetings(spec,service);
  IF jsonb_array_length(kinds)>1 AND NOT p_input ? 'meeting' THEN reason:='meeting_required';
  ELSIF p_input ? 'meeting' AND (jsonb_array_length(kinds)=1 OR NOT kinds @> jsonb_build_array(p_input->'meeting')) THEN
   reason:='invalid_request';
  ELSE
   chosen:=coalesce(p_input->>'meeting',kinds->>0);
   IF NOT appointment_system.meeting_ready(provider,chosen) THEN reason:='meeting_unavailable'; END IF;
  END IF;
 END IF;
 -- 6. Her route (session 3.2), from the recomputed promise only: the visitor never chooses it (step 3).
 -- Online: her account must be ready (as public_read_provider_ready, 054) and listed in the host's
 -- ready list, matched on all four fields, so a key missing on the host never becomes an order on
 -- another account. The refusal names her, and names her account when it is active and unmarked but
 -- not listed (the web marks it host_keys_missing once the host confirms it has no usable record).
 -- Direct: no account and no ready list; the visitor's phone is required (E3 sends her code to it), and
 -- the promise says how it is checked: a code (switch on, and whenever the promise does not say false)
 -- or Turnstile (switch off).
 IF reason IS NULL THEN
  her_route:=promised->>'payment';
  IF her_route='online' THEN
   listed:=EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_expected)='array' THEN p_expected ELSE '[]'::jsonb END) ready(item)
    WHERE ready.item=jsonb_build_object('provider_id',provider,'merchant_id',her_account.merchant_id,'mode',her_account.mode,
     'credential_version',her_account.credential_version));
   IF her_account.state IS DISTINCT FROM 'active' OR her_account.credential_version IS NULL OR her_account.problem IS NOT NULL
    OR NOT coalesce(her_account.mode='test' OR appointment_system.installation_value('environment')='production',false) OR NOT listed THEN
    reason:='payment_not_configured';
    answer:=jsonb_build_object('code',reason,'provider_id',provider)||CASE WHEN her_account.state='active' AND her_account.problem IS NULL AND NOT listed
     THEN jsonb_build_object('account',jsonb_build_object('merchant_id',her_account.merchant_id,'mode',her_account.mode,
      'credential_version',her_account.credential_version)) ELSE '{}'::jsonb END;
   END IF;
  ELSIF her_route='direct' THEN
   visitor_phone:=nullif(p_input->>'phone','');
   IF visitor_phone IS NULL THEN reason:='invalid_details'; END IF;
   -- Her note (S5), copied unchanged into the booking's terms at step 13 (C23).
   her_note:=(SELECT entry.item#>'{payment,direct_note}' FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=provider);
   phone_check:=CASE WHEN promised->'phone_code'='false'::jsonb THEN 'turnstile' ELSE 'code' END;
  ELSE
   reason:='payment_not_configured';
   answer:=jsonb_build_object('code',reason,'provider_id',provider);
  END IF;
 END IF;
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
   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised)||appointment_system.service_meeting_terms(spec,service,chosen);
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
 -- 10. The visitor's details, against what this service requires now (052: the second person too).
 IF reason IS NULL THEN
  reason:=appointment_system.checkout_details_reason(spec,p_input,terms->'required_preparation',instant);
  preparation:=appointment_system.checkout_preparation(spec,terms->'required_preparation',p_input);
 END IF;
 -- 11. Email verification, as 038 (generic; off for Project 005).
 IF reason IS NULL AND spec#>'{booking_verification,email}'='true'::jsonb THEN
  SELECT * INTO grant_row FROM appointment_system.booking_verification_grants
  WHERE digest=p_input->>'verification_grant' AND context_id=p_context AND email=p_input->>'email'
   AND purpose='booking' AND policy_digest=appointment_system.verification_policy(spec)
   AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN reason:='verification_required'; END IF;
 END IF;
 -- 11b. The visitor's phone for a direct booking (E3, C12, C13): the code grant bound to this context and
 -- this exact number, or with the owner's switch off Python's passing Turnstile check.
 IF reason IS NULL AND her_route='direct' THEN
  IF phone_check='code' THEN
   IF NOT EXISTS(SELECT 1 FROM appointment_system.phone_code_grants
    WHERE digest=p_input->>'phone_grant' AND context_id=p_context AND phone=visitor_phone
     AND purpose='direct_booking' AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL)
   THEN reason:='phone_code_required'; END IF;
  ELSIF p_input->'turnstile' IS DISTINCT FROM '"verified"'::jsonb THEN
   reason:=CASE WHEN p_input->'turnstile'='"unavailable"'::jsonb THEN 'turnstile_unavailable' ELSE 'turnstile_required' END;
  END IF;
 END IF;
 IF reason IS NOT NULL THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN coalesce(answer,jsonb_build_object('code',reason));
 END IF;
 -- 12. Capacity, as 038, on her own claims. A direct checkout first takes the lock on the visitor's
 -- number (E3, C24), taken by direct checkouts only and always just before the capacity window, so
 -- two requests for one number queue and the second counts the first's booking.
 IF her_route='direct' THEN PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||visitor_phone,0)); END IF;
 PERFORM appointment_system.lock_capacity_window(offer.occupied_start,offer.occupied_end);
 instant:=clock_timestamp();
 -- Her own notice (session 3.1, D-100): the same effective value the offer above was found with.
 IF offer.starts_at<instant+make_interval(mins=>(appointment_system.provider_timing(spec,provider)->>'notice_minutes')::integer) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END IF;
 -- At most direct_open_limit (G3; two when the document says nothing) open direct bookings per number (E3), with
 -- any providers: confirmed and not yet ended.
 -- A cancelled or ended booking no longer counts, and online bookings never do.
 IF her_route='direct' AND (SELECT count(*) FROM appointment_system.bookings WHERE phone=visitor_phone
  AND payment_method='direct' AND state='confirmed' AND ends_at>instant)>=appointment_system.direct_open_limit(spec) THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','direct_limit_reached');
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
 -- The code grant, locked (054): the code requests of this context wait on the context row checkout holds.
 IF her_route='direct' AND phone_check='code' THEN
  SELECT * INTO phone_row FROM appointment_system.phone_code_grants
   WHERE digest=p_input->>'phone_grant' AND context_id=p_context AND phone=visitor_phone
    AND purpose='direct_booking' AND expires_at>instant AND consumed_request IS NULL AND revoked_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN
   UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
   RETURN jsonb_build_object('code','phone_code_required');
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
 -- 13. The booking and its claim. Online: held for 10 minutes, its order on her own merchant, mode
 -- and version (the row locked at step 4). Direct (C20): confirmed at once, no hold, no order, the
 -- context's checkout pointer left null, her note frozen in its terms (an online booking's terms gain
 -- no key), and the jobs a paid booking gets when its payment is accepted (036:490-496) queued at
 -- once: both acknowledgements (the visitor's only with an email), her Meet, both Sheets rows.
 -- Every booking gets its 8-digit number (052, drawn last: it locks its candidate) and the page's language.
 identifier:=gen_random_uuid();
 number:=appointment_system.new_booking_number();
 BEGIN
  INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,
   amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,email,phone,preparation,
   hold_expires_at,receipt_expires_at,created_at,original_starts_at,activation_epoch,receipt_format,receipt_key_id,
   resource_id,payment_method,booking_for,booking_number,language)
  VALUES(identifier,p_request,p_context,CASE WHEN her_route='direct' THEN 'confirmed' ELSE 'held' END,service->>'id',settings.policy_version,
   CASE WHEN her_route='direct' THEN terms||jsonb_build_object('direct_note',her_note) ELSE terms END,
   (terms->>'amount_paise')::bigint,'INR',offer.starts_at,offer.ends_at,spec->>'timezone',
   p_input->>'full_name',p_input->>'email',nullif(p_input->>'phone',''),preparation,
   CASE WHEN her_route='online' THEN least(offer.starts_at,instant+interval '10 minutes') END,offer.ends_at+interval '24 hours',instant,
   offer.starts_at,ctx.activation_epoch,'v1',p_input#>>'{_receipt,key_id}',provider,her_route,whom,number,
   appointment_system.booking_language(spec,p_input));
  -- The occupied range carries the website's gap before and her own gap after (session 3.1): a
  -- later change of her gap leaves this booking's claim as it was booked.
  INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id)
  VALUES(gen_random_uuid(),identifier,offer.occupied_start,offer.occupied_end,provider);
  IF her_route='online' THEN
   INSERT INTO appointment_system.payment_orders(booking_id,merchant_id,mode,credential_version)
   VALUES(identifier,her_account.merchant_id,her_account.mode,her_account.credential_version);
  ELSE
   INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
   SELECT gen_random_uuid(),identifier,kind,role,1
   FROM (VALUES ('booking_ack','customer'),('booking_ack','client'),('booking_calendar','calendar'),
                ('sheet_booking','client_sheet'),('sheet_booking','agency_sheet')) jobs(kind,role)
   WHERE (kind<>'booking_calendar' OR terms->>'meeting'='google_meet')
    AND (role<>'customer' OR p_input->>'email' IS NOT NULL)
   ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
  END IF;
  IF grant_row.digest IS NOT NULL THEN
   UPDATE appointment_system.booking_verification_grants SET consumed_request=p_request
   WHERE digest=grant_row.digest AND consumed_request IS NULL AND expires_at>clock_timestamp() AND revoked_at IS NULL;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='40001',MESSAGE='verification changed'; END IF;
  END IF;
  -- The code grant is used once, by this booking, in its own transaction (as the email grant above).
  IF phone_row.digest IS NOT NULL THEN
   UPDATE appointment_system.phone_code_grants SET consumed_request=p_request,consumed_at=clock_timestamp()
   WHERE digest=phone_row.digest AND consumed_request IS NULL AND expires_at>clock_timestamp() AND revoked_at IS NULL;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='40001',MESSAGE='verification changed'; END IF;
  END IF;
  IF her_route='online' THEN UPDATE appointment_system.checkout_contexts SET active_checkout_id=identifier WHERE id=p_context; END IF;
  UPDATE appointment_system.checkout_admissions SET outcome='committed' WHERE request_id=p_request;
 EXCEPTION WHEN exclusion_violation THEN
  UPDATE appointment_system.checkout_admissions SET outcome='rejected' WHERE request_id=p_request;
  RETURN jsonb_build_object('code','time_unavailable');
 END;
 RETURN jsonb_build_object('code','reserved','booking_id',identifier);
END $function$;
-- G3: the contact correction's direct lock counts against direct_open_limit of the saved document instead of 2.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 054:746.
CREATE OR REPLACE FUNCTION appointment_system.entry_studio_support_change(p_session text, p_client text, p_origin text, p_operation uuid, p_reference uuid, p_revision integer, p_action text, p_reason text, p_payment text, p_email text, p_phone text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
 -- E3 (C31): the new number of a direct booking keeps at most direct_open_limit open direct bookings, as at checkout.
 IF p_action='contact_correction' AND b.payment_method='direct' AND b.phone IS DISTINCT FROM p_phone THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('direct-phone:'||p_phone,0));
  IF (SELECT count(*) FROM appointment_system.bookings WHERE phone=p_phone AND payment_method='direct' AND state='confirmed'
   AND ends_at>clock_timestamp() AND id<>b.id)>=appointment_system.direct_open_limit(appointment_system.current_business())
   THEN RETURN jsonb_build_object('code','direct_limit_reached'); END IF;
 END IF;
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
END $function$;
-- G1: a phone booking has no meeting to make, as internal and in_person (meeting_state `not_created`).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 056:96.
CREATE OR REPLACE FUNCTION appointment_system.booking_receipt_facts(p_booking appointment_system.bookings, p_at timestamp with time zone)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
          WHEN b.state='cancelled' THEN 'cancelled' WHEN b.service_snapshot->>'meeting' IN ('internal','in_person','phone') THEN 'not_created'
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

$function$;

-- =====================================================================================================
-- 6. The messages' state (G1): `meeting` with the names meet, phone and visit (a pack kind listing the state key
-- `meeting` picks its templates by the booking's kind; a pack whose kinds do not list it is unchanged)
-- =====================================================================================================
-- G1: the facts carry the booking's kind (the frozen snapshot's `meeting`).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 053 (C7).
CREATE OR REPLACE FUNCTION appointment_system.message_booking_facts(b appointment_system.bookings, p_contact jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT jsonb_build_object('pay',CASE WHEN b.payment_method='online' THEN 'online' ELSE 'direct' END,
  'other',b.booking_for='other',
  'ask',coalesce(b.service_snapshot#>>'{pricing,kind}'='per_question',false),
  'birth',coalesce(b.service_snapshot#>>'{pricing,kind}' IS DISTINCT FROM 'per_question'
   AND b.service_snapshot->'required_preparation' ?| ARRAY['birth_date','birth_time','birth_place'],false),
  'pair',jsonb_typeof(b.preparation->'person2')='object',
  'wa',coalesce(p_contact#>'{whatsapp,shown}'='true'::jsonb AND p_contact#>>'{whatsapp,value}' ~ '^\+[1-9][0-9]{6,14}$',false),
  'email',coalesce(b.email,'')<>'',
  'q',coalesce(btrim(b.preparation->>'notes'),'')<>'',
  'meeting',b.service_snapshot->>'meeting')
$function$;
-- G1: three names of the state key `meeting`: meet (google_meet), phone, visit (in_person); internal holds none.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 053 (C1).
CREATE OR REPLACE FUNCTION appointment_system.message_state(p_states jsonb, p_facts jsonb)
 RETURNS text
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT coalesce(string_agg(c.name,'+' ORDER BY c.name COLLATE "C"),'-')
 FROM (VALUES
  ('online','pay',p_facts->>'pay' IS DISTINCT FROM 'direct'),('direct','pay',p_facts->>'pay'='direct'),
  ('self','other',p_facts->'other' IS DISTINCT FROM 'true'::jsonb),('other','other',p_facts->'other'='true'::jsonb),
  ('birth','birth',p_facts->'birth'='true'::jsonb),('nobirth','birth',p_facts->'birth' IS DISTINCT FROM 'true'::jsonb),
  ('wa','wa',p_facts->'wa'='true'::jsonb),('pair','pair',p_facts->'pair'='true'::jsonb),('ask','ask',p_facts->'ask'='true'::jsonb),
  ('email','email',p_facts->'email'='true'::jsonb),('q','q',p_facts->'q'='true'::jsonb),
  ('topics','topics',p_facts->'topics'='true'::jsonb),('note','note',p_facts->'note'='true'::jsonb),
  ('course','course',p_facts->'course'='true'::jsonb),('nocourse','course',p_facts->'course' IS DISTINCT FROM 'true'::jsonb),
  ('account','form',p_facts->>'form' IN ('refused','nokeys','mismatch')),('refused','form',p_facts->>'form'='refused'),
  ('nokeys','form',p_facts->>'form'='nokeys'),('mismatch','form',p_facts->>'form'='mismatch'),
  ('meetwait','form',p_facts->>'form'='meetwait'),('daylimit','form',p_facts->>'form'='daylimit'),
  ('meet','meeting',p_facts->>'meeting'='google_meet'),('phone','meeting',p_facts->>'meeting'='phone'),
  ('visit','meeting',p_facts->>'meeting'='in_person')) c(name,state_key,holds)
 WHERE c.holds AND jsonb_typeof(p_states)='array' AND p_states ? c.state_key
$function$;

-- =====================================================================================================
-- 7. G7: every place format 3 builds or tests a provider calendar name (gains section 8, section 14's searches)
-- =====================================================================================================
-- G7: the Meet branch checks the owner of the provider's calendar resource (provider_calendar_resource: `calendar` for
-- `default`). The in-person private-copy branch keeps `calendar_<id>` (resource_calendars never lists `default`).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 053:852.
CREATE OR REPLACE FUNCTION appointment_system.entry_finish_google_delivery(p_job uuid, p_lease uuid, p_state text, p_provider text, p_meet text, p_error text, p_delay integer, p_ical_uid text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.delivery_jobs%ROWTYPE; b appointment_system.bookings%ROWTYPE; booking uuid; stale boolean; expected_event text;in_person boolean; v3 boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
    IF p_state IS NULL OR p_state NOT IN ('done','waiting','failed','attention','obsolete') OR p_delay IS NULL OR p_delay NOT BETWEEN 15 AND 3600
       OR (p_error IS NOT NULL AND p_error !~ '^[a-z_]{1,80}$')
       OR (p_ical_uid IS NOT NULL AND (length(p_ical_uid) NOT BETWEEN 3 AND 255 OR p_ical_uid ~ '[[:cntrl:][:space:]]')) THEN RETURN false; END IF;
    SELECT booking_id INTO booking FROM appointment_system.delivery_jobs WHERE id=p_job;
    SELECT * INTO b FROM appointment_system.bookings WHERE id=booking FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    v3:=b.service_snapshot->'settings_version'='3'::jsonb;
    SELECT * INTO j FROM appointment_system.delivery_jobs WHERE id=p_job FOR UPDATE;
    IF NOT FOUND OR j.lease_token IS DISTINCT FROM p_lease OR p_lease IS NULL OR j.state<>'processing'
       OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN false; END IF;
    IF j.kind NOT IN ('booking_calendar','sheet_booking') AND NOT(j.kind='booking_cancelled' AND j.recipient_role='calendar') THEN RETURN false; END IF;
    in_person:=j.kind<>'sheet_booking' AND coalesce(j.payload#>>'{service_snapshot,meeting}'='in_person',false);
    IF in_person AND (p_meet IS NOT NULL OR p_state='waiting'
      OR j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
      OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    IF j.kind<>'sheet_booking' AND NOT in_person AND p_state IN ('done','waiting','obsolete')
      AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb
       OR EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=b.policy_version AND specification->'version'='3'::jsonb))
      AND (j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'
       OR j.payload->>'resource_id' IS DISTINCT FROM b.resource_id
       OR appointment_system.google_resource_owner(appointment_system.provider_calendar_resource(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;
    stale:=b.state<>'confirmed' OR b.revision<>j.booking_revision;
    IF p_state='obsolete' THEN
      IF j.kind<>'booking_calendar' OR NOT stale THEN RETURN false; END IF;
      IF NOT in_person THEN UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL WHERE booking_id=b.id AND booking_revision=j.booking_revision;END IF;
    ELSIF j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN
      expected_event:=appointment_system.calendar_event_identity(b.id,j.booking_revision,b.calendar_protocol);
      IF p_provider IS DISTINCT FROM expected_event THEN RETURN false; END IF;
      IF NOT in_person THEN
      INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,meet_url,ical_uid)
        VALUES(b.id,j.booking_revision,p_provider,CASE WHEN p_state='done' THEN 'ready' ELSE 'waiting' END,p_meet,p_ical_uid)
        ON CONFLICT(booking_id,booking_revision) DO UPDATE SET state=excluded.state,meet_url=excluded.meet_url,
         ical_uid=coalesce(excluded.ical_uid,appointment_system.meeting_events.ical_uid);
      END IF;
      IF stale THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload)
          VALUES(gen_random_uuid(),b.id,'booking_cancelled','calendar',j.booking_revision,j.payload)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO UPDATE
          SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL;
      ELSIF p_state='done' AND NOT in_person THEN
        INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,payload) SELECT gen_random_uuid(),b.id,'sheet_booking',destination,j.booking_revision,'meeting-ready',appointment_system.booking_snapshot(b.id) FROM unnest(ARRAY['client_sheet','agency_sheet'])destination ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        IF v3 THEN
         UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()
          WHERE booking_id=b.id AND booking_revision=j.booking_revision AND kind='booking_ack' AND state='pending' AND next_attempt_at='infinity';
        ELSIF b.email IS NOT NULL THEN
         INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision)
          VALUES(gen_random_uuid(),b.id,'booking_details','customer',j.booking_revision)
          ON CONFLICT(kind,booking_id,recipient_role,booking_revision,event_key) DO NOTHING;
        END IF;
      END IF;
    ELSIF j.kind='booking_cancelled' AND p_state='done' AND NOT in_person THEN
      UPDATE appointment_system.meeting_events SET state='cancelled',meet_url=NULL
        WHERE booking_id=b.id AND booking_revision=j.booking_revision;
    END IF;
    UPDATE appointment_system.delivery_jobs SET state=CASE WHEN p_state='obsolete' THEN 'suppressed' WHEN stale AND j.kind='booking_calendar' AND p_state IN ('done','waiting') THEN 'suppressed'
      WHEN p_state='done' THEN 'completed' WHEN p_state='attention' THEN 'needs_review' WHEN p_state='waiting' THEN 'retry_wait' ELSE 'retry_wait' END,
      provider_id=coalesce(p_provider,provider_id),last_error_code=p_error,
      next_attempt_at=clock_timestamp()+make_interval(secs=>p_delay),lease_token=NULL,lease_expires_at=NULL WHERE id=p_job;
    RETURN true;
END
$function$;
-- G7: each provider's calendar is her provider_calendar_resource (`calendar` for `default`).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 063:354.
CREATE OR REPLACE FUNCTION appointment_system.plug_providers(p_session text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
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
     WHERE r.resource=appointment_system.provider_calendar_resource(p->>'id'))) ORDER BY ordinality)
  FROM jsonb_array_elements(spec->'providers') WITH ORDINALITY AS listed(p,ordinality)),'[]'::jsonb));
END $function$;
-- G7: a calendar resource names its provider through calendar_provider (`default` for `calendar` while the saved
-- document lists it).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 063:513.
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
  ||CASE WHEN appointment_system.calendar_provider(r.resource) IS NOT NULL AND appointment_system.current_business()->'version'='3'::jsonb
   THEN jsonb_build_object('provider_id',appointment_system.calendar_provider(r.resource),
   'names',(SELECT p->'names' FROM jsonb_array_elements(appointment_system.current_business()->'providers') p
    WHERE p->>'id'=appointment_system.calendar_provider(r.resource))) ELSE '{}'::jsonb END
  ORDER BY r.resource),'[]'::jsonb) FROM appointment_system.google_resources r
  LEFT JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
  LEFT JOIN appointment_system.google_workbooks w ON w.role=CASE WHEN r.resource='agency_sheet' THEN 'agency' WHEN r.resource='client_sheet' THEN 'client' ELSE '' END
  WHERE (p_authority='company' OR r.resource IN ('calendar','client_sheet')) AND NOT (client AND r.resource='agency_sheet'));
END $function$;
-- G7: every provider calendar (calendar_provider IS NOT NULL: `calendar_<id>`, and `calendar` while `default` is listed).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 047:88.
CREATE OR REPLACE FUNCTION appointment_system.mark_expired_calendar_connections()
 RETURNS integer
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE marked integer;
BEGIN
 WITH expired AS (
  SELECT g.id FROM appointment_system.google_resource_grants g
  WHERE g.grant_expires_at<=clock_timestamp() AND g.revoked_at IS NULL
   AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required'
   AND coalesce(g.refresh_lease_until<=clock_timestamp(),true)
   AND EXISTS(SELECT 1 FROM appointment_system.google_resources r WHERE r.grant_id=g.id
    AND appointment_system.calendar_provider(r.resource) IS NOT NULL)
  ORDER BY g.id FOR UPDATE OF g SKIP LOCKED
 ) UPDATE appointment_system.google_resource_grants g SET last_error_code='google_reconnect_required'
   FROM expired e WHERE g.id=e.id;
 GET DIAGNOSTICS marked=ROW_COUNT;
 IF marked>0 THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN marked;
END $function$;
-- G7: a provider calendar's consent refreshes the public read (calendar_provider IS NOT NULL).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 047:20.
CREATE OR REPLACE FUNCTION appointment_system.finish_resource_consent(p_authority text, p_parent text, p_csrf text, p_id uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE a appointment_system.google_resource_attempts%ROWTYPE;parent_revision bigint;installed boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE id=p_id AND authority=p_authority AND parent_digest=p_parent;
 IF NOT FOUND THEN RETURN jsonb_build_object('code','consent_unavailable'); END IF;
 parent_revision:=appointment_system.resource_parent(p_authority,p_parent,p_csrf,a.signin_client,a.resource,true);
 IF a.result='saved' THEN RETURN jsonb_build_object('code','saved','resource',a.resource); END IF;
 IF a.result IS DISTINCT FROM 'pending' OR NOT appointment_system.resource_consent_current(a) THEN RETURN jsonb_build_object('code','consent_changed'); END IF;
 SELECT * INTO a FROM appointment_system.google_resource_attempts WHERE id=p_id FOR UPDATE;
 IF a.result='saved' THEN RETURN jsonb_build_object('code','saved','resource',a.resource); END IF;
 installed:=appointment_system.install_resource_grant(a.resource,a.resource_revision,a.grant_id,a.subject,a.owner_email,
  a.client_id,ARRAY[a.resource],a.scopes,a.encrypted_grant,a.grant_expires_at,'v1');
 UPDATE appointment_system.google_resource_attempts SET result=CASE WHEN installed THEN 'saved' ELSE 'changed' END,
  finished_at=clock_timestamp(),encrypted_grant=NULL WHERE id=p_id;
 IF installed AND appointment_system.calendar_provider(a.resource) IS NOT NULL THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN jsonb_build_object('code',CASE WHEN installed THEN 'saved' ELSE 'consent_changed' END,'resource',a.resource);
END $function$;
-- G7: the three tests of a provider calendar use calendar_provider IS NOT NULL.
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 047:49.
CREATE OR REPLACE FUNCTION appointment_system.finish_google_resource_refresh(p_resource text, p_id uuid, p_revision bigint, p_resource_revision bigint, p_lease uuid, p_encrypted text, p_expires timestamp with time zone, p_scopes jsonb, p_error text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE target appointment_system.google_resources%ROWTYPE;g appointment_system.google_resource_grants%ROWTYPE;was_ready boolean;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['worker','staff','company']);
 IF EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user AND purpose='staff')
  AND p_resource NOT IN ('calendar','client_sheet') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='resource access denied'; END IF;
 SELECT * INTO target FROM appointment_system.google_resources WHERE resource=p_resource AND revision=p_resource_revision AND (grant_id=p_id OR EXISTS(SELECT 1 FROM appointment_system.google_workbook_volumes v WHERE v.grant_id=p_id AND v.role=CASE WHEN p_resource='client_sheet' THEN 'client' WHEN p_resource='agency_sheet' THEN 'agency' ELSE '' END)) FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO g FROM appointment_system.google_resource_grants WHERE id=p_id AND revision=p_revision
  AND refresh_revision=p_revision AND refresh_lease=p_lease AND refresh_lease_until>clock_timestamp() AND revoked_at IS NULL FOR UPDATE;
 IF NOT FOUND OR g.owner_email<>target.owner_email OR NOT p_resource=ANY(g.resources) OR NOT g.client_id=ANY(target.retained_clients) THEN RETURN false; END IF;
 was_ready:=g.last_error_code IS NULL OR g.last_error_code='google_request_failed';
 IF p_error IS NOT NULL THEN
  IF p_error NOT IN ('google_reconnect_required','google_request_failed','google_account_mismatch','google_permissions_mismatch','google_token_invalid','google_saved_grant_invalid') THEN RETURN false; END IF;
  UPDATE appointment_system.google_resource_grants SET refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL,
   last_error_code=CASE WHEN appointment_system.calendar_provider(p_resource) IS NOT NULL AND NOT was_ready AND p_error='google_request_failed' THEN g.last_error_code ELSE p_error END WHERE id=p_id;
  IF appointment_system.calendar_provider(p_resource) IS NOT NULL AND was_ready AND p_error<>'google_request_failed' THEN PERFORM appointment_system.refresh_public_read(); END IF;
  RETURN true;
 END IF;
 IF p_encrypted IS NULL OR length(p_encrypted) NOT BETWEEN 100 AND 32768
  OR NOT coalesce(appointment_system.resource_scopes_valid(g.resources,p_scopes),false)
  OR (SELECT array_agg(CASE WHEN s#>>'{}'='email' THEN 'https://www.googleapis.com/auth/userinfo.email' ELSE s#>>'{}' END ORDER BY CASE WHEN s#>>'{}'='email' THEN 'https://www.googleapis.com/auth/userinfo.email' ELSE s#>>'{}' END) FROM jsonb_array_elements(g.scopes)s)
     IS DISTINCT FROM (SELECT array_agg(s#>>'{}' ORDER BY s#>>'{}') FROM jsonb_array_elements(p_scopes)s)
  OR (p_expires IS NOT NULL AND (NOT isfinite(p_expires) OR p_expires<=clock_timestamp())) THEN RETURN false; END IF;
 UPDATE appointment_system.google_resource_grants SET encrypted_grant=p_encrypted,grant_format='v1',scopes=p_scopes,
  grant_expires_at=p_expires,revision=revision+1,refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL,last_error_code=NULL WHERE id=p_id;
 IF appointment_system.calendar_provider(p_resource) IS NOT NULL AND NOT was_ready THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN true;
END $function$;
-- Security review L3 (chunk 02, 3 December 2026; the main agent's ruling): a lease keeps the effective features of the
-- key that last used it, as plug_open judged them (plug_effective of the token's grants; NULL for the master), so
-- 068's studio_site_state filters its items by the key's features in the database too (contract section 17).
ALTER TABLE appointment_system.plug_leases ADD COLUMN features text[]
 CHECK(features<@ARRAY['bookings.see','bookings.change','hours.see','hours.change','fees.see','fees.change',
  'inquiries.see','inquiries.answer','payments.see','booking.change','website.see','website.change']),
 ADD CONSTRAINT plug_leases_features CHECK(role<>'master' OR features IS NULL);
-- Build map request P9 (G7): the client owner's connection link names the one person's calendar through
-- provider_calendar_resource (`calendar` for a converted website's `default`). Build map request B1 (lane B, room map
-- section 9.6 rule 4, CR-S8): site.retry's item key, passed as the resource, is checked again here (B's exact lines).
-- Security review L3: the lease keeps this request's effective features (plug_leases.features, above).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 062 (plug_open, as lane P left it).
CREATE OR REPLACE FUNCTION appointment_system.plug_open(p_jti_digest text, p_sub uuid, p_role text, p_provider text, p_grants text[], p_sid text, p_sst timestamp with time zone, p_sxp timestamp with time zone, p_auth_time timestamp with time zone, p_amr text[], p_action text, p_operation uuid, p_claim uuid, p_reference uuid, p_case uuid, p_resource text, p_session_digest text, p_csrf_hash text, p_document jsonb, p_profile_provider text, p_kids text[], p_revision bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE v_now timestamptz:=clock_timestamp();v_rule appointment_system.plug_actions%ROWTYPE;
 v_state appointment_system.plug_state%ROWTYPE;v_lease appointment_system.plug_leases%ROWTYPE;v_found boolean;
 v_record boolean;v_effective text[];v_format integer;v_changes jsonb;v_old jsonb;v_scope text;v_identity text;
 v_wait integer;v_ends timestamptz;v_fresh timestamptz;v_rows integer;v_generation uuid;v_document jsonb;
 v_revision bigint;v_people text[];
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO v_rule FROM appointment_system.plug_actions WHERE name=p_action;
 IF NOT FOUND OR p_action='plug.sign_out' OR p_jti_digest IS NULL OR p_jti_digest!~'^[a-f0-9]{64}$' OR p_sub IS NULL
  OR p_role IS NULL OR p_role NOT IN ('master','client_owner','client_staff')
  OR (p_role='client_staff') IS DISTINCT FROM (p_provider IS NOT NULL) OR coalesce(p_provider,'a')!~'^[a-z0-9][a-z0-9-]{0,79}$'
  OR p_sid IS NULL OR p_sid!~'^[a-f0-9]{64}$' OR p_sst IS NULL OR p_sxp IS NULL OR p_sxp<=p_sst
  OR p_sxp>p_sst+interval '8 hours'
  OR (v_rule.scope<>'none' AND (coalesce(p_session_digest,'')!~'^[a-f0-9]{64}$' OR coalesce(p_csrf_hash,'')!~'^[a-f0-9]{64}$'))
  OR p_operation='00000000-0000-0000-0000-000000000000'::uuid OR (p_amr IS NOT NULL AND cardinality(p_amr)>5)
  OR (p_action IN ('fees.save','website.save','hours.save')) IS DISTINCT FROM (p_document IS NOT NULL)
  OR (p_profile_provider IS NOT NULL AND p_action NOT IN ('website.save','hours.save'))
  OR (p_action='hours.save' AND p_profile_provider IS NULL) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid plug request'; END IF;
 PERFORM appointment_system.plug_note_kids(p_kids);
 IF v_rule.scope<>'none' THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('plug-lease:'||p_sid||':'||p_sub::text||':'||p_role||':'||coalesce(p_provider,''),0));
 END IF;
 SELECT * INTO v_state FROM appointment_system.plug_state WHERE singleton;
 INSERT INTO appointment_system.plug_requests(jti_digest,received_at,sub,role,provider_id,action,kind,operation_id,
  booking_id,sid,auth_time,amr)
 VALUES(p_jti_digest,v_now,p_sub,p_role,p_provider,p_action,v_rule.kind,p_operation,
  coalesce((SELECT booking_id FROM appointment_system.slot_claims WHERE id=p_claim),
   (SELECT id FROM appointment_system.bookings WHERE request_id=p_reference),
   (SELECT booking_id FROM appointment_system.payment_cases WHERE id=p_case)),
  p_sid,p_auth_time,p_amr)
 ON CONFLICT(jti_digest) DO NOTHING;
 v_record:=FOUND;
 IF v_state.shut IS DISTINCT FROM false THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,v_record,'plug_shut',NULL); END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.plug_sign_outs WHERE sid=p_sid) OR p_sst<=v_state.restored_at
  OR p_sst<=v_state.sessions_after THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,v_record,'sign_in_required',NULL); END IF;
 IF NOT v_record THEN RETURN jsonb_build_object('code','plug_refused'); END IF;
 IF p_sst>v_now+interval '5 seconds' THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 v_wait:=appointment_system.plug_limits(v_rule.kind,p_sub,p_role,v_state,v_now);
 IF v_wait IS NOT NULL THEN RETURN appointment_system.plug_wait(p_jti_digest,v_wait,v_now); END IF;
 v_document:=appointment_system.current_business();
 v_format:=CASE WHEN jsonb_typeof(v_document->'version')='number' THEN (v_document->>'version')::integer ELSE 1 END;
 IF p_role='client_staff' AND v_format=3
  AND coalesce(appointment_system.provider_document_item(p_provider)->>'status','archived')='archived' THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 IF p_role='master' AND p_grants IS NOT NULL THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 IF p_role<>'master' THEN
  v_effective:=appointment_system.plug_effective(p_grants);
  IF v_effective IS NULL THEN RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
 END IF;
 IF NOT p_role=ANY(v_rule.roles)
  OR (p_role<>'master' AND cardinality(v_rule.features)>0 AND NOT v_effective&&v_rule.features)
  OR (p_role<>'master' AND p_resource IN ('agency_sheet','agency'))
  OR (p_role='client_staff' AND p_action='bookings.close_time' AND p_resource IS DISTINCT FROM p_provider) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 -- Room map section 9.6 rule 4 (CR-S8; lane B's request B1): site.retry's item key, which Python passes as the resource,
 -- decides its feature: `delivery:` and `message:` need bookings.change, `enquiry-delivery:` inquiries.answer (owner
 -- scope only), `record:` and `payment:` the master; any other item is refused.
 IF p_action='site.retry' AND (coalesce(p_resource,'')!~('^(delivery|message|enquiry-delivery|payment):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
   ||'|^record:(client|agency):(booking|enquiry):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[1-9][0-9]{0,18}$')
  OR (p_role<>'master' AND (p_resource~'^(record|payment):'
   OR (p_resource~'^(delivery|message):' AND NOT v_effective&&ARRAY['bookings.change'])
   OR (p_resource~'^enquiry-delivery:' AND (p_role<>'client_owner' OR NOT v_effective&&ARRAY['inquiries.answer']))))) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 -- Room map section 9.6 rule 3 (CR-M11, RD-61): a client owner's connection link only while the website has exactly one
 -- person who is not archived, only for that person's calendar, and only while it needs approving again (computed
 -- exactly as 063's plug_providers computes `reconnect_required`).
 IF p_action='connections.link' AND p_role='client_owner' AND v_format=3 THEN
  v_people:=ARRAY(SELECT p->>'id' FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v_document->'providers')='array'
   THEN v_document->'providers' ELSE '[]'::jsonb END) p WHERE coalesce(p->>'status','archived')<>'archived');
  IF cardinality(v_people)<>1 OR p_resource IS DISTINCT FROM appointment_system.provider_calendar_resource(v_people[1])
   OR NOT EXISTS(SELECT 1 FROM appointment_system.google_resources r
    JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id WHERE r.resource=p_resource
    AND (g.last_error_code='google_reconnect_required' OR g.revoked_at IS NOT NULL OR g.grant_expires_at<=v_now)) THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 END IF;
 -- Each save changes only its own members (room map section 9.6 rules 2 and 5): the settings part of fees.save and
 -- website.save, the profile part of hours.save and website.save.
 IF p_action IN ('fees.save','website.save') AND p_profile_provider IS NULL THEN
  SELECT configuration_revision INTO v_revision FROM appointment_system.intake_settings WHERE singleton;
  IF p_revision IS DISTINCT FROM v_revision THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'company_state_changed',NULL); END IF;
  v_changes:=appointment_system.plug_settings_sections(v_document,
   appointment_system.plug_settings_merge(v_document,p_document,p_role='master'));
 ELSIF p_action IN ('hours.save','website.save') THEN
  SELECT jsonb_build_object('hours',hours,'contact_hours',contact_hours,'contact',contact,'answering_phone',answering_phone),
   revision INTO v_old,v_revision FROM appointment_system.provider_profiles WHERE provider_id=p_profile_provider;
  IF FOUND AND p_revision IS DISTINCT FROM v_revision THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'company_state_changed',NULL); END IF;
  v_changes:=appointment_system.plug_profile_sections(v_old,p_document);
 END IF;
 IF v_changes IS NOT NULL AND NOT appointment_system.plug_changes_allowed(v_changes,p_action,v_effective) THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'not_allowed',NULL); END IF;
 IF NOT v_rule.old_format AND v_format<>3 THEN
  RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'settings_format_old',NULL); END IF;
 IF v_rule.scope='none' THEN
  RETURN jsonb_build_object('code','ok','lease_id',NULL,'scope',NULL,'format',v_format);
 END IF;

 -- The lease: used when alive; otherwise ended (if open) and made again for this room session.
 v_scope:=CASE WHEN p_role='client_staff' THEN 'provider' ELSE 'owner' END;
 v_identity:=CASE p_role WHEN 'master' THEN 'plug-team' WHEN 'client_owner' THEN 'plug-client' END;
 SELECT * INTO v_lease FROM appointment_system.plug_leases WHERE sid=p_sid AND sub=p_sub AND role=p_role
  AND provider_id IS NOT DISTINCT FROM p_provider AND ended_at IS NULL FOR UPDATE;
 v_found:=FOUND;
 IF v_found AND v_lease.session_digest<>p_session_digest THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,'ring_changed');v_found:=false;
 ELSIF v_found AND v_lease.ends_at<=v_now THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,CASE WHEN v_lease.ends_at=v_lease.sxp THEN 'session_end' ELSE 'expired' END);
  v_found:=false;
 ELSIF v_found AND v_lease.last_used_at<=v_now-interval '30 minutes' THEN
  PERFORM appointment_system.plug_close_lease(v_lease.id,'idle');v_found:=false;
 END IF;
 IF v_found THEN
  IF p_sxp<>v_lease.sxp OR p_sst<>v_lease.sst THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
  v_fresh:=least(v_now+interval '600 seconds',v_lease.ends_at);
  IF v_scope='owner' THEN
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh,features=v_effective
    WHERE id=v_lease.id
    RETURNING session_digest)
   UPDATE appointment_system.control_company_sessions s SET last_used_at=v_now,fresh_until=v_fresh FROM used
   WHERE s.token_hash=used.session_digest AND s.revoked_at IS NULL;
  ELSE
   WITH used AS (UPDATE appointment_system.plug_leases SET last_used_at=v_now,fresh_until=v_fresh,features=v_effective
    WHERE id=v_lease.id
    RETURNING session_digest)
   UPDATE appointment_system.provider_sessions s SET last_used_at=v_now,fresh_until=v_fresh FROM used
   WHERE s.token_digest=used.session_digest AND s.revoked_at IS NULL;
  END IF;
  GET DIAGNOSTICS v_rows=ROW_COUNT;
  IF v_rows=0 THEN
   -- Its session row was ended some other way: the lease ends with it and is made again below.
   PERFORM appointment_system.plug_close_lease(v_lease.id,'engine_refused');v_found:=false;
  END IF;
 END IF;
 IF NOT v_found THEN
  -- One `sst` per room session (CR-S1): a room session that had a lease here keeps its start.
  IF EXISTS(SELECT 1 FROM appointment_system.plug_leases WHERE sid=p_sid AND sst<>p_sst) THEN
   RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'plug_refused',NULL); END IF;
  v_ends:=least(p_sxp,p_sst+interval '8 hours');
  IF v_ends<=v_now THEN RETURN appointment_system.plug_open_refusal(p_jti_digest,true,'sign_in_required',NULL); END IF;
  v_fresh:=least(v_now+interval '600 seconds',v_ends);
  SELECT restore_generation INTO v_generation FROM appointment_system.control_product_state WHERE singleton;
  INSERT INTO appointment_system.plug_leases(sid,sub,role,provider_id,scope,identity,session_digest,sst,sxp,
   created_at,ends_at,last_used_at,fresh_until,features)
  VALUES(p_sid,p_sub,p_role,p_provider,v_scope,v_identity,p_session_digest,p_sst,p_sxp,v_now,v_ends,v_now,v_fresh,v_effective)
  RETURNING * INTO v_lease;
  IF v_scope='owner' THEN
   INSERT INTO appointment_system.control_company_sessions(token_hash,subject,csrf_hash,restore_generation,created_at,
    expires_at,fresh_until,credential_revision,last_used_at,device_label,source_digest)
   VALUES(p_session_digest,v_identity,p_csrf_hash,v_generation,p_sst,v_ends,v_fresh,1,v_now,'plug',
    encode(sha256(convert_to('plug-lease:'||v_lease.id::text,'UTF8')),'hex'))
   ON CONFLICT(token_hash) DO UPDATE SET subject=excluded.subject,csrf_hash=excluded.csrf_hash,
    restore_generation=excluded.restore_generation,created_at=excluded.created_at,expires_at=excluded.expires_at,
    fresh_until=excluded.fresh_until,credential_revision=1,last_used_at=excluded.last_used_at,revoked_at=NULL,
    ended_reason=NULL,device_label=excluded.device_label,source_digest=excluded.source_digest;
  ELSE
   INSERT INTO appointment_system.provider_sessions(token_digest,provider_id,csrf_hash,method,code_only,must_set_password,
    restore_generation,credential_revision,created_at,expires_at,fresh_until,last_used_at,device_label,source_digest)
   VALUES(p_session_digest,p_provider,p_csrf_hash,'plug',true,false,v_generation,1,p_sst,v_ends,v_fresh,v_now,'plug',
    encode(sha256(convert_to('plug-lease:'||v_lease.id::text,'UTF8')),'hex'))
   ON CONFLICT(token_digest) DO UPDATE SET provider_id=excluded.provider_id,csrf_hash=excluded.csrf_hash,method='plug',
    code_only=true,must_set_password=false,restore_generation=excluded.restore_generation,credential_revision=1,
    created_at=excluded.created_at,expires_at=excluded.expires_at,fresh_until=excluded.fresh_until,
    last_used_at=excluded.last_used_at,revoked_at=NULL,revoked_reason=NULL,device_label=excluded.device_label,
    source_digest=excluded.source_digest;
  END IF;
 END IF;
 UPDATE appointment_system.plug_requests SET lease_id=v_lease.id WHERE jti_digest=p_jti_digest;
 RETURN jsonb_build_object('code','ok','lease_id',v_lease.id,'scope',v_scope,'format',v_format);
END $function$;
-- G7: the gathered due work's grant-refresh row covers every provider calendar (calendar_provider IS NOT NULL).
-- Source: 055:1097-1215 (the running definition; pg_get_viewdef compared), with only that change.
CREATE OR REPLACE VIEW appointment_system.recovery_due_work AS
 SELECT
        CASE
            WHEN appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) THEN 'notification_email'::text
            ELSE 'booking_records'::text
        END AS lane,
        CASE
            WHEN appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) THEN 'booking'::text
            WHEN ((delivery_jobs.recipient_role = 'calendar'::text) OR (delivery_jobs.kind = 'booking_calendar'::text)) THEN 'calendar'::text
            WHEN (delivery_jobs.kind = 'sheet_booking'::text) THEN delivery_jobs.recipient_role
            ELSE 'calendar'::text
        END AS resource,
    GREATEST(delivery_jobs.next_attempt_at, COALESCE(delivery_jobs.lease_expires_at, delivery_jobs.next_attempt_at)) AS due
   FROM appointment_system.delivery_jobs
  WHERE ((delivery_jobs.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text])) AND (appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) OR (delivery_jobs.kind = ANY (ARRAY['booking_calendar'::text, 'sheet_booking'::text])) OR ((delivery_jobs.kind = 'booking_cancelled'::text) AND (delivery_jobs.recipient_role = 'calendar'::text)))
    AND (delivery_jobs.next_attempt_at <> 'infinity'::timestamp with time zone))
UNION ALL
 SELECT
        CASE
            WHEN (enquiry_delivery_jobs.kind = 'verification'::text) THEN 'verification_email'::text
            WHEN (enquiry_delivery_jobs.kind = ANY (ARRAY['client_sheet'::text, 'agency_sheet'::text])) THEN 'enquiry_records'::text
            ELSE 'notification_email'::text
        END AS lane,
        CASE
            WHEN (enquiry_delivery_jobs.kind = 'verification'::text) THEN 'enquiry_code'::text
            WHEN (enquiry_delivery_jobs.kind = ANY (ARRAY['client_sheet'::text, 'agency_sheet'::text])) THEN enquiry_delivery_jobs.kind
            ELSE 'enquiry'::text
        END AS resource,
    GREATEST(enquiry_delivery_jobs.next_attempt_at, COALESCE(enquiry_delivery_jobs.lease_expires_at, enquiry_delivery_jobs.next_attempt_at)) AS due
   FROM appointment_system.enquiry_delivery_jobs
  WHERE (enquiry_delivery_jobs.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text]))
UNION ALL
 SELECT 'verification_email'::text AS lane,
    'booking_code'::text AS resource,
    GREATEST(booking_verification_mail.next_attempt_at, COALESCE(booking_verification_mail.lease_expires_at, booking_verification_mail.next_attempt_at)) AS due
   FROM appointment_system.booking_verification_mail
  WHERE (booking_verification_mail.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text]))
UNION ALL
 SELECT
        CASE
            WHEN (p.provider = 'resend'::text) THEN 'email_events'::text
            ELSE 'payment_events'::text
        END AS lane,
        CASE
            WHEN (p.provider <> 'resend'::text) THEN 'inbox'::text
            WHEN (EXISTS ( SELECT 1
               FROM appointment_system.enquiry_delivery_jobs c
              WHERE ((c.id)::text = (p.payload ->> 'job_id'::text)))) THEN 'enquiry'::text
            WHEN (EXISTS ( SELECT 1
               FROM appointment_system.booking_verification_mail c
              WHERE ((c.id)::text = (p.payload ->> 'job_id'::text)))) THEN 'verification'::text
            ELSE 'booking'::text
        END AS resource,
    GREATEST(p.next_attempt_at, COALESCE(p.lease_expires_at, p.next_attempt_at)) AS due
   FROM appointment_system.provider_inbox p
  WHERE (p.processed_at IS NULL)
UNION ALL
 SELECT 'payment_events'::text AS lane,
    'resource'::text AS resource,
    GREATEST(c.next_check_at, COALESCE(c.financial_lease_until, c.next_check_at)) AS due
   FROM (appointment_system.payment_cases c
     JOIN appointment_system.financial_resource_states f ON (((f.booking_id = c.booking_id) AND (f.resource_id = split_part(c.event_key, ':'::text, 2)))))
  WHERE ((c.resolved_at IS NULL) AND ((NOT f.verified) OR (f.attention_reason IS NOT NULL) OR (f.status = ANY (ARRAY['pending'::text, 'open'::text, 'under_review'::text]))))
UNION ALL
 SELECT 'payment'::text AS lane,
    'order'::text AS resource,
    GREATEST(payment_orders.next_check_at, COALESCE(payment_orders.lease_expires_at, payment_orders.next_check_at),
        CASE
            WHEN (payment_orders.state = 'creating'::text) THEN (payment_orders.attempted_at + '00:00:30'::interval)
            ELSE payment_orders.next_check_at
        END) AS due
   FROM appointment_system.payment_orders
  WHERE ((payment_orders.resolved_at IS NULL) OR (payment_orders.recovery_followup AND (payment_orders.resolution = 'confirmed'::text)))
UNION ALL
 SELECT 'control_publication'::text AS lane,
    'display'::text AS resource,
    (statement_timestamp() + make_interval(secs => (((publication.h ->> 'due'::text))::integer)::double precision)) AS due
   FROM ( SELECT appointment_system.control_publication_schedule() AS h) publication
  WHERE ((publication.h ->> 'due'::text) IS NOT NULL)
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(google_attempts.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.google_attempts
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(s.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.studio_sessions s
  WHERE (NOT (EXISTS ( SELECT 1
           FROM appointment_system.google_attempts a
          WHERE (a.session_digest = s.digest))))
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    (min(request_limits.expires_at) + '24:00:00'::interval) AS due
   FROM appointment_system.request_limits
UNION ALL
 SELECT 'maintenance'::text AS lane,
    'temporary'::text AS resource,
    min(enquiries.code_expires_at) AS due
   FROM appointment_system.enquiries
  WHERE (enquiries.code_ciphertext IS NOT NULL)
UNION ALL SELECT CASE WHEN record_kind='booking' THEN 'booking_records' ELSE 'enquiry_records' END,role||'_sheet',greatest(due_at,coalesce(lease_until,due_at)) FROM appointment_system.sheet_current_records WHERE NOT attention
UNION ALL SELECT 'maintenance','temporary',min(greatest(g.grant_expires_at,coalesce(g.refresh_lease_until,g.grant_expires_at))) FROM appointment_system.google_resources r
 JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id
 WHERE appointment_system.calendar_provider(r.resource) IS NOT NULL AND g.revoked_at IS NULL
  AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required'
UNION ALL SELECT 'payment','order',min(a.next_check_at) FROM appointment_system.provider_payment_accounts a
 WHERE a.state='active' AND a.problem IN ('credentials_refused','host_keys_missing')
  AND appointment_system.provider_payment_route_online(a.provider_id)
 HAVING count(*)>0
-- 053's rows (s2.md section 4): due message rows per lane (pending, or a lease that ran out) and the 30-minute
-- "Meet waiting" check. Held and not-sent rows, delivery reports and removals are never due here.
UNION ALL SELECT m.lane,CASE WHEN m.lane='verification_sms' THEN 'code' ELSE 'message' END,
  greatest(m.next_attempt_at,coalesce(m.lease_expires_at,m.next_attempt_at))
 FROM appointment_system.message_jobs m WHERE m.state IN ('pending','processing')
UNION ALL SELECT 'messages','message',min(w.due) FROM appointment_system.message_meet_waiting w HAVING count(*)>0
;

-- =====================================================================================================
-- 8. G1b: the private calendar map under format 3 (gains section 3)
-- =====================================================================================================
-- G1b: a map never names the legacy provider `default` (its calendar is the website's own, G7).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 046:18.
CREATE OR REPLACE FUNCTION appointment_system.resource_calendar_map_valid(p_manifest jsonb, p_business jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE item record; calendars jsonb:=coalesce(p_manifest->'resource_calendars','{}'::jsonb);
BEGIN
 IF jsonb_typeof(calendars) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_each(calendars))>100 THEN RETURN false;END IF;
 IF calendars='{}'::jsonb THEN RETURN true;END IF;
 IF p_business->'version'='3'::jsonb THEN
  IF jsonb_typeof(p_business->'providers') IS DISTINCT FROM 'array' THEN RETURN false;END IF;
 ELSIF p_business->'version' IS DISTINCT FROM '2'::jsonb OR p_business->>'meeting' IS DISTINCT FROM 'in_person'
  OR jsonb_typeof(p_business->'resources') IS DISTINCT FROM 'array' THEN RETURN false;END IF;
 FOR item IN SELECT * FROM jsonb_each(calendars) LOOP
  IF item.key !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR item.key='default' OR jsonb_typeof(item.value) IS DISTINCT FROM 'string'
   OR length(item.value#>>'{}') NOT BETWEEN 3 AND 254
   OR item.value#>>'{}' IS DISTINCT FROM lower(item.value#>>'{}')
   OR item.value#>>'{}' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR item.value IS DISTINCT FROM p_manifest#>ARRAY['resource_notifications',item.key]
   OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN p_business->'version'='3'::jsonb THEN p_business->'providers' ELSE p_business->'resources' END) r WHERE r->>'id'=item.key)
  THEN RETURN false;END IF;
 END LOOP;
 RETURN (SELECT count(*)=count(DISTINCT value) FROM jsonb_each(calendars));
END $function$;
-- G1b: under format 3 a map entry added here names an active or draft provider of the saved document (entries already
-- saved stay while she is listed, so archiving her never needs the map changed).
-- Source: the running definition on a database migrated 001-064 (pg_get_functiondef); last written 042:414.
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
 next_spec:=saved.specification||jsonb_build_object('resource_calendars',p_calendars);
 old_calendars:=coalesce(saved.specification->'resource_calendars','{}'::jsonb);
 IF NOT appointment_system.resource_calendar_map_valid(next_spec,appointment_system.current_business())
  OR EXISTS(SELECT 1 FROM jsonb_each(old_calendars) old WHERE old.value IS DISTINCT FROM p_calendars->old.key)
  OR (appointment_system.current_business()->'version'='3'::jsonb AND EXISTS(SELECT 1 FROM jsonb_each(p_calendars) added
   WHERE NOT old_calendars ? added.key AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.current_business()->'providers') p
    WHERE p->>'id'=added.key AND p->>'status' IN ('active','draft')))) THEN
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
-- 9. Grants: every new function closed to PUBLIC and granted to no login (re-made functions keep theirs)
-- =====================================================================================================
REVOKE ALL ON FUNCTION appointment_system.direct_open_limit(jsonb),
 appointment_system.provider_calendar_resource(text),
 appointment_system.calendar_provider(text),
 appointment_system.settings_catalogue_valid(jsonb),
 appointment_system.public_catalogue_members(jsonb),
 appointment_system.service_meetings(jsonb,jsonb),
 appointment_system.meeting_ready(text,text),
 appointment_system.meeting_location_valid(jsonb),
 appointment_system.service_meeting_terms(jsonb,jsonb,text),
 appointment_system.meeting_words_line(text),
 appointment_system.message_pack_meeting_words(jsonb,jsonb),
 appointment_system.refuse_pack_without_meeting_words() FROM PUBLIC;
RESET ROLE;
