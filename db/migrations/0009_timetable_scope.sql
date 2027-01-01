-- 0009 timetable: the whole-section vs own-group trigger must not fire for the
-- same group key. The unique constraint (version, slot, section, group) reports
-- that case; the trigger reports only different keys where one is the whole section.
CREATE OR REPLACE FUNCTION timetable_section_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE clash uuid;
BEGIN
    SELECT id INTO clash FROM meeting_slot
     WHERE version_id = NEW.version_id
       AND slot_id = NEW.slot_id
       AND section_id = NEW.section_id
       AND group_key <> NEW.group_key
       AND (group_key = '*' OR NEW.group_key = '*')
       AND id <> NEW.id
     LIMIT 1;
    IF clash IS NOT NULL THEN
        RAISE EXCEPTION 'section % already has a meeting in this slot', NEW.section_id
            USING ERRCODE = '23505', CONSTRAINT = 'meeting_slot_section_scope';
    END IF;
    RETURN NEW;
END;
$$;
