-- Chunk 04, lane S (its plan, sections 0 and 4-10;
-- build map 11 section 3, exact; decisions RD-88 to RD-95): the frozen format and schema every other lane of chunk 04
-- builds against. Nothing here changes how a website that uses none of the new members reads, books or sends.
--
--   1. bookings: the language may be `hi-Latn` (Hinglish, RD-95); the booker's name, the relation, the patient's age and
--      the time the guardian agreed (B4), each NULL unless set, blanked with the other personal details at erasure except
--      `guardian_at` (the agreement's proof); `link_epoch` (B3, RD-92: a private link names the booking and this counter,
--      so raising it stops every older link); one receipt number per website, whoever's booking it is (RD-90).
--   2. receipt_counters: one series per receipt prefix and financial year (RD-90), seeded from the highest number stored
--      per prefix and year (and never below a counter the earlier per-person key held, read through the current
--      settings' seller prefix, so a restore's raised counter is kept); receipt_number_gaps keyed the same way (S-2).
--   3. provider_payment_accounts: a row without a provider is the website's own account (RD-90); the stored, generated
--      `holder` (`*` for the website, the selector closures already use for "everyone") carries the three one-account
--      rules, so one merchant names one person or the website, never both, and NULL can never slip past them.
--   4. resource_closure_actions: an optional public part (B6): `away` for one person's leave, `closed` with its names for
--      the whole website.
--   5. phone_code_challenges and phone_code_grants: the purpose `booking_lookup` (B3) and Hinglish; a lookup code may go
--      by email (`channel`), a direct-booking code only by SMS.
--   6. message_jobs: Hinglish; the lookup code (`lookupCode`) on the verification lane by SMS or email; delivery_jobs: the
--      day-before reminder email (`booking_reminder`, B5).
--   7. Four helpers shared by lanes R, P, K, M and G: settings_languages_valid, payment_holder, sms_code_ready and
--      phone_code_effective (C1: the phone code applies only while its switch is on and SMS can really send it, by
--      configuration alone, never by a send's result).
--   8. Re-made from their running definitions (pg_get_functiondef on a database migrated to 075), each with only the
--      named change: validate_business_v3, settings_providers_valid, settings_provider_valid, settings_catalogue_valid
--      (section 3.1's members, both validators with `settings.py`), interest_payload_valid and configure_message_pack
--      (Hinglish; the reminder's grid row), is_email_job (the reminder email), booking_facts_guard (S-1: the counter by
--      prefix) and control_restore_barrier (S-2: the counter seed, raise and gap rows by prefix).
--
-- `direct_per_phone` is gone from the format (RD-89): a document carrying it is refused as an unknown member;
-- direct_open_limit and the checkout's count are lane P's (078). No timer, schedule or request-limit scope is added. Every
-- new function is the owner's, with a fixed search path, closed to PUBLIC and granted to no login (RD-65); re-made
-- functions keep their owner and grants (CREATE OR REPLACE). Lock order is unchanged everywhere.
SET LOCAL ROLE appointment_system_owner;

-- 1. bookings.
ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_language_check,
 ADD CONSTRAINT bookings_language_check CHECK (language IN ('en','hi','hi-Latn')),
 ADD COLUMN booker_name text NULL CONSTRAINT bookings_booker_name_check CHECK (booker_name IS NULL
  OR (length(btrim(booker_name)) BETWEEN 2 AND 100 AND booker_name !~ '[\u0001-\u001F\u007F-\u009F]')),
 ADD COLUMN relation text NULL CONSTRAINT bookings_relation_check CHECK (relation IS NULL
  OR relation IN ('parent','child','spouse','sibling','other_family','friend','ward')),
 ADD COLUMN age_years integer NULL CONSTRAINT bookings_age_years_check CHECK (age_years IS NULL OR age_years BETWEEN 0 AND 120),
 ADD COLUMN guardian_at timestamptz NULL,
 ADD COLUMN link_epoch integer NOT NULL DEFAULT 1 CONSTRAINT bookings_link_epoch_check CHECK (link_epoch BETWEEN 1 AND 1000000),
 ADD CONSTRAINT bookings_booker_for_other CHECK ((booker_name IS NULL AND relation IS NULL AND guardian_at IS NULL)
  OR booking_for='other'),
 ADD CONSTRAINT bookings_erased_booker CHECK (personal_erased_at IS NULL
  OR (booker_name IS NULL AND relation IS NULL AND age_years IS NULL));
DROP INDEX appointment_system.bookings_receipt_number_key;
CREATE UNIQUE INDEX bookings_receipt_number_key ON appointment_system.bookings(receipt_number) WHERE receipt_number IS NOT NULL;

-- 2. receipt_counters and receipt_number_gaps: keyed by receipt prefix. The column keeps its place and its grants (SELECT
-- to the backup login); every row is made again from the stored numbers and the earlier counters (never lower).
ALTER TABLE appointment_system.receipt_counters DROP CONSTRAINT receipt_counters_pkey,
 DROP CONSTRAINT receipt_counters_provider_id_check;
ALTER TABLE appointment_system.receipt_counters RENAME COLUMN provider_id TO receipt_prefix;
WITH earlier AS (DELETE FROM appointment_system.receipt_counters RETURNING receipt_prefix AS provider_id,financial_year,last_number),
people AS (SELECT item->>'id' AS provider_id,item#>>'{seller,receipt_prefix}' AS prefix FROM jsonb_array_elements(CASE
  WHEN jsonb_typeof(appointment_system.current_business()->'providers')='array'
  THEN appointment_system.current_business()->'providers' ELSE '[]'::jsonb END) item),
numbers AS (SELECT split_part(receipt_number,'/',1) AS prefix,split_part(receipt_number,'/',2) AS financial_year,
  split_part(receipt_number,'/',3)::integer AS last_number FROM appointment_system.bookings WHERE receipt_number IS NOT NULL
 UNION ALL SELECT p.prefix,e.financial_year,e.last_number FROM earlier e JOIN people p USING(provider_id)
  WHERE p.prefix ~ '^[A-Z]{1,4}$')
INSERT INTO appointment_system.receipt_counters(receipt_prefix,financial_year,last_number)
 SELECT prefix,financial_year,max(last_number) FROM numbers GROUP BY prefix,financial_year;
ALTER TABLE appointment_system.receipt_counters
 ADD CONSTRAINT receipt_counters_receipt_prefix_check CHECK (receipt_prefix ~ '^[A-Z]{1,4}$'),
 ADD CONSTRAINT receipt_counters_pkey PRIMARY KEY (receipt_prefix,financial_year);
-- A gap row names the prefix its person had in the current settings; rows of people sharing one prefix in one restore
-- become one row spanning both. A row whose person the settings do not list stops the migration (the column stays NOT NULL).
ALTER TABLE appointment_system.receipt_number_gaps DROP CONSTRAINT receipt_number_gaps_pkey;
ALTER TABLE appointment_system.receipt_number_gaps RENAME COLUMN provider_id TO receipt_prefix;
WITH earlier AS (DELETE FROM appointment_system.receipt_number_gaps RETURNING *),
people AS (SELECT item->>'id' AS provider_id,item#>>'{seller,receipt_prefix}' AS prefix FROM jsonb_array_elements(CASE
  WHEN jsonb_typeof(appointment_system.current_business()->'providers')='array'
  THEN appointment_system.current_business()->'providers' ELSE '[]'::jsonb END) item)
