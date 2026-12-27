import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.logging import get_logger
from app.core.recovery import recovery_mode
from app.core.security import JWTUtils, PasswordUtils
from app.domains.auth.dependencies import get_current_user, require_admin, security
from app.domains.auth.refresh_intent import RefreshIntents
from app.domains.auth.session_lifecycle import SessionLifecycle, subject
from app.domains.auth.session_store import SqlSessionFamilies
from app.domains.auth.models import ActivityLog, User, UserProfile, UserRole
from app.domains.auth.schemas import (
    GoogleSignInRequest,
    ForgotPasswordRequest,
    LoginResponse,
    RefreshTokenRequest,
    RegisterResponse,
    ResetPasswordRequest,
    TokenResponse,
    UpdatePasswordRequest,
    UpdateProfileRequest,
    ProfilePreferencesResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    WebSocketTicketResponse,
)
from app.domains.auth.websocket_tickets import (
    WEBSOCKET_TICKET_TTL_SECONDS,
    issue_websocket_ticket,
)
from app.domains.auth.workflow_models import StageModelSelection, read_stage_models, save_stage_models
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from app.domains.auth.strategy_preferences import router as strategy_preferences_router
from app.domains.auth.theme_preferences import router as theme_preferences_router
from app.domains.auth.tasks import send_reset_password_email_task
from app.infrastructure.database.session import get_async_db
from app.shared.exceptions import NotFoundException, ValidationException

router = APIRouter(prefix="/auth", tags=["auth"])
router.include_router(strategy_preferences_router)
router.include_router(theme_preferences_router)
logger = get_logger(__name__)


@router.get("/google/config")
async def google_config(db: AsyncSession = Depends(get_async_db)):
    from app.domains.auth.google_signin import google_signin_client_id

    client_id = await google_signin_client_id(db)
    return {"client_id": client_id, "enabled": bool(client_id)}


@router.post("/google", response_model=LoginResponse)
async def google_login(request: GoogleSignInRequest, db: AsyncSession = Depends(get_async_db)):
    from app.domains.auth.google_signin import (
        google_signin_client_id, resolve_google_user, verify_google_identity,
    )

    client_id = await google_signin_client_id(db)
    email = await run_in_threadpool(verify_google_identity, request.credential, client_id)
    user = await resolve_google_user(db, email)
    # Only the successfully verified Google credential and unique active account
    # resolution above may establish verification for a pre-existing account.
    if not user.is_verified:
        user.is_verified = True
        db.add(ActivityLog(user_id=user.id, action="email_verified",
                           details="Email verified by successful Google sign-in"))
    user.last_login = datetime.utcnow()
    db.add(ActivityLog(user_id=user.id, action="login", details="User logged in with Google"))
    tokens = await SessionLifecycle(SqlSessionFamilies(db)).issue(user)
    await db.commit()
    return LoginResponse(
        access_token=tokens["access_token"], refresh_token=tokens["refresh_token"],
        token_type="bearer", user=UserResponse.model_validate(user), expires_in=900,
    )


@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
async def register(request: UserRegisterRequest, db: AsyncSession = Depends(get_async_db)):
    # This address belongs to the existing owner. Public registration cannot
    # provision a password for it or create a case variant that breaks Google linking.
    if request.email.lower() == OWNER_EMAIL:
        raise ValidationException("Email or username already registered", {"field": "email"})
    result = await db.execute(
        select(User).where((User.email == request.email) | (User.username == request.username))
    )
    existing = result.scalar_one_or_none()
    if existing:
        field = "email" if str(existing.email) == request.email else "username"
        raise ValidationException("Email or username already registered", {"field": field})

    if len(request.password) < 8:
        raise ValidationException("Password must be at least 8 characters")
    if not any(c.isupper() for c in request.password):
        raise ValidationException("Password must contain uppercase letter")
    if not any(c.islower() for c in request.password):
        raise ValidationException("Password must contain lowercase letter")
    if not any(c.isdigit() for c in request.password):
        raise ValidationException("Password must contain digit")

    try:
        password_hash = PasswordUtils.hash_password(request.password)
    except ValueError as e:
        if "longer than 72 bytes" in str(e):
            raise HTTPException(400, detail="Password is too long (max 72 chars)")
        raise HTTPException(400, detail=f"Invalid password: {e}")

    user = User(
        email=request.email,
        username=request.username,
        password_hash=password_hash,
        full_name=request.full_name,
        role=UserRole.USER,
        is_active=True,
        is_verified=False,
    )
    db.add(user)
    await db.flush()
    db.add(UserProfile(user_id=user.id))
    db.add(ActivityLog(user_id=user.id, action="register", details="User registered"))
    await db.commit()

    logger.info("New user registered: %s", user.email)
    return RegisterResponse(id=user.id, email=user.email, username=user.username)


