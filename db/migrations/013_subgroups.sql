-- Sprint 3: subgroups of a class and switching to another group (F-38, F-40).
-- subgroup: the "Pogrupis" column of the timetable (0 = the whole stream); is_active: the student attends this
-- class (FALSE = a class of another subgroup that is kept only as an alternative for a recommendation).
ALTER TABLE study_events ADD COLUMN IF NOT EXISTS subgroup SMALLINT NOT NULL DEFAULT 0;
ALTER TABLE study_events ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TYPE recommendation_type ADD VALUE IF NOT EXISTS 'KEISTI_GRUPE';

-- A group switch: study_event_id is the class attended now, switch_to_event_id the same subject and type in another subgroup.
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS switch_to_event_id INTEGER
    REFERENCES study_events(id) ON DELETE CASCADE;
ALTER TABLE recommendations DROP CONSTRAINT IF EXISTS recommendation_switch_target;
ALTER TABLE recommendations ADD CONSTRAINT recommendation_switch_target CHECK (
    (recommendation_type::text = 'KEISTI_GRUPE') = (switch_to_event_id IS NOT NULL)
    AND (recommendation_type::text <> 'KEISTI_GRUPE' OR study_event_id IS NOT NULL)
);