INSERT INTO appointment_system.receipt_number_gaps(restore_operation,receipt_prefix,financial_year,from_number,to_number,recorded_at)
 SELECT e.restore_operation,p.prefix,e.financial_year,min(e.from_number),max(e.to_number),min(e.recorded_at)
 FROM earlier e LEFT JOIN people p ON p.provider_id=e.receipt_prefix GROUP BY e.restore_operation,p.prefix,e.financial_year;
ALTER TABLE appointment_system.receipt_number_gaps
 ADD CONSTRAINT receipt_number_gaps_receipt_prefix_check CHECK (receipt_prefix ~ '^[A-Z]{1,4}$'),
 ADD CONSTRAINT receipt_number_gaps_pkey PRIMARY KEY (restore_operation,receipt_prefix,financial_year);

-- 3. provider_payment_accounts: NULL provider = the website's account (its key stays a foreign key on real people).
ALTER TABLE appointment_system.provider_payment_accounts ALTER COLUMN provider_id DROP NOT NULL,
 ADD COLUMN holder text NOT NULL GENERATED ALWAYS AS (coalesce(provider_id,'*')) STORED,
 DROP CONSTRAINT provider_payment_one_provider_per_merchant,
 DROP CONSTRAINT provider_payment_version_once;
ALTER TABLE appointment_system.provider_payment_accounts
 ADD CONSTRAINT provider_payment_one_holder_per_merchant EXCLUDE USING gist (merchant_id WITH =,holder WITH <>),
 ADD CONSTRAINT provider_payment_version_once UNIQUE (holder,merchant_id,mode,credential_version);
DROP INDEX appointment_system.provider_payment_current;
CREATE UNIQUE INDEX provider_payment_current ON appointment_system.provider_payment_accounts(holder)
 WHERE state IN ('waiting','active');
DROP INDEX appointment_system.provider_payment_recheck;
CREATE INDEX provider_payment_recheck ON appointment_system.provider_payment_accounts(next_check_at,holder)
 WHERE next_check_at IS NOT NULL;

-- 4. resource_closure_actions: the public part (lane G's close function writes it, 081; lane R's read shows it, 077).
ALTER TABLE appointment_system.resource_closure_actions
 ADD COLUMN public_kind text NULL CONSTRAINT resource_closure_actions_public_kind CHECK (public_kind IS NULL
  OR public_kind IN ('away','closed')),
 ADD COLUMN public_names jsonb NULL,
 ADD CONSTRAINT resource_closure_actions_public_names CHECK ((public_kind IS NOT DISTINCT FROM 'closed')=(public_names IS NOT NULL)
  AND (public_names IS NULL OR jsonb_typeof(public_names)='object')),
 ADD CONSTRAINT resource_closure_actions_public_selector CHECK (public_kind IS NULL OR (public_kind='closed')=(resource_selector='*'));

