-- Each astrologer paid into her own Razorpay account under format 3 (specification 04, S12, S13, S16,
-- S20; upgrade plan §13 E4, E6, E14; session 3.2, plan §4.2, §4.5, §4.6, calls C2, C4, C10, C11,
-- C15-C19). Which account is hers, and whether it is ready, is recorded here; her keys never are (they
-- stay in her own protected host value, C1). Her readiness in the read and checkout on her account are
-- 050; the stored method `direct` is 051. Earlier migrations and saved records stay unchanged; functions
-- and views of 001-048 change only by CREATE OR REPLACE, each body copied from its latest copy (as the
-- database holds it after 030's barrier rewrite) with only the change named above it, keeping its
-- signature, owner, grants and attributes. v1 and v2 answers are unchanged.
-- Lock order (S16): the team's writers take the shared barriers 83124/5 then 83124/4, intake_settings
-- FOR UPDATE, her account rows FOR UPDATE, then contexts, bookings, claims and orders in 001's order,
-- public_read_state last; the marks and the re-check take intake_settings FOR SHARE, the account row(s)
-- FOR UPDATE in provider-id order, public_read_state last, and never touch a context or a booking.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- A1. Her account (plan §4.2; no key, secret or webhook secret ever). `merchant_id` is canonical (no
-- `acc_` prefix, as razorpay.merchant_identity and 001's intake_settings). `waiting` is "under review"
-- (C10: Razorpay cannot be asked), `active` the account her orders are created on, `retired` history.
-- A waiting row that is replaced or retired keeps no version (it never had one), so a retired row has a
-- version exactly when it was once connected. A retired row is never active again (C19): connecting the
-- same key again needs a new version label in her host value. Rows are never removed (S20).
-- `account_mismatch` (the mix-up alarm, C16) has no re-check; the two problems Razorpay or the host can
-- put right are re-checked by the worker at `next_check_at` (C18).
CREATE TABLE appointment_system.provider_payment_accounts(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 provider_id text NOT NULL REFERENCES appointment_system.provider_profiles(provider_id),
 merchant_id text NOT NULL CHECK(merchant_id ~ '^[A-Za-z0-9]{1,64}$'),
 mode text NOT NULL CHECK(mode IN ('test','live')),
 credential_version text CHECK(credential_version ~ '^[A-Za-z0-9_-]{1,80}$'),
 state text NOT NULL CHECK(state IN ('waiting','active','retired')),
 problem text CHECK(problem IN ('credentials_refused','host_keys_missing','account_mismatch')),
 problem_at timestamptz,
 next_check_at timestamptz,
 check_attempts integer NOT NULL DEFAULT 0 CHECK(check_attempts>=0),
 connected_at timestamptz,
 checked_at timestamptz,
 retired_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 CONSTRAINT provider_payment_waiting_unversioned CHECK(state<>'waiting' OR credential_version IS NULL),
 CONSTRAINT provider_payment_version_connected CHECK((credential_version IS NULL)=(connected_at IS NULL)),
 CONSTRAINT provider_payment_problem_active CHECK(problem IS NULL OR state='active'),
 CONSTRAINT provider_payment_problem_time CHECK((problem IS NULL)=(problem_at IS NULL)),
 CONSTRAINT provider_payment_recheck_due CHECK((next_check_at IS NOT NULL)=coalesce(problem IN ('credentials_refused','host_keys_missing'),false)),
 CONSTRAINT provider_payment_retired_time CHECK((retired_at IS NOT NULL)=(state='retired')),
 CONSTRAINT provider_payment_connected CHECK((connected_at IS NOT NULL) OR state='waiting' OR state='retired'),
 CONSTRAINT provider_payment_version_once UNIQUE(provider_id,merchant_id,mode,credential_version),
 -- C4: every row of one merchant names one provider, whatever the mode or state (btree_gist, as 038).
 CONSTRAINT provider_payment_one_provider_per_merchant EXCLUDE USING gist(merchant_id WITH =,provider_id WITH <>));
-- At most one waiting or active row per provider: her current account.
CREATE UNIQUE INDEX provider_payment_current ON appointment_system.provider_payment_accounts(provider_id)
 WHERE state IN ('waiting','active');
-- The re-check's due order (C18): only marked rows carry next_check_at.
CREATE INDEX provider_payment_recheck ON appointment_system.provider_payment_accounts(next_check_at,provider_id)
 WHERE next_check_at IS NOT NULL;
REVOKE ALL ON TABLE appointment_system.provider_payment_accounts FROM PUBLIC;
GRANT SELECT ON TABLE appointment_system.provider_payment_accounts TO appointment_system_backup_access;

-- A2. The table's own guard (as 043's protect_booking_resource): a row is never removed (S20, the backup
-- check's history), says once whose account it is, and leaves `retired` never (C19). Only the fields a
-- writer or a mark may change can change: the state (waiting or active to retired), the problem and its
-- re-check, the check stamp and the retirement stamp.
CREATE FUNCTION appointment_system.protect_provider_payment_account() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'provider payment accounts are kept' USING ERRCODE='23514'; END IF;
 IF NEW.id IS DISTINCT FROM OLD.id OR NEW.provider_id IS DISTINCT FROM OLD.provider_id OR NEW.merchant_id IS DISTINCT FROM OLD.merchant_id
  OR NEW.mode IS DISTINCT FROM OLD.mode OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
  OR NEW.connected_at IS DISTINCT FROM OLD.connected_at OR NEW.created_at IS DISTINCT FROM OLD.created_at
 THEN RAISE EXCEPTION 'immutable provider payment account' USING ERRCODE='23514'; END IF;
 IF OLD.state='retired' THEN RAISE EXCEPTION 'retired provider payment account' USING ERRCODE='23514'; END IF;
 IF NEW.state IS DISTINCT FROM OLD.state AND NEW.state<>'retired' THEN
  RAISE EXCEPTION 'provider payment account state change' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_provider_payment_account BEFORE UPDATE OR DELETE ON appointment_system.provider_payment_accounts
 FOR EACH ROW EXECUTE FUNCTION appointment_system.protect_provider_payment_account();

-- A3. Her route is online in the saved document (her entry looked up by id; plan §4.2's due row, C18).
-- An archived astrologer is never booked, so her old marked account wakes nothing; the owner's save that
-- brings her back, or turns her online again, brings the due row back at once (the view reads the saved
-- document). False while the saved document is not format 3. 051 may re-make public_read_payment
-- ('online' or 'direct'); only 'online' counts here, under either body.
CREATE FUNCTION appointment_system.provider_payment_route_online(p_provider text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
 SELECT coalesce((SELECT appointment_system.public_read_payment(p.specification,entry.item)='online'
  FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers'
   ELSE '[]'::jsonb END) entry(item)
  WHERE s.singleton AND entry.item->>'id'=p_provider AND entry.item->>'status' IS DISTINCT FROM 'archived' LIMIT 1),false)
$$;

-- A4. Her held bookings whose order was never attempted on the account she has now (body of
-- 001:1097-1114, the installation's account change, limited to resource_id=p_provider; p_merchant NULL
-- = she has no account now, so every such hold of hers). Lock order as 001: her contexts, bookings,
-- claims, orders, in id order. The caller holds intake_settings FOR UPDATE. Returns how many expired.
CREATE FUNCTION appointment_system.expire_provider_unattempted_holds(p_provider text,p_merchant text,p_mode text,p_version text,p_instant timestamptz)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE affected uuid[];
BEGIN
 SELECT coalesce(array_agg(b.id ORDER BY b.id),'{}'::uuid[]) INTO affected
 FROM appointment_system.bookings b JOIN appointment_system.payment_orders p ON p.booking_id=b.id
 WHERE b.resource_id=p_provider AND b.state IN ('held','expired') AND p.state='not_attempted' AND p.attempted_at IS NULL
  AND p.provider_order_id IS NULL AND p.resolved_at IS NULL
  AND (p.merchant_id IS DISTINCT FROM p_merchant OR p.mode IS DISTINCT FROM p_mode OR p.credential_version IS DISTINCT FROM p_version)
  AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o WHERE o.booking_id=b.id);
 PERFORM 1 FROM appointment_system.checkout_contexts c WHERE c.id IN
  (SELECT b.context_id FROM appointment_system.bookings b WHERE b.id=ANY(affected)) ORDER BY c.id FOR UPDATE;
 PERFORM 1 FROM appointment_system.bookings WHERE id=ANY(affected) ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.slot_claims WHERE booking_id=ANY(affected) ORDER BY id FOR UPDATE;
 PERFORM 1 FROM appointment_system.payment_orders WHERE booking_id=ANY(affected) ORDER BY booking_id FOR UPDATE;
 UPDATE appointment_system.bookings SET state='expired' WHERE id=ANY(affected);
 UPDATE appointment_system.slot_claims SET released_at=p_instant WHERE booking_id=ANY(affected) AND released_at IS NULL;
 UPDATE appointment_system.payment_orders SET resolution='never_attempted_abandoned',resolved_at=p_instant,
  lease_token=NULL,lease_expires_at=NULL,recovery_followup=false WHERE booking_id=ANY(affected);
 UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL WHERE active_checkout_id=ANY(affected);
 RETURN cardinality(affected);
END $$;

-- A5. The team connects her account, or records it as waiting (plan §4.2, §4.7; owner only: no grant, the
-- real control room session adds the company-area wrapper). With a version, that account becomes her
-- `active` row: her earlier waiting or active row becomes `retired`; the very same account again (merchant,
-- mode and version) is put right in place instead (`rechecked`: every problem cleared, the mix-up alarm
-- included, C16, and the check stamped; nothing expires). Without a version, her account is recorded as
-- `waiting` (her earlier row retired; the same waiting account again changes nothing). The caller
-- (provider_payments.connect) has already proved her key and webhook secret inside the deployed app.
-- Refusals, each `P0422` with its code as the message, before anything changes:
--   invalid_account   malformed provider id, merchant id, mode or version
--   provider_unknown  the saved document is not format 3, or does not list her (any status)
--   mode_not_allowed  a non-production installation accepts `test` only (as 001:1092; C3's database half)
--   merchant_taken    the merchant is on a row of another astrologer, in any mode or state (C4)
--   version_retired   that version of hers was retired: a new label is needed (C19)
-- On a change of account her held bookings whose order was never attempted on the new account expire,
-- exactly as the installation's account change does (A4). The read is refreshed last (her readiness).
CREATE FUNCTION appointment_system.configure_provider_payment_account(p_provider text,p_merchant text,p_mode text,p_version text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE saved appointment_system.intake_settings%ROWTYPE; spec jsonb; mine appointment_system.provider_payment_accounts%ROWTYPE;
 instant timestamptz:=clock_timestamp(); code text;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 IF coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR (p_version IS NOT NULL AND p_version !~ '^[A-Za-z0-9_-]{1,80}$') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO saved FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=saved.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb
  OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(spec->'providers') entry(item) WHERE entry.item->>'id'=p_provider)
  OR NOT EXISTS(SELECT 1 FROM appointment_system.provider_profiles WHERE provider_id=p_provider) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='provider_unknown'; END IF;
 IF appointment_system.installation_value('environment') IS DISTINCT FROM 'production' AND p_mode<>'test' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='mode_not_allowed'; END IF;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider ORDER BY id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE merchant_id=p_merchant AND provider_id<>p_provider) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='merchant_taken'; END IF;
 IF p_version IS NOT NULL AND EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider
   AND merchant_id=p_merchant AND mode=p_mode AND credential_version=p_version AND state='retired') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='version_retired'; END IF;
 SELECT * INTO mine FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider AND state IN ('waiting','active');
 IF FOUND AND p_version IS NOT NULL AND mine.state='active'
  AND (mine.merchant_id,mine.mode,mine.credential_version)=(p_merchant,p_mode,p_version) THEN
  UPDATE appointment_system.provider_payment_accounts SET problem=NULL,problem_at=NULL,next_check_at=NULL,check_attempts=0,
   checked_at=instant WHERE id=mine.id;
  code:='rechecked';
 ELSIF FOUND AND p_version IS NULL AND mine.state='waiting' AND (mine.merchant_id,mine.mode)=(p_merchant,p_mode) THEN
  code:='waiting';
 ELSE
  IF FOUND THEN
   UPDATE appointment_system.provider_payment_accounts SET state='retired',retired_at=instant,problem=NULL,problem_at=NULL,
    next_check_at=NULL WHERE id=mine.id;
  END IF;
  INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,credential_version,state,connected_at,checked_at)
  VALUES(p_provider,p_merchant,p_mode,p_version,CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END,
   CASE WHEN p_version IS NOT NULL THEN instant END,CASE WHEN p_version IS NOT NULL THEN instant END);
  code:=CASE WHEN p_version IS NULL THEN 'waiting' ELSE 'active' END;
  PERFORM appointment_system.expire_provider_unattempted_holds(p_provider,
   CASE WHEN p_version IS NOT NULL THEN p_merchant END,CASE WHEN p_version IS NOT NULL THEN p_mode END,p_version,instant);
 END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('code',code,'provider_id',p_provider,'merchant_id',p_merchant,'mode',p_mode,'credential_version',p_version);
