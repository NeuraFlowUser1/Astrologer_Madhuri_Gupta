-- Removal on time under format 3 (plan 3.4 §4.17, §4.18; C23; D-84; legal pack §5 rows 1-3, 6-8, 11),
-- through the engine's own privacy journal (001:1455-1665, 017:50-121): approved policy, recorded intent,
-- frozen document, exported proof, apply under the target's own locks, and the replay after a restore, so
-- a restore repeats every removal. Four policies:
--   consultation-record-v1  a format 3 booking 366 days after its consultation's end (a cancelled one
--                           too, by its consultation time): the visitor's name, mobile, email and
--                           preparation (birth details, the question, the second person) are blanked in
--                           place, with every copy of them in its jobs, messages, correction rows, Sheets
--                           rows and code rows; kept for tax: the booking and receipt numbers, the
--                           astrologer, the service, the dates, the amount, the method and every payment
--                           fact (001:1564: payment history is never removed).
--   course-interest-v1      a format 3 course interest 366 days after it was sent: the same, for its
--                           payload, jobs, messages and Sheets rows.
--   change-record-v1        one UTC day of the change record 366 days old: the staff, profile, closure,
--                           configuration, audit and correction rows of that day, and message packs
--                           replaced that day; the newest configuration row, every astrologer's newest
--                           profile row and the current pack always stay.
--   message-traces-v1       one UTC day of message traces 366 days old: delivery reports, not-sent rows,
--                           sent code SMS rows, code challenges, grants and their action rows (kept a
--                           year from the processing, DPDP Rules 2025 r.8(3) with r.6(1)(e); main's
--                           change of 24 Nov to plan §4.17's 30 days).
-- 366 days, not 365: never earlier than twelve calendar months, at most one day later.
-- The workbooks follow with no new job kind (CLAUDE.md rule 8.5): each erased record's current row is
-- rewritten by the current-record projection (026:81-102; its sequence is raised and its saved snapshot
-- dropped), and each of its history rows (one per revision, 'Appointment history' / 'Enquiry history',
-- written by its own sheet_booking / client_sheet / agency_sheet job) is rewritten at its recorded row by
-- re-opening that same job, whose saved values (sheet_rows / enquiry_sheet_rows) now hold blank personal
-- cells; the history writer re-sends saved values as they are (google_records.py:97-99,
-- contact_records.py:97-98), so no Python changes.
-- The restore barrier (latest 042:317) also revokes every phone-code grant, ends every challenge and never
-- sends a code or an in-flight message twice. recovery_due_work (latest 049:520) is re-made last, gathering
-- the session's due rows. Earlier migrations are unchanged; re-made functions keep their signature, owner,
-- grants and attributes (CREATE OR REPLACE), and each names the copy its body starts from.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- A. The four policies, beside 001:8486's three. Policies and approvals stay insert-only (001's
-- control_protect_restore_history triggers); approvals are recorded by the team's step (G1).
ALTER TABLE appointment_system.control_privacy_policies DROP CONSTRAINT control_privacy_policies_kind_check;
ALTER TABLE appointment_system.control_privacy_policies ADD CONSTRAINT control_privacy_policies_kind_check CHECK
 (kind=ANY(ARRAY['abandoned_enquiry','routine_incident','resolved_transport',
  'consultation_record','course_interest','change_record','message_traces','erasure_request']));
-- erasure-request-v1 (review (c) 3): a visitor's request to remove her details now, recorded by the owner
-- (`python -m tools.privacy request`), applied through the same journal so a restore repeats it.
ALTER TABLE appointment_system.control_privacy_policies DROP CONSTRAINT control_privacy_policies_minimum_days_check;
ALTER TABLE appointment_system.control_privacy_policies ADD CONSTRAINT control_privacy_policies_minimum_days_check CHECK
 ((kind='erasure_request' AND minimum_days=0) OR (kind<>'erasure_request' AND minimum_days BETWEEN 7 AND 3650));
INSERT INTO appointment_system.control_privacy_policies(id,kind,version,minimum_days) VALUES
 ('erasure-request-v1','erasure_request',1,0),
 ('consultation-record-v1','consultation_record',1,366),('course-interest-v1','course_interest',1,366),
 ('change-record-v1','change_record',1,366),('message-traces-v1','message_traces',1,366);

-- B. The erased state. A booking keeps its row (tax facts and every payment reference point at it); its
-- personal columns are blanked once, with the time, and can never be filled again.
ALTER TABLE appointment_system.bookings ADD COLUMN personal_erased_at timestamptz;
ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_full_name_check;
ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_full_name_check CHECK
 ((personal_erased_at IS NULL AND length(btrim(full_name)) BETWEEN 2 AND 100)
  OR (personal_erased_at IS NOT NULL AND full_name='' AND email IS NULL AND phone='' AND preparation='{}'::jsonb));
ALTER TABLE appointment_system.enquiries ADD COLUMN personal_erased_at timestamptz;
-- The digest of the values the engine itself wrote to a history row before a removal blanked them (D1, D2):
-- the writer may overwrite exactly that remote content and nothing else (google_workspace.row_matches).
ALTER TABLE appointment_system.sheet_rows ADD COLUMN erased_from text CHECK (erased_from ~ '^[a-f0-9]{64}$');
ALTER TABLE appointment_system.enquiry_sheet_rows ADD COLUMN erased_from text CHECK (erased_from ~ '^[a-f0-9]{64}$');

-- B0. Removal requests (insert-only, owner-written). The row names the record and the team's reference for
-- the request (for example 'JG-2027-0042'), never the visitor's words; it stays as the proof of the request.
CREATE TABLE appointment_system.privacy_erasure_requests(
 subject text NOT NULL CHECK (subject IN ('booking','interest')),
 target_id uuid NOT NULL PRIMARY KEY,
 reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 180 AND reason !~ '[[:cntrl:]]'),
 recorded_by text NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TRIGGER privacy_erasure_request_immutable BEFORE UPDATE OR DELETE ON appointment_system.privacy_erasure_requests
 FOR EACH ROW EXECUTE FUNCTION appointment_system.control_protect_restore_history();
-- B0b. The receipt numbers a restore skips (H): one row per astrologer and financial year per restore. Kept
-- with the tax facts (it explains the gap in the series), never removed by a policy.
CREATE TABLE appointment_system.receipt_number_gaps(
 restore_operation uuid NOT NULL,
 provider_id text NOT NULL,
 financial_year text NOT NULL CHECK (financial_year ~ '^[0-9]{2}-[0-9]{2}$'),
 from_number integer NOT NULL CHECK (from_number BETWEEN 1 AND 999999),
 to_number integer NOT NULL CHECK (to_number BETWEEN 1 AND 999999),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (restore_operation,provider_id,financial_year),
 CHECK (to_number>=from_number));
REVOKE ALL ON TABLE appointment_system.privacy_erasure_requests,appointment_system.receipt_number_gaps FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.privacy_erasure_requests,appointment_system.receipt_number_gaps TO appointment_system_backup_access;

