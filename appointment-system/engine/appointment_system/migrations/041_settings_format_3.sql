-- Settings format 3 and saving it (specification 04, S1-S12). The public read, the promise and
-- public_read_state are migration 042. Earlier migrations and saved records stay unchanged.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

ALTER TABLE appointment_system.company_configuration_actions
 ALTER COLUMN reason DROP NOT NULL,
 ADD COLUMN previous_settings_digest text CHECK(previous_settings_digest IS NULL OR previous_settings_digest ~ '^[a-f0-9]{64}$'),
 ADD CONSTRAINT company_configuration_actions_reason_required CHECK(reason IS NOT NULL OR specification->'version'='3'::jsonb);

-- Her own rows (S10). A foreign key to a JSON document is impossible: the save creates the row
-- in the same transaction and the backup invariants check the pairing.
CREATE TABLE appointment_system.provider_profiles(
 provider_id text PRIMARY KEY CHECK(provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$' AND provider_id<>'default'),
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>=1),
 hours jsonb NOT NULL DEFAULT '[]'::jsonb CHECK(jsonb_typeof(hours)='array'),
 contact_hours jsonb NOT NULL DEFAULT '[]'::jsonb CHECK(jsonb_typeof(contact_hours)='array'),
 contact jsonb NOT NULL DEFAULT '{"whatsapp":{"shown":false,"value":null},"phone":{"shown":false,"value":null},"email":{"shown":false,"value":null},"map":{"shown":false,"kind":null,"label":null,"url":null}}'::jsonb
  CHECK(jsonb_typeof(contact)='object'),
 answering_phone boolean NOT NULL DEFAULT false,
 updated_by text NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp());

CREATE TABLE appointment_system.provider_profile_actions(
 operation_id uuid PRIMARY KEY,
 provider_id text NOT NULL REFERENCES appointment_system.provider_profiles(provider_id),
 actor text NOT NULL,
 expected_revision bigint NOT NULL CHECK(expected_revision>=1),
 revision bigint NOT NULL CHECK(revision>expected_revision),
 before jsonb NOT NULL,
 after jsonb NOT NULL,
 reason text CHECK(reason IS NULL OR length(reason) BETWEEN 5 AND 300),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp());

REVOKE ALL ON TABLE appointment_system.provider_profiles,appointment_system.provider_profile_actions FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.provider_profiles,appointment_system.provider_profile_actions TO appointment_system_backup_access;

