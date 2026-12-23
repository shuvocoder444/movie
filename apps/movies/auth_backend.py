import hashlib
import re
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import User
from django.db.models import Q
from apps.movies.models import Profile


class IndiMusicAuthBackend(BaseBackend):
    """
    Seamless Dual Authentication Backend:
    1. Authenticates against modern Django User passwords (PBKDF2).
    2. Seamlessly authenticates legacy 7,391 BoonEx Dolphin profiles using SHA1/Salt hashes.
    3. On successful legacy authentication, automatically provisions/links a Django User
       and upgrades their password to modern secure PBKDF2 hashing.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None

        # 1. Try standard Django User authentication first
        for django_user in User.objects.filter(
            Q(username__iexact=username) | Q(email__iexact=username)
        ):
            if django_user.is_active and django_user.check_password(password):
                return django_user

        # 2. Try legacy Profile from imported database (iterate all matches in case of duplicate emails)
        profiles = Profile.objects.filter(
            Q(nickname__iexact=username) | Q(email__iexact=username)
        ).select_related("user")

        for profile in profiles:
            # If already linked to a Django user whose nickname differed (e.g. spaces sanitized), check Django password
            if profile.user and profile.user.is_active and profile.user.check_password(password):
                return profile.user

            if not profile.password_hash:
                continue

            # Verify password using Dolphin 7 / legacy hash methods
            if self._verify_dolphin_password(password, profile.password_hash, profile.salt):
                # Password matched! Upgrade/link to Django User
                user = profile.user
                if not user:
                    # Check if an unlinked User with matching username or email already exists
                    user = User.objects.filter(
                        Q(username__iexact=profile.nickname) | (Q(email__iexact=profile.email) if profile.email else Q(pk__isnull=True))
                    ).filter(profile__isnull=True).first()

                if not user:
                    # Sanitize nickname for Django username constraints
                    clean_uname = re.sub(r'[^a-zA-Z0-9_@+.-]', '_', profile.nickname or f"user_{profile.id}")[:150]
                    if not clean_uname:
                        clean_uname = f"user_{profile.id}"
                    # Avoid duplicate username collision
                    base_uname = clean_uname
                    counter = 1
                    while User.objects.filter(username__iexact=clean_uname).exists():
                        suffix = f"_{counter}"
                        clean_uname = f"{base_uname[:150 - len(suffix)]}{suffix}"
                        counter += 1

                    user = User.objects.create(
                        username=clean_uname,
                        email=profile.email or "",
                        first_name=(profile.full_name or profile.nickname)[:150],
                    )

                # Update password to Django PBKDF2 standard
                user.set_password(password)
                user.is_active = True
                user.save()

                # Link Profile to User
                if profile.user_id != user.id:
                    profile.user = user
                    profile.save(update_fields=["user"])

                return user

        return None

    def _verify_dolphin_password(self, password, stored_hash, salt):
        stored = stored_hash.lower().strip()
        salt = salt or ""

        pwd_md5 = hashlib.md5(password.encode('utf-8')).hexdigest()

        candidates = (
            # Method 1: sha1(password + salt)
            hashlib.sha1((password + salt).encode('utf-8')).hexdigest(),
            # Method 2: sha1(md5(password) + salt) - Standard BoonEx Dolphin 7
            hashlib.sha1((pwd_md5 + salt).encode('utf-8')).hexdigest(),
            # Method 3: sha1(salt + password)
            hashlib.sha1((salt + password).encode('utf-8')).hexdigest(),
            # Method 4: sha1(salt + md5(password))
            hashlib.sha1((salt + pwd_md5).encode('utf-8')).hexdigest(),
            # Method 5: Plain sha1(password)
            hashlib.sha1(password.encode('utf-8')).hexdigest(),
            # Method 6: Plain md5(password) - BoonEx Dolphin 6 / legacy
            pwd_md5,
            # Method 7: md5(md5(password) + salt) & md5(password + salt)
            hashlib.md5((pwd_md5 + salt).encode('utf-8')).hexdigest(),
            hashlib.md5((password + salt).encode('utf-8')).hexdigest(),
        )
        return stored in candidates

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None
