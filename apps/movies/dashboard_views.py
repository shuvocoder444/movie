import io
import os

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views import View
from PIL import Image

from .b2_service import delete_b2_file, upload_file_to_b2
from .models import Category, Movie, Profile, SiteSetting

VIDEO_EXTENSIONS = {".mp4", ".m4v"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_VIDEO_SIZE = 5 * 1024 * 1024 * 1024  # Backblaze B2 single upload limit (5 GB)


def get_user_profile(user):
    """Return the Profile linked to a Django user, creating/linking one if needed."""
    profile = Profile.objects.filter(user=user).first()
    if profile:
        return profile

    # Link a legacy imported profile that has no Django user yet
    profile = None
    if user.email:
        profile = Profile.objects.filter(email__iexact=user.email, user__isnull=True).first()
    if not profile:
        profile = Profile.objects.filter(nickname__iexact=user.username, user__isnull=True).first()

    if not profile:
        max_id = Profile.objects.order_by("-id").values_list("id", flat=True).first() or 0
        profile = Profile(
            id=max_id + 1,
            nickname=user.username,
            email=user.email or "",
            full_name=user.get_full_name() or user.first_name or user.username,
            created_at=timezone.now(),
        )
    profile.user = user
    if not profile.nickname:
        profile.nickname = user.username
    if not profile.email:
        profile.email = user.email or ""
    if not profile.full_name:
        profile.full_name = user.get_full_name() or user.username
    profile.save()
    return profile


def _dashboard_context(request, active_nav, **extra):
    profile = get_user_profile(request.user)
    is_admin = request.user.is_staff or request.user.is_superuser
    context = {
        "active_nav": active_nav,
        "profile": profile,
        "is_admin": is_admin,
        "site_settings": SiteSetting.load(),
    }
    context.update(extra)
    return context


def _get_or_create_category(category_id, category_name):
    category = None
    if category_id and str(category_id).isdigit():
        category = Category.objects.filter(pk=int(category_id)).first()
    if not category_name:
        category_name = category.name if category else "Indie"
    if category is None:
        category = Category.objects.filter(name__iexact=category_name).first()
    if category is None:
        base_slug = slugify(category_name) or "category"
        slug = base_slug
        counter = 1
        while Category.objects.filter(slug=slug).exists():
            counter += 1
            slug = f"{base_slug}-{counter}"
        category = Category.objects.create(name=category_name, slug=slug)
    return category


def _image_to_jpeg(uploaded_file, max_size=(1280, 720)):
    uploaded_file.seek(0)
    img = Image.open(uploaded_file)
    if img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail(max_size)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    out.seek(0)
    return out


class StaffRequiredMixin:
    """Allow only staff/superusers. Sends other users back to their dashboard."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        if not (request.user.is_staff or request.user.is_superuser):
            messages.error(request, "Admin access is required for that page.")
            return redirect("user_dashboard")
        return super().dispatch(request, *args, **kwargs)


class UserDashboardView(View):
    template_name = "dashboard/user_dashboard.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        profile = get_user_profile(request.user)
        my_videos = Movie.objects.filter(owner=profile).order_by("-created_at", "-id")
        totals = my_videos.aggregate(total=Count("id"), views=Sum("views"))
        total_videos = totals["total"] or 0
        total_views = totals["views"] or 0
        b2_videos = my_videos.filter(has_b2_video=True).count()
        context = _dashboard_context(
            request,
            "dashboard",
            my_videos=my_videos.select_related("category")[:50],
            total_videos=total_videos,
            total_views=total_views,
            b2_videos=b2_videos,
            approved_videos=my_videos.filter(status="approved").count(),
            pending_videos=my_videos.filter(status="pending").count(),
        )
        return render(request, self.template_name, context)


class ProfileEditView(View):
    template_name = "dashboard/profile_edit.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        profile = get_user_profile(request.user)
        context = _dashboard_context(request, "profile", profile=profile)
        return render(request, self.template_name, context)

    def post(self, request):
        user = request.user
        profile = get_user_profile(user)

        full_name = request.POST.get("full_name", "").strip()
        nickname = request.POST.get("nickname", "").strip()
        email = request.POST.get("email", "").strip().lower()
        headline = request.POST.get("headline", "").strip()
        country = request.POST.get("country", "").strip()
        city = request.POST.get("city", "").strip()
        description = request.POST.get("description", "").strip()

        current_password = request.POST.get("current_password", "")
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        errors = []
        if not full_name and not nickname:
            errors.append("Full name or nickname is required.")
        if email and "@" not in email:
            errors.append("Please enter a valid email address.")
        if email and User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
            errors.append("That email address is already used by another account.")

        wants_password_change = bool(current_password or new_password or confirm_password)
        if wants_password_change:
            if not user.check_password(current_password):
                errors.append("Current password is incorrect.")
            elif len(new_password) < 6:
                errors.append("New password must be at least 6 characters.")
            elif new_password != confirm_password:
                errors.append("New password and confirm password do not match.")

        if errors:
            for err in errors:
                messages.error(request, err)
            context = _dashboard_context(
                request,
                "profile",
                profile=profile,
                form_data={
                    "full_name": full_name,
                    "nickname": nickname,
                    "email": email,
                    "headline": headline,
                    "country": country,
                    "city": city,
                    "description": description,
                },
            )
            return render(request, self.template_name, context)

        with transaction.atomic():
            user.email = email
            user.first_name = (full_name or nickname)[:150]
            if wants_password_change:
                user.set_password(new_password)
            user.save()

            profile.full_name = full_name
            profile.nickname = nickname or profile.nickname or user.username
            profile.email = email
            profile.headline = headline
            profile.country = country
            profile.city = city
            profile.description = description
            profile.save()

        if wants_password_change:
            update_session_auth_hash(request, user)
            messages.success(request, "Password updated successfully.")

        messages.success(request, "Profile updated successfully.")
        return redirect("profile_edit")


class VideoUploadView(View):
    template_name = "dashboard/video_upload.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        return super().dispatch(request, *args, **kwargs)

    def _get_context(self, request, form_data=None):
        profile = get_user_profile(request.user)
        my_videos = Movie.objects.filter(owner=profile).order_by("-created_at", "-id")[:10]
        return _dashboard_context(
            request,
            "upload",
            categories=Category.objects.all(),
            my_videos=my_videos,
            form_data=form_data or {},
        )

    def get(self, request):
        return render(request, self.template_name, self._get_context(request))

    def post(self, request):
        title = request.POST.get("title", "").strip()
        description = request.POST.get("description", "").strip()
        tags = request.POST.get("tags", "").strip()
        category_id = request.POST.get("category", "").strip()
        category_name = request.POST.get("category_name", "").strip()
        duration_raw = request.POST.get("duration", "").strip()
        video = request.FILES.get("video")
        thumbnail = request.FILES.get("thumbnail")

        form_data = {
            "title": title,
            "description": description,
            "tags": tags,
            "category": category_id,
            "category_name": category_name,
            "duration": duration_raw,
        }

        errors = []
        if not title:
            errors.append("Title is required.")
        elif len(title) > 255:
            errors.append("Title must be 255 characters or less.")
        if not video:
            errors.append("Please choose a video file to upload.")
        else:
            ext = os.path.splitext(video.name)[1].lower()
            if ext not in VIDEO_EXTENSIONS:
                errors.append("Only MP4 or M4V video files are allowed.")
            elif video.size > MAX_VIDEO_SIZE:
                errors.append("Video file is too large. The maximum size is 5 GB.")
        if thumbnail:
            thumb_ext = os.path.splitext(thumbnail.name)[1].lower()
            if thumb_ext not in IMAGE_EXTENSIONS:
                errors.append("Thumbnail must be a JPG, PNG, WEBP or GIF image.")

        duration = 0
        if duration_raw:
            if duration_raw.isdigit():
                duration = int(duration_raw)
            else:
                errors.append("Duration must be a number of seconds.")

        if errors:
            for err in errors:
                messages.error(request, err)
            return render(request, self.template_name, self._get_context(request, form_data))

        profile = get_user_profile(request.user)
        category = _get_or_create_category(category_id, category_name)

        # Allocate the next movie ID. B2 streaming expects <id>.mp4 and <id>.jpg.
        new_id = (Movie.objects.order_by("-id").values_list("id", flat=True).first() or 0) + 1
        video_file_name = f"{new_id}.mp4"
        poster_file_name = f"{new_id}.jpg"
        uploaded_poster = False

        try:
            upload_file_to_b2(video, video_file_name, "video/mp4")

            has_poster = False
            if thumbnail:
                poster_stream = _image_to_jpeg(thumbnail)
                upload_file_to_b2(poster_stream, poster_file_name, "image/jpeg")
                uploaded_poster = True
                has_poster = True

            Movie.objects.create(
                id=new_id,
                title=title,
                slug=slugify(title)[:200] or f"movie-{new_id}",
                category=category,
                category_name=category.name,
                tags=tags,
                description=description,
                duration=duration,
                created_at=timezone.now(),
                owner=profile,
                status="pending",
                source="upload",
                has_video=True,
                has_b2_video=True,
                has_b2_poster=has_poster,
            )
        except Exception as exc:
            delete_b2_file(video_file_name)
            if uploaded_poster:
                delete_b2_file(poster_file_name)
            messages.error(request, f"Upload to Backblaze B2 failed: {exc}")
            return render(request, self.template_name, self._get_context(request, form_data))

        messages.success(
            request,
            f"Video \"{title}\" uploaded to Backblaze B2 successfully (file: {video_file_name}).",
        )
        return redirect("video_upload")


class VideoDeleteView(View):
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, pk):
        movie = get_object_or_404(Movie, pk=pk)
        profile = get_user_profile(request.user)
        is_admin = request.user.is_staff or request.user.is_superuser

        if not is_admin and movie.owner_id != profile.id:
            messages.error(request, "You can only delete your own videos.")
            return redirect("user_dashboard")

        if movie.has_b2_video:
            delete_b2_file(f"{movie.id}.mp4")
            delete_b2_file(f"{movie.id}.m4v")
            delete_b2_file(f"{movie.id}.webm")
        if movie.has_b2_poster:
            delete_b2_file(f"{movie.id}.jpg")

        title = movie.title
        movie.delete()
        messages.success(request, f"Video \"{title}\" deleted.")
        next_url = request.POST.get("next", "")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect("admin_dashboard" if is_admin and request.POST.get("from_admin") else "user_dashboard")


class AdminDashboardView(StaffRequiredMixin, View):
    template_name = "dashboard/admin_dashboard.html"

    def get(self, request):
        movies = Movie.objects.all()
        totals = movies.aggregate(total=Count("id"), views=Sum("views"))

        recent_movies = (
            Movie.objects.select_related("owner", "category")
            .order_by("-created_at", "-id")[:12]
        )
        recent_users = User.objects.order_by("-date_joined")[:10]
        top_movies = (
            Movie.objects.filter(has_video=True)
            .order_by("-views")[:5]
        )

        context = _dashboard_context(
            request,
            "admin",
            total_users=User.objects.count(),
            total_profiles=Profile.objects.count(),
            total_movies=totals["total"] or 0,
            total_views=totals["views"] or 0,
            b2_movies=movies.filter(has_b2_video=True).count(),
            total_categories=Category.objects.count(),
            pending_movies=movies.filter(status="pending").count(),
            approved_movies=movies.filter(status="approved").count(),
            recent_movies=recent_movies,
            recent_users=recent_users,
            top_movies=top_movies,
        )
        return render(request, self.template_name, context)


class AdminVideoActionView(StaffRequiredMixin, View):
    def post(self, request, pk):
        movie = get_object_or_404(Movie, pk=pk)
        action = request.POST.get("action", "")

        if action == "approve":
            movie.status = "approved"
            movie.save(update_fields=["status"])
            messages.success(request, f"\"{movie.title}\" approved.")
        elif action == "pending":
            movie.status = "pending"
            movie.save(update_fields=["status"])
            messages.info(request, f"\"{movie.title}\" moved back to pending.")
        elif action == "feature":
            movie.is_featured = not movie.is_featured
            movie.save(update_fields=["is_featured"])
            state = "featured" if movie.is_featured else "removed from featured"
            messages.success(request, f"\"{movie.title}\" {state}.")
        elif action == "delete":
            if movie.has_b2_video:
                delete_b2_file(f"{movie.id}.mp4")
                delete_b2_file(f"{movie.id}.m4v")
                delete_b2_file(f"{movie.id}.webm")
            if movie.has_b2_poster:
                delete_b2_file(f"{movie.id}.jpg")
            title = movie.title
            movie.delete()
            messages.success(request, f"Video \"{title}\" deleted.")
        else:
            messages.error(request, "Unknown action.")

        return redirect("admin_dashboard")
