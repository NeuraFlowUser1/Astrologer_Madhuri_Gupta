-- 067: format 3's website switches and reviews (G9; chunk 02, lane G3; contract docs/format-3-gains.md sections 10,
-- 12, 13, 15 and docs/format-3-site-catalogue.md; room map section 9.3; build map 09 sections 5, 9, 11). Version 2.0,
-- development and testing.
--
--   G9  two optional members of a format 3 document: `site_catalogue` (1-40 switches {key, group, label, off_text, on})
--       and `reviews` (1-60 reviews {id, name, place, text, stars, shown}); together their words take at most 65,536
--       bytes as written in the document (each text's octet_length(value::text)-2: UTF-8 with JSON's escapes), so the
--       largest document these rules admit stays under the document's 131,072 bytes. Judged by the hook
--       settings_catalogue_valid (065, final here), whose Python twin is site_catalogue.validate_members.
--       The public read serves each switch's `on` (with its words for "off" while it is off) and the shown reviews,
--       through the hook public_catalogue_members (065, final here); public_read_body (065) merges it unchanged.
--       Permissions (room map section 9.3, RD-57): both members are website.save's; a website.change key may change
--       each switch's `on` and each review's `shown`, and nothing else in them; entries added, removed, reworded or
--       reordered are the master's. A client role reads both members whole: plug_settings_projection and
--       plug_settings_merge (063) carry them, and plug_settings_sections (062) compares them entry by entry.
--       Python twins: plug_features.settings_changes, owner_operations.settings_projection / merge_settings through
--       site_catalogue.client_members / merge_client (build map request G3-1).
--
-- Every re-made function comes from its running definition on a database migrated 001-065 (pg_get_functiondef), with
-- only the change its comment names. A document without the two members answers exactly as before everywhere, so no
-- saved document and no public read changes here (nothing to refresh). Plain ASCII (RD-34).

SET LOCAL ROLE appointment_system_owner;

-- =====================================================================================================
-- 1. The hooks, final (gains section 13)
-- =====================================================================================================
-- G9's rules (gains section 10; site_catalogue.validate_members is the Python twin, same vectors in
-- tests/fixtures/format-3-gains/catalogue.json). Absent members are valid; a document carrying either needs its own
-- languages, and anything validate_business_v3 refuses anyway answers false here without raising.
-- Source: 065's hook (`true only when both members are absent`); final form.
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
 IF coalesce(p_spec->'languages' IN ('["hi"]'::jsonb,'["en"]'::jsonb,'["hi","en"]'::jsonb,'["en","hi"]'::jsonb),false) IS NOT TRUE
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

-- G9 in the public read (gains section 10.3; public_read_body merges this into its top level, so the read's revision
-- follows every change): `site_catalogue` as {key: {on, off_text}} with the switch's words for "off" only while it is
-- off (null while on), and `reviews` as the shown reviews in their order, each without `shown`. Labels and groups are
-- the room's words and stay out. A member the document does not carry is not served: a document without either
-- answers {} as before. Vectors: tests/fixtures/format-3-gains/catalogue.json (`public`).
-- Source: 065's hook (`answers {}`); final form.
CREATE OR REPLACE FUNCTION appointment_system.public_catalogue_members(p_spec jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT CASE WHEN jsonb_typeof(p_spec->'site_catalogue')='array' THEN jsonb_build_object('site_catalogue',
   (SELECT coalesce(jsonb_object_agg(s->>'key',jsonb_build_object('on',s->'on','off_text',
     CASE WHEN s->'on'='false'::jsonb THEN s->'off_text' ELSE 'null'::jsonb END)),'{}'::jsonb)
    FROM jsonb_array_elements(p_spec->'site_catalogue') s)) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_spec->'reviews')='array' THEN jsonb_build_object('reviews',
   (SELECT coalesce(jsonb_agg(r-'shown' ORDER BY n),'[]'::jsonb)
    FROM jsonb_array_elements(p_spec->'reviews') WITH ORDINALITY x(r,n) WHERE r->'shown'='true'::jsonb)) ELSE '{}'::jsonb END
$function$;

