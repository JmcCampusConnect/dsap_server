import uuid

from django.db import models


class Role(models.Model):

    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=50, unique=True, null=False)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "role"

    def __str__(self):
        return self.name


class User(models.Model):

    id = models.BigAutoField(primary_key=True)
    username = models.CharField(max_length=100,unique=True)

    email = models.EmailField(
        max_length=150,
        unique=True,
        null=True,
        blank=True
    )

    password_hash = models.CharField(max_length=255)

    role_id = models.ForeignKey(
        'accounts.Role',
        on_delete=models.RESTRICT,
        db_column='role_id'
    )

    service_department_id = models.ForeignKey(
        'departments.ServiceDepartment',
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        db_column='service_department_id'
    )

    is_active = models.BooleanField(default=True)

    last_login = models.DateTimeField(
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = ['email']
    
    @property
    def is_authenticated(self):
        return True
    
    @property
    def is_anonymous(self):
        return False
    
    # --- RBAC helpers (NEW) ---
    @property
    def role_name(self) -> str | None:
        return getattr(self.role_id, 'name', None) if self.role_id else None
    
    @property
    def service_department(self):
        return self.service_department_id
    
    def has_role(self, role_name: str) -> bool:
        return self.role_name == role_name
    
    def has_any_role(self, roles: list[str]) -> bool:
        return self.role_name in roles
    
    def is_system_admin(self) -> bool:
        from.role_constants import Roles
        return self.has_role(Roles.SYSTEM_ADMIN)

    class Meta:
        db_table = 'user'

    def __str__(self):
        return self.username


class UserSession(models.Model):
    id = models.BigAutoField(primary_key=True)
    session_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(
        "accounts.User",
        db_column="user_id",
        on_delete=models.CASCADE,
        related_name="sessions",
    )
    tab_id_hash = models.CharField(max_length=64, db_index=True)
    refresh_token_hash = models.CharField(max_length=64, unique=True)
    previous_refresh_token_hash = models.CharField(max_length=64, blank=True, default="")
    rotated_at = models.DateTimeField(null=True, blank=True)
    refresh_expires_at = models.DateTimeField()
    absolute_expires_at = models.DateTimeField()
    last_activity_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=32, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "user_session"
        indexes = [
            models.Index(fields=["user", "revoked_at"]),
            models.Index(fields=["previous_refresh_token_hash"]),
            models.Index(fields=["absolute_expires_at"]),
        ]

    def active(self):
        return self.revoked_at is None

    def status(self, now=None):
        from django.utils import timezone

        now = now or timezone.now()
        if self.revoked_at is not None:
            return "revoked"
        if now >= self.absolute_expires_at or now >= self.refresh_expires_at:
            return "expired"
        idle_timeout = getattr(self, "_idle_timeout", None)
        if idle_timeout is not None and now - self.last_activity_at > idle_timeout:
            return "idle_expired"
        return "active"
    