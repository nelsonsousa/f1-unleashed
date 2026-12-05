import json
import logging
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from datetime import datetime, timezone

import jwt

from app import settings

logger = logging.getLogger(__name__)

AUTH_DATA_DIR = settings.DATA_HOME
AUTH_DATA_FILE = AUTH_DATA_DIR / "f1auth.json"


@dataclass
class AuthStatus:
    is_authenticated: bool
    subscription_status: Optional[str] = None
    subscribed_product: Optional[str] = None
    expires_at: Optional[str] = None
    expires_in_hours: Optional[float] = None
    expires_in_days: Optional[float] = None
    expiring_soon: bool = False
    error: Optional[str] = None


class F1AuthService:
    def _load_token(self) -> Optional[str]:
        """Load token."""
        if not AUTH_DATA_FILE.exists():
            return None

        try:
            content = AUTH_DATA_FILE.read_text().strip()
            if not content:
                return None

            data = json.loads(content)
            return data.get("subscription_token")
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to load auth token: {e}")
            return None

    def _save_token(self, token: str) -> None:
        """Save token."""
        AUTH_DATA_DIR.mkdir(parents=True, exist_ok=True)

        data = {"subscription_token": token}
        AUTH_DATA_FILE.write_text(json.dumps(data, indent=2))
        try:
            AUTH_DATA_FILE.chmod(0o600)
        except OSError:
            pass
        logger.info("Auth token saved successfully")

    def _decode_token(self, token: str) -> Optional[dict]:
        """Decode token."""
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
            return claims
        except jwt.exceptions.DecodeError as e:
            logger.warning(f"Failed to decode token: {e}")
            return None

    def get_status(self) -> AuthStatus:
        """Get status."""
        token = self._load_token()

        if not token:
            return AuthStatus(
                is_authenticated=False,
                error="No authentication token found. Please log in."
            )

        claims = self._decode_token(token)
        if not claims:
            return AuthStatus(
                is_authenticated=False,
                error="Invalid token format"
            )

        exp = claims.get("exp")
        expires_at = None
        expires_in_hours = None
        expires_in_days = None
        expiring_soon = False

        expiry_warning_hours = float(settings.get("auth.expiryWarningHours", 24.0))

        if exp:
            exp_time = datetime.fromtimestamp(exp, tz=timezone.utc)
            now = datetime.now(tz=timezone.utc)

            if exp_time < now:
                return AuthStatus(
                    is_authenticated=False,
                    error="Token has expired. Please log in again."
                )

            expires_at = exp_time.isoformat()
            time_remaining = exp_time - now
            expires_in_hours = time_remaining.total_seconds() / 3600
            expires_in_days = expires_in_hours / 24
            expiring_soon = expires_in_hours <= expiry_warning_hours

        subscription_status = claims.get("SubscriptionStatus")
        subscribed_product = claims.get("SubscribedProduct")

        if subscription_status and subscription_status.lower() != "active":
            return AuthStatus(
                is_authenticated=False,
                subscription_status=subscription_status,
                subscribed_product=subscribed_product,
                expires_at=expires_at,
                expires_in_hours=expires_in_hours,
                expires_in_days=expires_in_days,
                expiring_soon=expiring_soon,
                error=f"Subscription is not active: {subscription_status}"
            )

        return AuthStatus(
            is_authenticated=True,
            subscription_status=subscription_status,
            subscribed_product=subscribed_product,
            expires_at=expires_at,
            expires_in_hours=expires_in_hours,
            expires_in_days=expires_in_days,
            expiring_soon=expiring_soon
        )

    def logout(self) -> dict:
        """Logout."""
        try:
            if AUTH_DATA_FILE.exists():
                AUTH_DATA_FILE.write_text("")
            logger.info("Logged out successfully")
            return {"success": True, "message": "Logged out successfully"}
        except IOError as e:
            logger.error(f"Failed to logout: {e}")
            return {"success": False, "error": str(e)}

    def is_authenticated(self) -> bool:
        return self.get_status().is_authenticated
auth_service = F1AuthService()
