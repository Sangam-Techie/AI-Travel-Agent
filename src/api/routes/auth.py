import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.models import LoginRequest, RegisterRequest, TokenResponse, UserOut
from src.api.ratelimit import limit_login
from src.auth.deps import get_current_user
from src.auth.security import DUMMY_HASH, create_access_token, hash_password, verify_password
from src.db.models import User
from src.db.session import get_db

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)):
    email = body.email.lower()

    exists = await db.scalar(select(User.id).where(User.email == email))
    if exists:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    # hashing is deliberately slow CPU work: run it in a thread so it can't freeze the event loop
    password_hash = await asyncio.to_thread(hash_password, body.password)
    user = User(email=email, password_hash=password_hash)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as e:
        # two requests registered the same email at the same moment; the unique index caught it
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        ) from e
    return user


@router.post("/login", response_model=TokenResponse)
async def login(request: Request, body: LoginRequest, db: AsyncSession = Depends(get_db)):
    limit_login(request, body.email)
    user = await db.scalar(select(User).where(User.email == body.email.lower()))

    # Always run one password check, and give the same error for "unknown email" and
    # "wrong password", so the endpoint can't be used to discover which emails exist.
    password_ok = await asyncio.to_thread(
        verify_password, body.password, user.password_hash if user else DUMMY_HASH
    )
    if user is None or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user