END $$;

-- A6. Her account retired (owner only): her waiting or active row becomes `retired` (its problem with it),
-- her held bookings whose order was never attempted expire (she has no account now), and the read is
-- refreshed last. `none` when she has no current row.
CREATE FUNCTION appointment_system.retire_provider_payment_account(p_provider text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE mine appointment_system.provider_payment_accounts%ROWTYPE; instant timestamptz:=clock_timestamp(); code text:='none';
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 IF coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid_account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider ORDER BY id FOR UPDATE;
 SELECT * INTO mine FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider AND state IN ('waiting','active');
 IF FOUND THEN
  UPDATE appointment_system.provider_payment_accounts SET state='retired',retired_at=instant,problem=NULL,problem_at=NULL,
   next_check_at=NULL WHERE id=mine.id;
  PERFORM appointment_system.expire_provider_unattempted_holds(p_provider,NULL,NULL,NULL,instant);
  code:='retired';
 END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN jsonb_build_object('code',code);
END $$;

-- A7. Her account rows for the team (owner only), newest first. Never a key: the database holds none.
CREATE FUNCTION appointment_system.provider_payment_account_state(p_provider text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER') THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 RETURN coalesce((SELECT jsonb_agg(jsonb_build_object('merchant_id',a.merchant_id,'mode',a.mode,'credential_version',a.credential_version,
   'state',a.state,'problem',a.problem,'problem_at',a.problem_at,'next_check_at',a.next_check_at,'check_attempts',a.check_attempts,
   'connected_at',a.connected_at,'checked_at',a.checked_at,'retired_at',a.retired_at) ORDER BY a.created_at DESC,a.id DESC)
  FROM appointment_system.provider_payment_accounts a WHERE a.provider_id=p_provider),'[]'::jsonb);