-- 5. The phone code: "My booking" by code (lane K, 079) and Hinglish.
ALTER TABLE appointment_system.phone_code_challenges DROP CONSTRAINT phone_code_challenges_purpose_check,
 DROP CONSTRAINT phone_code_challenges_language_check,
 ADD CONSTRAINT phone_code_challenges_purpose_check CHECK (purpose IN ('direct_booking','booking_lookup')),
 ADD CONSTRAINT phone_code_challenges_language_check CHECK (language IN ('en','hi','hi-Latn')),
 ADD COLUMN channel text NOT NULL DEFAULT 'sms' CONSTRAINT phone_code_challenges_channel_check CHECK (channel IN ('sms','email')),
 ADD CONSTRAINT phone_code_challenges_channel CHECK (channel='sms' OR purpose='booking_lookup');
ALTER TABLE appointment_system.phone_code_grants DROP CONSTRAINT phone_code_grants_purpose_check,
 ADD CONSTRAINT phone_code_grants_purpose_check CHECK (purpose IN ('direct_booking','booking_lookup'));

-- 6. Message rows. Each check is today's rule (053, 058) with one arm added.
ALTER TABLE appointment_system.message_jobs DROP CONSTRAINT message_jobs_language_check,
 DROP CONSTRAINT message_jobs_code_lane,
 DROP CONSTRAINT message_jobs_team_by_email,
 ADD CONSTRAINT message_jobs_language_check CHECK (language IN ('en','hi','hi-Latn')),
 ADD CONSTRAINT message_jobs_code_lane CHECK (((lane='verification_sms')=(subject='code') AND (subject<>'code' OR (channel='sms'
  AND ((kind='code' AND recipient='visitor' AND event_key LIKE 'challenge:%')
   OR (kind IN ('signinCode','resetCode') AND recipient='her' AND event_key LIKE 'provider-challenge:%')))))
  OR (subject='code' AND lane='verification_sms' AND kind='lookupCode' AND recipient='visitor' AND channel IN ('sms','email')
   AND event_key LIKE 'challenge:%')),
 ADD CONSTRAINT message_jobs_team_by_email CHECK ((recipient<>'team' OR channel='email') AND (channel<>'email' OR recipient='team'
  OR (subject='account' AND kind='invite' AND recipient='her') OR (subject='code' AND kind='lookupCode' AND recipient='visitor')));
ALTER TABLE appointment_system.delivery_jobs DROP CONSTRAINT delivery_jobs_destination_check,
 ADD CONSTRAINT delivery_jobs_destination_check CHECK ((kind='payment_review' AND recipient_role IN ('client','resource','agency')
  AND length(event_key)>0)
  OR (event_key='' AND ((kind='booking_ack' AND recipient_role IN ('customer','client','resource','agency'))
   OR (kind='booking_calendar' AND recipient_role='calendar') OR (kind='booking_details' AND recipient_role='customer')
   OR (kind='booking_cancelled' AND recipient_role IN ('customer','client','calendar','resource','agency'))
   OR (kind='sheet_booking' AND recipient_role IN ('client_sheet','agency_sheet'))
   OR (kind='booking_reminder' AND recipient_role='customer')))
  OR (event_key='meeting-ready' AND kind='sheet_booking' AND recipient_role IN ('client_sheet','agency_sheet'))
  OR (kind='booking_receipt' AND recipient_role='customer'
   AND event_key ~ '^receipt:[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$'));

-- 7. The four shared helpers.
-- A document's languages: an array of one to three unique codes, each `en`, `hi` or `hi-Latn` (settings.py LANGUAGES).
CREATE FUNCTION appointment_system.settings_languages_valid(p_languages jsonb)
 RETURNS boolean
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN jsonb_typeof(p_languages)='array' AND jsonb_array_length(p_languages) BETWEEN 1 AND 3 THEN
  NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_languages) l WHERE l NOT IN ('"en"'::jsonb,'"hi"'::jsonb,'"hi-Latn"'::jsonb))
  AND (SELECT count(DISTINCT l) FROM jsonb_array_elements(p_languages) l)=jsonb_array_length(p_languages)
 ELSE false END
$function$;

