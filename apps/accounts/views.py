import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.cart.services import merge_cart
from apps.cms.models import SiteSettings
from apps.common import ip, notify, rate_limit

from . import google_auth
from .models import Address, EmailOTP, User

OTP_MINUTES = 10
MAX_OTP_TRIES = 5


def user_data(u):
    return {"id": u.id, "name": u.name, "email": u.email, "phone": u.phone, "is_admin": u.is_staff}


def check_password_rules(password, user):
    try:
        validate_password(password, user=user)
    except DjangoValidationError as e:
        raise ValidationError({"password": e.messages})


def start_otp(request, user, purpose):
    EmailOTP.objects.filter(user=user, used=False).update(used=True)
    code = f"{secrets.randbelow(1_000_000):06d}"
    EmailOTP.objects.create(user=user, purpose=purpose, code_hash=make_password(code),
                            expires_at=timezone.now() + timedelta(minutes=OTP_MINUTES))
    request.session["otp_user"] = user.id
    request.session["otp_purpose"] = purpose
    sent = notify(user.email, "Your NESTIQUE verification code",
                  f"Your verification code is {code}.\nIt expires in {OTP_MINUTES} minutes.\n\n"
                  "If you did not try to sign in, you can ignore this email.")
    if not sent:
        raise ValidationError("We could not send the verification email. Please check the email settings and try again.")


@ensure_csrf_cookie
@api_view(["GET"])
def csrf(request):
    return Response({"ok": True})


@api_view(["GET"])
def me(request):
    return Response({"user": user_data(request.user) if request.user.is_authenticated else None})


@api_view(["POST"])
def register(request):
    rate_limit(f"register:{ip(request)}", 10, 3600)
    name = str(request.data.get("name", "")).strip()
    email = str(request.data.get("email", "")).strip().lower()
    password = str(request.data.get("password", ""))
    if len(name) < 2:
        raise ValidationError({"name": ["Please enter your name."]})
    try:
        validate_email(email)
    except DjangoValidationError:
        raise ValidationError({"email": ["Please enter a valid email address."]})
    user = User.objects.filter(email__iexact=email).first()
    if user and user.email_verified:
        raise ValidationError({"email": ["An account with this email already exists. Please log in."]})
    check_password_rules(password, user or User(email=email, name=name))
    if user:  # unverified account: let them register again
        user.name = name
        user.set_password(password)
        user.save()
    else:
        user = User.objects.create_user(email=email, password=password, name=name)
    start_otp(request, user, "verify")
    return Response({"otp_required": True, "email": email})


@api_view(["POST"])
def login_view(request):
    email = str(request.data.get("email", "")).strip().lower()
    rate_limit(f"login:{ip(request)}", 30, 900)
    rate_limit(f"login:{email}", 10, 900)
    user = authenticate(request, email=email, password=str(request.data.get("password", "")))
    if not user:
        raise ValidationError("Wrong email or password.")
    start_otp(request, user, "login")
    return Response({"otp_required": True, "email": user.email})


@api_view(["POST"])
def verify_otp(request):
    rate_limit(f"otp:{ip(request)}", 20, 600)
    uid, purpose = request.session.get("otp_user"), request.session.get("otp_purpose")
    if not uid:
        raise ValidationError("Your session expired. Please log in again.")
    otp = EmailOTP.objects.filter(user_id=uid, purpose=purpose, used=False).order_by("-created").first()
    if not otp or otp.expires_at < timezone.now():
        raise ValidationError("This code has expired. Please request a new one.")
    if otp.attempts >= MAX_OTP_TRIES:
        otp.used = True
        otp.save()
        raise ValidationError("Too many wrong codes. Please request a new one.")
    if not check_password(str(request.data.get("code", "")).strip(), otp.code_hash):
        otp.attempts += 1
        otp.save()
        raise ValidationError(f"Wrong code. {MAX_OTP_TRIES - otp.attempts} attempt(s) left.")
    otp.used = True
    otp.save()
    return finish_login(request, User.objects.get(pk=uid))


def finish_login(request, user):
    if not user.email_verified:
        user.email_verified = True
        user.save(update_fields=["email_verified"])
    guest_key = request.session.session_key
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    merge_cart(guest_key, user)
    request.session.pop("otp_user", None)
    request.session.pop("otp_purpose", None)
    return Response({"user": user_data(user)})