@router.post("/login", response_model=LoginResponse)
async def login(request: UserLoginRequest, db: AsyncSession = Depends(get_async_db)):
    if request.email:
        result = await db.execute(
            select(User).where(User.email == request.email).options(selectinload(User.profile)).with_for_update(of=User)
        )
    elif request.username:
        result = await db.execute(
            select(User).where(User.username == request.username).options(selectinload(User.profile)).with_for_update(of=User)
        )
    else:
        raise ValidationException("Either email or username is required")

    user = result.scalar_one_or_none()
    if not user or not PasswordUtils.verify_password(request.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="User account is inactive")

    user.last_login = datetime.utcnow()
    db.add(ActivityLog(user_id=user.id, action="login", details="User logged in"))
    tokens = await SessionLifecycle(SqlSessionFamilies(db)).issue(user)
    await db.commit()
    return LoginResponse(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        token_type="bearer",
        user=UserResponse.model_validate(user),
        expires_in=900,
    )


@router.post("/refresh", response_model=LoginResponse)
async def refresh_token(request: RefreshTokenRequest, db: AsyncSession = Depends(get_async_db)):
    user, tokens = await SessionLifecycle(SqlSessionFamilies(db)).rotate(request.refresh_token, request.intent_nonce)
    await db.commit()
    return LoginResponse(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        token_type="bearer",
        user=UserResponse.model_validate(user),
        expires_in=900,
    )


@router.post("/refresh-intent")
async def claim_refresh_intent(request: RefreshTokenRequest, db: AsyncSession = Depends(get_async_db)):
    nonce = await RefreshIntents(SqlSessionFamilies(db)).claim(request.refresh_token)
    await db.commit()
    return {"intent_nonce": nonce}


@router.post("/browser-refresh", response_model=TokenResponse)
async def browser_refresh(request: RefreshTokenRequest, db: AsyncSession = Depends(get_async_db)):
    tokens = await RefreshIntents(SqlSessionFamilies(db)).prepare_browser_refresh(request.refresh_token)
    await db.commit()
    return tokens


@router.post("/logout")
async def logout(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    payload = JWTUtils.verify_access_token(credentials.credentials) if credentials else None
    if not payload:
        raise HTTPException(401, detail="Not authenticated")
    await SessionLifecycle(SqlSessionFamilies(db)).revoke_current(payload)
    db.add(ActivityLog(user_id=current_user.id, action="logout", details="User logged out"))
    await db.commit()
    return {"message": "Logged out successfully", "session_revocation": "confirmed"}


@router.post("/logout-refresh")
async def logout_refresh(request: RefreshTokenRequest, db: AsyncSession = Depends(get_async_db)):
    # Revocation needs no replacement credentials and must not compete for a
    # refresh intent when access has expired. A signed, unexpired family-bound
    # refresh credential can only revoke its own family, never authorize data.
    payload = JWTUtils.verify_refresh_token(request.refresh_token)
    if payload is None:
        raise HTTPException(401, detail="Not authenticated")
    await SessionLifecycle(SqlSessionFamilies(db)).revoke_current(payload)
    db.add(ActivityLog(user_id=subject(payload), action="logout", details="User logged out"))
    await db.commit()
    return {"message": "Logged out successfully", "session_revocation": "confirmed"}


@router.post("/websocket-ticket", response_model=WebSocketTicketResponse)
async def create_websocket_ticket(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user: User = Depends(get_current_user),
):
    payload = JWTUtils.verify_access_token(credentials.credentials) if credentials else None
    if not payload or "sid" not in payload:
        raise HTTPException(401, detail="Not authenticated")
    return WebSocketTicketResponse(
        ticket=await issue_websocket_ticket(current_user.id, payload["sid"], payload["exp"]),
        expires_in=WEBSOCKET_TICKET_TTL_SECONDS,
    )


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: User = Depends(get_current_user),
):
    return UserResponse.model_validate(current_user)