-- Whose payment account serves a person (RD-90): `*` (the website's) when her `payment.account` is `website`, else her id.
CREATE FUNCTION appointment_system.payment_holder(p_provider jsonb)
 RETURNS text
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN p_provider#>>'{payment,account}'='website' THEN '*' ELSE p_provider->>'id' END
$function$;

-- Whether SMS can send kind `p_kind` in every language of the document, by configuration alone: the SMS connection is
-- ready, the current pack has the kind on SMS, and each language's templates exist and are registered (the same tests
-- queue_phone_code_sms, 053, makes before it queues a code).
CREATE FUNCTION appointment_system.sms_code_ready(p_spec jsonb, p_kind text)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE pack appointment_system.message_packs%ROWTYPE; kind_entry jsonb; language text; keys text[];
BEGIN
 IF NOT appointment_system.settings_languages_valid(p_spec->'languages') OR p_kind IS NULL
  OR NOT EXISTS(SELECT 1 FROM appointment_system.message_connections WHERE channel='sms' AND state='ready') THEN RETURN false; END IF;
 SELECT * INTO pack FROM appointment_system.message_pack_now();
 IF pack.revision IS NULL THEN RETURN false; END IF;
 SELECT k INTO kind_entry FROM jsonb_array_elements(CASE WHEN jsonb_typeof(pack.pack->'kinds')='array' THEN pack.pack->'kinds'
  ELSE '[]'::jsonb END) k WHERE k->>'id'=p_kind;
 IF kind_entry IS NULL OR jsonb_typeof(kind_entry->'channels') IS DISTINCT FROM 'array' OR NOT kind_entry->'channels' ? 'sms'
 THEN RETURN false; END IF;
 FOR language IN SELECT value FROM jsonb_array_elements_text(p_spec->'languages') LOOP
  keys:=appointment_system.message_template_keys(pack.pack,p_kind,'sms',language,
   appointment_system.message_state(kind_entry->'states','{}'::jsonb));
  IF keys IS NULL OR NOT appointment_system.message_registered(pack.pack,keys,'sms') THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END $function$;

