-- The booking's own facts under format 3 (Project 005 session 3.4, "Messages", plan §4.16, §4.8; calls
-- C14, C15, C28; interfaces §2-§3): an 8-digit booking number, the page's language, the receipt number
-- per astrologer per Indian financial year, her message language and her seller details in the settings
-- (frozen into the booking at checkout), the second person of a pair service, the Sheets row's booking
-- number and the lookup's name rule. Checkout itself (054) draws the number, the language and the
-- preparation from the helpers here. Versions 1 and 2 are unchanged: every new fact exists only for a
-- booking whose frozen terms say `settings_version` 3. Earlier migrations and saved records stay unchanged;
-- functions of 001-051 change only by CREATE OR REPLACE, each body copied from its latest copy with only
-- the change named above it, keeping its signature, owner, grants and attributes.
-- Lock order: a booking row, then (receipt trigger) its astrologer's receipt counter; a booking number's
-- advisory lock is taken by checkout last, right before its insert (054).
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- 1. The columns (interfaces §2). The booking number is unique across the installation and the receipt
-- number per astrologer; both, and the language, are fixed for ever (zz_booking_facts, §4).
ALTER TABLE appointment_system.bookings
 ADD COLUMN booking_number text CONSTRAINT bookings_booking_number_check CHECK(booking_number ~ '^[1-9][0-9]{7}$'),
 ADD COLUMN language text CONSTRAINT bookings_language_check CHECK(language IN ('en','hi')),
 ADD COLUMN receipt_number text CONSTRAINT bookings_receipt_number_check CHECK(receipt_number ~ '^[A-Z]{1,4}/[0-9]{2}-[0-9]{2}/([0-9]{4}|[1-9][0-9]{4,5})$');
CREATE UNIQUE INDEX bookings_booking_number_key ON appointment_system.bookings(booking_number) WHERE booking_number IS NOT NULL;
CREATE UNIQUE INDEX bookings_receipt_number_key ON appointment_system.bookings(resource_id,receipt_number) WHERE receipt_number IS NOT NULL;

-- Each astrologer's last receipt number in each Indian financial year (1 April-31 March, `26-27`): at
-- most 999999, so a busy year never stops a paid booking being confirmed (review (b) M4).
CREATE TABLE appointment_system.receipt_counters(
 provider_id text NOT NULL CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),
 financial_year text NOT NULL CHECK(financial_year ~ '^[0-9]{2}-[0-9]{2}$'
  AND substr(financial_year,4,2)::integer=(substr(financial_year,1,2)::integer+1)%100),
 last_number integer NOT NULL CHECK(last_number BETWEEN 0 AND 999999),
 PRIMARY KEY(provider_id,financial_year));
REVOKE ALL ON TABLE appointment_system.receipt_counters FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.receipt_counters TO appointment_system_backup_access;

-- 2. Helpers. A candidate number: eight digits, the first 1-9, from 48 random bits of gen_random_uuid()
-- (so every number is about equally likely). It is shown to people and is never a credential.
CREATE FUNCTION appointment_system.booking_number_candidate() RETURNS text
LANGUAGE sql VOLATILE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT (10000000+('x'||substr(replace(gen_random_uuid()::text,'-',''),1,12))::bit(48)::bigint%90000000)::text
$$;

-- The booking number checkout gives a format 3 booking (054 calls it right before its insert). The lock
-- on the candidate makes a second checkout that drew the same number wait until the first one ends,
-- then see its booking and draw again; a clash with any saved booking draws again too.
CREATE FUNCTION appointment_system.new_booking_number() RETURNS text
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE candidate text;
BEGIN
 FOR attempt IN 1..20 LOOP
  candidate:=appointment_system.booking_number_candidate();
  PERFORM pg_advisory_xact_lock(hashtextextended('booking-number:'||candidate,0));
  IF NOT EXISTS(SELECT 1 FROM appointment_system.bookings WHERE booking_number=candidate) THEN RETURN candidate; END IF;
 END LOOP;
 RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='booking number unavailable';