@router.post("/forgot-password")
async def forgot_password(
    request: ForgotPasswordRequest, db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(User).where(User.email == request.email))
    user = result.scalar_one_or_none()
    if user:
        token = secrets.token_urlsafe(32)
        user.reset_password_token = token
        user.reset_password_expires = datetime.utcnow() + timedelta(hours=1)
        await db.commit()
        send_reset_password_email_task.delay(user.email, token)
    # Always return success to prevent user enumeration
    return {"message": "If an account with that email exists, a password reset link has been sent."}


@router.post("/reset-password")
async def reset_password(
    request: ResetPasswordRequest, db: AsyncSession = Depends(get_async_db)
):
    if request.new_password != request.confirm_password:
        raise ValidationException("Passwords do not match")

    result = await db.execute(
        select(User).where(
            User.reset_password_token == request.token,
            User.reset_password_expires > datetime.utcnow(),
        ).with_for_update(of=User).execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if not user:
        raise ValidationException("Invalid or expired reset token")

    user.password_hash = PasswordUtils.hash_password(request.new_password)
    user.reset_password_token = None
    user.reset_password_expires = None
    await SessionLifecycle(SqlSessionFamilies(db)).revoke_all(user.id)
    db.add(ActivityLog(user_id=user.id, action="reset_password", details="Password reset via token"))
    await db.commit()

    return {"message": "Password reset successful"}


@router.put("/password")
async def update_password(
    request: UpdatePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    current_user = await SqlSessionFamilies(db).lock_user(current_user.id)
    if current_user is None or not current_user.is_active:
        raise HTTPException(401, detail="Not authenticated")
    if not PasswordUtils.verify_password(request.current_password, current_user.password_hash):
        raise ValidationException("Current password is incorrect")
    if request.new_password != request.confirm_password:
        raise ValidationException("Passwords do not match")
    if request.new_password == request.current_password:
        raise ValidationException("New password must be different from current password")

    current_user.password_hash = PasswordUtils.hash_password(request.new_password)
    await SessionLifecycle(SqlSessionFamilies(db)).revoke_all(current_user.id)
    db.add(ActivityLog(user_id=current_user.id, action="change_password", details="Password changed"))
    await db.commit()

    return {"message": "Password updated successfully"}


@router.get("/profile/workflow-models", response_model=dict[str, list[str]])
async def get_workflow_models(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    return await read_stage_models(db, current_user.id)


@router.put("/profile/workflow-models", response_model=StageModelSelection)
async def update_workflow_models(
    selection: StageModelSelection,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    await save_stage_models(db, current_user.id, selection)
    return selection


@router.get("/profile", response_model=ProfilePreferencesResponse)
async def get_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    result = await db.execute(
        select(UserProfile).where(UserProfile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise NotFoundException("User profile not found")
    return ProfilePreferencesResponse(
        preferences_writable=not recovery_mode(),
        theme_writable=True,
        full_name=current_user.full_name,
        avatar_url=profile.avatar_url,
        bio=profile.bio,
        timezone=profile.timezone,
        notification_preferences=profile.notification_preferences,
        theme_preference=profile.theme_preference,
        zerodha_buy_threshold=profile.zerodha_buy_threshold,
        indmoney_buy_threshold=profile.indmoney_buy_threshold,
    )


@router.put("/profile")
async def update_profile(
    request: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    if request.full_name is not None:
        current_user.full_name = request.full_name

    result = await db.execute(
        select(UserProfile).where(UserProfile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.add(profile)

    for field in (
        "avatar_url",
        "bio",
        "timezone",
        "notification_preferences",
        "theme_preference",
        "zerodha_buy_threshold",
        "indmoney_buy_threshold",
    ):
        val = getattr(request, field)
        if val is not None:
            setattr(profile, field, val)

    db.add(ActivityLog(user_id=current_user.id, action="update_profile", details="Profile updated"))
    await db.commit()

    return {"message": "Profile updated successfully"}

