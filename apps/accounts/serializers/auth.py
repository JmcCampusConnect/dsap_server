from django.contrib.auth.hashers import check_password
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed

from ..models import User


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField(
        write_only=True, required=False, allow_blank=True, trim_whitespace=False
    )
    tab_id = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        username = (attrs.get("username") or "").strip()
        password = attrs.get("password")

        if not username and not password:
            raise serializers.ValidationError("Username and password are required")
        if not username:
            raise serializers.ValidationError("Username is required")
        if password is None or password == "":
            raise serializers.ValidationError("Password is required")

        queryset = User.objects.select_related("role_id", "service_department_id")
        try:
            user = queryset.get(username__iexact=username)
        except User.DoesNotExist:
            raise AuthenticationFailed("Username not found", code="username_not_found")
        except User.MultipleObjectsReturned:
            user = queryset.filter(username=username).first()
            if user is None:
                raise AuthenticationFailed("Username not found", code="username_not_found")

        password_matches = check_password(password, user.password_hash)
        if not user.is_active:
            raise AuthenticationFailed(
                "Invalid username or password.", code="invalid_credentials"
            )
        if not password_matches:
            raise AuthenticationFailed("Incorrect password", code="incorrect_password")

        self.user = user
        return attrs


class RefreshSerializer(serializers.Serializer):
    refresh_token = serializers.CharField()


class MeSerializer(serializers.Serializer):
    username = serializers.CharField()
    email = serializers.EmailField(allow_null=True, allow_blank=True)
    student_name = serializers.CharField(allow_null=True, allow_blank=True)
    register_number = serializers.CharField(allow_null=True, allow_blank=True)
    mobile_number = serializers.CharField(allow_null=True, allow_blank=True)
    year_of_admission = serializers.CharField(allow_null=True, allow_blank=True)
    dob = serializers.DateField(allow_null=True)
    section = serializers.CharField(allow_null=True, allow_blank=True)
    stream = serializers.CharField(allow_null=True, allow_blank=True)
    role = serializers.CharField()
    role_id = serializers.IntegerField(allow_null=True)
    service_department_id = serializers.IntegerField(allow_null=True)
    is_active = serializers.BooleanField()
    department = serializers.CharField(allow_null=True, allow_blank=True)
    menus = serializers.ListField(child=serializers.CharField())
    capabilities = serializers.ListField(child=serializers.CharField())
    session_id = serializers.UUIDField(allow_null=True)
    department_name = serializers.CharField(allow_null=True, allow_blank=True)
    degree = serializers.CharField(allow_null=True, allow_blank=True)
    branch = serializers.CharField(allow_null=True, allow_blank=True)


class ResetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, required=True)