END $$;

-- The page's language at booking (plan 4.16): one of the document's languages, else NULL (054 answers
-- invalid_details).
CREATE FUNCTION appointment_system.booking_language(p_spec jsonb,p_input jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_input->'language')='string' AND jsonb_typeof(p_spec->'languages')='array'
  AND p_spec->'languages' @> jsonb_build_array(p_input->'language') THEN p_input->>'language' END
$$;

-- What a format 3 booking keeps as its preparation (054, step 10): today's four keys exactly, and, when
-- the service asks for a second person (`second_person`), `person2` = {name, birth_date, birth_time,
-- birth_place} with empty keys dropped and the birth details only while the site asks for them.
-- checkout_details_reason (below) has already checked every value.
CREATE FUNCTION appointment_system.checkout_preparation(p_spec jsonb,p_required jsonb,p_input jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT jsonb_build_object('birth_date',p_input->'birth_date','birth_time',p_input->'birth_time',
   'birth_place',p_input->'birth_place','notes',p_input->'notes')
  ||CASE WHEN coalesce(p_required @> '["second_person"]'::jsonb,false) AND jsonb_typeof(p_input->'person2')='object' THEN
   jsonb_build_object('person2',jsonb_strip_nulls(jsonb_build_object('name',p_input#>'{person2,name}')
    ||CASE WHEN p_spec#>'{site,birth_details}'='true'::jsonb THEN jsonb_build_object('birth_date',p_input#>'{person2,birth_date}',
      'birth_time',p_input#>'{person2,birth_time}','birth_place',p_input#>'{person2,birth_place}') ELSE '{}'::jsonb END))
  ELSE '{}'::jsonb END
$$;

-- The Indian financial year of an instant (1 April-31 March, India time): `26-27` from 1 April 2026.
CREATE FUNCTION appointment_system.receipt_financial_year(p_at timestamptz) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT lpad((fy.start_year%100)::text,2,'0')||'-'||lpad(((fy.start_year+1)%100)::text,2,'0')
 FROM (SELECT extract(year FROM d.local_day)::integer-CASE WHEN extract(month FROM d.local_day)<4 THEN 1 ELSE 0 END AS start_year
  FROM (SELECT (p_at AT TIME ZONE 'Asia/Kolkata')::date AS local_day) d) fy
$$;

-- Her seller details (S5, plan 4.16, C14): exactly these keys; her legal name in every listed language
-- (1-150 characters) and her address in every listed language (1-300) or null; her phone (+ and 7-15
-- digits); her email (lower-case ASCII, as one rule on both sides); a GSTIN only when she has one
-- (the standard 15-character form); her receipt prefix of 1-4 capital letters. The same rules as
-- settings.py's `seller` (Python), so neither side lets through what the other refuses.
CREATE FUNCTION appointment_system.seller_valid(p_seller jsonb,p_languages text[]) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.exact_keys(p_seller,ARRAY['legal_name','address','phone','email','gstin','receipt_prefix']) THEN
  appointment_system.language_words(p_seller->'legal_name',p_languages,150)
  AND (p_seller->'address'='null'::jsonb OR appointment_system.language_words(p_seller->'address',p_languages,300))
  AND coalesce(jsonb_typeof(p_seller->'phone')='string' AND p_seller->>'phone' ~ '^\+[1-9][0-9]{6,14}$',false)
  AND coalesce(jsonb_typeof(p_seller->'email')='string' AND length(p_seller->>'email') BETWEEN 3 AND 254
   AND p_seller->>'email' ~ '^[!-~]+$' AND p_seller->>'email' !~ '[A-Z<>]' AND p_seller->>'email' ~ '^[^@]+@[^@]+\.[^@]+$',false)
  AND (p_seller->'gstin'='null'::jsonb OR coalesce(jsonb_typeof(p_seller->'gstin')='string'
   AND p_seller->>'gstin' ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$',false))
  AND coalesce(jsonb_typeof(p_seller->'receipt_prefix')='string' AND p_seller->>'receipt_prefix' ~ '^[A-Z]{1,4}$',false)
 ELSE false END
$$;

-- D-104 for the second person (plan 4.16): true when a cell of a Sheets row holds one of her birth
-- details, other than the cells at `p_skip` (0-based: the consultation's own local date and time, which
-- may equal a birth date or time by chance). No Sheets column carries her; this refuses any that would.
CREATE FUNCTION appointment_system.sheet_row_has_person2_birth(p_values jsonb,p_person2 jsonb,p_skip integer[]) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_person2)='object' AND jsonb_typeof(p_values)='array' THEN EXISTS(
  SELECT 1 FROM jsonb_array_elements(p_values) WITH ORDINALITY cell(value,n)
  CROSS JOIN unnest(ARRAY['birth_date','birth_time','birth_place']) field(name)
  WHERE NOT (cell.n-1)::integer=ANY(coalesce(p_skip,ARRAY[]::integer[])) AND jsonb_typeof(cell.value)='string'
   AND coalesce(length(btrim(p_person2->>field.name)),0)>0 AND btrim(cell.value#>>'{}')=btrim(p_person2->>field.name))
 ELSE false END
$$;

-- 3. Format 3 bookings made before this migration (development databases only) get their number and the
-- language their document listed first, one by one so every number is checked against the earlier ones.
-- Only these two new columns change, so no trigger of 001-051 reacts (they follow state and revision).
DO $backfill$ DECLARE item record; BEGIN
 FOR item IN SELECT b.id,p.specification->'languages'->>0 AS language FROM appointment_system.bookings b
  JOIN appointment_system.booking_policies p ON p.version=b.policy_version
  WHERE b.service_snapshot->'settings_version'='3'::jsonb AND b.booking_number IS NULL ORDER BY b.created_at,b.id LOOP
  UPDATE appointment_system.bookings SET booking_number=appointment_system.new_booking_number(),language=item.language WHERE id=item.id;
 END LOOP;
END $backfill$;

-- Every format 3 booking has its number and language; versions 1 and 2 have neither, and no receipt
-- number. A receipt number belongs to an online booking only (a direct booking is paid to her, C15).
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_format_3_facts CHECK(
 CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN booking_number IS NOT NULL AND language IS NOT NULL
  ELSE booking_number IS NULL AND language IS NULL AND receipt_number IS NULL END);
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_receipt_online CHECK(receipt_number IS NULL OR payment_method='online');

-- 4. Fixed for ever, and the receipt number (C15). Checkout sets the number and the language at insert;
-- nothing changes them afterwards. The receipt number is never inserted; it is given here, once, when a
-- format 3 online booking becomes confirmed (its payment accepted): <her frozen prefix>/<financial
-- year of now()>/<number, padded to 4 digits: 0042, then 10000 after 9999>, consecutive per astrologer
-- per financial year from 0001, from her counter
-- row (taken after the booking row, which the update already holds). A booking made before this
-- migration has no frozen seller and gets none. Named to fire after every other BEFORE trigger, so the
-- state it reads is final.
CREATE FUNCTION appointment_system.booking_facts_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE prefix text; year text; counter integer;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.receipt_number IS NOT NULL THEN
   RAISE EXCEPTION 'a receipt number is given only when its payment is accepted' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.booking_number IS DISTINCT FROM OLD.booking_number OR NEW.language IS DISTINCT FROM OLD.language
  OR NEW.receipt_number IS DISTINCT FROM OLD.receipt_number THEN
  RAISE EXCEPTION 'immutable booking number, language and receipt number' USING ERRCODE='23514'; END IF;
 IF OLD.receipt_number IS NULL AND NEW.state='confirmed' AND OLD.state IS DISTINCT FROM 'confirmed'
  AND NEW.payment_method='online' AND NEW.service_snapshot->'settings_version'='3'::jsonb THEN
  prefix:=NEW.service_snapshot#>>'{seller,receipt_prefix}';
  IF prefix ~ '^[A-Z]{1,4}$' THEN
   year:=appointment_system.receipt_financial_year(now());
   INSERT INTO appointment_system.receipt_counters AS c(provider_id,financial_year,last_number) VALUES(NEW.resource_id,year,1)
   ON CONFLICT(provider_id,financial_year) DO UPDATE SET last_number=c.last_number+1 RETURNING c.last_number INTO counter;
   NEW.receipt_number:=prefix||'/'||year||'/'||lpad(counter::text,greatest(4,length(counter::text)),'0');
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER zz_booking_facts BEFORE INSERT OR UPDATE ON appointment_system.bookings
 FOR EACH ROW EXECUTE FUNCTION appointment_system.booking_facts_guard();

-- 5. Her message language and her seller details in the settings (S5, plan 4.16, §4.8; body of
-- 041:121-142): two more required keys, `message_language` (one of the document's languages: the
-- language of the messages that reach her) and `seller` (seller_valid above). Must agree with
-- settings.py's provider rules.
CREATE OR REPLACE FUNCTION appointment_system.settings_provider_valid(p_item jsonb,p_languages text[]) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 -- `timing` (session 3.1, D-100/D-103) is optional: absent means all three are the website's.
 IF NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item)='object' THEN p_item-'timing' ELSE p_item END,
   ARRAY['id','status','shown','names','booking','payment','cancellation','self_service','message_language','seller'])
  OR (p_item ? 'timing' AND NOT appointment_system.provider_timing_valid(p_item->'timing'))
  OR NOT appointment_system.settings_id(p_item->'id') OR p_item->>'id'='default'
  OR jsonb_typeof(p_item->'status') IS DISTINCT FROM 'string' OR p_item->>'status' NOT IN ('draft','active','archived')
  OR jsonb_typeof(p_item->'shown') IS DISTINCT FROM 'boolean'
  OR (p_item->'shown'='true'::jsonb AND p_item->>'status'<>'active')
  OR NOT appointment_system.language_words(p_item->'names',p_languages,80)
  OR jsonb_typeof(p_item->'booking') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.exact_keys(p_item->'payment',ARRAY['online','direct_note'])
  OR jsonb_typeof(p_item#>'{payment,online}') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.language_words(p_item#>'{payment,direct_note}',p_languages,80)
  OR NOT appointment_system.cancellation_valid(p_item->'cancellation')
  OR NOT appointment_system.switches_valid(p_item->'self_service',ARRAY['hours_and_leave','contact_lines','see_enquiries'])
  OR jsonb_typeof(p_item->'message_language') IS DISTINCT FROM 'string' OR NOT p_item->>'message_language'=ANY(p_languages)
  OR NOT appointment_system.seller_valid(p_item->'seller',p_languages)
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_each_text(p_item#>'{payment,direct_note}') note
  WHERE note.value ~ appointment_system.direct_note_pattern());
END $$;

-- The second person (plan 4.16; body of 041:144-166): `second_person` joins the preparation items a
-- service may ask for (a pair service such as Kundli Matching); still each item at most once.
CREATE OR REPLACE FUNCTION appointment_system.settings_service_valid(p_item jsonb,p_providers text[],p_languages text[]) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NOT appointment_system.exact_keys(p_item,ARRAY['id','provider_id','enabled','names','duration_minutes','pricing','required_preparation'])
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
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_item->'required_preparation') field
   WHERE jsonb_typeof(field)<>'string' OR field#>>'{}' NOT IN ('birth_date','birth_time','birth_place','notes','second_person'))
  AND (SELECT count(*)=count(DISTINCT field) FROM jsonb_array_elements(p_item->'required_preparation') field);
END $$;

-- 6. What a format 3 booking freezes (body of 043:113-131): also her seller details and her message
-- language from her saved entry (C14), so a later change of either never changes a booking; and NULL
-- when her entry has neither (a document saved before this migration), so checkout refuses before any
-- payment (`invalid_details`) and her free times answer service_unavailable, rather than a booking
-- without a seller on its receipt.
CREATE OR REPLACE FUNCTION appointment_system.booking_terms_v3(p_spec jsonb,p_service jsonb,p_questions integer,p_promise jsonb) RETURNS jsonb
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
  'questions',p_questions,'currency','INR','promise',p_promise,'promise_digest',appointment_system.settings_digest(p_promise),
  'seller',provider.item->'seller','message_language',provider.item->'message_language')
 FROM (SELECT p_spec->'languages'->>0 AS language) words
 JOIN LATERAL (SELECT entry.item FROM jsonb_array_elements(p_spec->'providers') entry(item)
  WHERE entry.item->'id'=p_service->'provider_id') provider ON true
 WHERE p_promise IS NOT NULL AND p_questions BETWEEN 1 AND (p_service#>>'{pricing,maximum_questions}')::integer
  AND (p_service#>>'{pricing,kind}' IS DISTINCT FROM 'fixed' OR p_questions=1)
  AND jsonb_typeof(provider.item->'seller')='object' AND jsonb_typeof(provider.item->'message_language')='string'
$$;

-- 7. 038's details rules for a format 3 request (body of 043:171-207): the second person (plan 4.16),
-- checked like the first person. Only when the service asks for one: an object with keys among name,
-- birth_date, birth_time and birth_place, her name as the visitor's (2-100 characters after trimming,
-- no control characters), her birth details in the same forms (a date not in the future) and none
-- while the site does not ask for birth details (option_unavailable); her name and every birth detail
-- the service requires must be given (preparation_required). A second person for a service that does
-- not ask for one is invalid_details. `second_person` itself is not a request field.
CREATE OR REPLACE FUNCTION appointment_system.checkout_details_reason(p_spec jsonb,p_input jsonb,p_required jsonb,p_instant timestamptz) RETURNS text
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $_$
DECLARE birth_day date; person2 jsonb:=nullif(p_input->'person2','null'::jsonb);
 pair boolean:=coalesce(p_required @> '["second_person"]'::jsonb,false);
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
 IF person2 IS NOT NULL THEN
  IF NOT pair OR jsonb_typeof(person2) IS DISTINCT FROM 'object' THEN RETURN 'invalid_details'; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_object_keys(person2) key WHERE key NOT IN ('name','birth_date','birth_time','birth_place'))
   OR (person2 ? 'name' AND jsonb_typeof(person2->'name') IS DISTINCT FROM 'string')
   OR coalesce(length(btrim(person2->>'name')),0)=1 OR coalesce(length(btrim(person2->>'name')),0)>100
   OR person2->>'name' ~ '[[:cntrl:]]'
   OR (person2->>'birth_date' IS NOT NULL AND (jsonb_typeof(person2->'birth_date') IS DISTINCT FROM 'string'
    OR person2->>'birth_date' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'))
   OR (person2->'birth_time' IS NOT NULL AND jsonb_typeof(person2->'birth_time') IS DISTINCT FROM 'string')
   OR coalesce(person2->>'birth_time','') !~ '^(|([01][0-9]|2[0-3]):[0-5][0-9])$'
   OR (person2->'birth_place' IS NOT NULL AND jsonb_typeof(person2->'birth_place') IS DISTINCT FROM 'string')
   OR coalesce(length(person2->>'birth_place'),0)>200 THEN RETURN 'invalid_details'; END IF;
  IF person2->>'birth_date' IS NOT NULL THEN
   BEGIN
    birth_day:=(person2->>'birth_date')::date;
    IF to_char(birth_day,'YYYY-MM-DD')<>person2->>'birth_date' OR birth_day>(p_instant AT TIME ZONE(p_spec->>'timezone'))::date THEN
     RETURN 'invalid_details'; END IF;
   EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN RETURN 'invalid_details'; END;
  END IF;
  IF p_spec#>'{site,birth_details}' IS DISTINCT FROM 'true'::jsonb AND EXISTS(SELECT 1 FROM unnest(ARRAY['birth_date','birth_time','birth_place']) field
   WHERE coalesce(length(person2->>field),0)>0) THEN RETURN 'option_unavailable'; END IF;
 END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements_text(p_required) field WHERE field<>'second_person' AND coalesce(length(btrim(p_input->>field)),0)=0)
  OR (pair AND (coalesce(length(btrim(person2->>'name')),0)=0 OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(p_required) field
   WHERE field IN ('birth_date','birth_time','birth_place') AND coalesce(length(btrim(person2->>field)),0)=0))) THEN
  RETURN 'preparation_required'; END IF;
 RETURN NULL;
END $_$;

-- 8. The booking snapshot (body of 051:57-71): a format 3 booking also carries its number, its language,
-- its receipt number (null until its payment is accepted, and for a direct booking) and, for a pair
-- service, `person2` (the second person as kept in its preparation). Messages, the calendar and the
-- Sheets read only this and `service_snapshot` (interfaces §2).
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
  ||CASE WHEN b.service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',b.booking_number,
    'language',b.language,'receipt_number',b.receipt_number)
   ||CASE WHEN jsonb_typeof(b.preparation->'person2')='object' THEN jsonb_build_object('person2',b.preparation->'person2') ELSE '{}'::jsonb END
  ELSE '{}'::jsonb END
 FROM appointment_system.bookings b WHERE id=p_booking
$$;

-- The receipt facts (body of 051:76-131): a format 3 booking's also carry its number, its receipt number
-- and her seller details as frozen at checkout (plan 4.16).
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
   'receipt_number',b.receipt_number,'seller',b.service_snapshot->'seller') ELSE '{}'::jsonb END FROM (SELECT (p_booking).*) b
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

-- 9. The history row (body of 047:234-271; D-104, plan 4.16): one more refusal (NULL), after the first
-- person's: a row holding one of the second person's birth details, from the booking or its job's
-- frozen snapshot (the layout-4 row's local date and time, cells 33-34, may equal one by chance).
CREATE OR REPLACE FUNCTION appointment_system.entry_assign_sheet_row(p_role text, p_job uuid, p_values jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE w appointment_system.google_workbooks%ROWTYPE; old jsonb;
BEGIN
 IF p_role IS NULL OR p_role NOT IN ('client','agency') OR p_values IS NULL OR jsonb_typeof(p_values)<>'array'
  OR jsonb_array_length(p_values) NOT IN (12,33,36)
  OR p_values->>1 IS DISTINCT FROM p_job::text THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(CASE WHEN p_role='client' THEN 4004201 ELSE 4004202 END);
 IF NOT EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j WHERE j.id=p_job AND j.kind='sheet_booking'
  AND j.recipient_role=CASE WHEN p_role='client' THEN 'client_sheet' ELSE 'agency_sheet' END
  AND j.booking_id::text=p_values->>2 AND j.booking_revision::text=p_values->>3) THEN RETURN NULL; END IF;
 IF jsonb_array_length(p_values) IN (33,36)
  AND (p_values->14 IS DISTINCT FROM '""'::jsonb OR p_values->15 IS DISTINCT FROM '""'::jsonb OR p_values->16 IS DISTINCT FROM '""'::jsonb)
  AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j JOIN appointment_system.bookings b ON b.id=j.booking_id WHERE j.id=p_job
   AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb
    OR EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=b.policy_version AND p.specification->'version'='3'::jsonb)))
 THEN RETURN NULL; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j JOIN appointment_system.bookings b ON b.id=j.booking_id WHERE j.id=p_job
  AND (appointment_system.sheet_row_has_person2_birth(p_values,b.preparation->'person2',
    CASE WHEN jsonb_array_length(p_values)=36 THEN ARRAY[33,34] ELSE ARRAY[]::integer[] END)
   OR appointment_system.sheet_row_has_person2_birth(p_values,j.payload#>'{preparation,person2}',
    CASE WHEN jsonb_array_length(p_values)=36 THEN ARRAY[33,34] ELSE ARRAY[]::integer[] END)))
 THEN RETURN NULL; END IF;
 old:=appointment_system.mapped_google_row(p_role,p_job,'booking');
 IF old IS NOT NULL THEN
  IF old->'values' IS DISTINCT FROM p_values THEN RETURN NULL; END IF;
  RETURN old;
 END IF;
 SELECT * INTO w FROM appointment_system.google_workbooks WHERE role=p_role AND state='ready' FOR UPDATE;
 IF NOT FOUND OR greatest(w.next_row,w.next_enquiry_row)>=9000 THEN RETURN NULL; END IF;
 IF p_values->>0 IS DISTINCT FROM (SELECT CASE WHEN v.workbook_protocol IN('legacy-sarsa-workbook-v1','legacy-sarsa-workbook-v2')
  THEN '004-sarsa-jyotish-sansthan' ELSE appointment_system.installation_value('project_id') END
  FROM appointment_system.google_workbook_volumes v WHERE v.role=p_role AND v.volume_number=w.volume_number) THEN RETURN NULL;END IF;
 IF (w.layout_version IN (1,2) AND jsonb_array_length(p_values)<>12) OR (w.layout_version=3 AND jsonb_array_length(p_values)<>33) OR (w.layout_version=4 AND jsonb_array_length(p_values)<>36) THEN RETURN NULL; END IF;
 IF w.layout_version=4 AND p_values->>35 IS DISTINCT FROM encode(sha256(convert_to('['||(
  SELECT string_agg(v::text,',' ORDER BY n) FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n)
  WHERE n<jsonb_array_length(p_values))||']','UTF8')),'hex') THEN RETURN NULL;END IF;
 INSERT INTO appointment_system.sheet_rows(role,job_id,row_number,values_json,volume_number)
  VALUES(p_role,p_job,w.next_row,p_values,w.volume_number);
 UPDATE appointment_system.google_workbooks SET next_row=next_row+1 WHERE role=p_role;
 RETURN appointment_system.mapped_google_row(p_role,p_job,'booking');