END $$;

-- B1. Her keys refused, or missing on the host (plan §4.5, C8, C17): the matching **active** row (all four
-- fields) gets the problem, re-checked by the worker from 15 minutes on (C18). Idempotent: false for no
-- match, a retired or waiting row, or a row that already has a problem (the first problem stays; the
-- mix-up alarm is never weakened). The read is refreshed last (her booking closes). Never touches a
-- context or a booking, so it never crosses a checkout.
CREATE FUNCTION appointment_system.entry_note_provider_payment_problem(p_provider text,p_merchant text,p_mode text,p_version text,p_problem text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE target uuid;
BEGIN
 IF p_problem IS NULL OR p_problem NOT IN ('credentials_refused','host_keys_missing')
  OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR coalesce(p_version,'') !~ '^[A-Za-z0-9_-]{1,80}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid payment account mark'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT id INTO target FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider AND merchant_id=p_merchant
  AND mode=p_mode AND credential_version=p_version AND state='active' FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE appointment_system.provider_payment_accounts SET problem=p_problem,problem_at=clock_timestamp(),
  next_check_at=clock_timestamp()+interval '15 minutes',check_attempts=0 WHERE id=target AND problem IS NULL;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM appointment_system.refresh_public_read();
 RETURN true;
END $$;

CREATE FUNCTION appointment_system.api_note_provider_payment_problem(p_provider text,p_merchant text,p_mode text,p_version text,p_problem text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['web','worker']);
 RETURN appointment_system.entry_note_provider_payment_problem(p_provider,p_merchant,p_mode,p_version,p_problem);
END $$;

-- B2. The mix-up alarm (plan §4.6, C16, I1): a verified notice of one merchant names a website order
-- recorded under another. The active rows of both merchants in that mode get `account_mismatch`, which
-- has no re-check and replaces a problem the worker could clear (so a passing re-check can never reopen a
-- mixed-up account); only the team's connect clears it (A5). Rows locked in provider-id order. Returns the
-- rows newly marked; the read is refreshed last when any was.
CREATE FUNCTION appointment_system.entry_note_payment_account_mismatch(p_event_merchant text,p_order_merchant text,p_mode text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE marked integer;
BEGIN
 IF coalesce(p_event_merchant,'') !~ '^[A-Za-z0-9]{1,64}$' OR coalesce(p_order_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid payment account mark'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 PERFORM 1 FROM appointment_system.provider_payment_accounts WHERE state='active' AND mode=p_mode
  AND merchant_id IN (p_event_merchant,p_order_merchant) ORDER BY provider_id,id FOR UPDATE;
 UPDATE appointment_system.provider_payment_accounts SET problem='account_mismatch',problem_at=clock_timestamp(),
  next_check_at=NULL,check_attempts=0
  WHERE state='active' AND mode=p_mode AND merchant_id IN (p_event_merchant,p_order_merchant)
   AND problem IS DISTINCT FROM 'account_mismatch';
 GET DIAGNOSTICS marked=ROW_COUNT;
 IF marked>0 THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN marked;
END $$;

CREATE FUNCTION appointment_system.api_note_payment_account_mismatch(p_event_merchant text,p_order_merchant text,p_mode text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN appointment_system.entry_note_payment_account_mismatch(p_event_merchant,p_order_merchant,p_mode);
END $$;

-- B3. The worker's re-check (C18), claimed on the payment lane's own turn: the earliest due row with a
-- problem the worker can clear, of an astrologer whose route is online in the saved document (exactly the
-- rows behind the due row, D1), leased for 10 minutes (a lost worker run is caught again
-- after it). SQL null when none is due.
CREATE FUNCTION appointment_system.api_claim_provider_payment_check() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE chosen appointment_system.provider_payment_accounts%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT * INTO chosen FROM appointment_system.provider_payment_accounts a
 WHERE a.state='active' AND a.problem IN ('credentials_refused','host_keys_missing') AND a.next_check_at<=clock_timestamp()
  AND appointment_system.provider_payment_route_online(a.provider_id)
 ORDER BY a.next_check_at,a.provider_id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE appointment_system.provider_payment_accounts SET next_check_at=clock_timestamp()+interval '10 minutes' WHERE id=chosen.id;
 RETURN jsonb_build_object('provider_id',chosen.provider_id,'merchant_id',chosen.merchant_id,'mode',chosen.mode,
  'credential_version',chosen.credential_version,'problem',chosen.problem,'check_attempts',chosen.check_attempts);
END $$;

-- B4. The re-check's outcome (the worker's turn, or the team's "check again" through entry_ as the owner).
-- Passed: the problem cleared (her booking opens; the read is refreshed last). Failed: the next try after
-- 15 minutes, 1 hour, 6 hours, then every 24 hours (attempts 1, 2, 3, 4 and on, counted after this one).
-- Only `credentials_refused` and `host_keys_missing` are touched: `account_mismatch` never is. False when
-- no active row of hers with such a problem matches.
CREATE FUNCTION appointment_system.entry_finish_provider_payment_check(p_provider text,p_merchant text,p_mode text,p_version text,p_passed boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE chosen appointment_system.provider_payment_accounts%ROWTYPE;
BEGIN
 IF p_passed IS NULL OR coalesce(p_provider,'') !~ '^[a-z0-9][a-z0-9-]{0,79}$' OR coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$'
  OR p_mode IS NULL OR p_mode NOT IN ('test','live') OR coalesce(p_version,'') !~ '^[A-Za-z0-9_-]{1,80}$' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid payment account check'; END IF;
 PERFORM 1 FROM appointment_system.intake_settings WHERE singleton FOR SHARE;
 SELECT * INTO chosen FROM appointment_system.provider_payment_accounts WHERE provider_id=p_provider AND merchant_id=p_merchant
  AND mode=p_mode AND credential_version=p_version AND state='active' AND problem IN ('credentials_refused','host_keys_missing') FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF p_passed THEN
  UPDATE appointment_system.provider_payment_accounts SET problem=NULL,problem_at=NULL,next_check_at=NULL,check_attempts=0,
   checked_at=clock_timestamp() WHERE id=chosen.id;
  PERFORM appointment_system.refresh_public_read();
 ELSE
  UPDATE appointment_system.provider_payment_accounts SET check_attempts=chosen.check_attempts+1,checked_at=clock_timestamp(),
   next_check_at=clock_timestamp()+CASE chosen.check_attempts+1 WHEN 1 THEN interval '15 minutes' WHEN 2 THEN interval '1 hour'
    WHEN 3 THEN interval '6 hours' ELSE interval '24 hours' END WHERE id=chosen.id;
 END IF;
 RETURN true;
END $$;

CREATE FUNCTION appointment_system.api_finish_provider_payment_check(p_provider text,p_merchant text,p_mode text,p_version text,p_passed boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN appointment_system.entry_finish_provider_payment_check(p_provider,p_merchant,p_mode,p_version,p_passed);
END $$;

-- B5. Every active account, for the payment lane's `host_keys_missing` scan (C17: on turns that happen
-- anyway). Ids, modes, versions and problems only.
CREATE FUNCTION appointment_system.api_active_provider_payment_accounts() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN coalesce((SELECT jsonb_agg(jsonb_build_object('provider_id',a.provider_id,'merchant_id',a.merchant_id,'mode',a.mode,
   'credential_version',a.credential_version,'problem',a.problem) ORDER BY a.provider_id)
  FROM appointment_system.provider_payment_accounts a WHERE a.state='active'),'[]'::jsonb);
END $$;

-- B6. The mix-up alarm's look-up (C16): the website order with this Razorpay order id under any merchant
-- and any mode (api_find_order, 001:2034-2043, matches on the event's own merchant only), with whose
-- booking it is. SQL null when the order is not a website order.
CREATE FUNCTION appointment_system.api_find_order_any_merchant(p_order text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN (SELECT jsonb_build_object('merchant_id',p.merchant_id,'mode',p.mode,'provider_id',b.resource_id)
  FROM appointment_system.payment_orders p JOIN appointment_system.bookings b ON b.id=p.booking_id
  WHERE p.provider_order_id=p_order ORDER BY p.merchant_id,p.mode LIMIT 1);
END $$;

-- B6b. Whether a booking id is one of this database's bookings (review A, finding 8): a notice whose order
-- carries one of the engine's receipts but that no order row names is ours only if the receipt's intent
-- id (the booking id, razorpay.order_receipt) is a booking here, as after a lost save of the order id;
-- otherwise it is another installation's order on a shared merchant and is closed as foreign (B7).
CREATE FUNCTION appointment_system.api_booking_exists(p_booking uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN p_booking IS NOT NULL AND EXISTS(SELECT 1 FROM appointment_system.bookings WHERE id=p_booking);
END $$;

-- B7. A notice that is not about a website payment (plan §4.6, C15, I3): her own account may take other
-- income. The leased event (the identity entry_finish_payment_event takes, 001:3211-3229) is done with
-- the outcome `foreign_order`: its stored original body (the provider journal's sealed envelope) is
-- erased, and only a minimal reference stays: the event id, merchant and mode (the row's key), the event
-- kind, and the body's hash (so a repeat delivery of this very notice is still answered as saved, B8, and
-- Razorpay never disables her webhook for it). It is no longer due, so the quiet timer stops waking for
-- it. Never for a notice about one of our own orders or payments: if its reference names a website order
-- (any merchant) or a payment we observed, nothing changes and false is returned, as for a lease that is
-- not current.
CREATE FUNCTION appointment_system.entry_close_foreign_payment_event(p_account text,p_mode text,p_event text,p_lease uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE e appointment_system.provider_inbox%ROWTYPE;
BEGIN
 SELECT * INTO e FROM appointment_system.provider_inbox WHERE provider='razorpay' AND account_id=p_account AND environment=p_mode
  AND event_id=p_event AND lease_token=p_lease AND lease_expires_at>clock_timestamp() AND processed_at IS NULL FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.payment_orders o WHERE o.provider_order_id=e.payload->>'order_id')
  OR EXISTS(SELECT 1 FROM appointment_system.payment_observations o WHERE o.payment_id=e.payload->>'payment_id') THEN RETURN false; END IF;
 UPDATE appointment_system.provider_inbox SET payload=jsonb_build_object('event',e.payload->'event'),journal_envelope=NULL,
  lease_token=NULL,lease_expires_at=NULL,processed_at=clock_timestamp(),next_attempt_at=clock_timestamp(),last_error_code='foreign_order'
 WHERE provider='razorpay' AND account_id=p_account AND environment=p_mode AND event_id=p_event;
 RETURN true;
END $$;

CREATE FUNCTION appointment_system.api_close_foreign_payment_event(p_account text,p_mode text,p_event text,p_lease uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM appointment_system.require_registered_caller(ARRAY['worker']);
 RETURN appointment_system.entry_close_foreign_payment_event(p_account,p_mode,p_event,p_lease);
END $$;

-- B8. The provider journal accepts her merchant's notices (body of 004:103-143 as 030 left it, the
-- latest copy; no later migration re-makes it). Two changes: (1) a Razorpay merchant on any row of
-- provider_payment_accounts (any state, so a retired merchant's later refunds and disputes still arrive)
-- is registered, as the installation's merchant and an order's merchant already are; without it her
-- notices, and every notice about her other income (B7), would be refused until her first website order
-- and Razorpay would disable her webhook after 24 hours. (2) A repeat delivery of a notice already closed
-- as `foreign_order` (B7: its body erased, its reference reduced) is answered with its body hash, as any
-- repeat delivery is, so Razorpay sees it saved. entry_api_save_provider_event (001:2126, the path without
-- a journal) has no registration check and answers a repeat by its stored hash already: unchanged.
CREATE OR REPLACE FUNCTION appointment_system.journal_provider_event(p_provider text, p_account text, p_mode text, p_event text, p_hash text, p_payload jsonb, p_envelope jsonb)
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
BEGIN
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 PERFORM appointment_system.require_registered_caller(ARRAY['journal']);
 IF p_provider NOT IN ('razorpay','resend') OR p_provider IS NULL OR p_mode NOT IN ('test','live')
  OR p_mode IS NULL OR p_account IS NULL OR length(p_account) NOT BETWEEN 1 AND 320
  OR p_event IS NULL OR length(p_event) NOT BETWEEN 1 AND 200 OR p_hash IS NULL OR p_hash !~ '^[a-f0-9]{64}$'
  OR jsonb_typeof(p_payload) IS DISTINCT FROM 'object' OR octet_length(p_payload::text)>262144
  OR jsonb_typeof(p_envelope) IS DISTINCT FROM 'object' OR p_envelope->>'sha256' IS DISTINCT FROM p_hash
  OR (p_provider='resend' AND p_mode<>'live')
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid provider journal event'; END IF;
 IF NOT (p_envelope ?& ARRAY['version','bytes','sha256','chunks'])
  OR (SELECT count(*) FROM jsonb_object_keys(p_envelope))<>4
  OR p_envelope->'version' IS DISTINCT FROM '1'::jsonb
  OR jsonb_typeof(p_envelope->'bytes') IS DISTINCT FROM 'number'
  OR p_envelope->>'bytes' !~ '^[1-9][0-9]{0,5}$'
  OR jsonb_typeof(p_envelope->'chunks') IS DISTINCT FROM 'array'
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid provider journal envelope'; END IF;
 IF (p_envelope->>'bytes')::integer NOT BETWEEN 1 AND 131072
  OR jsonb_array_length(p_envelope->'chunks')<>((p_envelope->>'bytes')::integer+65535)/65536
  OR octet_length(p_envelope::text)>200000
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_envelope->'chunks') x WHERE jsonb_typeof(x)<>'object')
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid provider journal envelope'; END IF;
 IF NOT (
  (p_provider='razorpay' AND (
    EXISTS(SELECT 1 FROM appointment_system.intake_settings WHERE merchant_id=p_account AND payment_mode=p_mode)
    OR EXISTS(SELECT 1 FROM appointment_system.payment_orders WHERE merchant_id=p_account AND mode=p_mode)
    OR EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts WHERE merchant_id=p_account AND mode=p_mode)))
  OR (p_provider='resend' AND EXISTS(SELECT 1 FROM appointment_system.mail_connection m
    WHERE m.account_id=p_account OR EXISTS(SELECT 1 FROM jsonb_array_elements(m.legacy_identities) x
      WHERE x->>'event_account_id'=p_account)))
  OR EXISTS(SELECT 1 FROM appointment_system.conversion_handover h CROSS JOIN LATERAL jsonb_array_elements(h.provider_accounts) x
    WHERE h.phase IN ('prepared','journal_only','fenced','imported') AND x->>'provider'=p_provider
      AND x->>'account_id'=p_account AND x->>'mode'=p_mode)
 )
 THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='provider account not registered'; END IF;
 INSERT INTO appointment_system.provider_inbox(provider,account_id,environment,event_id,body_hash,payload,journal_envelope)
 VALUES(p_provider,p_account,p_mode,p_event,p_hash,p_payload,p_envelope)
 ON CONFLICT(provider,account_id,environment,event_id) DO NOTHING;
 RETURN (SELECT body_hash FROM appointment_system.provider_inbox WHERE provider=p_provider AND account_id=p_account
  AND environment=p_mode AND event_id=p_event AND body_hash=p_hash AND (payload=p_payload
   OR (provider='razorpay' AND processed_at IS NOT NULL AND last_error_code='foreign_order' AND journal_envelope IS NULL)));
END $function$;

-- C1. The installation's one account is switched off for format 3 (C11; spec S12's rule for v2-only
-- paths; body of 001:1084-1119 as 030 left it, the latest copy). One change: once a format 3 document is
-- saved (read under intake_settings FOR UPDATE), it refuses with `P0422 settings version not supported
-- here`; each astrologer's own account is A5's. Under version 1 and 2 every step is unchanged.
CREATE OR REPLACE FUNCTION appointment_system.configure_payment_account(p_merchant text, p_mode text, p_version text)
 RETURNS boolean
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE affected uuid[];previous appointment_system.intake_settings%ROWTYPE;instant timestamptz:=clock_timestamp();
BEGIN
 IF coalesce(p_merchant,'') !~ '^[A-Za-z0-9]{1,64}$' OR p_mode NOT IN ('test','live')
  OR coalesce(p_version,'') !~ '^[A-Za-z0-9_-]{1,80}$'
  OR (appointment_system.installation_value('environment')='production' AND p_mode<>'live') THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid owned payment account'; END IF;
 PERFORM pg_advisory_xact_lock_shared(83124,5);
 PERFORM pg_advisory_xact_lock_shared(83124,4);
 SELECT * INTO previous FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=previous.policy_version
  AND p.specification->'version'='3'::jsonb) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 IF previous.merchant_id IS DISTINCT FROM p_merchant OR previous.payment_mode IS DISTINCT FROM p_mode
  OR previous.credential_version IS DISTINCT FROM p_version THEN
  SELECT coalesce(array_agg(b.id ORDER BY b.id),'{}'::uuid[]) INTO affected
  FROM appointment_system.bookings b JOIN appointment_system.payment_orders p ON p.booking_id=b.id
  WHERE b.state IN ('held','expired') AND p.state='not_attempted' AND p.attempted_at IS NULL
   AND p.provider_order_id IS NULL AND p.resolved_at IS NULL
   AND (p.merchant_id IS DISTINCT FROM p_merchant OR p.mode IS DISTINCT FROM p_mode OR p.credential_version IS DISTINCT FROM p_version)
   AND NOT EXISTS(SELECT 1 FROM appointment_system.payment_observations o WHERE o.booking_id=b.id);
  PERFORM 1 FROM appointment_system.checkout_contexts c WHERE c.id IN
   (SELECT b.context_id FROM appointment_system.bookings b WHERE b.id=ANY(affected)) ORDER BY c.id FOR UPDATE;
  PERFORM 1 FROM appointment_system.bookings WHERE id=ANY(affected) ORDER BY id FOR UPDATE;
  PERFORM 1 FROM appointment_system.slot_claims WHERE booking_id=ANY(affected) ORDER BY id FOR UPDATE;
  PERFORM 1 FROM appointment_system.payment_orders WHERE booking_id=ANY(affected) ORDER BY booking_id FOR UPDATE;
  UPDATE appointment_system.bookings SET state='expired' WHERE id=ANY(affected);
  UPDATE appointment_system.slot_claims SET released_at=instant WHERE booking_id=ANY(affected) AND released_at IS NULL;
  UPDATE appointment_system.payment_orders SET resolution='never_attempted_abandoned',resolved_at=instant,
   lease_token=NULL,lease_expires_at=NULL,recovery_followup=false WHERE booking_id=ANY(affected);
  UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL WHERE active_checkout_id=ANY(affected);
 END IF;
 UPDATE appointment_system.intake_settings SET merchant_id=p_merchant,payment_mode=p_mode,
  credential_version=p_version,public_open=true WHERE singleton;
 RETURN true;
END $function$;

-- D1. The re-check is due work (C18, D-118; body of 047's copy, the latest, with one more row at the end):
-- lane `payment`, resource `order` (so claim_recovery_turn's choice for that lane, 001:746-747, and the
-- worker contract stay unchanged), due at the earliest `next_check_at` among exactly the rows B3 claims:
-- active, marked `credentials_refused` or `host_keys_missing`, of an astrologer whose route is online in
-- the saved document (A3). The row is present only while such a mark exists, so the free database is
-- woken for nothing else; the claim's 10-minute lease moves `next_check_at` on, so the row follows it.
-- `account_mismatch` is never due (no re-check). The lane list is unchanged.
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
  WHERE ((delivery_jobs.state = ANY (ARRAY['pending'::text, 'processing'::text, 'retry_wait'::text, 'delivery_unknown'::text])) AND (appointment_system.is_email_job(delivery_jobs.kind, delivery_jobs.recipient_role) OR (delivery_jobs.kind = ANY (ARRAY['booking_calendar'::text, 'sheet_booking'::text])) OR ((delivery_jobs.kind = 'booking_cancelled'::text) AND (delivery_jobs.recipient_role = 'calendar'::text))))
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
 HAVING count(*)>0;

-- E. Grants. The team's writers and every entry_ are the owner's only; the marks and the worker's reads
-- are granted to their purposes behind the caller check; journal_provider_event and configure_payment_account
-- keep theirs (CREATE OR REPLACE). The read login gains nothing; the direct route adds nothing here.
DO $block$ DECLARE p regprocedure; BEGIN
 FOR p IN SELECT oid::regprocedure FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname IN
 ('protect_provider_payment_account','provider_payment_route_online','expire_provider_unattempted_holds',
  'configure_provider_payment_account','retire_provider_payment_account','provider_payment_account_state',
  'entry_note_provider_payment_problem','api_note_provider_payment_problem','entry_note_payment_account_mismatch',
  'api_note_payment_account_mismatch','api_claim_provider_payment_check','entry_finish_provider_payment_check',
  'api_finish_provider_payment_check','api_active_provider_payment_accounts','api_find_order_any_merchant','api_booking_exists',
  'entry_close_foreign_payment_event','api_close_foreign_payment_event','journal_provider_event','configure_payment_account') LOOP
  EXECUTE 'REVOKE ALL ON FUNCTION '||p||' FROM PUBLIC';
 END LOOP;
END $block$;
GRANT EXECUTE ON FUNCTION appointment_system.api_note_provider_payment_problem(text,text,text,text,text) TO appointment_system_web_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_note_provider_payment_problem(text,text,text,text,text) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_note_payment_account_mismatch(text,text,text) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_claim_provider_payment_check() TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_finish_provider_payment_check(text,text,text,text,boolean) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_active_provider_payment_accounts() TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_find_order_any_merchant(text) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_booking_exists(uuid) TO appointment_system_worker_access;
GRANT EXECUTE ON FUNCTION appointment_system.api_close_foreign_payment_event(text,text,text,uuid) TO appointment_system_worker_access;
RESET ROLE;
