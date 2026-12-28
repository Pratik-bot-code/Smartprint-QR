from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class SmartPrintAuthBackend(ModelBackend):
    """
    Unified Django authentication backend for SmartPrint QR.
    Supports exact username, case-insensitive username, or case-insensitive email
    against the configured AUTH_USER_MODEL using Django's password hashing & active checks.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        UserModel = get_user_model()
        identifier = username if username is not None else kwargs.get(UserModel.USERNAME_FIELD)
        if not identifier or not password:
            return None

        cleaned = str(identifier).strip()
        if not cleaned:
            return None

        user = None
        if "@" in cleaned:
            user = UserModel._default_manager.filter(email__iexact=cleaned).first()
        if user is None:
            user = UserModel._default_manager.filter(username=cleaned).first()
        if user is None:
            user = UserModel._default_manager.filter(username__iexact=cleaned).first()

        if user is None:
            # Mitigate timing-based user enumeration
            UserModel().set_password(password)
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
