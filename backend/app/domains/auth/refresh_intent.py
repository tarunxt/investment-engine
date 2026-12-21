"""Coordinate legacy refresh reservations and browser-acknowledged renewal."""
from datetime import datetime, timedelta
import secrets
from fastapi import HTTPException
from app.core.security import ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_DAYS, JWTUtils
from .session_lifecycle import confirm_browser_refresh, denied, digest, subject, session_id


class RefreshIntents:
    def __init__(self, store):
        self.store = store

    async def _lock_subject(self, token):
        payload = JWTUtils.verify_refresh_token(token)
        if payload is None:
            raise denied()
        uid, sid = subject(payload), session_id(payload)
        user = await self.store.lock_user(uid)
        family = await self.store.lock_family(uid, sid)
        if user is None or not user.is_active or family is None or not family.is_active or family.expires_at <= datetime.utcnow():
            raise denied()
        return payload, user, family

    async def prepare_browser_refresh(self, token):
        payload, user, family = await self._lock_subject(token)
        token_hash = digest(token)
        if (not secrets.compare_digest(family.refresh_digest, token_hash)
                and not await confirm_browser_refresh(self.store, payload, family, token_hash)):
            # Another tab may already have delivered the next cookie. A stale
            # browser request cannot renew or revoke that newer credential.
            if await self.store.lock_intent(token_hash) is not None:
                raise HTTPException(409, detail="Session already updated; reload the latest session.")
            raise denied()

        intent = await self.store.lock_intent(token_hash)
        if intent is None:
            intent = await self.store.create_intent(token_hash, family.id, digest(secrets.token_urlsafe(32)))
        if intent.browser_prepared_at is None:
            intent.browser_prepared_at = datetime.utcnow().replace(microsecond=0)
            # Fence a legacy request for the same parent and honor the original
            # lifetime of the successor even if its receipt arrives later.
            intent.started = True
            family.expires_at = intent.browser_prepared_at + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)

        issued_at = intent.browser_prepared_at
        access_expiry = issued_at + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        return {
            "access_token": JWTUtils.create_access_token(
                user.id, user.email, user.role.value, session_id=family.id, issued_at=issued_at,
            ),
            "refresh_token": JWTUtils.create_refresh_token(
                user.id, payload["email"], session_id=family.id, refresh_id=intent.nonce_digest,
                issued_at=issued_at, browser_parent=token_hash,
            ),
            "expires_in": max(0, int((access_expiry - datetime.utcnow()).total_seconds())),
        }

    async def claim(self, token):
        payload, _, family = await self._lock_subject(token)
        token_hash = digest(token)
        if await self.store.lock_intent(token_hash) is not None:
            raise HTTPException(409, detail="Refresh already reserved or uncertain; reload the latest session or sign in again. Do not retry this credential.")
        if (not secrets.compare_digest(family.refresh_digest, token_hash)
                and not await confirm_browser_refresh(self.store, payload, family, token_hash)):
            family.is_active = False
            await self.store.commit()
            raise denied()
        nonce = secrets.token_urlsafe(32)
        await self.store.create_intent(token_hash, family.id, digest(nonce))
        return nonce

    async def begin(self, token, nonce, uid, sid):
        intent = await self.store.lock_intent(digest(token))
        if (intent is None or intent.family_id != sid or intent.started or
                not isinstance(nonce, str) or not secrets.compare_digest(intent.nonce_digest, digest(nonce))):
            raise denied()
        intent.started = True
        # Commit before rotation may consume the credential. Any failure/lost
        # acknowledgement now requires reauthentication, never nonce takeover.
        await self.store.commit()