-- B1. True only inside the owner's apply/replay for this exact target: the transaction-local marker the
-- erase functions set, and a recorded, approved, frozen and exported intent of that kind for it.
CREATE FUNCTION appointment_system.privacy_erasing(p_target uuid, p_kind text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT p_target IS NOT NULL AND current_setting('appointment_system.privacy_target',true) IS NOT DISTINCT FROM p_target::text
  AND EXISTS(SELECT 1 FROM appointment_system.control_privacy_intents i
   JOIN appointment_system.control_privacy_policies p ON p.id=i.policy_id AND p.kind IN (p_kind,'erasure_request')
   JOIN appointment_system.control_privacy_policy_approvals a ON a.policy_id=p.id
   JOIN appointment_system.control_privacy_exports e ON e.intent_id=i.id
   JOIN appointment_system.control_privacy_documents d ON d.intent_id=i.id
   WHERE i.target_id=p_target)
$$;

CREATE FUNCTION appointment_system.privacy_erased_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE old_row jsonb:=to_jsonb(OLD);new_row jsonb:=to_jsonb(NEW);personal text[];kind text;target uuid;
BEGIN
 IF TG_TABLE_NAME='bookings' THEN
  personal:=ARRAY['full_name','email','phone','preparation'];kind:='consultation_record';target:=(old_row->>'id')::uuid;
 ELSE
  personal:=ARRAY['payload'];kind:='course_interest';target:=(old_row->>'request_id')::uuid;
 END IF;
 IF OLD.personal_erased_at IS NOT NULL THEN
  IF NEW.personal_erased_at IS DISTINCT FROM OLD.personal_erased_at
   OR EXISTS(SELECT 1 FROM unnest(personal) n WHERE new_row->n IS DISTINCT FROM old_row->n) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='erased personal details cannot be restored'; END IF;
 ELSIF NEW.personal_erased_at IS NOT NULL AND NOT appointment_system.privacy_erasing(target,kind) THEN
  RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='recorded removal required'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER privacy_erased_guard BEFORE UPDATE ON appointment_system.bookings
 FOR EACH ROW EXECUTE FUNCTION appointment_system.privacy_erased_guard();
CREATE TRIGGER privacy_erased_guard BEFORE UPDATE ON appointment_system.enquiries
 FOR EACH ROW EXECUTE FUNCTION appointment_system.privacy_erased_guard();

-- B2. Pure helpers. Cells are blanked by position; a row whose last cell is its own checksum (layout 4:
-- sha256 of the other cells' JSON array, 047:265-267) gets that checksum re-made over the new cells.
CREATE FUNCTION appointment_system.privacy_row_checksum(p_values jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT encode(sha256(convert_to('['||coalesce((SELECT string_agg(v::text,',' ORDER BY n)
  FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n) WHERE n<jsonb_array_length(p_values)),'')||']','UTF8')),'hex')
$$;

-- The digest Python's serialization.fingerprint gives the same list of strings (as approve_sheet_projection, 026).
CREATE FUNCTION appointment_system.privacy_values_digest(p_values jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT encode(sha256(convert_to('['||coalesce((SELECT string_agg(v::text,',' ORDER BY n)
  FROM jsonb_array_elements(p_values) WITH ORDINALITY x(v,n)),'')||']','UTF8')),'hex')
$$;

CREATE FUNCTION appointment_system.privacy_blank_cells(p_values jsonb, p_positions integer[]) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE result jsonb:=p_values;position integer;last integer;
BEGIN
 IF p_values IS NULL OR jsonb_typeof(p_values)<>'array' THEN RETURN p_values; END IF;
 last:=jsonb_array_length(p_values)-1;
 FOREACH position IN ARRAY p_positions LOOP
  IF position<last OR (position=last AND last>=0) THEN result:=jsonb_set(result,ARRAY[position::text],'""'::jsonb); END IF;
 END LOOP;
 IF last>0 AND p_values->>last IS NOT DISTINCT FROM appointment_system.privacy_row_checksum(p_values) THEN
  result:=jsonb_set(result,ARRAY[last::text],to_jsonb(appointment_system.privacy_row_checksum(result)));
 END IF;
 RETURN result;
END $$;

-- The personal keys of a booking snapshot (booking_snapshot, latest 051:57 / 052) at the top and inside a
-- format 3 job's `booking` object; everything else in a snapshot (her name, the service, times, fee,
-- seller, payment references) is not the visitor's and stays.
CREATE FUNCTION appointment_system.privacy_strip_booking(p jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT CASE WHEN p IS NULL OR jsonb_typeof(p)<>'object' THEN p
  WHEN jsonb_typeof(p->'booking')='object'
   THEN jsonb_set(p-ARRAY['full_name','email','phone','preparation','person2'],'{booking}',
    (p->'booking')-ARRAY['full_name','email','phone','preparation','person2'])
  ELSE p-ARRAY['full_name','email','phone','preparation','person2'] END
$$;

-- A course interest's payload (045:66-101) keeps its exact key set; its personal values become ''.
CREATE FUNCTION appointment_system.privacy_blank_interest(p jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT coalesce((SELECT jsonb_object_agg(key,CASE WHEN key IN ('name','phone','email','note','message','dob','location')
   THEN '""'::jsonb ELSE value END) FROM jsonb_each(p)),'{}'::jsonb)
$$;

-- C. Re-made protections, each letting exactly the recorded removal through.
-- C1. protect_email_snapshot (latest 036:893-911): a booking's attempted email keeps its identity, except
-- that the removal may drop the rendered message and the address (a receipt copy keeps '' for 036's
-- receipt_copy_metadata_check) while nothing else of the row changes.
CREATE OR REPLACE FUNCTION appointment_system.protect_email_snapshot() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 IF appointment_system.privacy_erasing(OLD.booking_id,'consultation_record') AND NEW.message_snapshot IS NULL
  AND NEW.destination IS NOT DISTINCT FROM (CASE WHEN OLD.receipt_copy_request IS NOT NULL THEN '' END)
  AND ROW(NEW.id,NEW.booking_id,NEW.booking_revision,NEW.kind,NEW.recipient_role,NEW.event_key,NEW.send_deadline_at,
   NEW.receipt_copy_request,NEW.first_attempt_at,NEW.template_version,NEW.message_hash,NEW.state)
   IS NOT DISTINCT FROM ROW(OLD.id,OLD.booking_id,OLD.booking_revision,OLD.kind,OLD.recipient_role,OLD.event_key,OLD.send_deadline_at,
   OLD.receipt_copy_request,OLD.first_attempt_at,OLD.template_version,OLD.message_hash,OLD.state) THEN
  RETURN NEW;
 END IF;
 IF OLD.receipt_copy_request IS NOT NULL AND ROW(NEW.id,NEW.booking_id,NEW.booking_revision,NEW.kind,NEW.recipient_role,
  NEW.event_key,NEW.destination,NEW.send_deadline_at,NEW.receipt_copy_request) IS DISTINCT FROM
  ROW(OLD.id,OLD.booking_id,OLD.booking_revision,OLD.kind,OLD.recipient_role,OLD.event_key,OLD.destination,OLD.send_deadline_at,OLD.receipt_copy_request)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Accepted receipt copy identity is immutable'; END IF;
 IF appointment_system.is_email_job(OLD.kind,OLD.recipient_role) AND OLD.message_snapshot IS NOT NULL AND
   ((OLD.first_attempt_at IS NOT NULL AND NEW.first_attempt_at IS DISTINCT FROM OLD.first_attempt_at AND NOT(NEW.first_attempt_at IS NULL AND NOT OLD.prior_send_uncertain AND NOT NEW.send_uncertain AND NEW.last_error_code IN('daily_quota_exceeded','monthly_quota_exceeded','provider_rate_limited'))) OR NEW.message_snapshot IS DISTINCT FROM OLD.message_snapshot
    OR NEW.template_version IS DISTINCT FROM OLD.template_version OR NEW.message_hash IS DISTINCT FROM OLD.message_hash OR NEW.destination IS DISTINCT FROM OLD.destination
    OR NEW.booking_id IS DISTINCT FROM OLD.booking_id OR NEW.booking_revision IS DISTINCT FROM OLD.booking_revision
    OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.recipient_role IS DISTINCT FROM OLD.recipient_role
    OR NEW.event_key IS DISTINCT FROM OLD.event_key OR NEW.send_deadline_at IS DISTINCT FROM OLD.send_deadline_at) THEN
   RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Attempted email identity is immutable';
 END IF;
 RETURN NEW;
END $$;

-- C2. protect_enquiry_identity (latest 001:5101-5130; invoker rights kept): the payload of a format 3
-- course interest may change once, to its blanked form, during its recorded removal.
CREATE OR REPLACE FUNCTION appointment_system.protect_enquiry_identity() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE erasing boolean:=false;
BEGIN
 IF NEW.payload IS DISTINCT FROM OLD.payload THEN
  IF current_user='appointment_system_owner'
   AND OLD.verified_at IS NULL AND NEW.payload='{}'::jsonb AND NEW.code_digest IS NULL AND NEW.code_ciphertext IS NULL THEN
   SELECT EXISTS(SELECT 1 FROM appointment_system.control_privacy_intents i
    JOIN appointment_system.control_privacy_policies p ON p.id=i.policy_id
    JOIN appointment_system.control_privacy_policy_approvals a ON a.policy_id=p.id
    JOIN appointment_system.control_privacy_exports e ON e.intent_id=i.id
    JOIN appointment_system.control_privacy_documents d ON d.intent_id=i.id
    WHERE i.target_id=OLD.request_id AND p.kind='abandoned_enquiry') INTO erasing;
  ELSIF current_user='appointment_system_owner' AND OLD.payload->>'format'='3'
   AND NEW.payload=appointment_system.privacy_blank_interest(OLD.payload) THEN
   erasing:=appointment_system.privacy_erasing(OLD.request_id,'course_interest');
  END IF;
 END IF;
 IF NEW.request_id IS DISTINCT FROM OLD.request_id OR NEW.receipt_digest IS DISTINCT FROM OLD.receipt_digest
  OR NEW.email_key IS DISTINCT FROM OLD.email_key OR (NEW.payload IS DISTINCT FROM OLD.payload AND NOT erasing)
  OR NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint OR NEW.created_at IS DISTINCT FROM OLD.created_at
  OR NEW.receipt_expires_at IS DISTINCT FROM OLD.receipt_expires_at
  OR (OLD.verified_at IS NOT NULL AND NEW.verified_at IS DISTINCT FROM OLD.verified_at)
  OR NEW.generation<OLD.generation OR NEW.generation>OLD.generation+1
  OR (NEW.generation=OLD.generation AND NEW.code_digest IS NOT NULL AND
    (NEW.code_digest IS DISTINCT FROM OLD.code_digest OR NEW.code_ciphertext IS DISTINCT FROM OLD.code_ciphertext)) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Enquiry identity is immutable';
 END IF;
 RETURN NEW;
END $$;

-- C3. protect_enquiry_delivery (latest 001:5085-5099): during a course interest's recorded removal its
-- jobs may drop their address and sealed message and nothing else.
CREATE OR REPLACE FUNCTION appointment_system.protect_enquiry_delivery() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 IF appointment_system.privacy_erasing(OLD.request_id,'course_interest') AND NEW.destination IS NULL AND NEW.message_ciphertext IS NULL
  AND ROW(NEW.id,NEW.request_id,NEW.kind,NEW.generation,NEW.deadline_at,NEW.created_at,NEW.provider_id,NEW.first_attempt_at,
   NEW.message_digest,NEW.template_version,NEW.state)
   IS NOT DISTINCT FROM ROW(OLD.id,OLD.request_id,OLD.kind,OLD.generation,OLD.deadline_at,OLD.created_at,OLD.provider_id,OLD.first_attempt_at,
   OLD.message_digest,OLD.template_version,OLD.state) THEN
  RETURN NEW;
 END IF;
 IF NEW.id IS DISTINCT FROM OLD.id OR NEW.request_id IS DISTINCT FROM OLD.request_id
  OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.generation IS DISTINCT FROM OLD.generation
  OR NEW.deadline_at IS DISTINCT FROM OLD.deadline_at OR NEW.created_at IS DISTINCT FROM OLD.created_at
  OR (OLD.provider_id IS NOT NULL AND NEW.provider_id IS DISTINCT FROM OLD.provider_id)
  OR (OLD.message_ciphertext IS NOT NULL AND ((OLD.first_attempt_at IS NOT NULL AND NEW.first_attempt_at IS DISTINCT FROM OLD.first_attempt_at AND NOT(NEW.first_attempt_at IS NULL AND NOT OLD.prior_send_uncertain AND NOT NEW.send_uncertain AND NEW.last_error_code IN('daily_quota_exceeded','monthly_quota_exceeded','provider_rate_limited')))
   OR NEW.destination IS DISTINCT FROM OLD.destination OR NEW.message_digest IS DISTINCT FROM OLD.message_digest
   OR NEW.template_version IS DISTINCT FROM OLD.template_version
   OR (NEW.message_ciphertext IS DISTINCT FROM OLD.message_ciphertext AND NEW.message_ciphertext IS NOT NULL))) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Enquiry delivery identity is immutable'; END IF;
 IF NEW.state IN ('accepted','done','suppressed','expired','attention') THEN NEW.message_ciphertext:=NULL; END IF;
 RETURN NEW;
END $$;

-- D. The erasures. Owner-only (no grant); called by apply and replay only, after their own checks.
-- D1. One format 3 booking. Apply reaches it only when nothing is in flight (E1); a replay after a restore
-- also stops what the restored copy still had queued for it, so nothing personal is sent again.
CREATE FUNCTION appointment_system.privacy_erase_consultation(p_booking uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE b appointment_system.bookings%ROWTYPE;
BEGIN
 PERFORM set_config('appointment_system.privacy_target',p_booking::text,true);
 SELECT * INTO b FROM appointment_system.bookings WHERE id=p_booking FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM 1 FROM appointment_system.delivery_jobs WHERE booking_id=p_booking ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.message_jobs WHERE booking_id=p_booking ORDER BY id FOR UPDATE;
 IF b.personal_erased_at IS NULL THEN
  UPDATE appointment_system.bookings SET full_name='',email=NULL,phone='',preparation='{}'::jsonb,personal_erased_at=clock_timestamp()
   WHERE id=p_booking;
 END IF;
 UPDATE appointment_system.delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,last_error_code='privacy_removed'
  WHERE booking_id=p_booking AND state IN ('pending','processing','retry_wait','delivery_unknown');
 UPDATE appointment_system.delivery_jobs SET message_snapshot=NULL,destination=CASE WHEN receipt_copy_request IS NOT NULL THEN '' END,
  payload=appointment_system.privacy_strip_booking(payload)
  WHERE booking_id=p_booking AND (message_snapshot IS NOT NULL OR destination IS DISTINCT FROM (CASE WHEN receipt_copy_request IS NOT NULL THEN '' END)
   OR payload IS DISTINCT FROM appointment_system.privacy_strip_booking(payload));
 UPDATE appointment_system.sheet_rows r SET values_json=appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=18 THEN ARRAY[8,9,10,14,15,16,17] ELSE ARRAY[8,9,10] END),
  erased_from=coalesce(r.erased_from,appointment_system.privacy_values_digest(r.values_json))
  FROM appointment_system.delivery_jobs j
  WHERE j.id=r.job_id AND j.booking_id=p_booking
   AND appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=18 THEN ARRAY[8,9,10,14,15,16,17] ELSE ARRAY[8,9,10] END) IS DISTINCT FROM r.values_json;
 -- Each history row is re-written at its own row by its own job, from the saved (now blank) values.
 UPDATE appointment_system.delivery_jobs j SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL,
  last_error_code=NULL,attempts=0
  WHERE j.booking_id=p_booking AND j.kind='sheet_booking' AND EXISTS(SELECT 1 FROM appointment_system.sheet_rows r WHERE r.job_id=j.id);
 UPDATE appointment_system.sheet_current_records SET snapshot=NULL,approved_digest=NULL,sequence=sequence+1,due_at=clock_timestamp(),
  attention=false,failures=0,last_error_code=NULL
  WHERE booking_id=p_booking;
 UPDATE appointment_system.message_jobs SET state=CASE WHEN state IN ('pending','held','processing') THEN 'suppressed' ELSE state END,
  lease_token=NULL,lease_expires_at=NULL,snapshot=NULL,values_ciphertext=NULL,destination_digest=NULL
  WHERE booking_id=p_booking;
 UPDATE appointment_system.receipt_recoveries SET previous_email=NULL,previous_phone=NULL,new_email=NULL,new_phone=NULL
  WHERE request_id=b.request_id AND (previous_email IS NOT NULL OR previous_phone IS NOT NULL OR new_email IS NOT NULL OR new_phone IS NOT NULL);
 DELETE FROM appointment_system.phone_code_grants WHERE consumed_request=b.request_id
  OR (context_id=b.context_id AND consumed_request IS NULL AND expires_at<clock_timestamp());
 DELETE FROM appointment_system.phone_code_actions a USING appointment_system.phone_code_challenges c
  WHERE a.challenge_id=c.id AND c.context_id=b.context_id AND c.expires_at<clock_timestamp();
 DELETE FROM appointment_system.message_jobs m USING appointment_system.phone_code_challenges c
  WHERE m.subject='code' AND m.event_key LIKE 'challenge:'||c.id::text||':%' AND c.context_id=b.context_id AND c.expires_at<clock_timestamp()
   AND m.state NOT IN ('pending','processing');
 DELETE FROM appointment_system.phone_code_challenges WHERE context_id=b.context_id AND expires_at<clock_timestamp();
 -- The email code (booking_verification_*, off for this website) of the same context, when it has ended.
 DELETE FROM appointment_system.booking_verification_grants WHERE consumed_request=b.request_id
  OR (context_id=b.context_id AND consumed_request IS NULL AND expires_at<clock_timestamp());
 PERFORM appointment_system.privacy_remove_email_code(ARRAY(SELECT id FROM appointment_system.booking_verification_challenges
  WHERE context_id=b.context_id AND expires_at<clock_timestamp()));
 RETURN true;
END $$;

CREATE FUNCTION appointment_system.privacy_remove_email_code(p_challenges uuid[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE removed integer;
BEGIN
 DELETE FROM appointment_system.email_reservations WHERE verification_job_id IN
  (SELECT id FROM appointment_system.booking_verification_mail WHERE challenge_id=ANY(p_challenges) AND state NOT IN ('pending','processing'));
 DELETE FROM appointment_system.booking_verification_email_observations WHERE job_id IN
  (SELECT id FROM appointment_system.booking_verification_mail WHERE challenge_id=ANY(p_challenges) AND state NOT IN ('pending','processing'));
 DELETE FROM appointment_system.booking_verification_mail WHERE challenge_id=ANY(p_challenges) AND state NOT IN ('pending','processing');
 DELETE FROM appointment_system.booking_verification_challenges c WHERE c.id=ANY(p_challenges)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail m WHERE m.challenge_id=c.id);
 GET DIAGNOSTICS removed=ROW_COUNT;
 RETURN removed;
END $$;

-- D2. One format 3 course interest (enquiries keyed by request_id, 045).
CREATE FUNCTION appointment_system.privacy_erase_interest(p_request uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE e appointment_system.enquiries%ROWTYPE;
BEGIN
 PERFORM set_config('appointment_system.privacy_target',p_request::text,true);
 SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_request FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=p_request ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.message_jobs WHERE request_id=p_request ORDER BY id FOR UPDATE;
 IF e.personal_erased_at IS NULL THEN
  -- 026's dirty_current_enquiry raises the current rows' sequence for this payload change.
  UPDATE appointment_system.enquiries SET payload=appointment_system.privacy_blank_interest(payload),personal_erased_at=clock_timestamp()
   WHERE request_id=p_request;
 END IF;
 UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,last_error_code='privacy_removed'
  WHERE request_id=p_request AND state IN ('pending','processing','retry_wait','delivery_unknown');
 UPDATE appointment_system.enquiry_delivery_jobs SET destination=NULL,message_ciphertext=NULL
  WHERE request_id=p_request AND (destination IS NOT NULL OR message_ciphertext IS NOT NULL);
 UPDATE appointment_system.enquiry_sheet_rows r SET values_json=appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=15 THEN ARRAY[4,5,6,8,13,14] ELSE ARRAY[4,5,6,8] END),
  erased_from=coalesce(r.erased_from,appointment_system.privacy_values_digest(r.values_json))
  FROM appointment_system.enquiry_delivery_jobs j
  WHERE j.id=r.job_id AND j.request_id=p_request
   AND appointment_system.privacy_blank_cells(r.values_json,CASE WHEN jsonb_array_length(r.values_json)>=15 THEN ARRAY[4,5,6,8,13,14] ELSE ARRAY[4,5,6,8] END) IS DISTINCT FROM r.values_json;
 UPDATE appointment_system.enquiry_delivery_jobs j SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL,
  last_error_code=NULL,attempts=0
  WHERE j.request_id=p_request AND j.kind IN ('client_sheet','agency_sheet') AND EXISTS(SELECT 1 FROM appointment_system.enquiry_sheet_rows r WHERE r.job_id=j.id);
 UPDATE appointment_system.sheet_current_records SET snapshot=NULL,approved_digest=NULL,sequence=sequence+1,due_at=clock_timestamp(),
  attention=false,failures=0,last_error_code=NULL
  WHERE enquiry_id=p_request;
 UPDATE appointment_system.message_jobs SET state=CASE WHEN state IN ('pending','held','processing') THEN 'suppressed' ELSE state END,
  lease_token=NULL,lease_expires_at=NULL,snapshot=NULL,values_ciphertext=NULL,destination_digest=NULL
  WHERE request_id=p_request;
 RETURN true;
END $$;

-- D3. A UTC day's change record and message traces, one target per day (a per-row intent would write
-- two ledger entries per report). The target id is derived from the policy and the day; its hash covers
-- every row of the day the policy removes. Only whole days already past the cut-off are offered, so a
-- day's rows never change after its intent.
CREATE FUNCTION appointment_system.privacy_day_target(p_kind text, p_day date) RETURNS uuid
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$ SELECT md5(p_kind||':'||to_char(p_day,'YYYY-MM-DD'))::uuid $$;

CREATE FUNCTION appointment_system.privacy_change_rows(p_cutoff timestamptz)
 RETURNS TABLE(target uuid, day date, source text, key text, row_hash text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 WITH limit_day AS (SELECT (p_cutoff AT TIME ZONE 'UTC')::date AS first_kept),
 rows AS (
  SELECT (c.created_at AT TIME ZONE 'UTC')::date d,'company_configuration_actions' s,c.operation_id::text k,to_jsonb(c)::text body
   FROM appointment_system.company_configuration_actions c
   WHERE (c.created_at,c.operation_id)<>(SELECT x.created_at,x.operation_id FROM appointment_system.company_configuration_actions x ORDER BY x.created_at DESC,x.operation_id DESC LIMIT 1)
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'provider_profile_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.provider_profile_actions a
   WHERE EXISTS(SELECT 1 FROM appointment_system.provider_profile_actions n WHERE n.provider_id=a.provider_id
    AND (n.created_at,n.operation_id)>(a.created_at,a.operation_id))
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'staff_appointment_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.staff_appointment_actions a
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'resource_closure_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.resource_closure_actions a
  UNION ALL SELECT (a.at AT TIME ZONE 'UTC')::date,'studio_audit',a.id::text,to_jsonb(a)::text FROM appointment_system.studio_audit a
  UNION ALL SELECT (r.created_at AT TIME ZONE 'UTC')::date,'receipt_recoveries',r.operation_id::text,to_jsonb(r)::text
   FROM appointment_system.receipt_recoveries r
   WHERE r.expires_at IS NULL OR r.expires_at<p_cutoff OR r.redeemed_at IS NOT NULL OR r.superseded_at IS NOT NULL
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'staff_reviews',a.operation_id::text,to_jsonb(a)::text FROM appointment_system.staff_reviews a
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'staff_calendar_actions',a.operation_id::text,to_jsonb(a)::text FROM appointment_system.staff_calendar_actions a
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'company_sheet_reviews',a.operation_id::text,to_jsonb(a)::text FROM appointment_system.company_sheet_reviews a
  UNION ALL SELECT (n.loaded_at AT TIME ZONE 'UTC')::date,'message_packs',m.revision::text,to_jsonb(m)::text
   FROM appointment_system.message_packs m
   CROSS JOIN LATERAL (SELECT x.loaded_at FROM appointment_system.message_packs x WHERE x.revision>m.revision ORDER BY x.revision LIMIT 1) n
 )
 SELECT appointment_system.privacy_day_target('change-record',r.d),r.d,r.s,r.k,encode(sha256(convert_to(r.body,'UTF8')),'hex')
 FROM rows r,limit_day l WHERE r.d<l.first_kept
$$;

CREATE FUNCTION appointment_system.privacy_trace_rows(p_cutoff timestamptz)
 RETURNS TABLE(target uuid, day date, source text, key text, row_hash text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 WITH limit_day AS (SELECT (p_cutoff AT TIME ZONE 'UTC')::date AS first_kept),
 rows AS (
  SELECT (e.received_at AT TIME ZONE 'UTC')::date d,'message_delivery_events' s,e.provider_request_id||'|'||e.status k,to_jsonb(e)::text body
   FROM appointment_system.message_delivery_events e
  UNION ALL SELECT (j.created_at AT TIME ZONE 'UTC')::date,'message_jobs',j.id::text,to_jsonb(j)::text
   FROM appointment_system.message_jobs j
   WHERE j.state='not_sent' OR (j.subject='code' AND j.state IN ('sent','delivery_unknown','failed','suppressed'))
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'phone_code_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.phone_code_challenges c
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'phone_code_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.phone_code_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'phone_code_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.phone_code_actions a
  UNION ALL SELECT (c.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_challenges',c.id::text,to_jsonb(c)::text
   FROM appointment_system.booking_verification_challenges c
   WHERE NOT EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail m WHERE m.challenge_id=c.id AND m.state IN ('pending','processing'))
  UNION ALL SELECT (g.expires_at AT TIME ZONE 'UTC')::date,'booking_verification_grants',g.digest,to_jsonb(g)::text
   FROM appointment_system.booking_verification_grants g
  UNION ALL SELECT (a.created_at AT TIME ZONE 'UTC')::date,'booking_verification_actions',a.operation_id::text,to_jsonb(a)::text
   FROM appointment_system.booking_verification_actions a
  UNION ALL SELECT (i.processed_at AT TIME ZONE 'UTC')::date,'provider_inbox',i.account_id||'|'||i.environment||'|'||i.event_id,to_jsonb(i)::text
   FROM appointment_system.provider_inbox i WHERE i.provider='resend' AND i.processed_at IS NOT NULL
 )
 SELECT appointment_system.privacy_day_target('message-traces',r.d),r.d,r.s,r.k,encode(sha256(convert_to(r.body,'UTF8')),'hex')
 FROM rows r,limit_day l WHERE r.d<l.first_kept
$$;

CREATE FUNCTION appointment_system.privacy_day_hash(p_rows jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
 SELECT encode(sha256(convert_to(coalesce((SELECT string_agg((x->>'source')||':'||(x->>'key')||':'||(x->>'row_hash'),',' ORDER BY x->>'source',x->>'key')
  FROM jsonb_array_elements(p_rows) x),''),'UTF8')),'hex')
$$;

-- Removes exactly the rows privacy_change_rows / privacy_trace_rows give for that day at that cut-off
-- (the list is read whole before the first delete, so "newest row" exclusions cannot shift under it).
CREATE FUNCTION appointment_system.privacy_remove_day(p_kind text, p_target uuid, p_cutoff timestamptz) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE chosen record;removed integer:=0;changed integer;day_rows jsonb;
BEGIN
 SELECT coalesce(jsonb_agg(jsonb_build_object('source',g.source,'keys',g.keys)),'[]'::jsonb) INTO day_rows FROM
  (SELECT r.source,array_agg(r.key) keys FROM (SELECT * FROM appointment_system.privacy_change_rows(p_cutoff) WHERE p_kind='change_record'
    UNION ALL SELECT * FROM appointment_system.privacy_trace_rows(p_cutoff) WHERE p_kind='message_traces') r
   WHERE r.target=p_target GROUP BY r.source) g;
 FOR chosen IN SELECT x->>'source' source,ARRAY(SELECT jsonb_array_elements_text(x->'keys')) keys
  FROM jsonb_array_elements(day_rows) x ORDER BY x->>'source' LOOP
  CASE chosen.source
   WHEN 'company_configuration_actions' THEN DELETE FROM appointment_system.company_configuration_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_profile_actions' THEN DELETE FROM appointment_system.provider_profile_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_appointment_actions' THEN DELETE FROM appointment_system.staff_appointment_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'resource_closure_actions' THEN DELETE FROM appointment_system.resource_closure_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'studio_audit' THEN DELETE FROM appointment_system.studio_audit WHERE id::text=ANY(chosen.keys);
   WHEN 'receipt_recoveries' THEN DELETE FROM appointment_system.receipt_recoveries WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'message_packs' THEN DELETE FROM appointment_system.message_packs WHERE revision::text=ANY(chosen.keys);
   WHEN 'message_delivery_events' THEN DELETE FROM appointment_system.message_delivery_events WHERE provider_request_id||'|'||status=ANY(chosen.keys);
   WHEN 'message_jobs' THEN DELETE FROM appointment_system.message_jobs WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_challenges' THEN DELETE FROM appointment_system.phone_code_challenges WHERE id::text=ANY(chosen.keys);
   WHEN 'phone_code_grants' THEN DELETE FROM appointment_system.phone_code_grants WHERE digest=ANY(chosen.keys);
   WHEN 'phone_code_actions' THEN DELETE FROM appointment_system.phone_code_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_reviews' THEN DELETE FROM appointment_system.staff_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'staff_calendar_actions' THEN DELETE FROM appointment_system.staff_calendar_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'company_sheet_reviews' THEN DELETE FROM appointment_system.company_sheet_reviews WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'booking_verification_challenges' THEN PERFORM appointment_system.privacy_remove_email_code(chosen.keys::uuid[]);
   WHEN 'booking_verification_grants' THEN DELETE FROM appointment_system.booking_verification_grants WHERE digest=ANY(chosen.keys);
   WHEN 'booking_verification_actions' THEN DELETE FROM appointment_system.booking_verification_actions WHERE operation_id::text=ANY(chosen.keys);
   WHEN 'provider_inbox' THEN DELETE FROM appointment_system.provider_inbox WHERE provider='resend' AND processed_at IS NOT NULL
    AND account_id||'|'||environment||'|'||event_id=ANY(chosen.keys);
  END CASE;
  GET DIAGNOSTICS changed=ROW_COUNT;removed:=removed+changed;
 END LOOP;
 RETURN removed;
END $$;

-- E. The journal's three entries for the new kinds (bodies of 001:1529-1569, 001:1455-1506, 017:50-121;
-- the existing kinds' arms are unchanged, word for word).
-- E1. The candidates. A booking is offered 366 days after its consultation ended, once confirmed,
-- cancelled or expired, with nothing in flight (no job being sent, no message pending, no Sheets lease,
-- no open payment case, no open correction); held or payment_review bookings wait. An email still held
-- for a Meet link that never came (pending at 'infinity', 053) and held messages do not hold the removal
-- back: the erase stops them for good. Its hash is the
-- whole row, so any later change cancels the removal (eligibility_changed) and it is offered again.
CREATE OR REPLACE FUNCTION appointment_system.control_privacy_candidates(p_policy text, p_limit integer DEFAULT 100, p_after uuid DEFAULT NULL::uuid, p_exact uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    SET "TimeZone" TO 'UTC'
    AS $$
DECLARE policy appointment_system.control_privacy_policies%ROWTYPE;records jsonb;cutoff timestamptz;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_policy IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid retention inspection'; END IF;
 SELECT * INTO policy FROM appointment_system.control_privacy_policies WHERE id=p_policy;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown retention policy'; END IF;
 cutoff:=clock_timestamp()-make_interval(days=>policy.minimum_days);
 IF policy.kind='routine_incident' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT id,encode(sha256(convert_to(to_jsonb(i)::text,'UTF8')),'hex') AS target_hash
    FROM appointment_system.operational_incidents i WHERE last_seen_at<clock_timestamp()-make_interval(days=>policy.minimum_days)
      AND (p_after IS NULL OR id>p_after) AND (p_exact IS NULL OR id=p_exact) ORDER BY id LIMIT p_limit) x;
 ELSIF policy.kind='abandoned_enquiry' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT e.request_id AS id,encode(sha256(convert_to(e.payload::text,'UTF8')),'hex') AS target_hash
    FROM appointment_system.enquiries e WHERE e.verified_at IS NULL AND e.payload<>'{}'::jsonb
     AND e.created_at<clock_timestamp()-make_interval(days=>policy.minimum_days)
     AND e.receipt_expires_at<=clock_timestamp() AND e.code_expires_at<=clock_timestamp()
     AND (p_after IS NULL OR e.request_id>p_after) AND (p_exact IS NULL OR e.request_id=p_exact)
     AND NOT EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs j WHERE j.request_id=e.request_id
       AND (j.kind<>'verification' OR j.state NOT IN('completed','suppressed')
        OR j.send_uncertain OR j.prior_send_uncertain OR j.deadline_at>clock_timestamp()
        OR j.lease_expires_at>clock_timestamp())) ORDER BY e.request_id LIMIT p_limit) x;
 ELSIF policy.kind='resolved_transport' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT e.id,encode(sha256(convert_to(to_jsonb(e)::text,'UTF8')),'hex') AS target_hash
    FROM appointment_system.transport_attempt_events e WHERE e.occurred_at<clock_timestamp()-make_interval(days=>policy.minimum_days)
     AND appointment_system.transport_job_resolved(e.job_kind,e.job_id)
     AND (p_after IS NULL OR e.id>p_after) AND (p_exact IS NULL OR e.id=p_exact) ORDER BY e.id LIMIT p_limit) x;
 ELSIF policy.kind='consultation_record' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT b.id,encode(sha256(convert_to(to_jsonb(b)::text,'UTF8')),'hex') AS target_hash
    FROM appointment_system.bookings b
    WHERE b.service_snapshot->'settings_version'='3'::jsonb AND b.personal_erased_at IS NULL
     AND b.state IN ('confirmed','cancelled','expired') AND b.ends_at<cutoff
     AND (p_after IS NULL OR b.id>p_after) AND (p_exact IS NULL OR b.id=p_exact)
     AND NOT EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j WHERE j.booking_id=b.id
      AND ((j.state IN ('pending','processing','retry_wait','delivery_unknown') AND j.next_attempt_at IS DISTINCT FROM 'infinity'::timestamptz)
       OR j.lease_expires_at>clock_timestamp()))
     AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs m WHERE m.booking_id=b.id
      AND (m.state IN ('pending','processing') OR m.lease_expires_at>clock_timestamp()))
     AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_records s WHERE s.booking_id=b.id AND s.lease_until>clock_timestamp())
     AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_cases c WHERE c.booking_id=b.id AND c.resolved_at IS NULL)
     AND NOT EXISTS(SELECT 1 FROM appointment_system.receipt_recoveries r WHERE r.request_id=b.request_id
      AND r.redeemed_at IS NULL AND r.superseded_at IS NULL AND r.expires_at>clock_timestamp())
    ORDER BY b.id LIMIT p_limit) x;
 ELSIF policy.kind='course_interest' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT e.request_id AS id,encode(sha256(convert_to(to_jsonb(e)::text,'UTF8')),'hex') AS target_hash
    FROM appointment_system.enquiries e
    WHERE e.payload->>'format'='3' AND e.personal_erased_at IS NULL AND e.created_at<cutoff
     AND (p_after IS NULL OR e.request_id>p_after) AND (p_exact IS NULL OR e.request_id=p_exact)
     AND NOT EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs j WHERE j.request_id=e.request_id
      AND (j.state IN ('pending','processing','retry_wait','delivery_unknown') OR j.lease_expires_at>clock_timestamp()))
     AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs m WHERE m.request_id=e.request_id
      AND (m.state IN ('pending','processing') OR m.lease_expires_at>clock_timestamp()))
     AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_records s WHERE s.enquiry_id=e.request_id AND s.lease_until>clock_timestamp())
    ORDER BY e.request_id LIMIT p_limit) x;
 ELSIF policy.kind='erasure_request' THEN
  -- A request is offered at once when its record has ended (a booking cancelled, expired or past its
  -- consultation; an interest always) and nothing is in flight; the hash covers the request and the record.
  SELECT coalesce(jsonb_agg(x ORDER BY x.id),'[]'::jsonb) INTO records FROM
   (SELECT q.target_id AS id,encode(sha256(convert_to(to_jsonb(q)::text||coalesce(to_jsonb(b)::text,to_jsonb(e)::text),'UTF8')),'hex') AS target_hash
    FROM appointment_system.privacy_erasure_requests q
    LEFT JOIN appointment_system.bookings b ON q.subject='booking' AND b.id=q.target_id
    LEFT JOIN appointment_system.enquiries e ON q.subject='interest' AND e.request_id=q.target_id
    WHERE (p_after IS NULL OR q.target_id>p_after) AND (p_exact IS NULL OR q.target_id=p_exact)
     AND ((q.subject='booking' AND b.id IS NOT NULL AND b.personal_erased_at IS NULL
       AND (b.state IN ('cancelled','expired') OR (b.state='confirmed' AND b.ends_at<clock_timestamp()))
       AND NOT EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j WHERE j.booking_id=b.id
        AND ((j.state IN ('pending','processing','retry_wait','delivery_unknown') AND j.next_attempt_at IS DISTINCT FROM 'infinity'::timestamptz)
         OR j.lease_expires_at>clock_timestamp()))
       AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs m WHERE m.booking_id=b.id AND m.state='processing')
       AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_records s WHERE s.booking_id=b.id AND s.lease_until>clock_timestamp())
       AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_cases c WHERE c.booking_id=b.id AND c.resolved_at IS NULL))
      OR (q.subject='interest' AND e.request_id IS NOT NULL AND e.personal_erased_at IS NULL
       AND NOT EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs j WHERE j.request_id=e.request_id AND j.state='processing')
       AND NOT EXISTS(SELECT 1 FROM appointment_system.message_jobs m WHERE m.request_id=e.request_id AND m.state='processing')
       AND NOT EXISTS(SELECT 1 FROM appointment_system.sheet_current_records s WHERE s.enquiry_id=e.request_id AND s.lease_until>clock_timestamp())))
    ORDER BY q.target_id LIMIT p_limit) x;
 ELSIF policy.kind IN ('change_record','message_traces') THEN
  SELECT coalesce(jsonb_agg(jsonb_build_object('id',g.target,'target_hash',g.target_hash) ORDER BY g.target),'[]'::jsonb) INTO records FROM
   (SELECT r.target,appointment_system.privacy_day_hash(jsonb_agg(jsonb_build_object('source',r.source,'key',r.key,'row_hash',r.row_hash))) target_hash
    FROM (SELECT * FROM appointment_system.privacy_change_rows(cutoff) WHERE policy.kind='change_record'
     UNION ALL SELECT * FROM appointment_system.privacy_trace_rows(cutoff) WHERE policy.kind='message_traces') r
    WHERE (p_after IS NULL OR r.target>p_after) AND (p_exact IS NULL OR r.target=p_exact)
    GROUP BY r.target ORDER BY r.target LIMIT p_limit) g;
 ELSE
  -- Payment/provider/audit history is never a resolved transport log.
  records:='[]'::jsonb;
 END IF;
 RETURN jsonb_build_object('project',appointment_system.installation_value('project_id'),'environment',appointment_system.installation_value('environment'),'policy_id',policy.id,'version',policy.version,
  'approved',EXISTS(SELECT 1 FROM appointment_system.control_privacy_policy_approvals WHERE policy_id=policy.id),'targets',records);
