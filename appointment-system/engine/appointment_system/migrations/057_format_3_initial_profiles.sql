-- Each provider's own row filled once, at first installation, from the installation's own settings folder
-- (Project 005, priority 1 order 3, the booking panel and the switch; lane E4). After `initialize` every
-- format 3 row is empty (configure_installation, latest copy 041:747, inserts the rows with no hours and no
-- contact line); until now only the company area's save (save_provider_profile, 041:607, a company session and
-- its CSRF) could fill them, so a fresh installation listed every provider without a contact line or hours.
-- initialize_provider_profiles is the set-up step's own extension ("initialize writes the initial business
-- settings"): the set-up login (BOOKING_MIGRATION_DATABASE_URL, a member of appointment_system_owner) fills
-- each row that was never saved, with exactly the columns and the change record a company save writes.
-- It never overwrites a saved row: a row already saved with the same content is `existing` (a repeat is
-- harmless); a row already saved with other content refuses the whole call and nothing is written (the
-- company's decisions stand). Docs: docs/format-3-initial-profiles.md; the tool: tools/initialize_profiles.py.
-- Versions 1 and 2 are untouched: nothing earlier is re-made, and the function refuses any saved document that
-- is not format 3. Earlier migrations and saved records stay unchanged; the read does not change here.
SET LOCAL ROLE appointment_system_owner;
SELECT pg_advisory_xact_lock(83124,5);
SELECT pg_advisory_xact_lock(83124,4);

-- p_profiles: an object whose keys are exactly the saved document's provider ids, each value her row as the
-- company save takes it (provider_profile_valid, 041:381: hours, contact_hours, contact, answering_phone).
-- Who may call: the set-up login only. EXECUTE is the owner's alone (PUBLIC revoked below, no grant), which the
-- set-up login holds through its membership in appointment_system_owner (001:11); a registered application
-- login is refused even if a membership were added by mistake (as require_registered_caller, 004:79-80).
-- Locks (S16): set-up's own maintenance order, as initialize takes it (tools/setup.py owner(), 041:797):
-- 83124/5 then 83124/4 exclusive, intake_settings FOR UPDATE (so no settings save or profile save can run
-- between the check and the write), her rows FOR UPDATE in provider-id order, public_read_state last.
-- "Never saved" = the row as configure_installation left it: revision 1, updated_by 'installation' and no
-- change record. Such a row whose content already equals the file is left as it is (nothing to change).
-- Each filled row: revision 1 -> 2, the four columns save_provider_profile writes (041:643-645), updated_by and
-- the change record's actor 'setup:' || sha256(set-up login), reason 'initial set-up', before = the empty row,
-- after = the file's row (041:646-648). A later company save then continues from revision 2.
-- Answers {status: initialized|existing, providers: n} (n = the providers whose row now holds the file's row,
-- every listed provider). Refusals, as the company save's (service_control.py REFUSALS):
--   42501 owner setup required                 not the set-up login
--   P0422 invalid provider profile             not an object, keys not exactly her ids, or a row invalid
--   P0422 settings version not supported here  no installation, or the saved document is not format 3
--   P0409 provider profile changed             a row already saved with other content (nothing written)
CREATE FUNCTION appointment_system.initialize_provider_profiles(p_profiles jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$
DECLARE config appointment_system.intake_settings%ROWTYPE; spec jsonb; ids text[]; provider text;
 saved appointment_system.provider_profiles%ROWTYPE; present jsonb; wanted jsonb; actor text; filled integer:=0;
BEGIN
 IF NOT pg_has_role(session_user,'appointment_system_owner','MEMBER')
  OR EXISTS(SELECT 1 FROM appointment_system.caller_logins WHERE login_role=session_user) THEN
  RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='owner setup required'; END IF;
 IF jsonb_typeof(p_profiles) IS DISTINCT FROM 'object' THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM pg_advisory_xact_lock(83124,5);
 PERFORM pg_advisory_xact_lock(83124,4);
 SELECT * INTO config FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;
 SELECT specification INTO spec FROM appointment_system.booking_policies WHERE version=config.policy_version;
 IF spec->'version' IS DISTINCT FROM '3'::jsonb THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;
 SELECT coalesce(array_agg(item->>'id'),ARRAY[]::text[]) INTO ids FROM jsonb_array_elements(spec->'providers') item;
 -- Exactly her ids (both sides hold unique ids): as many keys as providers, and no key that is not one.
 IF (SELECT count(*) FROM jsonb_object_keys(p_profiles))<>cardinality(ids)
  OR EXISTS(SELECT 1 FROM jsonb_object_keys(p_profiles) k WHERE NOT k=ANY(ids))
  OR EXISTS(SELECT 1 FROM jsonb_each(p_profiles) entry WHERE appointment_system.provider_profile_valid(entry.value) IS DISTINCT FROM true) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 PERFORM 1 FROM appointment_system.provider_profiles WHERE provider_id=ANY(ids) ORDER BY provider_id FOR UPDATE;
 IF (SELECT count(*) FROM appointment_system.provider_profiles WHERE provider_id=ANY(ids))<>cardinality(ids) THEN
  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='invalid provider profile'; END IF;
 -- First every row is judged, then any is written: one row saved with other content refuses them all.
 FOR provider IN SELECT x FROM unnest(ids) x ORDER BY x LOOP
  SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=provider;
  present:=jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,'contact',saved.contact,
   'answering_phone',saved.answering_phone);
  IF present IS DISTINCT FROM p_profiles->provider AND NOT (saved.revision=1 AND saved.updated_by='installation'
   AND NOT EXISTS(SELECT 1 FROM appointment_system.provider_profile_actions WHERE provider_id=provider)) THEN
   RAISE EXCEPTION USING ERRCODE='P0409',MESSAGE='provider profile changed'; END IF;
 END LOOP;
 actor:='setup:'||encode(sha256(convert_to(session_user::text,'UTF8')),'hex');
 FOR provider IN SELECT x FROM unnest(ids) x ORDER BY x LOOP
  SELECT * INTO saved FROM appointment_system.provider_profiles WHERE provider_id=provider;
  present:=jsonb_build_object('hours',saved.hours,'contact_hours',saved.contact_hours,'contact',saved.contact,
   'answering_phone',saved.answering_phone);
  wanted:=p_profiles->provider;
  CONTINUE WHEN present IS NOT DISTINCT FROM wanted;
  -- Only a never-saved row reaches here (judged above). Her completeness rule of the company save (041:639-642)
  -- cannot refuse: a never-saved row is never complete (no hours, no shown line), so it is not repeated.
  UPDATE appointment_system.provider_profiles SET revision=revision+1,hours=wanted->'hours',contact_hours=wanted->'contact_hours',
   contact=wanted->'contact',answering_phone=(wanted->>'answering_phone')::boolean,updated_by=actor,updated_at=clock_timestamp()
  WHERE provider_id=provider;
  INSERT INTO appointment_system.provider_profile_actions(operation_id,provider_id,actor,expected_revision,revision,before,after,reason)
  VALUES(gen_random_uuid(),provider,actor,saved.revision,saved.revision+1,present,wanted,'initial set-up');
  filled:=filled+1;
 END LOOP;
 -- S16, last: public_read_state after intake_settings and her rows (migration 042), only when a row changed.
 IF filled>0 THEN PERFORM appointment_system.refresh_public_read(); END IF;
 RETURN jsonb_build_object('status',CASE WHEN filled>0 THEN 'initialized' ELSE 'existing' END,'providers',cardinality(ids));
END $$;

REVOKE ALL ON FUNCTION appointment_system.initialize_provider_profiles(jsonb) FROM PUBLIC;
RESET ROLE;