def google_user(claims):
    """The account for a verified Google token: linked before, same email, or new."""
    sub, email = str(claims["sub"]), str(claims["email"]).strip().lower()
    user = User.objects.filter(google_sub=sub).first()
    if user:
        return user
    user = User.objects.filter(email__iexact=email).first()
    if not user:
        return User.objects.create_user(email=email, password=None, name=str(claims.get("name", ""))[:120],
                                        email_verified=True, google_sub=sub)
    if user.google_sub:
        raise ValidationError("This email is linked to a different Google account. Please log in with your password.")
    if not user.email_verified:  # whoever started this account never proved they own the email
        user.set_unusable_password()
        user.email_verified = True
    user.google_sub = sub
    user.save()
    return user


@api_view(["POST"])
def google_login(request):
    rate_limit(f"google:{ip(request)}", 30, 900)
    # another website cannot send JSON here without permission, so it cannot sign a visitor in
    if not request.content_type.startswith("application/json"):
        raise ValidationError("Send the Google token as JSON.")
    if not settings.GOOGLE_CLIENT_ID:
        raise ValidationError("Google sign-in is not set up for this store.")
    try:
        claims = google_auth.verify(str(request.data.get("credential", "")))
    except google_auth.GoogleUnreachable:
        raise ValidationError("We could not reach Google to check your sign-in. Please try again.")
    except ValueError:
        raise ValidationError("Google sign-in could not be verified. Please try again.")
    rate_limit(f"login:{str(claims['email']).lower()}", 10, 900)
    user = google_user(claims)
    if not user.is_active:
        raise ValidationError("This account is disabled.")
    if user.is_staff or SiteSettings.load().otp_for_google or not google_auth.owns_mailbox(claims):
        start_otp(request, user, "login")
        return Response({"otp_required": True, "email": user.email})
    EmailOTP.objects.filter(user=user, used=False).update(used=True)
    return finish_login(request, user)


@api_view(["POST"])
def resend_otp(request):
    rate_limit(f"resend:{ip(request)}", 5, 600)
    uid = request.session.get("otp_user")
    if not uid:
        raise ValidationError("Your session expired. Please log in again.")
    start_otp(request, User.objects.get(pk=uid), request.session.get("otp_purpose", "login"))
    return Response({"ok": True})


@api_view(["POST"])
def logout_view(request):
    logout(request)
    return Response({"ok": True})


@api_view(["POST"])
def password_reset(request):
    rate_limit(f"reset:{ip(request)}", 5, 3600)
    user = User.objects.filter(email__iexact=str(request.data.get("email", "")).strip()).first()
    if user and user.is_active:
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        notify(user.email, "Reset your NESTIQUE password",
               f"Open this link to choose a new password:\n{settings.FRONTEND_URL}/reset-password/{uid}/{token}\n\n"
               "If you did not ask for this, you can ignore this email.")
    # same answer either way, so nobody can find out which emails are registered
    return Response({"ok": True, "message": "If that email is registered, a reset link has been sent."})


@api_view(["POST"])
def password_reset_confirm(request):
    rate_limit(f"reset-confirm:{ip(request)}", 10, 3600)
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(str(request.data.get("uid", "")))))
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        user = None
    if not user or not default_token_generator.check_token(user, str(request.data.get("token", ""))):
        raise ValidationError("This reset link is invalid or has expired. Please request a new one.")
    password = str(request.data.get("password", ""))
    check_password_rules(password, user)
    user.set_password(password)
    user.save()
    EmailOTP.objects.filter(user=user, used=False).update(used=True)
    return Response({"ok": True})


ADDRESS_FIELDS = ["full_name", "phone", "line1", "line2", "city", "state", "pincode"]


def address_data(a):
    return {"id": a.id, **{f: getattr(a, f) for f in ADDRESS_FIELDS}, "text": str(a)}


def create_address(user, data):
    values = {f: str(data.get(f, "")).strip() for f in ADDRESS_FIELDS}
    missing = [f for f in ADDRESS_FIELDS if f != "line2" and not values[f]]
    if missing:
        raise ValidationError({f: ["This field is required."] for f in missing})
    if not values["pincode"].isdigit() or len(values["pincode"]) != 6:
        raise ValidationError({"pincode": ["Enter a 6-digit PIN code."]})
    return Address.objects.create(user=user, **values)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def addresses(request):
    if request.method == "POST":
        return Response(address_data(create_address(request.user, request.data)), status=201)
    return Response([address_data(a) for a in request.user.addresses.order_by("-id")])


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def delete_address(request, pk):
    get_object_or_404(Address, pk=pk, user=request.user).delete()
    return Response(status=204)
