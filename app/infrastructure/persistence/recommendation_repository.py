from datetime import date

from app.domain.entities import Recommendation, RecommendationStatus, RecommendationType
from app.infrastructure.database import Database

_COLUMNS = """id, user_id, week_start, recommendation_type, study_event_id, work_shift_id, new_start_time,
              free_time_change, conflict_change, status, notes, explanation, created_at, switch_to_event_id, new_date"""


def _to_recommendation(row: dict) -> Recommendation:
    return Recommendation(
        id=row["id"],
        user_id=row["user_id"],
        week_start=row["week_start"],
        recommendation_type=RecommendationType(row["recommendation_type"]),
        study_event_id=row["study_event_id"],
        work_shift_id=row["work_shift_id"],
        new_start_time=row["new_start_time"],
        free_time_change=row["free_time_change"],
        conflict_change=row["conflict_change"],
        status=RecommendationStatus(row["status"]),
        notes=row["notes"],
        explanation=row["explanation"],
        created_at=row["created_at"],
        switch_to_event_id=row["switch_to_event_id"],
        new_date=row["new_date"],
    )


class PostgresRecommendationRepository:
    def __init__(self, database: Database):
        self._db = database

    def add(self, recommendation: Recommendation) -> Recommendation:
        with self._db.cursor(commit=True) as cur:
            cur.execute(
                f"""
                INSERT INTO recommendations
                    (user_id, week_start, recommendation_type, study_event_id, work_shift_id, new_start_time,
                     free_time_change, conflict_change, status, notes, explanation, switch_to_event_id, new_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {_COLUMNS}
                """,
                (
                    recommendation.user_id,
                    recommendation.week_start,
                    recommendation.recommendation_type.value,
                    recommendation.study_event_id,
                    recommendation.work_shift_id,
                    recommendation.new_start_time,
                    recommendation.free_time_change,
                    recommendation.conflict_change,
                    recommendation.status.value,
                    recommendation.notes,
                    recommendation.explanation,
                    recommendation.switch_to_event_id,
                    recommendation.new_date,
                ),
            )
            return _to_recommendation(cur.fetchone())

    def get(self, user_id: int, recommendation_id: int) -> Recommendation | None:
        with self._db.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM recommendations WHERE id = %s AND user_id = %s", (recommendation_id, user_id)
            )
            row = cur.fetchone()
        return _to_recommendation(row) if row else None

    def list_for_week(self, user_id: int, week_start: date) -> list[Recommendation]:
        with self._db.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM recommendations WHERE user_id = %s AND week_start = %s ORDER BY id",
                (user_id, week_start),
            )
            return [_to_recommendation(row) for row in cur.fetchall()]

    def set_status(
        self, user_id: int, recommendation_id: int, status: RecommendationStatus, notes: str | None = None
    ) -> None:
        with self._db.cursor(commit=True) as cur:
            cur.execute(
                "UPDATE recommendations SET status = %s, notes = COALESCE(%s, notes) WHERE id = %s AND user_id = %s",
                (status.value, notes, recommendation_id, user_id),
            )