END $$;

-- The 'Appointments' row (body of 047:275-306): a format 3 booking's row carries its booking number at
-- the end (plan 4.16: 22 cells, the number at index 21, which must be the booking's own; versions 1/2
-- keep 21), and, after the first person's D-104 refusal, one for the second person's birth details
-- (the row's own date and time, cells 10-11, may equal one by chance).
CREATE OR REPLACE FUNCTION appointment_system.approve_sheet_projection(p_role text,p_kind text,p_record uuid,p_lease uuid,p_sequence bigint,p_values jsonb,p_digest text,p_observed text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog','appointment_system','pg_temp' AS $$
DECLARE chosen appointment_system.sheet_current_records%ROWTYPE; v3 boolean;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 SELECT * INTO chosen FROM appointment_system.sheet_current_records WHERE role=p_role AND record_kind=p_kind AND record_id=p_record
  AND lease=p_lease AND lease_until>clock_timestamp() AND sequence=p_sequence AND lease_sequence=p_sequence
  AND claim_generation=(SELECT restore_generation FROM appointment_system.control_product_state WHERE singleton)
  AND claim_release=(SELECT release_digest FROM appointment_system.worker_release WHERE singleton) FOR UPDATE;
 IF NOT FOUND THEN RETURN 'changed';END IF;
 v3:=p_kind='booking' AND coalesce(chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb
  OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
   WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb),false);
 IF p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$' OR jsonb_typeof(p_values) IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_values)<>(CASE WHEN p_kind='booking' THEN CASE WHEN v3 THEN 22 ELSE 21 END ELSE 14 END)
  OR p_values->>0 IS DISTINCT FROM chosen.snapshot->>'request_id'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_values)v WHERE jsonb_typeof(v)<>'string' OR length(v#>>'{}')>4000)
  OR (p_kind='booking' AND p_values->>20 IS DISTINCT FROM chosen.snapshot->>'revision')
  OR (v3 AND p_values->>21 IS DISTINCT FROM (SELECT b.booking_number FROM appointment_system.bookings b WHERE b.id=chosen.booking_id))
 THEN RETURN 'invalid';END IF;
 IF p_kind='booking' AND (p_values->>13<>'' OR p_values->>14<>'' OR p_values->>15<>'')
  AND (chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb
   OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
    WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb)) THEN RETURN 'invalid';END IF;
 IF p_kind='booking' AND (appointment_system.sheet_row_has_person2_birth(p_values,chosen.snapshot#>'{preparation,person2}',ARRAY[10,11])
  OR appointment_system.sheet_row_has_person2_birth(p_values,
   (SELECT b.preparation->'person2' FROM appointment_system.bookings b WHERE b.id=chosen.booking_id),ARRAY[10,11])) THEN RETURN 'invalid';END IF;
 IF p_digest IS DISTINCT FROM encode(sha256(convert_to('['||(SELECT string_agg(v::text,',' ORDER BY n)
  FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n))||']','UTF8')),'hex') THEN RETURN 'invalid';END IF;
 IF chosen.approved_digest IS NOT NULL AND chosen.approved_digest<>p_digest THEN RETURN 'invalid';END IF;
 -- Check occupied content against an earlier *committed* attempted digest,
 -- before recording today's intention. Foreign occupied cells are not ours.
 IF p_observed IS NOT NULL AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_digests
  WHERE role=p_role AND record_kind=p_kind AND record_id=p_record AND digest=p_observed) THEN RETURN 'conflict';END IF;
 INSERT INTO appointment_system.sheet_current_digests(role,record_kind,record_id,digest)
  VALUES(p_role,p_kind,p_record,p_digest) ON CONFLICT DO NOTHING;
 UPDATE appointment_system.sheet_current_records SET approved_digest=p_digest WHERE role=p_role AND record_kind=p_kind AND record_id=p_record;
 RETURN 'ok';
