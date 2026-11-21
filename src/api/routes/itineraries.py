import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.models import ItineraryOut
from src.auth.deps import get_current_user
from src.db.models import Itinerary, User
from src.db.session import get_db

router = APIRouter(prefix="/itineraries", tags=["itineraries"])


@router.get("", response_model=list[ItineraryOut])
async def list_itineraries(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Trips the agent saved for the caller, soonest departure first."""
    rows = await db.scalars(
        select(Itinerary).where(Itinerary.user_id == user.id).order_by(Itinerary.departure_date)
    )
    return list(rows)


@router.delete("/{itinerary_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_itinerary(
    itinerary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # ownership is part of the query, same pattern as conversations: others get a plain 404
    itinerary = await db.scalar(
        select(Itinerary).where(Itinerary.id == itinerary_id, Itinerary.user_id == user.id)
    )
    if itinerary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Itinerary not found")
    await db.delete(itinerary)
    await db.commit()