-- C1 (RD-91, plan J2): the visitor's phone code applies while its switch is on and SMS can send the code; otherwise the
-- "are you a person" check stands in. Configuration only, never a send's result.
CREATE FUNCTION appointment_system.phone_code_effective(p_spec jsonb)
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT coalesce(p_spec#>'{booking_verification,sms}'='true'::jsonb,false)
  AND appointment_system.sms_code_ready(p_spec,'code')
$function$;

-- 8. Re-made from their running definitions.
-- validate_business_v3, last made in 065 (from 054 and 041): section 3.1's members. `lookup` and `ages` join the optional
-- members and `direct_per_phone` leaves them (a document carrying it is refused, RD-89); the languages through
-- settings_languages_valid (`hi-Latn`, up to three); `messages.reminder_hours_before` (2-72) and the grid row
-- `booking_reminder` optional; two people sharing a receipt prefix only with equal seller details (RD-90). Unchanged:
-- every other rule, the order of the checks, STABLE SECURITY DEFINER and the search path.
CREATE OR REPLACE FUNCTION appointment_system.validate_business_v3(p_spec jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE item jsonb; languages text[]; visits boolean; kinds jsonb; providers text[]:=ARRAY[]::text[]; seen text[]:=ARRAY[]::text[];
BEGIN
 IF octet_length(p_spec::text)>131072 OR NOT appointment_system.bounded_integer(p_spec->'version',3,3)
  OR NOT appointment_system.exact_keys(p_spec-'appointment_changes'-'site_catalogue'-'reviews'-'lookup'-'ages',ARRAY['version','timezone','languages','provider_word','offer_word',
   'slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','meeting','location',
   'display_duration','booking_verification','required_contacts','email_budget','site','messages','providers','services','offers'])
  OR NOT appointment_system.no_control_characters(p_spec)
  OR (p_spec ? 'lookup' AND (jsonb_typeof(p_spec->'lookup') IS DISTINCT FROM 'string'
      OR p_spec->>'lookup' NOT IN ('name_phone','code')))
  OR (p_spec ? 'ages' AND (NOT appointment_system.exact_keys(p_spec->'ages',ARRAY['asked','adult_from'])
      OR jsonb_typeof(p_spec#>'{ages,asked}') IS DISTINCT FROM 'boolean'
      OR NOT appointment_system.bounded_integer(p_spec#>'{ages,adult_from}',12,21)))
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
  OR NOT appointment_system.settings_languages_valid(p_spec->'languages')
  OR NOT appointment_system.switches_valid(p_spec->'site',ARRAY['online_payment','offers','enquiry','booking_for_someone_else','birth_details'])
  OR NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_spec->'messages')='object' THEN (p_spec->'messages')-'reminder_hours_before'
   ELSE p_spec->'messages' END,ARRAY['channels','grid','team_copy','daily_limit','code_daily_limit'])
  OR (p_spec->'messages' ? 'reminder_hours_before'
      AND NOT appointment_system.bounded_integer(p_spec#>'{messages,reminder_hours_before}',2,72))
  OR NOT appointment_system.switches_valid(p_spec#>'{messages,channels}',ARRAY['whatsapp','sms','email'])
  OR NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_spec#>'{messages,grid}')='object'
   THEN (p_spec#>'{messages,grid}')-'booking_reminder' ELSE p_spec#>'{messages,grid}' END,ARRAY['booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received'])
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
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'providers') WITH ORDINALITY a(item,n)
   JOIN jsonb_array_elements(p_spec->'providers') WITH ORDINALITY b(item,n) ON a.n<b.n
    AND a.item#>>'{seller,receipt_prefix}'=b.item#>>'{seller,receipt_prefix}' AND a.item->'seller'<>b.item->'seller')
 THEN RETURN false; END IF;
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
-- settings_providers_valid, made in 041 (066 set it STABLE by ALTER FUNCTION): the languages through settings_languages_valid.
-- Unchanged: the rest, STABLE included.
CREATE OR REPLACE FUNCTION appointment_system.settings_providers_valid(p_spec jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE item jsonb; languages text[]; providers text[]:=ARRAY[]::text[];
BEGIN
 IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object'
  OR NOT appointment_system.settings_languages_valid(p_spec->'languages')
  OR jsonb_typeof(p_spec->'providers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'providers') NOT BETWEEN 1 AND 50
 THEN RETURN false; END IF;
 SELECT array_agg(value) INTO languages FROM jsonb_array_elements_text(p_spec->'languages');
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'providers') LOOP
  IF NOT appointment_system.settings_provider_valid(item,languages) OR item->>'id'=ANY(providers) THEN RETURN false; END IF;
  providers:=array_append(providers,item->>'id');
 END LOOP;
 RETURN true;
END $function$;
-- settings_provider_valid, last made in 066 (from 052 and 041): her `payment` may carry `direct` (a boolean; absent: not
-- online) and `account` (`own` or `website`; absent: own), and `online:false` with `direct:false` is refused (RD-88,
-- RD-90). Unchanged: the rest, including the direct note's pattern.
CREATE OR REPLACE FUNCTION appointment_system.settings_provider_valid(p_item jsonb, p_languages text[])
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 -- `timing` (session 3.1, D-100/D-103) is optional: absent means all three are the website's.
 IF NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item)='object' THEN p_item-'timing' ELSE p_item END,
   ARRAY['id','status','shown','names','booking','payment','cancellation','self_service','message_language','seller'])
  OR (p_item ? 'timing' AND NOT appointment_system.provider_timing_valid(p_item->'timing'))
  -- 066: `default` only while the saved document allows it (G2).
  OR NOT appointment_system.settings_id(p_item->'id')
  OR (p_item->>'id'='default' AND NOT appointment_system.settings_default_allowed(appointment_system.current_business()))
  OR jsonb_typeof(p_item->'status') IS DISTINCT FROM 'string' OR p_item->>'status' NOT IN ('draft','active','archived')
  OR jsonb_typeof(p_item->'shown') IS DISTINCT FROM 'boolean'
  OR (p_item->'shown'='true'::jsonb AND p_item->>'status'<>'active')
  OR NOT appointment_system.language_words(p_item->'names',p_languages,80)
  OR jsonb_typeof(p_item->'booking') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item->'payment')='object'
   THEN (p_item->'payment')-'direct'-'account' ELSE p_item->'payment' END,ARRAY['online','direct_note'])
  OR jsonb_typeof(p_item#>'{payment,online}') IS DISTINCT FROM 'boolean'
  -- 076 (RD-88, RD-90): `direct` (absent: not online) and `account` (absent: own); offering neither route is refused.
  OR (p_item->'payment' ? 'direct' AND jsonb_typeof(p_item#>'{payment,direct}') IS DISTINCT FROM 'boolean')
  OR (p_item->'payment' ? 'account' AND (jsonb_typeof(p_item#>'{payment,account}') IS DISTINCT FROM 'string'
      OR p_item#>>'{payment,account}' NOT IN ('own','website')))
  OR (p_item#>'{payment,online}'='false'::jsonb AND p_item#>'{payment,direct}'='false'::jsonb)
  OR NOT appointment_system.language_words(p_item#>'{payment,direct_note}',p_languages,80)
  OR NOT appointment_system.cancellation_valid(p_item->'cancellation')
  OR NOT appointment_system.switches_valid(p_item->'self_service',ARRAY['hours_and_leave','contact_lines','see_enquiries'])
  OR jsonb_typeof(p_item->'message_language') IS DISTINCT FROM 'string' OR NOT p_item->>'message_language'=ANY(p_languages)
  OR NOT appointment_system.seller_valid(p_item->'seller',p_languages)
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_each_text(p_item#>'{payment,direct_note}') note
  WHERE note.value ~ appointment_system.direct_note_pattern());
END $function$;
-- settings_catalogue_valid, last made in 067 (from 065): the languages through settings_languages_valid. Unchanged: the rest.
CREATE OR REPLACE FUNCTION appointment_system.settings_catalogue_valid(p_spec jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE languages text[];item jsonb;seen text[]:=ARRAY[]::text[];used bigint:=0;
BEGIN
 IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object' THEN RETURN false; END IF;
 IF NOT (p_spec ? 'site_catalogue' OR p_spec ? 'reviews') THEN RETURN true; END IF;
 IF NOT appointment_system.settings_languages_valid(p_spec->'languages')
 THEN RETURN false; END IF;
 SELECT array_agg(value) INTO languages FROM jsonb_array_elements_text(p_spec->'languages');
 IF p_spec ? 'site_catalogue' THEN
  IF jsonb_typeof(p_spec->'site_catalogue') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
  IF jsonb_array_length(p_spec->'site_catalogue') NOT BETWEEN 1 AND 40 THEN RETURN false; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'site_catalogue') LOOP
   IF NOT appointment_system.exact_keys(item,ARRAY['key','group','label','off_text','on']) THEN RETURN false; END IF;
   IF jsonb_typeof(item->'key') IS DISTINCT FROM 'string' OR item->>'key' !~ '^[a-z][a-z0-9-]{0,39}$'
    OR item->>'key'=ANY(seen)
    OR jsonb_typeof(item->'group') IS DISTINCT FROM 'string'
    OR item->>'group' NOT IN ('booking','contact','content','offers','other')
    OR jsonb_typeof(item->'on') IS DISTINCT FROM 'boolean'
    OR NOT appointment_system.language_words(item->'label',languages,80)
    OR (item->'off_text'<>'null'::jsonb AND NOT appointment_system.language_words(item->'off_text',languages,300))
   THEN RETURN false; END IF;
   seen:=array_append(seen,item->>'key');
   used:=used+(SELECT sum(octet_length(value::text)-2) FROM jsonb_each(item->'label'))
    +coalesce((SELECT sum(octet_length(value::text)-2) FROM jsonb_each(CASE WHEN item->'off_text'='null'::jsonb
      THEN '{}'::jsonb ELSE item->'off_text' END)),0);
  END LOOP;
 END IF;
 seen:=ARRAY[]::text[];
 IF p_spec ? 'reviews' THEN
  IF jsonb_typeof(p_spec->'reviews') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
  IF jsonb_array_length(p_spec->'reviews') NOT BETWEEN 1 AND 60 THEN RETURN false; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'reviews') LOOP
   IF NOT appointment_system.exact_keys(item,ARRAY['id','name','place','text','stars','shown']) THEN RETURN false; END IF;
   IF NOT appointment_system.settings_id(item->'id') OR item->>'id'=ANY(seen)
    OR NOT appointment_system.bounded_text(item->'name',1,80)
    OR (item->'place'<>'null'::jsonb AND NOT appointment_system.bounded_text(item->'place',1,80))
    OR NOT appointment_system.language_words(item->'text',languages,600)
    OR (item->'stars'<>'null'::jsonb AND NOT appointment_system.bounded_integer(item->'stars',1,5))
    OR jsonb_typeof(item->'shown') IS DISTINCT FROM 'boolean'
   THEN RETURN false; END IF;
   seen:=array_append(seen,item->>'id');
   used:=used+octet_length((item->'name')::text)-2
    +CASE WHEN item->'place'='null'::jsonb THEN 0 ELSE octet_length((item->'place')::text)-2 END
    +(SELECT sum(octet_length(value::text)-2) FROM jsonb_each(item->'text'));
  END LOOP;
 END IF;
 RETURN used<=65536;
END $function$;
-- interest_payload_valid, last made in 053 (from 045): the interest's `language` may be `hi-Latn`. Unchanged: the rest.
CREATE OR REPLACE FUNCTION appointment_system.interest_payload_valid(p_payload jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE topics jsonb; note text; expected text;
BEGIN
 IF NOT coalesce(appointment_system.exact_keys(p_payload,ARRAY['format','teacher_id','offer_id','name','phone','email','topics',
   'note','consent','subject','message','source','kind','service_interest','language']),false) THEN RETURN false; END IF;
 IF octet_length(p_payload::text)>16000
  OR jsonb_typeof(p_payload->'format') IS DISTINCT FROM 'number' OR p_payload->>'format' IS DISTINCT FROM '3'
  OR NOT appointment_system.settings_id(p_payload->'teacher_id')
  OR jsonb_typeof(p_payload->'offer_id') NOT IN ('null','string')
  OR (jsonb_typeof(p_payload->'offer_id')='string' AND NOT appointment_system.settings_id(p_payload->'offer_id'))
  OR NOT appointment_system.bounded_text(p_payload->'name',2,100) OR NOT appointment_system.no_control_characters(p_payload->'name')
  OR jsonb_typeof(p_payload->'phone') IS DISTINCT FROM 'string' OR p_payload->>'phone' !~ '^\+[1-9][0-9]{6,14}$'
  OR jsonb_typeof(p_payload->'email') IS DISTINCT FROM 'string'
  OR (p_payload->>'email'<>'' AND (p_payload->>'email' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR length(p_payload->>'email') NOT BETWEEN 3 AND 254))
  OR jsonb_typeof(p_payload->'topics') IS DISTINCT FROM 'array'
  OR jsonb_typeof(p_payload->'note') IS DISTINCT FROM 'string'
  OR p_payload->'consent' IS DISTINCT FROM 'true'::jsonb
  OR p_payload->'source' IS DISTINCT FROM '"course"'::jsonb OR p_payload->'kind' IS DISTINCT FROM '"interest"'::jsonb
  OR p_payload->'service_interest' IS DISTINCT FROM p_payload->'offer_id'
  OR jsonb_typeof(p_payload->'subject') IS DISTINCT FROM 'string' OR jsonb_typeof(p_payload->'message') IS DISTINCT FROM 'string'
  OR p_payload->'language' NOT IN ('"en"'::jsonb,'"hi"'::jsonb,'"hi-Latn"'::jsonb) OR p_payload->'language' IS NULL
 THEN RETURN false; END IF;
 topics:=p_payload->'topics'; note:=p_payload->>'note';
 IF jsonb_array_length(topics)>6 OR (jsonb_array_length(topics)>0 AND p_payload->'offer_id'='null'::jsonb)
  OR length(note)>1000 OR note ~ '[\u0001-\u0009\u000B-\u001F\u007F-\u009F]'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(topics) topic WHERE jsonb_typeof(topic)<>'string'
   OR length(topic#>>'{}') NOT BETWEEN 1 AND 40 OR NOT appointment_system.no_control_characters(topic))
 THEN RETURN false; END IF;
 IF p_payload->>'subject' IS DISTINCT FROM
   'Course interest: '||coalesce(p_payload->>'offer_id','not decided yet')||' '||chr(183)||' '||(p_payload->>'teacher_id')
 THEN RETURN false; END IF;
 expected:=CASE WHEN jsonb_array_length(topics)=0 THEN note
  ELSE note||CASE WHEN note<>'' THEN chr(10) ELSE '' END||'Topics: '||
   (SELECT string_agg(topic,', ' ORDER BY n) FROM jsonb_array_elements_text(topics) WITH ORDINALITY entry(topic,n)) END;
 RETURN p_payload->>'message' IS NOT DISTINCT FROM expected;
END $function$;
-- configure_message_pack, last made in 053: the pack's `languages` may hold `hi-Latn`, an index key's language may be
-- `hi-Latn`, and a kind's grid row may be `booking_reminder` (B5). Unchanged: the locks, the checks' order, the digest
-- rule, the revision and the read refresh.
CREATE OR REPLACE FUNCTION appointment_system.configure_message_pack(p_pack jsonb, p_reason text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE spec jsonb; current appointment_system.message_packs%ROWTYPE; next_revision integer; body text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-message-pack',0));
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 3 AND 500 OR p_reason ~ '[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack reason'; END IF;
 IF jsonb_typeof(p_pack) IS DISTINCT FROM 'object'
  OR NOT appointment_system.exact_keys(p_pack,ARRAY['format','digest','site','brand','languages','kinds','templates','index','vars',
   'formats','people','facts','courses','links','smsLinks','limits','cal','foot','mailFoot','registered'])
  OR p_pack->'format' IS DISTINCT FROM '1'::jsonb
  OR coalesce(p_pack->>'digest','') !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_pack->'languages') IS DISTINCT FROM 'array'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_pack->'languages') l WHERE l NOT IN ('"en"'::jsonb,'"hi"'::jsonb,'"hi-Latn"'::jsonb))
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'languages') l WHERE NOT p_pack->'languages' @> jsonb_build_array(l))
  OR jsonb_typeof(p_pack->'kinds') IS DISTINCT FROM 'array' OR jsonb_typeof(p_pack->'templates') IS DISTINCT FROM 'object'
  OR jsonb_typeof(p_pack->'index') IS DISTINCT FROM 'object' OR jsonb_typeof(p_pack->'registered') IS DISTINCT FROM 'object'
  OR p_pack->>'site' IS DISTINCT FROM appointment_system.installation_value('origin')
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 body:=appointment_system.canonical_json(p_pack-'digest');
 IF octet_length(body)>1048576 OR encode(sha256(convert_to(body,'UTF8')),'hex') IS DISTINCT FROM p_pack->>'digest' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_pack->'kinds') k WHERE jsonb_typeof(k) IS DISTINCT FROM 'object'
   OR coalesce(k->>'id','') !~ '^[A-Za-z]{1,40}$' OR k->>'to' NOT IN ('visitor','her','team') OR k->>'to' IS NULL
   OR jsonb_typeof(k->'channels') IS DISTINCT FROM 'array' OR jsonb_typeof(k->'states') IS DISTINCT FROM 'array'
   OR k->>'grid' IS NULL OR k->>'grid' NOT IN ('booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received','booking_reminder',
    'security','team'))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_pack->'index') e WHERE jsonb_typeof(e.value) IS DISTINCT FROM 'array'
   OR e.key !~ '^[A-Za-z]{1,40}\|(whatsapp|sms|email|calendar)\|(en|hi|hi-Latn)\|(-|[a-z]+(\+[a-z]+)*)$'
   OR jsonb_array_length(e.value) NOT BETWEEN 1 AND 20
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(e.value) t WHERE jsonb_typeof(t) IS DISTINCT FROM 'string' OR NOT p_pack->'templates' ? (t#>>'{}')))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_pack->'registered') r WHERE NOT p_pack->'templates' ? r.key OR jsonb_typeof(r.value) IS DISTINCT FROM 'object')
 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid message pack'; END IF;
 SELECT * INTO current FROM appointment_system.message_pack_now();
 IF current.digest IS NOT DISTINCT FROM p_pack->>'digest' THEN
  RETURN jsonb_build_object('revision',current.revision,'digest',current.digest);
 END IF;
 next_revision:=coalesce(current.revision,0)+1;
 INSERT INTO appointment_system.message_packs(revision,digest,pack,loaded_at,reason)
 VALUES(next_revision,p_pack->>'digest',p_pack,clock_timestamp(),btrim(p_reason));
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('revision',next_revision,'digest',p_pack->>'digest');
END $function$;
-- is_email_job, last made in 038 (from 036 and 001): the reminder email to the visitor is an email job (B5), so the
-- due-work view counts it. Unchanged: every other kind and role.
CREATE OR REPLACE FUNCTION appointment_system.is_email_job(k text, r text)
 RETURNS boolean
 LANGUAGE sql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$ SELECT (k='booking_ack' AND r IN ('customer','client','resource','agency'))
 OR(k='booking_details' AND r='customer') OR(k='booking_cancelled' AND r IN ('customer','client','resource','agency'))
 OR(k='payment_review' AND r IN ('client','resource','agency')) OR(k='booking_receipt' AND r='customer')
 OR(k='booking_reminder' AND r='customer') $function$;
-- booking_facts_guard, last made in 069 (from 052): S-1, the receipt counter is the frozen seller prefix's (RD-90), so two
-- people sharing one prefix (allowed only with equal seller details) share one series. Unchanged: every other rule.
CREATE OR REPLACE FUNCTION appointment_system.booking_facts_guard()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE prefix text; year text; counter integer;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.receipt_number IS NOT NULL THEN
   RAISE EXCEPTION 'a receipt number is given only when its payment is accepted' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.booking_number IS DISTINCT FROM OLD.booking_number OR NEW.language IS DISTINCT FROM OLD.language
  OR NEW.receipt_number IS DISTINCT FROM OLD.receipt_number THEN
  IF NOT (OLD.booking_number IS NULL AND NEW.booking_number IS NOT NULL
    AND NEW.language IS NOT DISTINCT FROM OLD.language AND NEW.receipt_number IS NOT DISTINCT FROM OLD.receipt_number
    AND OLD.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb
    AND NEW.service_snapshot IS NOT DISTINCT FROM OLD.service_snapshot
    AND coalesce(current_setting('appointment_system.numbering_open_bookings',true),'')='on') THEN
   RAISE EXCEPTION 'immutable booking number, language and receipt number' USING ERRCODE='23514'; END IF;
  PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 END IF;
 IF OLD.receipt_number IS NULL AND NEW.state='confirmed' AND OLD.state IS DISTINCT FROM 'confirmed'
  AND NEW.payment_method='online' AND NEW.service_snapshot->'settings_version'='3'::jsonb THEN
  prefix:=NEW.service_snapshot#>>'{seller,receipt_prefix}';
  IF prefix ~ '^[A-Z]{1,4}$' THEN
   year:=appointment_system.receipt_financial_year(now());
   INSERT INTO appointment_system.receipt_counters AS c(receipt_prefix,financial_year,last_number) VALUES(prefix,year,1)
   ON CONFLICT(receipt_prefix,financial_year) DO UPDATE SET last_number=c.last_number+1 RETURNING c.last_number INTO counter;
   NEW.receipt_number:=prefix||'/'||year||'/'||lpad(counter::text,greatest(4,length(counter::text)),'0');
  END IF;
 END IF;
 RETURN NEW;
END $function$;
-- control_restore_barrier, last made in 064 (from 059, 055, 042, 017 and 001): S-2, the counters it seeds and raises and
-- the gaps it records are per receipt prefix (one for every prefix the current settings' people name, as 055 seeded one
-- for every person). Unchanged: every other step, the locks, the caller check, the order and the grant to maintenance.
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
 -- 076 (S-2): one series per receipt prefix (RD-90): a counter for every prefix the current settings' people name.
 INSERT INTO appointment_system.receipt_counters(receipt_prefix,financial_year,last_number)
  SELECT DISTINCT item#>>'{seller,receipt_prefix}',fy,0 FROM jsonb_array_elements(CASE
   WHEN jsonb_typeof(appointment_system.current_business()->'providers')='array'
   THEN appointment_system.current_business()->'providers' ELSE '[]'::jsonb END) item
  WHERE item#>>'{seller,receipt_prefix}' ~ '^[A-Z]{1,4}$' ON CONFLICT DO NOTHING;
 WITH before AS (SELECT receipt_prefix,last_number FROM appointment_system.receipt_counters WHERE financial_year=fy AND last_number<999999 FOR UPDATE),
 raised AS (UPDATE appointment_system.receipt_counters r SET last_number=least(b.last_number+100,999999) FROM before b
  WHERE r.receipt_prefix=b.receipt_prefix AND r.financial_year=fy RETURNING r.receipt_prefix,b.last_number AS old_number,r.last_number AS new_number)
 INSERT INTO appointment_system.receipt_number_gaps(restore_operation,receipt_prefix,financial_year,from_number,to_number,recorded_at)
  SELECT p_operation,receipt_prefix,fy,old_number+1,new_number,instant FROM raised;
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
-- New functions reach no login (RD-65).
REVOKE ALL ON FUNCTION appointment_system.settings_languages_valid(jsonb),appointment_system.payment_holder(jsonb),
 appointment_system.sms_code_ready(jsonb,text),appointment_system.phone_code_effective(jsonb) FROM PUBLIC;
RESET ROLE;
