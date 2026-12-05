-- Sprint 3: AI recommendations for changing the schedule (F-38..F-42, N-50..N-54).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'recommendation_type') THEN
        CREATE TYPE recommendation_type AS ENUM ('PERKELTI', 'ISIMTI');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'recommendation_status') THEN
        CREATE TYPE recommendation_status AS ENUM ('PASIULYTA', 'PRIIMTA', 'ATMESTA');
    END IF;
END $$;

-- The AI request log gets a type for recommendation requests.
ALTER TYPE ai_request_type ADD VALUE IF NOT EXISTS 'REKOMENDACIJA';

-- A recommendation belongs to one user and refers to exactly one study event or work shift of the chosen week.
-- It disappears with the record it refers to and with the user (ON DELETE CASCADE, F-35).
CREATE TABLE IF NOT EXISTS recommendations (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_start DATE NOT NULL,
    recommendation_type recommendation_type NOT NULL,
    study_event_id INTEGER REFERENCES study_events(id) ON DELETE CASCADE,
    work_shift_id INTEGER REFERENCES work_shifts(id) ON DELETE CASCADE,
    new_start_time TIME,
    free_time_change INTEGER NOT NULL DEFAULT 0,
    conflict_change INTEGER NOT NULL DEFAULT 0,
    status recommendation_status NOT NULL DEFAULT 'PASIULYTA',
    notes VARCHAR(500),
    explanation TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT now(),
    CONSTRAINT recommendation_one_target CHECK (num_nonnulls(study_event_id, work_shift_id) = 1),
    CONSTRAINT recommendation_move_time CHECK (recommendation_type <> 'PERKELTI' OR new_start_time IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_recommendations_user_week ON recommendations(user_id, week_start);
