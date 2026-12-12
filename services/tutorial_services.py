from enum import Enum

from sqlalchemy.dialects.postgresql import insert


class TutorialType(str, Enum):
    BATTLE = "battle"


# Active progress belongs to the current process. A player can run one tutorial at a time.
ACTIVE_TUTORIALS: set[int] = set()


def _completion_store():
    from database.sessionmaker import Session
    from models.users_model import TutorialCompletion

    return Session, TutorialCompletion


def tutorial_completed(user_id: int, tutorial_type: TutorialType) -> bool:
    Session, TutorialCompletion = _completion_store()
    with Session() as session:
        return session.get(TutorialCompletion, (user_id, tutorial_type.value)) is not None


def complete_tutorial(user_id: int, tutorial_type: TutorialType) -> bool:
    """Record completion and return True only for the first successful completion."""
    Session, TutorialCompletion = _completion_store()
    with Session.begin() as session:
        first_completion = session.scalar(
            insert(TutorialCompletion)
            .values(user_id=user_id, tutorial_type=tutorial_type.value)
            .on_conflict_do_nothing(index_elements=[TutorialCompletion.user_id, TutorialCompletion.tutorial_type])
            .returning(TutorialCompletion.user_id)
        )
        # Any future first-completion reward belongs in this same transaction.
    return first_completion is not None