END $$;

-- E2. Apply: under the target's own locks the candidate is re-read with p_exact; the same hash erases,
-- anything else is recorded as cancelled (eligibility_changed) and offered again later.
CREATE OR REPLACE FUNCTION appointment_system.control_privacy_apply(p_operation uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    SET "TimeZone" TO 'UTC'
    AS $$
DECLARE intent appointment_system.control_privacy_intents%ROWTYPE;completed appointment_system.control_privacy_completions%ROWTYPE;
 policy appointment_system.control_privacy_policies%ROWTYPE;target record;eligible boolean:=false;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_operation IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid retention operation'; END IF;
 PERFORM pg_advisory_xact_lock(83125,4);
 SELECT * INTO intent FROM appointment_system.control_privacy_intents WHERE id=p_operation;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_exports WHERE intent_id=p_operation) THEN
  RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='independent retention intent required'; END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_documents WHERE intent_id=p_operation) THEN RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='frozen independent document required'; END IF;
 SELECT * INTO completed FROM appointment_system.control_privacy_completions WHERE intent_id=p_operation;
 IF FOUND THEN RETURN to_jsonb(completed)||jsonb_build_object('replayed',true); END IF;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_policy_approvals WHERE policy_id=intent.policy_id) THEN
  RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='owner retention approval required'; END IF;
 SELECT * INTO policy FROM appointment_system.control_privacy_policies WHERE id=intent.policy_id;
 IF policy.kind='routine_incident' THEN
  SELECT * INTO target FROM appointment_system.operational_incidents WHERE id=intent.target_id FOR UPDATE;
  eligible:=FOUND AND target.last_seen_at<clock_timestamp()-make_interval(days=>policy.minimum_days)
    AND encode(sha256(convert_to(to_jsonb(target)::text,'UTF8')),'hex')=intent.target_hash;
  IF eligible THEN DELETE FROM appointment_system.operational_incidents WHERE id=intent.target_id; END IF;
 ELSIF policy.kind='abandoned_enquiry' THEN
  SELECT * INTO target FROM appointment_system.enquiries WHERE request_id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   PERFORM 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
   eligible:=EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.control_privacy_candidates(intent.policy_id,1,NULL,intent.target_id)->'targets') x
    WHERE x->>'target_hash'=intent.target_hash);
   IF eligible THEN
    UPDATE appointment_system.enquiries SET payload='{}'::jsonb,code_digest=NULL,code_ciphertext=NULL WHERE request_id=intent.target_id;
    -- Terminalization clears frozen ciphertext through the existing invariant;
    -- only then is expired addressing erased. Identity/evidence hashes remain.
    UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,message_ciphertext=NULL WHERE request_id=intent.target_id;
    UPDATE appointment_system.enquiry_delivery_jobs SET destination=NULL WHERE request_id=intent.target_id;
   END IF;
  END IF;
 ELSIF policy.kind='resolved_transport' THEN
  SELECT * INTO target FROM appointment_system.transport_attempt_events WHERE id=intent.target_id;
  IF FOUND AND appointment_system.transport_job_resolved(target.job_kind,target.job_id,true) THEN
   SELECT * INTO target FROM appointment_system.transport_attempt_events WHERE id=intent.target_id FOR UPDATE;
   eligible:=FOUND AND target.occurred_at<clock_timestamp()-make_interval(days=>policy.minimum_days)
    AND encode(sha256(convert_to(to_jsonb(target)::text,'UTF8')),'hex')=intent.target_hash;
   IF eligible THEN DELETE FROM appointment_system.transport_attempt_events WHERE id=intent.target_id; END IF;
  END IF;
 ELSIF policy.kind='consultation_record' THEN
  SELECT * INTO target FROM appointment_system.bookings WHERE id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   PERFORM 1 FROM appointment_system.delivery_jobs WHERE booking_id=intent.target_id ORDER BY id FOR UPDATE;
   PERFORM 1 FROM appointment_system.message_jobs WHERE booking_id=intent.target_id ORDER BY id FOR UPDATE;
   eligible:=EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.control_privacy_candidates(intent.policy_id,1,NULL,intent.target_id)->'targets') x
    WHERE x->>'target_hash'=intent.target_hash);
   IF eligible THEN PERFORM appointment_system.privacy_erase_consultation(intent.target_id); END IF;
  END IF;
 ELSIF policy.kind='course_interest' THEN
  SELECT * INTO target FROM appointment_system.enquiries WHERE request_id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   PERFORM 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
   PERFORM 1 FROM appointment_system.message_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
   eligible:=EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.control_privacy_candidates(intent.policy_id,1,NULL,intent.target_id)->'targets') x
    WHERE x->>'target_hash'=intent.target_hash);
   IF eligible THEN PERFORM appointment_system.privacy_erase_interest(intent.target_id); END IF;
  END IF;
 ELSIF policy.kind='erasure_request' THEN
  SELECT * INTO target FROM appointment_system.privacy_erasure_requests WHERE target_id=intent.target_id;
  IF FOUND AND target.subject='booking' THEN
   PERFORM 1 FROM appointment_system.bookings WHERE id=intent.target_id FOR UPDATE;
   PERFORM 1 FROM appointment_system.delivery_jobs WHERE booking_id=intent.target_id ORDER BY id FOR UPDATE;
   PERFORM 1 FROM appointment_system.message_jobs WHERE booking_id=intent.target_id ORDER BY id FOR UPDATE;
  ELSIF FOUND THEN
   PERFORM 1 FROM appointment_system.enquiries WHERE request_id=intent.target_id FOR UPDATE;
   PERFORM 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
   PERFORM 1 FROM appointment_system.message_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
  END IF;
  eligible:=target.target_id IS NOT NULL AND EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.control_privacy_candidates(intent.policy_id,1,NULL,intent.target_id)->'targets') x
   WHERE x->>'target_hash'=intent.target_hash);
  IF eligible AND target.subject='booking' THEN PERFORM appointment_system.privacy_erase_consultation(intent.target_id);
  ELSIF eligible THEN PERFORM appointment_system.privacy_erase_interest(intent.target_id); END IF;
 ELSIF policy.kind IN ('change_record','message_traces') THEN
  eligible:=EXISTS(SELECT 1 FROM jsonb_array_elements(appointment_system.control_privacy_candidates(intent.policy_id,1,NULL,intent.target_id)->'targets') x
   WHERE x->>'target_hash'=intent.target_hash);
  IF eligible THEN PERFORM appointment_system.privacy_remove_day(policy.kind,intent.target_id,clock_timestamp()-make_interval(days=>policy.minimum_days)); END IF;
 END IF;
 INSERT INTO appointment_system.control_privacy_completions(intent_id,outcome,reason)
 VALUES(p_operation,CASE WHEN eligible THEN 'applied' ELSE 'cancelled' END,CASE WHEN eligible THEN 'content_erased' ELSE 'eligibility_changed' END) RETURNING * INTO completed;
 RETURN to_jsonb(completed)||jsonb_build_object('replayed',false);
