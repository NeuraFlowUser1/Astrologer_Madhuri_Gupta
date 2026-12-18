-- Room session 06, lane S (its plan, sections 17
-- and 22, Q3 (d); decision RD-121; contract `docs/room-plug.md` sections 7 and 15.2): a profile save keeps a person's
-- saved `hours` and `contact_hours` when the body leaves them out, as it already keeps `contact` and `answering_phone`
-- (070, review M1). So `website.save`'s profile part may send a person's contact lines alone, and a key that may change
-- the Website screen but does not see Hours saves them without reading her hours first. `plug.hello` names the plug
-- feature `filled_profile` (`plug_features.PLUG_FEATURES`, Python only).
--
-- plug_profile_filled is the only function re-made. Its callers are unchanged:
--   * plug_open (070) compares the saved profile with the filled one, so `website.save` with the hours left out
--     changes only its own members (and `hours.save` with the hours left out changes nothing);
--   * save_provider_profile_body (070) fills from a copy holding only the saved contact lines, so a profile reaching it
--     without `hours` is still checked whole and refused (the plug's Python layer, `plug_features.filled_profile`,
--     fills all four before an owner-scope save; a team member's own save sends what it was given, as before);
--   * its replay check compares a stored operation's whole `after` with the body filled from it, as before.
-- Nothing else changes: no table, column, timer, schedule or grant, and nothing names who changed something (RD-49).
SET LOCAL ROLE appointment_system_owner;

-- Re-made from its running definition (070_staff_own.sql, section 1). Change, marked "083": `contact_hours` and
-- `hours` are filled like the contact lines. The twin of `plug_features.filled_profile` (shared vectors in
-- `tests/fixtures/plug/sections.json`, `filled`). Owner-only, as `plug_profile_sections`.
CREATE OR REPLACE FUNCTION appointment_system.plug_profile_filled(p_old jsonb,p_new jsonb) RETURNS jsonb
 LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path TO 'pg_catalog','appointment_system','pg_temp'
AS $function$
 SELECT CASE WHEN jsonb_typeof(p_old)='object' AND jsonb_typeof(p_new)='object'
  -- 083: the four profile members (070: the contact lines only).
  THEN coalesce((SELECT jsonb_object_agg(k,p_old->k) FROM unnest(ARRAY['answering_phone','contact','contact_hours','hours']) k
   WHERE p_old ? k AND NOT p_new ? k),'{}'::jsonb)||p_new
  ELSE p_new END
$function$;
REVOKE ALL ON FUNCTION appointment_system.plug_profile_filled(jsonb,jsonb) FROM PUBLIC;
