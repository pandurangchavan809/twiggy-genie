"""What Genie remembers within one conversation. Stored as JSON in the conversations table."""
import uuid

from pydantic import BaseModel, Field

from ..db import SessionLocal, utcnow
from ..guardrails import Constraints
from ..models import Conversation


class PendingOrder(BaseModel):
    """Set only when the last thing Genie said was "shall I place this order?"."""
    confirmation_id: str
    total: int


class ChatState(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    messages: list[dict] = []          # plain user / assistant text, newest last
    diet: str = "nonveg"               # limits stated in this chat; can only tighten the profile
    allergens: list[str] = []
    options: list[dict] = []           # dishes last shown, so "the second one" works
    picked_from: list[dict] = []       # that list once a dish was taken from it, for "the second one too"
    quantity: int = 1                  # how many the user asked for when those were shown
    pending: PendingOrder | None = None
    just_asked: bool = False           # the last turn was a clarifying question: do not ask twice in a row
    replace_with: dict | None = None   # the dish waiting for "yes, empty my cart"

    @property
    def rules(self) -> Constraints:
        return Constraints(self.diet, frozenset(self.allergens))

    def remember(self, role: str, text: str) -> None:
        self.messages = [*self.messages, {"role": role, "content": text[:1500]}][-14:]


def load(user_id: str, conversation_id: str | None) -> ChatState:
    if conversation_id:
        with SessionLocal() as db:
            row = db.get(Conversation, conversation_id)
            if row and row.user_id == user_id:
                return ChatState(**row.state)
    return ChatState()


def save(user_id: str, state: ChatState) -> None:
    with SessionLocal() as db:
        db.merge(Conversation(id=state.id, user_id=user_id, state=state.model_dump(), updated_at=utcnow()))
        db.commit()