END $$;

-- E3. The replay on an isolated restored generation (017:50-121 plus the new arms). The restored copy is
-- older than the removal, so the record is erased again; a booking or interest that is newer than the
-- intent's own cut-off, or a booking whose consultation moved past it, asks for a privacy review instead.
CREATE OR REPLACE FUNCTION appointment_system.control_privacy_replay_apply(p_restore uuid, p_operation uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    SET "TimeZone" TO 'UTC'
    AS $$
DECLARE intent appointment_system.control_privacy_intents%ROWTYPE;completed appointment_system.control_privacy_completions%ROWTYPE;
 policy appointment_system.control_privacy_policies%ROWTYPE;document jsonb;current_state jsonb;restore_state jsonb;
 target record;intent_time timestamptz;cutoff timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 IF p_restore IS NULL OR p_operation IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid privacy recovery operation'; END IF;
 PERFORM pg_advisory_xact_lock(83124,4);
 PERFORM pg_advisory_xact_lock(83125,4);
 SELECT appointment_system.control_snapshot() INTO current_state;
 SELECT result_snapshot INTO restore_state FROM appointment_system.control_restore_operations WHERE id=p_restore;
 IF restore_state IS NULL OR current_state IS DISTINCT FROM restore_state OR current_state->'enabled'<>'false'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0503',MESSAGE='isolated restored generation required'; END IF;
 SELECT * INTO intent FROM appointment_system.control_privacy_intents WHERE id=p_operation;
 SELECT body INTO document FROM appointment_system.control_privacy_documents WHERE intent_id=p_operation;
 IF intent.id IS NULL OR document IS NULL OR NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_exports WHERE intent_id=p_operation) THEN
  RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='verified independent privacy intent required'; END IF;
 SELECT * INTO completed FROM appointment_system.control_privacy_completions WHERE intent_id=p_operation;
 IF FOUND THEN
  IF completed.outcome<>'applied' THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='privacy recovery outcome changed'; END IF;
  RETURN to_jsonb(completed)||jsonb_build_object('replayed',true);
 END IF;
 SELECT * INTO policy FROM appointment_system.control_privacy_policies WHERE id=intent.policy_id;
 IF NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_policy_approvals WHERE policy_id=intent.policy_id)
  OR document->>'operation_id' IS DISTINCT FROM intent.id::text OR document->>'policy_id' IS DISTINCT FROM intent.policy_id
  OR document->>'target_id' IS DISTINCT FROM intent.target_id::text OR document->>'target_hash' IS DISTINCT FROM intent.target_hash
  OR document->>'policy_version' IS DISTINCT FROM policy.version::text OR document->>'minimum_days' IS DISTINCT FROM policy.minimum_days::text
  OR document->>'intent_created_at' IS NULL THEN RAISE EXCEPTION USING ERRCODE='P0403',MESSAGE='privacy recovery authorization changed'; END IF;
 intent_time:=(document->>'intent_created_at')::timestamptz;
 IF intent_time>clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='future privacy intent rejected'; END IF;
 cutoff:=intent_time-make_interval(days=>policy.minimum_days);
 IF policy.kind='routine_incident' THEN
  SELECT * INTO target FROM appointment_system.operational_incidents WHERE id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   IF target.last_seen_at>=cutoff THEN RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='newer activity requires privacy review'; END IF;
   DELETE FROM appointment_system.operational_incidents WHERE id=intent.target_id;
  END IF;
 ELSIF policy.kind='abandoned_enquiry' THEN
  SELECT * INTO target FROM appointment_system.enquiries WHERE request_id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   PERFORM 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=intent.target_id ORDER BY id FOR UPDATE;
   IF target.verified_at IS NOT NULL OR target.created_at>=cutoff OR target.receipt_expires_at>intent_time OR target.code_expires_at>intent_time
    OR EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE request_id=intent.target_id AND (kind<>'verification' OR deadline_at>intent_time OR lease_expires_at>intent_time)) THEN
    RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='newer enquiry activity requires privacy review'; END IF;
   UPDATE appointment_system.enquiries SET payload='{}'::jsonb,code_digest=NULL,code_ciphertext=NULL WHERE request_id=intent.target_id;
   UPDATE appointment_system.enquiry_delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,message_ciphertext=NULL WHERE request_id=intent.target_id;
   UPDATE appointment_system.enquiry_delivery_jobs SET destination=NULL WHERE request_id=intent.target_id;
  END IF;
 ELSIF policy.kind='resolved_transport' THEN
  SELECT * INTO target FROM appointment_system.transport_attempt_events WHERE id=intent.target_id;
  IF FOUND THEN
   IF NOT appointment_system.transport_job_resolved(target.job_kind,target.job_id,true) THEN
    RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='unresolved transport requires privacy review'; END IF;
   SELECT * INTO target FROM appointment_system.transport_attempt_events WHERE id=intent.target_id FOR UPDATE;
   IF FOUND THEN
    IF target.occurred_at>=cutoff OR encode(sha256(convert_to(to_jsonb(target)::text,'UTF8')),'hex') IS DISTINCT FROM intent.target_hash THEN
     RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='newer transport activity requires privacy review'; END IF;
    DELETE FROM appointment_system.transport_attempt_events WHERE id=intent.target_id;
   END IF;
  END IF;
 ELSIF policy.kind='consultation_record' THEN
  SELECT * INTO target FROM appointment_system.bookings WHERE id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   IF target.service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb OR target.ends_at>=cutoff THEN
    RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='newer booking activity requires privacy review'; END IF;
   PERFORM appointment_system.privacy_erase_consultation(intent.target_id);
  END IF;
 ELSIF policy.kind='course_interest' THEN
  SELECT * INTO target FROM appointment_system.enquiries WHERE request_id=intent.target_id FOR UPDATE;
  IF FOUND THEN
   IF (target.payload->>'format' IS DISTINCT FROM '3' AND target.personal_erased_at IS NULL) OR target.created_at>=cutoff THEN
    RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='newer enquiry activity requires privacy review'; END IF;
   PERFORM appointment_system.privacy_erase_interest(intent.target_id);
  END IF;
 ELSIF policy.kind='erasure_request' THEN
  IF EXISTS(SELECT 1 FROM appointment_system.bookings WHERE id=intent.target_id) THEN
   PERFORM appointment_system.privacy_erase_consultation(intent.target_id);
  ELSIF EXISTS(SELECT 1 FROM appointment_system.enquiries WHERE request_id=intent.target_id) THEN
   PERFORM appointment_system.privacy_erase_interest(intent.target_id);
  END IF;
 ELSIF policy.kind IN ('change_record','message_traces') THEN
  PERFORM appointment_system.privacy_remove_day(policy.kind,intent.target_id,cutoff);
 ELSE RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unsupported privacy recovery policy';
 END IF;
 INSERT INTO appointment_system.control_privacy_completions(intent_id,outcome,reason) VALUES(p_operation,'applied','content_erased') RETURNING * INTO completed;
 RETURN to_jsonb(completed)||jsonb_build_object('replayed',false);
