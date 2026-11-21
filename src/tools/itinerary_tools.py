"""The agent's only tool that WRITES data: saving a trip for the logged-in user."""
import uuid
from datetime import date

from sqlalchemy import select

from src.db.models import Itinerary
from src.db.session import SessionLocal


class ItineraryTools:
    """
    Built fresh for each request, already knowing WHO is chatting and in WHICH conversation.

    The model never supplies a user id. If it did, a prompt-injected or confused model could
    save trips into somebody else's account. Identity comes from the authenticated request.
    """

    def __init__(self, user_id: uuid.UUID, conversation_id: uuid.UUID, session_factory=SessionLocal):
        self.user_id = user_id
        self.conversation_id = conversation_id
        self._session_factory = session_factory

    async def save_itinerary(
        self,
        title: str,
        destination: str,
        departure_date: date,
        return_date: date | None = None,
        summary: str | None = None,
    ) -> dict:
        # Its own short-lived database session: the request's session is not open during the agent run.
        async with self._session_factory() as db:
            # Idempotent: if the model calls this twice for the same trip (it happens), keep one row.
            existing = await db.scalar(
                select(Itinerary).where(
                    Itinerary.user_id == self.user_id,
                    Itinerary.destination == destination,
                    Itinerary.departure_date == departure_date,
                    Itinerary.return_date == return_date,
                )
            )
            if existing:
                return {"success": True, "already_saved": True, "itinerary_id": str(existing.id)}

            itinerary = Itinerary(
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                title=title,
                destination=destination,
                departure_date=departure_date,
                return_date=return_date,
                summary=summary,
            )
            db.add(itinerary)
            await db.commit()
            return {
                "success": True,
                "already_saved": False,
                "itinerary_id": str(itinerary.id),
                "message": f"Saved '{title}' to the user's itineraries.",
            }
