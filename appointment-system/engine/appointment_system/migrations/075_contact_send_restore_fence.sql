-- Chunk 03, lane T2 (editor pass 03 finding F-2; build map 10 sections 11 and 12): the contact send's restore fence reads
-- the generation the snapshot really carries.
--
-- control_snapshot() (001, never re-made) names the product's generation `restore_generation`; it carries no key
-- `generation`. entry_claim_enquiry_delivery handed the worker `observed_product_generation` as
-- control_snapshot()->>'generation', and entry_begin_contact_send compared the worker's p_generation with the same
-- missing key, so both sides were NULL: the fence let a NULL through, refused every real generation, and stamped NULL
-- into enquiry_delivery_jobs.product_generation. Now both read `restore_generation`: the claim hands over the
-- generation it was made under, the first send stamps it, and a send whose generation is not the current one (or is
-- NULL) is put back with `message_policy_changed`, the outcome the fence was written to give. A restore itself also
-- clears every lease (the restore barrier, 064), which this file does not change.
--
-- Both re-made from their running definitions (pg_get_functiondef on a database migrated to 074); no later file
-- re-makes either. Changed: only the key each reads. Unchanged: the rows they read and lock, the lock order (83124,5
-- then 83124,4 in the send), the language, SECURITY DEFINER, the search path, the owner and the grants (CREATE OR
-- REPLACE keeps them; neither has a grant to any login: begin_contact_send and begin_scoped_contact_mail, their
-- caller-checking wrappers, and claim_enquiry_delivery are unchanged). The Python worker passes the claim's value
-- through as it is (storage.py). No table, view or caller changes.
SET LOCAL ROLE appointment_system_owner;

-- entry_claim_enquiry_delivery, last made in 055 (from 053): `observed_product_generation` reads `restore_generation`.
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
    'observed_product_generation',appointment_system.control_snapshot()->>'restore_generation',
    'code_format',e.code_format,'code_ciphertext',CASE WHEN j.kind='verification' THEN e.code_ciphertext END,'code_expires_at',e.code_expires_at);
 END LOOP;
 RETURN NULL;
END $function$;

-- entry_begin_contact_send, made in 001 and never re-made: the fence compares p_generation with `restore_generation`.
CREATE OR REPLACE FUNCTION appointment_system.entry_begin_contact_send(p_job uuid, p_lease uuid, p_cipher text, p_digest text, p_revision bigint, p_generation uuid, p_template integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE j appointment_system.enquiry_delivery_jobs%ROWTYPE;snapshot jsonb;owner_id uuid;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT request_id INTO owner_id FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job;
 PERFORM 1 FROM appointment_system.enquiries WHERE request_id=owner_id FOR SHARE;
 SELECT * INTO j FROM appointment_system.enquiry_delivery_jobs WHERE id=p_job FOR UPDATE;
 IF NOT FOUND OR j.lease_token IS DISTINCT FROM p_lease OR j.lease_expires_at<=clock_timestamp() OR NOT appointment_system.transport_claim_current(to_jsonb(j)) THEN RETURN NULL; END IF;
 IF j.first_attempt_at IS NULL AND j.message_ciphertext IS NULL THEN
  snapshot:=appointment_system.control_snapshot();
  IF p_revision IS DISTINCT FROM (snapshot->>'revision')::bigint OR p_generation IS DISTINCT FROM (snapshot->>'restore_generation')::uuid
   OR p_template IS DISTINCT FROM (CASE WHEN coalesce((snapshot->>'enabled')::boolean,false) THEN 2 ELSE 3 END) THEN
   UPDATE appointment_system.enquiry_delivery_jobs SET state='pending',next_attempt_at=clock_timestamp(),lease_token=NULL,lease_expires_at=NULL,last_error_code='message_policy_changed' WHERE id=j.id;
   RETURN NULL;
  END IF;
  UPDATE appointment_system.enquiry_delivery_jobs SET product_revision=p_revision,product_generation=p_generation,template_version=p_template WHERE id=j.id;
 END IF;
 RETURN appointment_system.begin_enquiry_send(p_job,p_lease,p_cipher,p_digest);
END $function$;

RESET ROLE;