END $$;

-- E4. entry_claim_enquiry_delivery, re-made a second time this session (latest 053:1895, S2's; review (c) 1):
-- 053 marks a job past its deadline needs_review and closes a job that already has its row as completed, so
-- the re-opened history jobs of an erased interest (D2) would never be written. For exactly those jobs both
-- rules are skipped; everything else is 053's body word for word.
CREATE OR REPLACE FUNCTION appointment_system.entry_claim_enquiry_delivery(p_lane text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE candidate record;e appointment_system.enquiries%ROWTYPE;j appointment_system.enquiry_delivery_jobs%ROWTYPE;rewrite boolean;
BEGIN
 IF p_lane IS NULL OR p_lane NOT IN ('email','google','verification','notification','client_sheet','agency_sheet') THEN RETURN NULL; END IF;
 FOR candidate IN SELECT id,request_id FROM appointment_system.enquiry_delivery_jobs
  WHERE ((p_lane='google' AND kind IN ('client_sheet','agency_sheet')) OR (p_lane='email' AND kind NOT IN ('client_sheet','agency_sheet')) OR (p_lane='verification' AND kind='verification') OR (p_lane='notification' AND kind NOT IN ('client_sheet','agency_sheet','verification')) OR kind=p_lane)
   AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
   AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) ORDER BY (kind='verification') DESC,next_attempt_at,id LIMIT 20 LOOP
  SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=candidate.request_id FOR SHARE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id=candidate.id
    AND state IN ('pending','retry_wait','delivery_unknown','processing') AND next_attempt_at<=clock_timestamp()
    AND (lease_expires_at IS NULL OR lease_expires_at<=clock_timestamp()) FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN CONTINUE; END IF;
  -- 055: an erased interest's re-opened Sheets job rewrites its saved (blank) row: no deadline, no shortcut.
  rewrite:=j.kind IN ('client_sheet','agency_sheet') AND e.personal_erased_at IS NOT NULL;
  IF NOT appointment_system.contact_job_eligible(e,j) OR (NOT rewrite AND j.deadline_at<=clock_timestamp() AND (j.kind NOT IN('acknowledgement','practice_notice','teacher_notice') OR j.send_uncertain OR coalesce(j.last_error_code,'') NOT IN('daily_quota_exceeded','monthly_quota_exceeded','provider_rate_limited'))) THEN
   UPDATE appointment_system.enquiry_delivery_jobs SET state=CASE WHEN kind='verification' THEN 'suppressed' ELSE 'needs_review' END,
    last_error_code='contact_deadline_or_state',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;
   CONTINUE;
  END IF;
  IF j.provider_id IS NOT NULL AND NOT rewrite THEN
   UPDATE appointment_system.enquiry_delivery_jobs SET state=CASE WHEN kind IN ('client_sheet','agency_sheet') THEN 'completed' ELSE 'completed' END,
    lease_token=NULL,lease_expires_at=NULL WHERE id=j.id; CONTINUE;
  END IF;
  IF j.attempts>=20 THEN UPDATE appointment_system.enquiry_delivery_jobs SET state='needs_review',last_error_code='job_attempt_limit',lease_token=NULL,lease_expires_at=NULL WHERE id=j.id;CONTINUE; END IF;
  UPDATE appointment_system.enquiry_delivery_jobs SET state='processing',lease_token=gen_random_uuid(),
   lease_expires_at=clock_timestamp()+interval '90 seconds',attempts=attempts+1,
   destination=coalesce(destination,CASE WHEN kind='practice_notice' THEN appointment_system.installation_value('owners.client_email')
    WHEN kind NOT IN ('client_sheet','agency_sheet') THEN e.payload->>'email' ELSE NULL END) WHERE id=j.id RETURNING * INTO j;
  RETURN to_jsonb(j)||jsonb_build_object('payload',CASE WHEN e.payload->>'format'='3' AND j.kind IN ('acknowledgement','teacher_notice')
    THEN appointment_system.message_interest_email_payload(e.request_id,j.kind) ELSE e.payload END,'verified_at',e.verified_at,
    'render_version',CASE WHEN j.first_attempt_at IS NULL AND j.message_ciphertext IS NULL THEN CASE WHEN coalesce((appointment_system.control_snapshot()->>'enabled')::boolean,false) THEN 2 ELSE 3 END ELSE j.template_version END,
    'observed_product_revision',(appointment_system.control_snapshot()->>'revision')::bigint,
    'observed_product_generation',appointment_system.control_snapshot()->>'generation',
    'code_format',e.code_format,'code_ciphertext',CASE WHEN j.kind='verification' THEN e.code_ciphertext END,'code_expires_at',e.code_expires_at);
 END LOOP;
 RETURN NULL;
END $function$;

-- E5. entry_mapped_google_row (latest 001:3248-3265): a blanked history row also carries `replaces`, the
-- digest of the values written there before the removal; every other row's answer is unchanged.
CREATE OR REPLACE FUNCTION appointment_system.entry_mapped_google_row(p_role text, p_job uuid, p_kind text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE result jsonb;
BEGIN
 IF p_role NOT IN ('client','agency') OR p_role IS NULL THEN RETURN NULL; END IF;
 IF p_kind='booking' THEN
  SELECT to_jsonb(v)||jsonb_build_object('row',r.row_number,'values',r.values_json,'action','mapped')
    ||CASE WHEN r.erased_from IS NOT NULL THEN jsonb_build_object('replaces',r.erased_from) ELSE '{}'::jsonb END INTO result
   FROM appointment_system.sheet_rows r JOIN appointment_system.google_workbook_volumes v USING(role,volume_number)
   WHERE r.role=p_role AND r.job_id=p_job AND v.state IN ('ready','retired');
 ELSIF p_kind='enquiry' THEN
  SELECT to_jsonb(v)||jsonb_build_object('row',r.row_number,'values',r.values_json,'action','mapped')
    ||CASE WHEN r.erased_from IS NOT NULL THEN jsonb_build_object('replaces',r.erased_from) ELSE '{}'::jsonb END INTO result
   FROM appointment_system.enquiry_sheet_rows r JOIN appointment_system.google_workbook_volumes v USING(role,volume_number)
   WHERE r.role=p_role AND r.job_id=p_job AND v.state IN ('ready','retired');
 END IF;
 RETURN result;
END $$;

-- F. When removals are due (maintenance only): the earliest time each approved new policy next has work.
-- Not a row of recovery_due_work: the serving worker cannot run the journal (maintenance login, the
-- Drive ledger), so a due row there would keep the free database awake and raise attention for nothing
-- (D-118, 001:5300-5306); the daily maintenance pass reads this instead.
CREATE FUNCTION appointment_system.privacy_due() RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    SET "TimeZone" TO 'UTC'
    AS $$
DECLARE result jsonb;
BEGIN
 PERFORM appointment_system.require_registered_caller(ARRAY['maintenance']);
 SELECT jsonb_object_agg(p.id,jsonb_build_object('approved',EXISTS(SELECT 1 FROM appointment_system.control_privacy_policy_approvals a WHERE a.policy_id=p.id),
  'due_at',CASE p.kind
   WHEN 'consultation_record' THEN (SELECT min(b.ends_at)+make_interval(days=>p.minimum_days) FROM appointment_system.bookings b
    WHERE b.service_snapshot->'settings_version'='3'::jsonb AND b.personal_erased_at IS NULL AND b.state IN ('confirmed','cancelled','expired'))
   WHEN 'course_interest' THEN (SELECT min(e.created_at)+make_interval(days=>p.minimum_days) FROM appointment_system.enquiries e
    WHERE e.payload->>'format'='3' AND e.personal_erased_at IS NULL)
   WHEN 'change_record' THEN (SELECT (min(r.day)+1)::timestamp AT TIME ZONE 'UTC'+make_interval(days=>p.minimum_days)
    FROM appointment_system.privacy_change_rows('infinity'::timestamptz) r)
   WHEN 'message_traces' THEN (SELECT (min(r.day)+1)::timestamp AT TIME ZONE 'UTC'+make_interval(days=>p.minimum_days)
    FROM appointment_system.privacy_trace_rows('infinity'::timestamptz) r)
   WHEN 'erasure_request' THEN (SELECT min(q.recorded_at) FROM appointment_system.privacy_erasure_requests q
    LEFT JOIN appointment_system.bookings b ON b.id=q.target_id LEFT JOIN appointment_system.enquiries e ON e.request_id=q.target_id
    WHERE coalesce(b.personal_erased_at,e.personal_erased_at) IS NULL)
  END)) INTO result
 FROM appointment_system.control_privacy_policies p WHERE p.kind IN ('consultation_record','course_interest','change_record','message_traces','erasure_request');
 RETURN result;
END $$;

-- G1. The team's approval at installation (`python -m tools.privacy approve`), owner only: it records the
-- decision it rests on (D-84 and the privacy notice) as the approval's reference. Insert-only, idempotent.
CREATE FUNCTION appointment_system.configure_privacy_approval(p_policy text, p_reference text) RETURNS jsonb
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE saved appointment_system.control_privacy_policy_approvals%ROWTYPE;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required';END IF;
 IF p_policy IS NULL OR NOT EXISTS(SELECT 1 FROM appointment_system.control_privacy_policies WHERE id=p_policy) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='unknown retention policy'; END IF;
 IF p_reference IS NULL OR length(btrim(p_reference)) NOT BETWEEN 3 AND 180 OR p_reference ~ '[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='approval reference required'; END IF;
 INSERT INTO appointment_system.control_privacy_policy_approvals(policy_id,approved_by) VALUES(p_policy,btrim(p_reference)) ON CONFLICT DO NOTHING;
 SELECT * INTO saved FROM appointment_system.control_privacy_policy_approvals WHERE policy_id=p_policy;
 RETURN jsonb_build_object('policy_id',saved.policy_id,'approved_by',saved.approved_by,'approved_at',saved.approved_at);
END $$;

-- G2. A visitor's request to remove her details (review (c) 3), owner only (`python -m tools.privacy request`;
-- the real control room's button comes in order 6). Recorded once per record; the next maintenance pass erases
-- it through erasure-request-v1. A booking still to come (or held, or in payment review) is refused: the team
-- cancels it first. Answers {code:'recorded'|'already_recorded'|'already_erased'|'record_unknown'|'booking_still_open'}.
CREATE FUNCTION appointment_system.request_personal_erasure(p_subject text, p_id uuid, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
DECLARE b appointment_system.bookings%ROWTYPE;e appointment_system.enquiries%ROWTYPE;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required';END IF;
 IF p_subject IS NULL OR p_subject NOT IN ('booking','interest') OR p_id IS NULL
  OR p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 3 AND 180 OR p_reason ~ '[[:cntrl:]]' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid removal request'; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.privacy_erasure_requests WHERE target_id=p_id) THEN
  RETURN jsonb_build_object('code','already_recorded'); END IF;
 IF p_subject='booking' THEN
  SELECT * INTO b FROM appointment_system.bookings WHERE id=p_id AND service_snapshot->'settings_version'='3'::jsonb FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('code','record_unknown'); END IF;
  IF b.personal_erased_at IS NOT NULL THEN RETURN jsonb_build_object('code','already_erased'); END IF;
  IF b.state IN ('held','payment_review') OR (b.state='confirmed' AND b.ends_at>=clock_timestamp()) THEN
   RETURN jsonb_build_object('code','booking_still_open'); END IF;
 ELSE
  SELECT * INTO e FROM appointment_system.enquiries WHERE request_id=p_id AND payload->>'format'='3' FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('code','record_unknown'); END IF;
  IF e.personal_erased_at IS NOT NULL THEN RETURN jsonb_build_object('code','already_erased'); END IF;
 END IF;
 INSERT INTO appointment_system.privacy_erasure_requests(subject,target_id,reason,recorded_by) VALUES(p_subject,p_id,btrim(p_reason),session_user::text);
 RETURN jsonb_build_object('code','recorded','subject',p_subject,'id',p_id);
END $$;

CREATE FUNCTION appointment_system.privacy_policy_state() RETURNS jsonb
    LANGUAGE plpgsql STABLE
    SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
    AS $$
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required';END IF;
 RETURN (SELECT coalesce(jsonb_agg(jsonb_build_object('policy_id',p.id,'kind',p.kind,'minimum_days',p.minimum_days,
  'approved_by',a.approved_by,'approved_at',a.approved_at) ORDER BY p.id),'[]'::jsonb)
  FROM appointment_system.control_privacy_policies p LEFT JOIN appointment_system.control_privacy_policy_approvals a ON a.policy_id=p.id);
END $$;

-- H. The restore barrier (latest 042:317-409), with these additions after the booking code lines: receipt
-- numbers are never issued twice (review (c) 5: the copy's counters are behind any number sent after the copy,
-- so each astrologer's counter of the current financial year moves on by 100, the skipped range recorded in
-- receipt_number_gaps); and every
-- phone-code grant revoked, every challenge ended and its sealed code dropped, every code SMS not yet sent
-- dropped, and every other message being sent marked delivery_unknown (never sent twice).
CREATE OR REPLACE FUNCTION appointment_system.control_restore_barrier(p_operation uuid, p_external jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE previous appointment_system.control_restore_operations%ROWTYPE;current appointment_system.control_product_state%ROWTYPE;
 external_sequence bigint;result jsonb;archived jsonb;instant timestamptz:=clock_timestamp();fy text;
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
 UPDATE appointment_system.control_company_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 DELETE FROM appointment_system.control_login_challenges;
 UPDATE appointment_system.company_login_attempts SET consumed_at=instant WHERE consumed_at IS NULL;
 UPDATE appointment_system.studio_sessions SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.google_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_attempts SET consumed_at=coalesce(consumed_at,instant),finished_at=instant,
  encrypted_grant=NULL,result='changed' WHERE finished_at IS NULL;
 UPDATE appointment_system.google_resource_owner_links SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.google_resource_grants SET refresh_lease=NULL,refresh_lease_until=NULL,refresh_revision=NULL;
 UPDATE appointment_system.checkout_contexts SET expires_at=least(expires_at,instant),verification_id=NULL;
 UPDATE appointment_system.booking_verification_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.booking_verification_challenges SET expires_at=least(expires_at,instant),code_ciphertext=NULL,grant_digest=NULL;
 UPDATE appointment_system.booking_verification_mail SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,
  code_ciphertext=NULL,last_error_code='restore_invalidated' WHERE state IN ('pending','processing','retry_wait','delivery_unknown');
 -- 055: no receipt number is issued twice after a restore.
 fy:=appointment_system.receipt_financial_year(instant);
 INSERT INTO appointment_system.receipt_counters(provider_id,financial_year,last_number)
  SELECT provider_id,fy,0 FROM appointment_system.provider_profiles ON CONFLICT DO NOTHING;
 WITH before AS (SELECT provider_id,last_number FROM appointment_system.receipt_counters WHERE financial_year=fy AND last_number<999999 FOR UPDATE),
 raised AS (UPDATE appointment_system.receipt_counters r SET last_number=least(b.last_number+100,999999) FROM before b
  WHERE r.provider_id=b.provider_id AND r.financial_year=fy RETURNING r.provider_id,b.last_number AS old_number,r.last_number AS new_number)
 INSERT INTO appointment_system.receipt_number_gaps(restore_operation,provider_id,financial_year,from_number,to_number,recorded_at)
  SELECT p_operation,provider_id,fy,old_number+1,new_number,instant FROM raised;
 -- 055: the visitor's phone code is never revived by a restore (E5), and no message is sent twice.
 UPDATE appointment_system.phone_code_grants SET revoked_at=instant WHERE revoked_at IS NULL;
 UPDATE appointment_system.phone_code_challenges SET expires_at=least(expires_at,instant);
 UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL,values_ciphertext=NULL
  WHERE lane='verification_sms' AND state IN ('pending','held','processing');
 UPDATE appointment_system.message_jobs SET state='delivery_unknown',lease_token=NULL,lease_expires_at=NULL
  WHERE lane<>'verification_sms' AND state='processing';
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

-- I. recovery_due_work, gathered last (body of 049:520-622, the latest; the rows after it are this
-- session's, each from its lane's notes). Held emails (next_attempt_at='infinity'), held and not-sent
-- messages, delivery reports and removals are never due here.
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
 WHERE r.resource ~ '^calendar_' AND g.revoked_at IS NULL AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required'
UNION ALL SELECT 'payment','order',min(a.next_check_at) FROM appointment_system.provider_payment_accounts a
 WHERE a.state='active' AND a.problem IN ('credentials_refused','host_keys_missing')
  AND appointment_system.provider_payment_route_online(a.provider_id)
 HAVING count(*)>0
-- 053's rows (s2.md §4): due message rows per lane (pending, or a lease that ran out) and the 30-minute
-- "Meet waiting" check. Held and not-sent rows, delivery reports and removals are never due here.
UNION ALL SELECT m.lane,CASE WHEN m.lane='verification_sms' THEN 'code' ELSE 'message' END,
  greatest(m.next_attempt_at,coalesce(m.lease_expires_at,m.next_attempt_at))
 FROM appointment_system.message_jobs m WHERE m.state IN ('pending','processing')
UNION ALL SELECT 'messages','message',min(w.due) FROM appointment_system.message_meet_waiting w HAVING count(*)>0
;

-- J. Grants. Every new function is the owner's only (no grant): the erase helpers, the day rows and the
-- approval writer; privacy_due goes to the maintenance purpose behind its caller check. Re-made
-- functions keep theirs.
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('privacy_erasing','privacy_erased_guard','privacy_row_checksum','privacy_blank_cells','privacy_strip_booking',
  'privacy_blank_interest','privacy_erase_consultation','privacy_erase_interest','privacy_day_target','privacy_change_rows',
  'privacy_trace_rows','privacy_day_hash','privacy_remove_day','privacy_due','configure_privacy_approval','privacy_policy_state',
  'privacy_remove_email_code','request_personal_erasure','privacy_values_digest') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.privacy_due() TO appointment_system_maintenance_access;
RESET ROLE;
