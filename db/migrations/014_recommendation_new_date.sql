-- Sprint 3: a recommendation may move a work shift to another day of the same week (F-38, F-40).
-- new_date: the new date of a moved work shift; NULL = the shift stays on its day (only the start time changes).
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS new_date DATE;