END $$;

-- 10. "View my booking" (body of 038:658-714; chunk 30's knock-on row, plan 4.16): the form keeps the
-- asked-about person's name, so on this number every format 3 booking is matched once the name is that
-- of any one of them (the person it is for, or the second person of a pair); never a booking of another
-- number. Versions 1 and 2 keep one name per booking. A format 3 row of the list carries its number.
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
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,0 AS bucket FROM appointment_system.bookings b
  WHERE (p_bucket IS NULL OR p_bucket=0) AND b.phone=p_phone
   AND (appointment_system.booking_lookup_name(b.full_name)=normalized OR (named AND b.service_snapshot->'settings_version'='3'::jsonb)) AND b.starts_at>=ordering_at
   AND (p_bucket IS NULL OR (b.starts_at,b.request_id)>(p_start,p_last))
  ORDER BY b.starts_at,b.request_id LIMIT 21
 ), past AS MATERIALIZED (
  SELECT b.request_id,b.revision,b.service_snapshot->>'name' AS service_name,b.starts_at,b.ends_at,b.practice_timezone,
   b.state,b.hold_expires_at,b.resource_id,b.service_snapshot,b.booking_number,1 AS bucket FROM appointment_system.bookings b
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
    ||CASE WHEN service_snapshot->'settings_version'='3'::jsonb THEN jsonb_build_object('booking_number',booking_number) ELSE '{}'::jsonb END
   ORDER BY bucket,CASE WHEN bucket=0 THEN starts_at END,CASE WHEN bucket=0 THEN request_id END,
    CASE WHEN bucket=1 THEN starts_at END DESC,CASE WHEN bucket=1 THEN request_id END DESC),'[]'::jsonb)
  INTO result FROM page;
 RETURN jsonb_build_object('server_now',instant,'as_of',ordering_at,'items',result);
END $$;

DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('booking_number_candidate','new_booking_number','booking_language','checkout_preparation','receipt_financial_year',
  'seller_valid','sheet_row_has_person2_birth','booking_facts_guard','settings_provider_valid','settings_service_valid',
  'booking_terms_v3','checkout_details_reason','booking_snapshot','booking_receipt_facts','entry_assign_sheet_row',
  'approve_sheet_projection','booking_details') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
RESET ROLE;
