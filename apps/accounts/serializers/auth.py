from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework.exceptions import AuthenticationFailed
from django.contrib.auth.hashers import check_password
from ..role_constants import get_accessible_menus
from ..models import User
import time


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):

    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')

        try:
            user = User.objects.select_related('role_id', 'service_department_id').get(username=username)
        except User.DoesNotExist:
            raise AuthenticationFailed('User not found!')

        if not user.is_active:
            raise AuthenticationFailed('Account is deactivated!')

        if not check_password(password, user.password_hash):
            raise AuthenticationFailed('Incorrect password!')

        self.user = user

        refresh = self.get_token(user)
        refresh['session_started_at'] = int(time.time())

        role_name = user.role_name or ""
        data = {
            "username": user.username,
            "role": role_name,
            "role_id": user.role_id.id if user.role_id else None,
            "service_department_id": getattr(user.service_department_id, 'id', None) if user.service_department_id else None,
            "menus": get_accessible_menus(role_name) if role_name else [],
            "refresh": str(refresh),
        }
        return data


class ValidateTokenSerializer(serializers.Serializer):
    valid = serializers.BooleanField(default=True)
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
    session_started_at = serializers.IntegerField(allow_null=True)
    department_name = serializers.CharField(allow_null=True, allow_blank=True)
    degree = serializers.CharField(allow_null=True, allow_blank=True)
    branch = serializers.CharField(allow_null=True, allow_blank=True)
    impersonation = serializers.DictField(allow_null=True, required=False, default=None)


class ImpersonateStartSerializer(serializers.Serializer):
    target_user_id = serializers.IntegerField(required=True)
    reason = serializers.CharField(required=True, allow_blank=False, trim_whitespace=True)

    def validate_reason(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Reason is required.")
        return value.strip()


class ResetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, required=True)