-- Python's str.strip(), by code point: btrim sees only spaces and [[:space:]] follows the locale.
CREATE FUNCTION appointment_system.stripped_text(p_value text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT regexp_replace(p_value,
  '^[\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]+|[\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]+$',
  '','g')
$$;

CREATE FUNCTION appointment_system.bounded_text(p_value jsonb,p_minimum integer,p_maximum integer) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_value)='string' THEN length(p_value#>>'{}') BETWEEN p_minimum AND p_maximum
  AND appointment_system.stripped_text(p_value#>>'{}')=p_value#>>'{}' ELSE false END
$$;

-- By code point too: U+200C and U+200D stay allowed, Hindi text needs them.
CREATE FUNCTION appointment_system.no_control_characters(p_value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT NOT EXISTS(SELECT 1 FROM jsonb_path_query(p_value,'strict $.**') node
  WHERE jsonb_typeof(node)='string' AND node#>>'{}' ~ '[\u0001-\u001F\u007F-\u009F]')
$$;

CREATE FUNCTION appointment_system.settings_id(p_value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_value)='string' THEN p_value#>>'{}' ~ '^[a-z0-9][a-z0-9-]{0,79}$' ELSE false END
$$;

CREATE FUNCTION appointment_system.language_words(p_value jsonb,p_languages text[],p_maximum integer) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.exact_keys(p_value,p_languages) THEN
  NOT EXISTS(SELECT 1 FROM jsonb_each(p_value) word WHERE NOT appointment_system.bounded_text(word.value,1,p_maximum))
 ELSE false END
$$;

CREATE FUNCTION appointment_system.switches_valid(p_value jsonb,p_names text[]) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.exact_keys(p_value,p_names) THEN
  NOT EXISTS(SELECT 1 FROM jsonb_each(p_value) switch WHERE jsonb_typeof(switch.value)<>'boolean')
 ELSE false END
$$;

-- Both map rules of format 3: the host rule of settings.py and the database's own expression.
CREATE FUNCTION appointment_system.map_address_valid(p_value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.bounded_text(p_value,8,2048) THEN
  p_value#>>'{}' ~ '^https://[A-Za-z0-9][A-Za-z0-9.-]*(:443)?([/?#][^\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]*)?$'
  AND substring(p_value#>>'{}' FROM '^https://([A-Za-z0-9.-]+)') ~ '^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$'
 ELSE false END
$$;

CREATE FUNCTION appointment_system.cancellation_valid(p_value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN NOT appointment_system.exact_keys(p_value,ARRAY['rule','hours']) THEN false
  WHEN p_value->'rule'='"talk"'::jsonb THEN p_value->'hours'='null'::jsonb
  WHEN p_value->'rule' IN ('"free_until"'::jsonb,'"one_change"'::jsonb) THEN
   appointment_system.bounded_integer(p_value->'hours',12,48) AND p_value->'hours' IN ('12'::jsonb,'24'::jsonb,'48'::jsonb)
  ELSE false END
$$;

-- S5, the same text as settings.py DIRECT_NOTE_RULE (the SQL fixtures compare them). A digit is any
-- Unicode decimal digit; only a letter of the two languages a note can be in ends a run, so a dot,
-- a bracket or a no-break space cannot hide a phone number. Case is spelled out for the same
-- reason: neither a locale nor either side's Unicode tables may decide this.
CREATE FUNCTION appointment_system.direct_note_pattern() RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT '[@\uFE6B\uFF20]|[Hh][Tt][Tt][Pp]|[Ww][Ww][Ww]\.|['||digit||'](?:[^'||letter||digit||']*['||digit||']){6,}'
 FROM (SELECT
  '\U00000030-\U00000039\U00000660-\U00000669\U000006F0-\U000006F9\U000007C0-\U000007C9\U00000966-\U0000096F\U000009E6-\U000009EF\U00000A66-\U00000A6F\U00000AE6-\U00000AEF\U00000B66-\U00000B6F\U00000BE6-\U00000BEF\U00000C66-\U00000C6F\U00000CE6-\U00000CEF\U00000D66-\U00000D6F\U00000DE6-\U00000DEF\U00000E50-\U00000E59\U00000ED0-\U00000ED9\U00000F20-\U00000F29\U00001040-\U00001049\U00001090-\U00001099\U000017E0-\U000017E9\U00001810-\U00001819\U00001946-\U0000194F\U000019D0-\U000019D9\U00001A80-\U00001A89\U00001A90-\U00001A99\U00001B50-\U00001B59\U00001BB0-\U00001BB9\U00001C40-\U00001C49\U00001C50-\U00001C59\U0000A620-\U0000A629\U0000A8D0-\U0000A8D9\U0000A900-\U0000A909\U0000A9D0-\U0000A9D9\U0000A9F0-\U0000A9F9\U0000AA50-\U0000AA59\U0000ABF0-\U0000ABF9\U0000FF10-\U0000FF19\U000104A0-\U000104A9\U00010D30-\U00010D39\U00011066-\U0001106F\U000110F0-\U000110F9\U00011136-\U0001113F\U000111D0-\U000111D9\U000112F0-\U000112F9\U00011450-\U00011459\U000114D0-\U000114D9\U00011650-\U00011659\U000116C0-\U000116C9\U00011730-\U00011739\U000118E0-\U000118E9\U00011950-\U00011959\U00011C50-\U00011C59\U00011D50-\U00011D59\U00011DA0-\U00011DA9\U00011F50-\U00011F59\U00016A60-\U00016A69\U00016AC0-\U00016AC9\U00016B50-\U00016B59\U0001D7CE-\U0001D7D7\U0001D7D8-\U0001D7E1\U0001D7E2-\U0001D7EB\U0001D7EC-\U0001D7F5\U0001D7F6-\U0001D7FF\U0001E140-\U0001E149\U0001E2F0-\U0001E2F9\U0001E4F0-\U0001E4F9\U0001E950-\U0001E959\U0001FBF0-\U0001FBF9'::text AS digit,
  'A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u0900-\u0963\u0971-\u097F'::text AS letter) lists
$$;

-- Her own notice, window and gap (session 3.1, D-100/D-103): exactly these three keys, each null
-- ("same as the website") or a whole number inside the website's own bounds (S1). The gap before a
-- booking stays one value for the whole website. Must agree with settings.py's provider `timing`.
CREATE FUNCTION appointment_system.provider_timing_valid(p_timing jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.exact_keys(p_timing,ARRAY['notice_minutes','horizon_days','buffer_after_minutes']) THEN
  (p_timing->'notice_minutes'='null'::jsonb OR appointment_system.bounded_integer(p_timing->'notice_minutes',0,10080))
  AND (p_timing->'horizon_days'='null'::jsonb OR appointment_system.bounded_integer(p_timing->'horizon_days',1,365))
  AND (p_timing->'buffer_after_minutes'='null'::jsonb OR appointment_system.bounded_integer(p_timing->'buffer_after_minutes',0,120))
 ELSE false END
$$;

CREATE FUNCTION appointment_system.settings_provider_valid(p_item jsonb,p_languages text[]) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 -- `timing` (session 3.1, D-100/D-103) is optional: absent means all three are the website's.
 IF NOT appointment_system.exact_keys(CASE WHEN jsonb_typeof(p_item)='object' THEN p_item-'timing' ELSE p_item END,
   ARRAY['id','status','shown','names','booking','payment','cancellation','self_service'])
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
 THEN RETURN false; END IF;
 RETURN NOT EXISTS(SELECT 1 FROM jsonb_each_text(p_item#>'{payment,direct_note}') note
  WHERE note.value ~ appointment_system.direct_note_pattern());
END $$;

CREATE FUNCTION appointment_system.settings_service_valid(p_item jsonb,p_providers text[],p_languages text[]) RETURNS boolean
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
   WHERE jsonb_typeof(field)<>'string' OR field#>>'{}' NOT IN ('birth_date','birth_time','birth_place','notes'))
  AND (SELECT count(*)=count(DISTINCT field) FROM jsonb_array_elements(p_item->'required_preparation') field);
END $$;

CREATE FUNCTION appointment_system.settings_offer_valid(p_item jsonb,p_providers text[],p_languages text[]) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE teacher jsonb; seen text[]:=ARRAY[]::text[];
BEGIN
 IF NOT appointment_system.exact_keys(p_item,ARRAY['id','enabled','names','teachers'])
  OR NOT appointment_system.settings_id(p_item->'id')
  OR jsonb_typeof(p_item->'enabled') IS DISTINCT FROM 'boolean'
  OR NOT appointment_system.language_words(p_item->'names',p_languages,80)
  OR jsonb_typeof(p_item->'teachers') IS DISTINCT FROM 'array'
  OR jsonb_array_length(p_item->'teachers') NOT BETWEEN 1 AND 5
 THEN RETURN false; END IF;
 FOR teacher IN SELECT value FROM jsonb_array_elements(p_item->'teachers') LOOP
  IF NOT appointment_system.exact_keys(teacher,ARRAY['provider_id','enabled'])
   OR jsonb_typeof(teacher->'provider_id') IS DISTINCT FROM 'string'
   OR NOT teacher->>'provider_id'=ANY(p_providers) OR teacher->>'provider_id'=ANY(seen)
   OR jsonb_typeof(teacher->'enabled') IS DISTINCT FROM 'boolean'
  THEN RETURN false; END IF;
  seen:=array_append(seen,teacher->>'provider_id');
 END LOOP;
 RETURN true;
END $$;

-- The owner's rule U6 (S7); it also decides set-up, which has no other completeness check.
CREATE FUNCTION appointment_system.has_shown_provider(p_spec jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_spec->'providers')='array' THEN
  EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'providers') item
   WHERE item->'status'='"active"'::jsonb AND item->'shown'='true'::jsonb)
 ELSE false END
$$;

-- The providers list alone: 1-50 valid providers with unique ids, in the document's languages.
-- The refusal of rule U6 is named only for such a list, so a malformed list gets the plain refusal
-- (review P1-R4); the validator below uses the same check.
CREATE FUNCTION appointment_system.settings_providers_valid(p_spec jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE item jsonb; languages text[]; providers text[]:=ARRAY[]::text[];
BEGIN
 IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object'
  OR coalesce(p_spec->'languages' NOT IN ('["hi"]'::jsonb,'["en"]'::jsonb,'["hi","en"]'::jsonb,'["en","hi"]'::jsonb),true)
  OR jsonb_typeof(p_spec->'providers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'providers') NOT BETWEEN 1 AND 50
 THEN RETURN false; END IF;
 SELECT array_agg(value) INTO languages FROM jsonb_array_elements_text(p_spec->'languages');
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'providers') LOOP
  IF NOT appointment_system.settings_provider_valid(item,languages) OR item->>'id'=ANY(providers) THEN RETURN false; END IF;
  providers:=array_append(providers,item->>'id');
 END LOOP;
 RETURN true;
END $$;

-- Self-contained: the v1 and v2 validators are deleted in P8. Must agree with
-- BusinessSettings.parse version 3 on every file of tests/fixtures/settings-v3 (S9).
CREATE FUNCTION appointment_system.validate_business_v3(p_spec jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE item jsonb; languages text[]; providers text[]:=ARRAY[]::text[]; seen text[]:=ARRAY[]::text[];
BEGIN
 IF octet_length(p_spec::text)>131072 OR NOT appointment_system.bounded_integer(p_spec->'version',3,3)
  OR NOT appointment_system.exact_keys(p_spec-'appointment_changes',ARRAY['version','timezone','languages','provider_word','offer_word',
   'slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','meeting','location',
   'display_duration','booking_verification','required_contacts','email_budget','site','messages','providers','services','offers'])
  OR NOT appointment_system.no_control_characters(p_spec)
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
  OR p_spec#>'{booking_verification,sms}' IS DISTINCT FROM 'false'::jsonb
  OR p_spec->'required_contacts' NOT IN ('[]'::jsonb,'["phone"]'::jsonb,'["email"]'::jsonb,'["email","phone"]'::jsonb,'["phone","email"]'::jsonb)
  OR (p_spec->'required_contacts' @> '["email"]'::jsonb) IS DISTINCT FROM (p_spec#>'{booking_verification,email}'='true'::jsonb)
  OR NOT appointment_system.exact_keys(p_spec->'email_budget',ARRAY['daily','rolling','verification_daily','verification_rolling'])
  OR p_spec->'languages' NOT IN ('["hi"]'::jsonb,'["en"]'::jsonb,'["hi","en"]'::jsonb,'["en","hi"]'::jsonb)
  OR NOT appointment_system.switches_valid(p_spec->'site',ARRAY['online_payment','offers','enquiry','booking_for_someone_else','birth_details'])
  OR NOT appointment_system.exact_keys(p_spec->'messages',ARRAY['channels','grid'])
  OR NOT appointment_system.switches_valid(p_spec#>'{messages,channels}',ARRAY['whatsapp','sms','email'])
  OR NOT appointment_system.exact_keys(p_spec#>'{messages,grid}',ARRAY['booking_confirmation','booking_new','booking_changed','enquiry_new','enquiry_received'])
  OR jsonb_typeof(p_spec->'providers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'providers') NOT BETWEEN 1 AND 50
  OR jsonb_typeof(p_spec->'services') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'services') NOT BETWEEN 1 AND 200
  OR jsonb_typeof(p_spec->'offers') IS DISTINCT FROM 'array' OR jsonb_array_length(p_spec->'offers')>50
 THEN RETURN false; END IF;
 IF p_spec->>'meeting'='in_person' THEN
  IF NOT appointment_system.exact_keys(p_spec->'location',ARRAY['name','address','maps_url'])
   OR NOT appointment_system.bounded_text(p_spec#>'{location,name}',1,150)
   OR NOT appointment_system.bounded_text(p_spec#>'{location,address}',1,500)
   OR NOT appointment_system.map_address_valid(p_spec#>'{location,maps_url}')
  THEN RETURN false; END IF;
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
  seen:=array_append(seen,item->>'id');
 END LOOP;
 seen:=ARRAY[]::text[];
 FOR item IN SELECT value FROM jsonb_array_elements(p_spec->'offers') LOOP
  IF NOT appointment_system.settings_offer_valid(item,providers,languages) OR item->>'id'=ANY(seen) THEN RETURN false; END IF;
  seen:=array_append(seen,item->>'id');
 END LOOP;
 RETURN EXISTS(SELECT 1 FROM pg_timezone_names WHERE name=p_spec->>'timezone');
END $$;

-- 3.0 equals 3 as jsonb, so version 3 goes to the validator whose integer check refuses it.
ALTER FUNCTION appointment_system.validate_business(jsonb) RENAME TO validate_business_v2;
CREATE FUNCTION appointment_system.validate_business(p_spec jsonb) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_spec->'version'='3'::jsonb THEN appointment_system.validate_business_v3(p_spec)
  ELSE appointment_system.validate_business_v2(p_spec) END
$$;

-- v2-only code that format 3 must not reach (S12). Taken first in its transaction, in the
-- order of the checkout's own locks, and held to the end so a save cannot slip in between.
CREATE FUNCTION appointment_system.refuse_format_3() RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved text;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT policy_version INTO saved FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 IF (SELECT specification->'version' FROM appointment_system.booking_policies WHERE version=saved)='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
END $$;

-- The same refusal for enquiries (review P1-R2), without any lock: migration 030 keeps enquiry
-- admission off the booking lock and the settings row (tests/test_sql_mixed_workload.py), and an
-- enquiry reads nothing of the document, so the committed version is enough. An enquiry admitted
-- while a first format 3 save is still in flight is simply ordered before that save.
CREATE FUNCTION appointment_system.refuse_format_3_enquiry() RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF (SELECT p.specification->'version' FROM appointment_system.intake_settings s
     JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton)='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
END $$;

-- Hours share one shape rule: no two windows of a day overlap. Conversation hours add grace and
-- extra starts, so theirs may not touch either; plain contact hours may. Under format 3 an hours
-- window means "from start until she stops at end" (session 3.1, C1; 043's provider_windows), but
-- this shape rule still follows the older "end + grace = last start" reading: an hours window may
-- not end at 24:00 and two of a day may not touch. Both are kept in 3.1 (plan 3.1 §4.3).
CREATE FUNCTION appointment_system.weekly_windows_valid(p_windows jsonb,p_keys text[]) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE w jsonb; e jsonb; seen jsonb:='[]'::jsonb; opening integer; closing integer; last_start integer; extra integer;
 touching integer:=CASE WHEN 'start_grace_minutes'=ANY(p_keys) THEN 1 ELSE 0 END;
BEGIN
 IF jsonb_typeof(p_windows) IS DISTINCT FROM 'array' OR jsonb_array_length(p_windows)>28 THEN RETURN false; END IF;
 FOR w IN SELECT value FROM jsonb_array_elements(p_windows) LOOP
  IF NOT appointment_system.exact_keys(w,p_keys)
   OR NOT appointment_system.bounded_integer(w->'weekday',0,6)
   OR coalesce(w->>'start','') !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
   OR coalesce(w->>'end','') !~ '^(([01][0-9]|2[0-3]):[0-5][0-9]|24:00)$'
   OR NOT appointment_system.bounded_integer(coalesce(w->'start_grace_minutes','0'::jsonb),0,120)
   OR jsonb_typeof(coalesce(w->'extra_starts','[]'::jsonb))<>'array'
   OR jsonb_array_length(coalesce(w->'extra_starts','[]'::jsonb))>24 THEN RETURN false; END IF;
  opening:=extract(epoch FROM (w->>'start')::time)::integer/60;
  closing:=extract(epoch FROM (w->>'end')::time)::integer/60;
  last_start:=closing+coalesce((w->>'start_grace_minutes')::integer,0);
  IF opening>=closing OR (w ? 'start_grace_minutes' AND last_start>=1440) THEN RETURN false; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(seen) old WHERE old->'weekday'=w->'weekday'
   AND opening<(old->>'last_start')::integer+touching AND last_start+touching>(old->>'opening')::integer) THEN RETURN false; END IF;
  seen:=seen||jsonb_build_array(jsonb_build_object('weekday',w->'weekday','opening',opening,'last_start',last_start));
  IF (SELECT count(*)<>count(DISTINCT value) FROM jsonb_array_elements(coalesce(w->'extra_starts','[]'::jsonb))) THEN RETURN false; END IF;
  FOR e IN SELECT value FROM jsonb_array_elements(coalesce(w->'extra_starts','[]'::jsonb)) LOOP
   IF jsonb_typeof(e)<>'string' OR e#>>'{}' !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$' THEN RETURN false; END IF;
   extra:=extract(epoch FROM (e#>>'{}')::time)::integer/60;
   IF extra<opening OR extra>last_start THEN RETURN false; END IF;
  END LOOP;
 END LOOP;
 RETURN true;
END $$;

CREATE FUNCTION appointment_system.contact_line_valid(p_line jsonb,p_pattern text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN NOT appointment_system.exact_keys(p_line,ARRAY['shown','value'])
   OR jsonb_typeof(p_line->'shown')<>'boolean' THEN false
  WHEN p_line->'value'='null'::jsonb THEN p_line->'shown'='false'::jsonb
  WHEN jsonb_typeof(p_line->'value')='string' THEN p_line->>'value' ~ p_pattern
  ELSE false END
$$;

CREATE FUNCTION appointment_system.contact_map_valid(p_line jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN NOT appointment_system.exact_keys(p_line,ARRAY['shown','kind','label','url'])
   OR jsonb_typeof(p_line->'shown')<>'boolean' THEN false
  WHEN p_line->'kind'='null'::jsonb AND p_line->'label'='null'::jsonb AND p_line->'url'='null'::jsonb THEN p_line->'shown'='false'::jsonb
  ELSE p_line->'kind' IN ('"pin"'::jsonb,'"area"'::jsonb) AND appointment_system.bounded_text(p_line->'label',1,80)
   AND appointment_system.map_address_valid(p_line->'url') END
$$;

CREATE FUNCTION appointment_system.contact_email_valid(p_line jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT appointment_system.contact_line_valid(p_line,'^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$')
  AND coalesce(length(p_line->>'value') BETWEEN 3 AND 254 AND p_line->>'value'=lower(p_line->>'value'),true)
$$;

CREATE FUNCTION appointment_system.provider_profile_valid(p_profile jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN appointment_system.exact_keys(p_profile,ARRAY['hours','contact_hours','contact','answering_phone'])
   AND appointment_system.exact_keys(p_profile->'contact',ARRAY['whatsapp','phone','email','map']) THEN
  jsonb_typeof(p_profile->'answering_phone')='boolean'
  AND appointment_system.no_control_characters(p_profile)
  AND appointment_system.weekly_windows_valid(p_profile->'hours',ARRAY['weekday','start','end','start_grace_minutes','extra_starts'])
  AND appointment_system.weekly_windows_valid(p_profile->'contact_hours',ARRAY['weekday','start','end'])
  AND appointment_system.contact_line_valid(p_profile#>'{contact,whatsapp}','^\+[1-9][0-9]{6,14}$')
  -- Her phone line may carry a second number (session 3.1, 2.1 main decision 7): optional, only
  -- beside a number, never the same one, the same number rule; one switch shows both.
  AND appointment_system.contact_line_valid(CASE WHEN jsonb_typeof(p_profile#>'{contact,phone}')='object'
   THEN (p_profile#>'{contact,phone}')-'second' ELSE p_profile#>'{contact,phone}' END,'^\+[1-9][0-9]{6,14}$')
  AND (jsonb_typeof(p_profile#>'{contact,phone}') IS DISTINCT FROM 'object' OR NOT (p_profile#>'{contact,phone}') ? 'second'
   OR coalesce(jsonb_typeof(p_profile#>'{contact,phone,second}')='string' AND p_profile#>>'{contact,phone,second}' ~ '^\+[1-9][0-9]{6,14}$'
    AND jsonb_typeof(p_profile#>'{contact,phone,value}')='string'
    AND p_profile#>>'{contact,phone,second}'<>p_profile#>>'{contact,phone,value}',false))
  AND appointment_system.contact_email_valid(p_profile#>'{contact,email}')
  AND appointment_system.contact_map_valid(p_profile#>'{contact,map}')
 ELSE false END
$$;

CREATE FUNCTION appointment_system.has_enabled_service(p_spec jsonb,p_provider text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'services') service
  WHERE service->>'provider_id'=p_provider AND service->'enabled'='true'::jsonb)
$$;

-- Her effective notice, window and gap (session 3.1, D-100/D-103): the document with
-- notice_minutes, horizon_days and buffer_after_minutes replaced by her own `timing` values where
-- she has them; an unknown provider, no `timing` or a null value keeps the website's. Her window is
-- returned as she set it (N days); the format 3 free-times branch (043) applies "today and the next
-- N-1 days" itself (C11).
CREATE FUNCTION appointment_system.provider_timing(p_spec jsonb,p_provider text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(p_spec->'providers')='array' THEN p_spec||coalesce((
   SELECT jsonb_object_agg(field.name,item#>ARRAY['timing',field.name])
   FROM jsonb_array_elements(p_spec->'providers') item
   CROSS JOIN unnest(ARRAY['notice_minutes','horizon_days','buffer_after_minutes']) field(name)
   WHERE item->>'id'=p_provider AND jsonb_typeof(item#>ARRAY['timing',field.name])='number'),'{}'::jsonb)
  ELSE p_spec END
$$;

-- S7, one provider. Whole-site rule U6 lives in the validator. She has an enabled service or a
-- shown contact line, and, if she has an enabled service, her hours (session 3.1, C2: contact hours
-- are no longer required, D-109). p_contact_hours is kept so neither caller changes; it is unused.
CREATE FUNCTION appointment_system.provider_complete(p_spec jsonb,p_provider text,p_hours jsonb,p_contact_hours jsonb,p_contact jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 WITH facts AS (SELECT
  appointment_system.has_enabled_service(p_spec,p_provider) AS bookable,
  EXISTS(SELECT 1 FROM jsonb_each(p_contact) line WHERE line.value->'shown'='true'::jsonb) AS reachable)
 SELECT (bookable OR reachable) AND (NOT bookable OR jsonb_array_length(p_hours)>0) FROM facts
$$;

-- S11: trimmed first, and '' is no reason at all, before validation, storage and replay.
CREATE FUNCTION appointment_system.settings_reason(p_reason text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT nullif(appointment_system.stripped_text(p_reason),'')
$$;

CREATE FUNCTION appointment_system.settings_reason_valid(p_reason text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT CASE WHEN p_reason IS NULL THEN true ELSE length(p_reason) BETWEEN 5 AND 300
  AND appointment_system.no_control_characters(to_jsonb(p_reason)) END
$$;

CREATE FUNCTION appointment_system.settings_ids(p_spec jsonb,p_section text) RETURNS text[]
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(array_agg(item->>'id'),ARRAY[]::text[]) FROM jsonb_array_elements(p_spec->p_section) item
$$;

-- S11's big changes: only these need a reason. There is nothing to turn off before format 3.
-- Her last enabled service going off closes her booking (S13) and the last enabled offer going off
-- empties the list, so each counts as the switch it stands for, while there is a public effect.
CREATE FUNCTION appointment_system.settings_reason_required(p_prior jsonb,p_next jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM unnest(ARRAY['online_payment','offers','enquiry']) switch
   WHERE p_prior#>ARRAY['site',switch]='true'::jsonb AND p_next#>ARRAY['site',switch]='false'::jsonb)
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_prior->'providers') before
   JOIN jsonb_array_elements(p_next->'providers') after ON before->>'id'=after->>'id'
   WHERE (before->'shown'='true'::jsonb AND after->'shown'='false'::jsonb)
    OR (before->>'status'<>'archived' AND after->>'status'='archived')
    OR (before->'booking'='true'::jsonb AND after->'booking'='false'::jsonb)
    OR (before#>'{payment,online}'='true'::jsonb AND after#>'{payment,online}'='false'::jsonb)
    OR (before->>'status'='active' AND before->'shown'='true'::jsonb AND before->'booking'='true'::jsonb
     AND appointment_system.has_enabled_service(p_prior,before->>'id')
     AND NOT appointment_system.has_enabled_service(p_next,before->>'id')))
  OR (p_prior#>'{site,offers}'='true'::jsonb AND p_next#>'{site,offers}'='true'::jsonb
   AND EXISTS(SELECT 1 FROM jsonb_array_elements(p_prior->'offers') offer WHERE offer->'enabled'='true'::jsonb)
   AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_next->'offers') offer WHERE offer->'enabled'='true'::jsonb))
$$;

-- S5, S6, S8: nothing saved is deleted. Works on any earlier version: v1 and v2 have only services.
CREATE FUNCTION appointment_system.refuse_settings_removals(p_prior jsonb,p_next jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE removed text[];
BEGIN
 IF NOT appointment_system.settings_ids(p_prior,'providers') <@ appointment_system.settings_ids(p_next,'providers') THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='removed provider must be archived or switched off'; END IF;
 IF NOT appointment_system.settings_ids(p_prior,'offers') <@ appointment_system.settings_ids(p_next,'offers') THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='removed offer must be archived or switched off'; END IF;
 removed:=ARRAY(SELECT unnest(appointment_system.settings_ids(p_prior,'services'))
  EXCEPT SELECT unnest(appointment_system.settings_ids(p_next,'services')));
 IF EXISTS(SELECT 1 FROM appointment_system.bookings WHERE service_id=ANY(removed)) THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='removed booked service must be archived or switched off'; END IF;
END $$;

-- S5's moves, and a new provider first appears as draft.
CREATE FUNCTION appointment_system.refuse_provider_moves(p_prior jsonb,p_next jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_prior->'providers') before
  JOIN jsonb_array_elements(p_next->'providers') after ON before->>'id'=after->>'id'
  WHERE before->>'status'<>after->>'status' AND (before->>'status',after->>'status') NOT IN
   (('draft','active'),('active','archived'),('archived','active'),('draft','archived'))) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider status move not allowed'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_next->'providers') after
  WHERE after->>'status'<>'draft' AND NOT after->>'id'=ANY(appointment_system.settings_ids(p_prior,'providers'))) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='new provider must start as draft'; END IF;
END $$;

-- A booking stays with the provider who took it (S6), so its service does too.
CREATE FUNCTION appointment_system.refuse_booked_service_moves(p_prior jsonb,p_next jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_prior->'services') before
  JOIN jsonb_array_elements(p_next->'services') after ON before->>'id'=after->>'id'
  WHERE before->>'provider_id'<>after->>'provider_id'
   AND EXISTS(SELECT 1 FROM appointment_system.bookings WHERE service_id=before->>'id')) THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='booked service cannot change provider'; END IF;
END $$;

-- S7: a save may leave her as incomplete as she was, never make her so. She may be incomplete
-- from the first document (S5), and the owner must still be able to hide someone else. Her row is
-- read without a lock: this save holds intake_settings FOR UPDATE and hers holds it FOR SHARE.
CREATE FUNCTION appointment_system.refuse_new_incompleteness(p_prior jsonb,p_next jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_next->'providers') after
  JOIN jsonb_array_elements(p_prior->'providers') before ON before->>'id'=after->>'id'
  LEFT JOIN appointment_system.provider_profiles saved ON saved.provider_id=after->>'id'
  WHERE after->>'status'='active' AND after->'shown'='true'::jsonb
   AND NOT coalesce(appointment_system.provider_complete(p_next,after->>'id',saved.hours,saved.contact_hours,saved.contact),false)
   AND (before->>'status'<>'active' OR before->'shown'<>'true'::jsonb
    OR coalesce(appointment_system.provider_complete(p_prior,after->>'id',saved.hours,saved.contact_hours,saved.contact),false))) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider incomplete'; END IF;
END $$;

-- D-83: archiving is allowed; the caller lists what stays booked. Ids and times only, because
-- the result is kept in the change record.
CREATE FUNCTION appointment_system.upcoming_bookings_of(p_providers text[]) RETURNS jsonb
LANGUAGE sql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('booking_id',id,'reference',request_id,'provider_id',resource_id,
   'service_id',service_id,'state',state,'starts_at',starts_at) ORDER BY starts_at,id),'[]'::jsonb)
 FROM appointment_system.bookings WHERE resource_id=ANY(p_providers) AND state IN ('held','confirmed')
  AND starts_at>clock_timestamp() AND NOT(state='held' AND hold_expires_at<=clock_timestamp())
$$;

CREATE FUNCTION appointment_system.company_save_settings(p_session text,p_csrf text,p_operation uuid,p_expected bigint,p_spec jsonb,p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;config appointment_system.intake_settings%ROWTYPE;
 prior jsonb;digest text;result jsonb;clean_reason text;known text[];listed text[];archived text[];
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 IF p_spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF octet_length(p_spec::text)>131072 THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings too large'; END IF;
 IF NOT appointment_system.has_shown_provider(p_spec) AND appointment_system.settings_providers_valid(p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 clean_reason:=appointment_system.settings_reason(p_reason);
 IF p_csrf IS NULL OR p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 -- A private calendar map refuses format 3 until P2 (S12).
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 IF config.configuration_revision<>p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='settings changed'; END IF;
 SELECT specification INTO prior FROM appointment_system.booking_policies WHERE version=config.policy_version;
 PERFORM appointment_system.refuse_settings_removals(prior,p_spec);
 known:=appointment_system.settings_ids(prior,'providers');
 listed:=appointment_system.settings_ids(p_spec,'providers');
 IF prior->'version'='3'::jsonb THEN
  PERFORM appointment_system.refuse_provider_moves(prior,p_spec);
  PERFORM appointment_system.refuse_booked_service_moves(prior,p_spec);
  PERFORM appointment_system.refuse_new_incompleteness(prior,p_spec);
 ELSE
  -- The first format 3 document is set-up: her row cannot exist yet, so a provider may start
  -- active (S5) and only U6 applies (S7); after it, no save may make her incomplete.
  IF EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE released_at IS NULL AND ends_at>clock_timestamp()
   AND NOT resource_id=ANY(listed)) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider with active claims cannot be removed'; END IF;
 END IF;
 IF clean_reason IS NULL AND appointment_system.settings_reason_required(prior,p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='reason required'; END IF;
 digest:=appointment_system.settings_digest(p_spec);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_spec)
 ON CONFLICT(version) DO NOTHING;
 UPDATE appointment_system.intake_settings SET policy_version=digest,configuration_revision=configuration_revision+1 WHERE singleton;
 INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
 SELECT id,actor FROM unnest(listed) id WHERE NOT id=ANY(known);
 SELECT coalesce(array_agg(after->>'id'),ARRAY[]::text[]) INTO archived
 FROM jsonb_array_elements(prior->'providers') before JOIN jsonb_array_elements(p_spec->'providers') after ON before->>'id'=after->>'id'
 WHERE before->>'status'<>'archived' AND after->>'status'='archived';
 result:=jsonb_build_object('saved',true,'revision',(config.configuration_revision+1)::text,'quote_version',digest,
  'upcoming_bookings',appointment_system.upcoming_bookings_of(archived));
 INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,
  configuration_revision,settings_digest,specification,reason,result,previous_settings_digest)
 VALUES(p_operation,actor,p_expected,config.configuration_revision+1,digest,p_spec,clean_reason,result,config.policy_version);
 -- S16, last: public_read_state after intake_settings and her rows (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN result;
END $$;

CREATE FUNCTION appointment_system.save_provider_profile(p_session text,p_csrf text,p_operation uuid,p_provider text,p_expected bigint,p_profile jsonb,p_reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE actor text;config appointment_system.intake_settings%ROWTYPE;spec jsonb;provider jsonb;clean_reason text;
 saved appointment_system.provider_profiles%ROWTYPE;old appointment_system.provider_profile_actions%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 clean_reason:=appointment_system.settings_reason(p_reason);
 IF p_csrf IS NULL OR p_operation IS NULL OR p_provider IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
  OR NOT appointment_system.settings_reason_valid(clean_reason)
  OR appointment_system.provider_profile_valid(p_profile) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 -- S16's order: intake_settings, then her row. The owner's save holds intake_settings FOR
 -- UPDATE, so S7 below and the save's own S7 can never miss each other's change.
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 PERFORM pg_advisory_xact_lock(hashtextextended('provider-profile-operation:'||p_operation::text,0));
 SELECT * INTO old FROM appointment_system.provider_profile_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.provider_id IS DISTINCT FROM p_provider OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.after IS DISTINCT FROM p_profile OR old.reason IS DISTINCT FROM clean_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile operation changed'; END IF;
  RETURN jsonb_build_object('saved',true,'provider_id',old.provider_id,'revision',old.revision::text);
 END IF;
 PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=config.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=p_provider FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 IF saved.revision<>p_expected THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile changed'; END IF;
 SELECT item INTO provider FROM jsonb_array_elements(spec->'providers') item WHERE item->>'id'=p_provider;
 IF provider->>'status'='active' AND provider->'shown'='true'::jsonb
  AND NOT appointment_system.provider_complete(spec,p_provider,p_profile->'hours',p_profile->'contact_hours',p_profile->'contact')
  AND appointment_system.provider_complete(spec,p_provider,saved.hours,saved.contact_hours,saved.contact) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider incomplete'; END IF;
 UPDATE appointment_system.provider_profiles SET revision=revision+1,hours=p_profile->'hours',contact_hours=p_profile->'contact_hours',
  contact=p_profile->'contact',answering_phone=(p_profile->>'answering_phone')::boolean,updated_by=actor,updated_at=clock_timestamp()
 WHERE provider_id=p_provider;
 INSERT INTO appointment_system.provider_profile_actions(operation_id,provider_id,actor,expected_revision,revision,before,after,reason)
 VALUES(p_operation,p_provider,actor,p_expected,p_expected+1,jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,
  'contact',saved.contact,'answering_phone',saved.answering_phone),p_profile,clean_reason);
 -- S16, last: public_read_state after intake_settings and her row (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('saved',true,'provider_id',p_provider,'revision',(p_expected+1)::text);
END $$;

-- Her row with its revision, for the owner's screen: `profile` is the very object the save takes.
CREATE FUNCTION appointment_system.company_provider_profile(p_session text,p_provider text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.provider_profiles%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.control_authorize(p_session,'service_controller');
 SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=p_provider;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown provider'; END IF;
 RETURN jsonb_build_object('provider_id',saved.provider_id,'revision',saved.revision::text,'profile',jsonb_build_object(
  'hours',saved.hours,'contact_hours',saved.contact_hours,'contact',saved.contact,'answering_phone',saved.answering_phone));
END $$;

GRANT EXECUTE ON FUNCTION appointment_system.company_save_settings(text,text,uuid,bigint,jsonb,text) TO appointment_system_company_access;
GRANT EXECUTE ON FUNCTION appointment_system.save_provider_profile(text,text,uuid,text,bigint,jsonb,text) TO appointment_system_company_access;
GRANT EXECUTE ON FUNCTION appointment_system.company_provider_profile(text,text) TO appointment_system_company_access;

-- The older save neither takes format 3 nor goes back from it (S12); same replay as before.
CREATE OR REPLACE FUNCTION appointment_system.company_save_business_settings(p_session text, p_csrf text, p_operation uuid, p_expected bigint, p_spec jsonb, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE actor text;old appointment_system.company_configuration_actions%ROWTYPE;
 config appointment_system.intake_settings%ROWTYPE;digest text;result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['company']);
 IF p_spec->'version'='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF p_operation IS NULL OR p_expected IS NULL OR p_expected<1 OR p_expected>=9223372036854775807
 OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 5 AND 300 OR p_reason ~ '[[:cntrl:]]'
 OR appointment_system.validate_business(p_spec) IS DISTINCT FROM true THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid business settings'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF NOT appointment_system.resource_calendar_map_valid((SELECT specification FROM appointment_system.installation WHERE singleton),p_spec) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='calendar resources must remain declared';END IF;
 actor:=appointment_system.control_authorize(p_session,'service_controller',p_csrf,false);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM appointment_system.company_configuration_actions WHERE operation_id=p_operation;
 IF FOUND THEN
  IF old.actor IS DISTINCT FROM actor OR old.expected_revision IS DISTINCT FROM p_expected
   OR old.specification IS DISTINCT FROM p_spec OR old.reason IS DISTINCT FROM p_reason THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='configuration operation changed'; END IF;
  RETURN old.result;
 END IF;
 PERFORM appointment_system.control_authorize(p_session,'service_controller',p_csrf,true);
 IF (SELECT specification->'version' FROM appointment_system.booking_policies WHERE version=config.policy_version)='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF config.configuration_revision<>p_expected THEN
  RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='business settings changed'; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=config.policy_version AND specification->'version'='1'::jsonb)
 AND p_spec->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE resource_id='default' AND released_at IS NULL AND ends_at>clock_timestamp()) THEN
 RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='capacity cutover requires resolving existing default claims';END IF;
 IF p_spec->'version'='1'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.slot_claims WHERE resource_id<>'default' AND released_at IS NULL AND ends_at>clock_timestamp()) THEN
 RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='capacity downgrade requires resolving existing resource claims';END IF;
 IF p_spec->'version'='2'::jsonb AND EXISTS(SELECT 1 FROM appointment_system.slot_claims c WHERE c.resource_id<>'default' AND c.released_at IS NULL AND c.ends_at>clock_timestamp()
  AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_spec->'resources') r WHERE r->>'id'=c.resource_id)) THEN
 RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='resource with active claims cannot be removed';END IF;
 digest:=appointment_system.settings_digest(p_spec);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_spec)
 ON CONFLICT(version) DO NOTHING;
 UPDATE appointment_system.intake_settings SET policy_version=digest,configuration_revision=configuration_revision+1 WHERE singleton;
 result:=jsonb_build_object('saved',true,'revision',(config.configuration_revision+1)::text,'quote_version',digest);
 INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,
  configuration_revision,settings_digest,specification,reason,result,previous_settings_digest)
 VALUES(p_operation,actor,p_expected,config.configuration_revision+1,digest,p_spec,p_reason,result,config.policy_version);
 RETURN result;
END $$;

-- S12's private calendar map: an explicit refusal, not "invalid", while a map names format 3.
CREATE OR REPLACE FUNCTION appointment_system.resource_calendar_map_valid(p_manifest jsonb,p_business jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path TO pg_catalog,appointment_system,pg_temp AS $$
DECLARE item record; calendars jsonb:=coalesce(p_manifest->'resource_calendars','{}'::jsonb);
BEGIN
 IF jsonb_typeof(calendars) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_each(calendars))>100 THEN RETURN false;END IF;
 IF calendars='{}'::jsonb THEN RETURN true;END IF;
 IF p_business->'version'='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF p_business->'version' IS DISTINCT FROM '2'::jsonb OR p_business->>'meeting' IS DISTINCT FROM 'in_person'
  OR jsonb_typeof(p_business->'resources') IS DISTINCT FROM 'array' THEN RETURN false;END IF;
 FOR item IN SELECT * FROM jsonb_each(calendars) LOOP
  IF item.key !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR jsonb_typeof(item.value) IS DISTINCT FROM 'string'
   OR length(item.value#>>'{}') NOT BETWEEN 3 AND 254
   OR item.value#>>'{}' IS DISTINCT FROM lower(item.value#>>'{}')
   OR item.value#>>'{}' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$'
   OR item.value IS DISTINCT FROM p_manifest#>ARRAY['resource_notifications',item.key]
   OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_business->'resources') r WHERE r->>'id'=item.key)
  THEN RETURN false;END IF;
 END LOOP;
 RETURN (SELECT count(*)=count(DISTINCT value) FROM jsonb_each(calendars));
END $$;

-- Set-up: a format 3 document creates her rows; nothing goes back from format 3 (S12).
CREATE OR REPLACE FUNCTION appointment_system.configure_installation(p_manifest jsonb, p_business jsonb, p_enabled boolean) RETURNS jsonb
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE contact jsonb; labels text[]:=ARRAY[]::text[]; destination record; identifier uuid; old appointment_system.installation%ROWTYPE; digest text;
BEGIN
 IF p_business->'version'='3'::jsonb AND NOT appointment_system.has_shown_provider(p_business)
  AND appointment_system.settings_providers_valid(p_business) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='no provider active and shown'; END IF;
 IF p_enabled IS NULL OR NOT appointment_system.exact_keys(p_manifest-ARRAY['resource_notifications','schedule_management','public_contacts','resource_calendars'],ARRAY[
  'version','installation_id','project_id','label','environment','origin','aliases','database_targets',
  'owners','sender','providers','worker','surfaces'])
  OR p_manifest->'version' IS DISTINCT FROM '1'::jsonb
  OR coalesce(p_manifest->>'project_id','') !~ '^[a-z0-9][a-z0-9-]{0,79}$'
  OR coalesce(p_manifest->>'environment','') NOT IN ('development','test','production')
  OR coalesce(p_manifest->>'origin','') !~ '^https?://[a-z0-9.-]+(:[0-9]+)?$'
  OR NOT appointment_system.validate_business(p_business)
  OR NOT appointment_system.resource_calendar_map_valid(p_manifest,p_business)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation settings'; END IF;
 IF p_manifest ? 'public_contacts' THEN
  IF jsonb_typeof(p_manifest->'public_contacts') IS DISTINCT FROM 'array' OR jsonb_array_length(p_manifest->'public_contacts') NOT BETWEEN 1 AND 10 THEN
   RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid public contacts'; END IF;
  FOR contact IN SELECT value FROM jsonb_array_elements(p_manifest->'public_contacts') LOOP
   IF NOT appointment_system.exact_keys(contact,ARRAY['label','phone']) OR jsonb_typeof(contact->'label') IS DISTINCT FROM 'string'
    OR length(btrim(contact->>'label')) NOT BETWEEN 1 AND 100 OR contact->>'label' ~ '[[:cntrl:]]' OR contact->>'label'=ANY(labels)
    OR jsonb_typeof(contact->'phone') IS DISTINCT FROM 'string' OR contact->>'phone' !~ '^\+[1-9][0-9]{6,14}$' THEN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid public contacts'; END IF;
   labels:=array_append(labels,contact->>'label');
  END LOOP;
 END IF;
 IF p_manifest ? 'resource_notifications' THEN
  IF jsonb_typeof(p_manifest->'resource_notifications') IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_each(p_manifest->'resource_notifications'))>100 THEN
   RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid resource notifications'; END IF;
  FOR destination IN SELECT key,value FROM jsonb_each(p_manifest->'resource_notifications') LOOP
   IF destination.key !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR jsonb_typeof(destination.value) IS DISTINCT FROM 'string'
    OR length(destination.value#>>'{}') NOT BETWEEN 3 AND 254
    OR destination.value#>>'{}' IS DISTINCT FROM lower(destination.value#>>'{}')
    OR destination.value#>>'{}' !~ '^[^[:space:]@<>]+@[^[:space:]@<>]+\.[^[:space:]@<>]+$' THEN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid resource notifications'; END IF;
  END LOOP;
 END IF;
 IF p_manifest ? 'schedule_management' AND p_manifest->'schedule_management' NOT IN ('["agency"]'::jsonb,'["client"]'::jsonb,'["client","agency"]'::jsonb,'["agency","client"]'::jsonb) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid schedule management'; END IF;
 BEGIN identifier:=(p_manifest->>'installation_id')::uuid;
 EXCEPTION WHEN invalid_text_representation THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation identity';
 END;
 IF identifier IS NULL OR identifier::text IS DISTINCT FROM p_manifest->>'installation_id'
  OR identifier='00000000-0000-0000-0000-000000000000'::uuid
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid installation identity'; END IF;
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO old FROM appointment_system.installation WHERE singleton FOR UPDATE;
 IF FOUND AND (old.installation_id IS DISTINCT FROM identifier
  OR old.specification IS DISTINCT FROM p_manifest)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='installation identity cannot be replaced'; END IF;
 IF p_business->'version' IS DISTINCT FROM '3'::jsonb AND appointment_system.current_business()->'version'='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 INSERT INTO appointment_system.installation(installation_id,project_id,environment,specification)
 VALUES(identifier,p_manifest->>'project_id',p_manifest->>'environment',p_manifest)
 ON CONFLICT(singleton) DO NOTHING;
 digest:=appointment_system.settings_digest(p_business);
 INSERT INTO appointment_system.booking_policies(version,specification) VALUES(digest,p_business)
 ON CONFLICT(version) DO NOTHING;
 INSERT INTO appointment_system.intake_settings(policy_version,public_open,schedule_browsing_open)
 VALUES(digest,false,true) ON CONFLICT(singleton) DO NOTHING;
 -- Only the document that became current owns rows; a repeat run keeps what she saved.
 IF p_business->'version'='3'::jsonb AND (SELECT policy_version FROM appointment_system.intake_settings WHERE singleton)=digest THEN
  INSERT INTO appointment_system.provider_profiles(provider_id,updated_by)
  SELECT item->>'id','installation' FROM jsonb_array_elements(p_business->'providers') item
  ON CONFLICT(provider_id) DO NOTHING;
 END IF;
 -- Bootstrap respects a pre-existing switch and never reactivates a restored installation.
 INSERT INTO appointment_system.control_product_state
  (singleton,project,environment,origin,enabled,requested_enabled,restore_generation,generation_sequence,revision,activation_epoch,updated_at,provenance)
 VALUES(true,p_manifest->>'project_id',p_manifest->>'environment',p_manifest->>'origin',
  p_enabled,p_enabled,gen_random_uuid(),1,1,gen_random_uuid(),clock_timestamp(),'existing_service') ON CONFLICT(singleton) DO NOTHING;
 -- S16, last (migration 042).
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('installation_id',identifier,'policy_version',digest);
END $_$;

-- The public policy hands the whole saved document to a public route: format 3 must never get there.
CREATE OR REPLACE FUNCTION appointment_system.entry_public_policy() RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE spec jsonb; version text; browsing boolean;
BEGIN
 PERFORM appointment_system.control_admission(NULL);
 SELECT p.specification,p.version,s.schedule_browsing_open INTO spec,version,browsing FROM appointment_system.intake_settings s
 JOIN appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton FOR SHARE OF s;
 -- During a concurrent save the locked join can find nothing: that is not "not format 3".
 IF spec IS NULL OR spec->'version'='3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 RETURN jsonb_build_object('policy',spec,'quote_version',version,'server_now',clock_timestamp(),
  'schedule_browsing_open',browsing,'booking_verification_policy_hash',appointment_system.verification_policy(spec));
END $$;

-- Each granted entry below reads v1 or v2 fields of the saved document.
CREATE OR REPLACE FUNCTION appointment_system.api_scheduling_snapshot(p1 timestamp with time zone, p2 timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_api_scheduling_snapshot(p1, p2); END $$;

CREATE OR REPLACE FUNCTION appointment_system.available_times(p_service text, p_day date, p_questions integer DEFAULT 1) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_available_times(p_service, p_day, p_questions); END $$;

CREATE OR REPLACE FUNCTION appointment_system.reserve_configured_checkout(p_context uuid, p_request uuid, p_receipt text, p_fingerprint text, p_input jsonb, p_expected jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_reserve_configured_checkout(p_context, p_request, p_receipt, p_fingerprint, p_input, p_expected); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_cancel(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_studio_appointment_cancel(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_detail(p_session text, p_client text, p_origin text, p_claim uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_studio_appointment_detail(p_session, p_client, p_origin, p_claim); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_appointment_reschedule(p_session text, p_client text, p_origin text, p_operation uuid, p_claim uuid, p_revision integer, p_reason text, p_start timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_studio_appointment_reschedule(p_session, p_client, p_origin, p_operation, p_claim, p_revision, p_reason, p_start); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_studio_calendar_close(p_session, p_client, p_origin, p_operation, p_reason, p_start, p_end); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_list(p_session text, p_client text, p_origin text, p_day date, p_after uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']); PERFORM appointment_system.refuse_format_3(); RETURN appointment_system.entry_studio_calendar_list(p_session, p_client, p_origin, p_day, p_after); END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_time_context(p_session text, p_client text, p_origin text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE zone text;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.refuse_format_3();
 IF appointment_system.studio_calendar_actor(p_session,p_client,p_origin) IS NULL THEN
  RETURN jsonb_build_object('code','access_unavailable');END IF;
 zone:=appointment_system.current_business()->>'timezone';
 RETURN jsonb_build_object('code','ok','timezone',zone,'today',(clock_timestamp() AT TIME ZONE zone)::date)||CASE WHEN appointment_system.current_business()->'version'='2'::jsonb THEN jsonb_build_object('policy_version',2,'resources',(SELECT jsonb_agg(jsonb_build_object('id',r->>'id','name',r->>'name') ORDER BY r->>'id') FROM jsonb_array_elements(appointment_system.current_business()->'resources') r)) ELSE '{}'::jsonb END;
END $$;

CREATE OR REPLACE FUNCTION appointment_system.studio_calendar_close_resource(p_session text, p_client text, p_origin text, p_operation uuid, p_reason text, p_start timestamp with time zone, p_end timestamp with time zone, p_resource text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE actor text;spec jsonb;targets text[];target text;ids uuid[]:=ARRAY[]::uuid[];claim uuid;old appointment_system.resource_closure_actions%ROWTYPE;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['staff','company']);
 PERFORM appointment_system.refuse_format_3();
 actor:=appointment_system.studio_calendar_actor(p_session,p_client,p_origin);
 IF actor IS NULL THEN RETURN jsonb_build_object('code','access_unavailable'); END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 spec:=appointment_system.current_business();
 IF spec->'version'<>'2'::jsonb OR p_operation IS NULL OR p_resource IS NULL
 OR p_start IS NULL OR p_end IS NULL OR NOT isfinite(p_start) OR NOT isfinite(p_end)
 OR p_end<=p_start OR p_end<=clock_timestamp() OR p_end-p_start>interval '31 days'
 OR p_end>clock_timestamp()+interval '366 days' OR coalesce(length(btrim(p_reason)),0) NOT BETWEEN 2 AND 500
 OR p_reason ~ '[[:cntrl:]]' THEN RETURN jsonb_build_object('code','invalid_closure'); END IF;
 SELECT array_agg(r->>'id' ORDER BY r->>'id') INTO targets FROM jsonb_array_elements(spec->'resources') r
 WHERE p_resource='*' OR r->>'id'=p_resource;
 IF coalesce(array_length(targets,1),0)=0 THEN RETURN jsonb_build_object('code','invalid_resource'); END IF;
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

-- Enquiry admission fails closed on format 3 too (review P1-R2): the read may already tell the
-- website to hide the form (`site.enquiry: false`), so nothing here may admit an enquiry, send its
-- code or verify it. Real admission behind the `site.enquiry` switch comes in P2. The check takes no
-- lock (see refuse_format_3_enquiry); it runs after the caller's shared maintenance barrier and
-- before the request's own lock. Bodies otherwise as in 001.
CREATE OR REPLACE FUNCTION appointment_system.api_start_enquiry(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_digest text, p_cipher text, p_email_key text, p_receipt_key text, p_code_key text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE saved boolean;result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 PERFORM appointment_system.refuse_format_3_enquiry();
 PERFORM pg_advisory_xact_lock(hashtextextended('appointment-contact:'||p_id::text,0));
 saved:=EXISTS(SELECT 1 FROM appointment_system.enquiries WHERE request_id=p_id);
 IF NOT saved AND (p_receipt_key IS NULL OR p_code_key IS NULL OR p_receipt_key !~ '^[a-z0-9][a-z0-9_-]{0,31}$' OR p_code_key !~ '^[a-z0-9][a-z0-9_-]{0,31}$') THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 result:=appointment_system.start_enquiry(p_id,p_receipt,p_fingerprint,p_payload,p_digest,p_cipher,p_email_key);
 IF NOT saved AND result->>'code'='ok' THEN
  UPDATE appointment_system.enquiries SET receipt_key_id=p_receipt_key,code_digest_key_id=p_code_key WHERE request_id=p_id;
 END IF;
 RETURN result;
END $_$;

CREATE OR REPLACE FUNCTION appointment_system.api_resend_enquiry(p_id uuid, p_receipt text, p_operation uuid, p_generation integer, p_digest text, p_cipher text, p_code_key text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $_$
DECLARE previous integer;result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['web']);
 PERFORM appointment_system.refuse_format_3_enquiry();
 IF p_code_key IS NULL OR p_code_key !~ '^[a-z0-9][a-z0-9_-]{0,31}$' THEN RETURN jsonb_build_object('code','invalid_request'); END IF;
 SELECT generation INTO previous FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE;
 result:=appointment_system.resend_enquiry(p_id,p_receipt,p_operation,p_generation,p_digest,p_cipher);
 IF result->>'code'='ok' AND previous<p_generation THEN
  UPDATE appointment_system.enquiries SET code_format='v1',code_digest_format='v1',code_digest_key_id=p_code_key WHERE request_id=p_id;
 END IF;
 RETURN result;
END $_$;

CREATE OR REPLACE FUNCTION appointment_system.start_enquiry(p_id uuid, p_receipt text, p_fingerprint text, p_payload jsonb, p_digest text, p_cipher text, p_email_key text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3_enquiry(); RETURN appointment_system.entry_start_enquiry(p_id, p_receipt, p_fingerprint, p_payload, p_digest, p_cipher, p_email_key); END $$;

CREATE OR REPLACE FUNCTION appointment_system.resend_enquiry(p_id uuid, p_receipt text, p_operation uuid, p_generation integer, p_digest text, p_cipher text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3_enquiry(); RETURN appointment_system.entry_resend_enquiry(p_id, p_receipt, p_operation, p_generation, p_digest, p_cipher); END $$;

CREATE OR REPLACE FUNCTION appointment_system.verify_enquiry(p_id uuid, p_receipt text, p_generation integer, p_digest text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['web']); PERFORM appointment_system.refuse_format_3_enquiry(); RETURN appointment_system.entry_verify_enquiry(p_id, p_receipt, p_generation, p_digest); END $$;

-- Agency access by version: format 3 stays as closed as v2 on the booking address.
CREATE OR REPLACE FUNCTION appointment_system.staff_actor(p_session text, p_client text, p_origin text, p_capability text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE s appointment_system.studio_sessions%ROWTYPE;principal text;
BEGIN
 IF p_capability IS NULL OR p_capability NOT IN ('booking','enquiry') THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 IF p_origin=(appointment_system.installation_value('origin')||'/company/booking-support') THEN
  principal:=appointment_system.control_obligation_actor(p_session,p_client,p_origin);
  IF principal IS NULL THEN RETURN NULL; END IF;
  RETURN jsonb_build_object('role','client','actor',principal);
 END IF;
 SELECT * INTO s FROM appointment_system.studio_sessions WHERE digest=p_session FOR SHARE;
 IF NOT FOUND OR s.client_id IS DISTINCT FROM p_client OR s.origin IS DISTINCT FROM p_origin
  OR s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp()
  OR NOT EXISTS(SELECT 1 FROM appointment_system.studio_identities i WHERE i.role=s.role AND i.subject=s.subject) THEN RETURN NULL; END IF;
 IF s.role='agency' AND p_origin=appointment_system.installation_value('origin') AND appointment_system.current_business()->'version' IN ('2'::jsonb,'3'::jsonb) THEN RETURN NULL; END IF;
 IF s.role<>'client' AND p_capability='enquiry' THEN RETURN NULL; END IF;
 IF s.role='client' AND p_capability='booking' THEN PERFORM appointment_system.control_admission(NULL); END IF;
 RETURN jsonb_build_object('role',s.role,'actor',s.role||':'||encode(sha256(convert_to(s.subject,'UTF8')),'hex'));
END $$;

DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('stripped_text','bounded_text','no_control_characters','settings_id','language_words','switches_valid','map_address_valid',
  'cancellation_valid','direct_note_pattern','settings_provider_valid','settings_service_valid','settings_offer_valid','settings_providers_valid','has_shown_provider',
  'validate_business_v3','validate_business','refuse_format_3','refuse_format_3_enquiry','weekly_windows_valid','contact_line_valid','contact_map_valid',
  'contact_email_valid','provider_profile_valid','has_enabled_service','provider_complete','provider_timing_valid','provider_timing','settings_reason','settings_reason_valid','settings_ids',
  'settings_reason_required','refuse_settings_removals','refuse_provider_moves','refuse_booked_service_moves','refuse_new_incompleteness',
  'upcoming_bookings_of','company_save_settings','save_provider_profile','company_provider_profile') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
RESET ROLE;