-- =====================================================================================================
-- 2. What a client role reads and may change (room map section 9.3; gains section 10.4)
-- =====================================================================================================
-- New (G9): a list of objects with unique string `p_field` members, as those members in order; NULL when the value is
-- not one. 062's plug_section_ids with the member named (it keeps `id` for people and services).
CREATE FUNCTION appointment_system.plug_entry_keys(p_value jsonb,p_field text) RETURNS text[]
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $function$
 SELECT CASE WHEN jsonb_typeof(p_value)='array'
  AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p_value) e WHERE jsonb_typeof(e)<>'object'
   OR jsonb_typeof(e->p_field) IS DISTINCT FROM 'string')
  AND (SELECT count(DISTINCT e->>p_field)=count(*) FROM jsonb_array_elements(p_value) e)
 THEN coalesce((SELECT array_agg(x.e->>p_field ORDER BY x.o) FROM jsonb_array_elements(p_value) WITH ORDINALITY x(e,o)),
  '{}'::text[]) END
$function$;

-- G9 (067; room map section 9.3, gains section 10.4): `site_catalogue` and `reviews` compared entry by entry
-- (plug_features._entries is the Python twin); every other member exactly as before.
-- Source: the running definition on a database migrated 001-065 (pg_get_functiondef); last written 062.
CREATE OR REPLACE FUNCTION appointment_system.plug_settings_sections(p_old jsonb, p_new jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE v_found text[]:='{}';v_name text;v_inner text;v_before jsonb;v_after jsonb;v_old_ids text[];v_new_ids text[];
 v_id text;v_old_item jsonb;v_new_item jsonb;v_field text;v_switch text;
BEGIN
 -- Each changed member is noted as 'action|feature', '' standing for none.
 IF jsonb_typeof(p_old) IS DISTINCT FROM 'object' OR jsonb_typeof(p_new) IS DISTINCT FROM 'object' THEN
  v_found:=v_found||'website.save|'::text;
 ELSE
  FOR v_name IN SELECT k FROM (SELECT jsonb_object_keys(p_old) k UNION SELECT jsonb_object_keys(p_new)) s
   ORDER BY k COLLATE "C" LOOP
   v_before:=p_old->v_name;v_after:=p_new->v_name;
   CONTINUE WHEN v_before IS NOT DISTINCT FROM v_after;
   IF v_name='version' THEN
    v_found:=v_found||'|'::text;
   ELSIF v_name IN ('slot_step_minutes','notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes',
    'location','booking_verification','required_contacts') THEN
    v_found:=v_found||'website.save|website.change'::text;
   ELSIF v_name IN ('site','messages') THEN
    IF jsonb_typeof(v_before) IS DISTINCT FROM 'object' OR jsonb_typeof(v_after) IS DISTINCT FROM 'object' THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_before) k UNION SELECT jsonb_object_keys(v_after)) s LOOP
      CONTINUE WHEN v_before->v_inner IS NOT DISTINCT FROM v_after->v_inner;
      IF (v_name='site' AND v_inner IN ('online_payment','offers','enquiry','booking_for_someone_else','birth_details'))
       OR (v_name='messages' AND v_inner='channels') THEN
       v_found:=v_found||'website.save|website.change'::text;
      ELSE v_found:=v_found||'website.save|'::text; END IF;
     END LOOP;
    END IF;
   ELSIF v_name IN ('providers','services') THEN
    v_old_ids:=appointment_system.plug_section_ids(v_before);v_new_ids:=appointment_system.plug_section_ids(v_after);
    IF v_old_ids IS NULL OR v_new_ids IS NULL THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     -- People or services added, removed or reordered: the master's, through fees.save.
     IF v_old_ids IS DISTINCT FROM v_new_ids THEN v_found:=v_found||'fees.save|'::text; END IF;
     FOR v_id IN SELECT unnest(v_old_ids) INTERSECT SELECT unnest(v_new_ids) LOOP
      SELECT e INTO v_old_item FROM jsonb_array_elements(v_before) e WHERE e->>'id'=v_id;
      SELECT e INTO v_new_item FROM jsonb_array_elements(v_after) e WHERE e->>'id'=v_id;
      FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_old_item) k UNION SELECT jsonb_object_keys(v_new_item)) s LOOP
       CONTINUE WHEN v_old_item->v_inner IS NOT DISTINCT FROM v_new_item->v_inner;
       IF (v_name='providers' AND v_inner='shown')
        OR (v_name='services' AND v_inner IN ('enabled','duration_minutes','pricing')) THEN
        v_found:=v_found||'fees.save|fees.change'::text;
       ELSIF (v_name='providers' AND v_inner IN ('names','status','booking'))
        OR (v_name='services' AND v_inner IN ('names','provider_id','required_preparation','meetings','location')) THEN
        v_found:=v_found||'fees.save|'::text;
       ELSIF v_name='providers' AND v_inner='self_service' THEN NULL;
       ELSE v_found:=v_found||'website.save|'::text; END IF;
      END LOOP;
     END LOOP;
    END IF;
   ELSIF v_name IN ('site_catalogue','reviews') THEN
    -- G9 (067): switches matched by `key`, reviews by `id`; entries added, removed or reordered are the master's;
    -- an entry's own switch (`on`, `shown`) a website.change key's; any other member of an entry the master's.
    v_field:=CASE v_name WHEN 'site_catalogue' THEN 'key' ELSE 'id' END;
    v_switch:=CASE v_name WHEN 'site_catalogue' THEN 'on' ELSE 'shown' END;
    v_old_ids:=appointment_system.plug_entry_keys(v_before,v_field);v_new_ids:=appointment_system.plug_entry_keys(v_after,v_field);
    IF v_old_ids IS NULL OR v_new_ids IS NULL THEN
     v_found:=v_found||'website.save|'::text;
    ELSE
     IF v_old_ids IS DISTINCT FROM v_new_ids THEN v_found:=v_found||'website.save|'::text; END IF;
     FOR v_id IN SELECT unnest(v_old_ids) INTERSECT SELECT unnest(v_new_ids) LOOP
      SELECT e INTO v_old_item FROM jsonb_array_elements(v_before) e WHERE e->>v_field=v_id;
      SELECT e INTO v_new_item FROM jsonb_array_elements(v_after) e WHERE e->>v_field=v_id;
      FOR v_inner IN SELECT k FROM (SELECT jsonb_object_keys(v_old_item) k UNION SELECT jsonb_object_keys(v_new_item)) s LOOP
       CONTINUE WHEN v_old_item->v_inner IS NOT DISTINCT FROM v_new_item->v_inner;
       IF v_inner=v_switch THEN v_found:=v_found||'website.save|website.change'::text;
       ELSE v_found:=v_found||'website.save|'::text; END IF;
      END LOOP;
     END LOOP;
    END IF;
   ELSE
    v_found:=v_found||'website.save|'::text;
   END IF;
  END LOOP;
 END IF;
 RETURN appointment_system.plug_section_members(v_found);
END $function$;

-- G9 (067): a client role reads `site_catalogue` and `reviews` whole (the website's own words, website.see;
-- site_catalogue.client_members is the Python twin); everything else exactly as before.
-- Source: the running definition on a database migrated 001-065 (pg_get_functiondef); last written 063.
CREATE OR REPLACE FUNCTION appointment_system.plug_settings_projection(p_doc jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
 SELECT (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(p_doc)
   WHERE key IN ('version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes','notice_minutes',
    'horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification','required_contacts',
    'site_catalogue','reviews'))
  ||CASE WHEN jsonb_typeof(p_doc->'messages')='object' AND p_doc->'messages' ? 'channels'
   THEN jsonb_build_object('messages',jsonb_build_object('channels',p_doc#>'{messages,channels}')) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'providers')='array' THEN jsonb_build_object('providers',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item) WHERE key IN ('id','names','status','shown','timing'))
    ORDER BY place),'[]'::jsonb) FROM jsonb_array_elements(p_doc->'providers') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
  ||CASE WHEN jsonb_typeof(p_doc->'services')='array' THEN jsonb_build_object('services',(SELECT coalesce(jsonb_agg(
    (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(item)
     WHERE key IN ('id','provider_id','names','enabled','duration_minutes','pricing')) ORDER BY place),'[]'::jsonb)
    FROM jsonb_array_elements(p_doc->'services') WITH ORDINALITY listed(item,place))) ELSE '{}'::jsonb END
$function$;

-- G9 (067): a client's `site_catalogue` and `reviews` are taken as sent (it was shown both whole), else kept as
-- saved; plug_settings_sections then decides which changes the key may make (site_catalogue.merge_client is
-- the Python twin). Everything else exactly as before.
-- Source: the running definition on a database migrated 001-065 (pg_get_functiondef); last written 063.
CREATE OR REPLACE FUNCTION appointment_system.plug_settings_merge(p_saved jsonb, p_sent jsonb, p_whole boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 IMMUTABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'appointment_system', 'pg_temp'
AS $function$
DECLARE merged jsonb;name text;list text;keys text[];items jsonb;item jsonb;base jsonb;
BEGIN
 IF jsonb_typeof(p_sent) IS DISTINCT FROM 'object' THEN RETURN p_sent; END IF;
 IF p_whole OR jsonb_typeof(p_saved) IS DISTINCT FROM 'object' THEN merged:=p_sent;
 ELSE
  merged:=p_saved;
  FOREACH name IN ARRAY ARRAY['version','timezone','languages','provider_word','offer_word','meeting','slot_step_minutes',
   'notice_minutes','horizon_days','buffer_before_minutes','buffer_after_minutes','location','site','booking_verification',
   'required_contacts','site_catalogue','reviews'] LOOP
   IF p_sent ? name THEN merged:=jsonb_set(merged,ARRAY[name],p_sent->name,true); END IF;
  END LOOP;
  IF jsonb_typeof(p_sent->'messages')='object' AND p_sent->'messages' ? 'channels' AND jsonb_typeof(merged->'messages')='object' THEN
   merged:=jsonb_set(merged,'{messages,channels}',p_sent#>'{messages,channels}',true); END IF;
  FOR list,keys IN SELECT * FROM (VALUES('providers',ARRAY['id','names','status','shown','timing']),
   ('services',ARRAY['id','provider_id','names','enabled','duration_minutes','pricing'])) lists(list,keys) LOOP
   IF jsonb_typeof(p_sent->list)='array' THEN
    items:='[]'::jsonb;
    FOR item IN SELECT value FROM jsonb_array_elements(p_sent->list) WITH ORDINALITY AS sent(value,place) ORDER BY place LOOP
     IF jsonb_typeof(item)<>'object' THEN items:=items||jsonb_build_array(item); CONTINUE; END IF;
     base:=NULL;
     IF jsonb_typeof(p_saved->list)='array' THEN
      SELECT saved.value INTO base FROM jsonb_array_elements(p_saved->list) WITH ORDINALITY AS saved(value,place)
      WHERE jsonb_typeof(saved.value)='object' AND saved.value->'id'=item->'id' ORDER BY saved.place LIMIT 1;
     END IF;
     SELECT coalesce(base,'{}'::jsonb)||coalesce(jsonb_object_agg(key,value),'{}'::jsonb) INTO base
     FROM jsonb_each(item) WHERE key=ANY(keys);
     items:=items||jsonb_build_array(base);
    END LOOP;
    merged:=jsonb_set(merged,ARRAY[list],items,true);
   END IF;
  END LOOP;
 END IF;
 IF jsonb_typeof(merged#>'{booking_verification,email}')='boolean' AND jsonb_typeof(merged->'required_contacts')='array' THEN
  merged:=jsonb_set(merged,'{required_contacts}',CASE WHEN (merged#>>'{booking_verification,email}')::boolean
    THEN '["email"]'::jsonb ELSE '[]'::jsonb END
   ||coalesce((SELECT jsonb_agg(contact ORDER BY place) FROM jsonb_array_elements(merged->'required_contacts')
    WITH ORDINALITY AS contacts(contact,place) WHERE contact<>'"email"'::jsonb),'[]'::jsonb));
 END IF;
 RETURN merged;
END $function$;

-- =====================================================================================================
-- 3. Grants: the new helper closed to PUBLIC and granted to no login (re-made functions keep theirs)
-- =====================================================================================================
REVOKE ALL ON FUNCTION appointment_system.plug_entry_keys(jsonb,text) FROM PUBLIC;
RESET ROLE;
