from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower


class Service(models.Model):

    id = models.BigAutoField(primary_key=True)
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=200)

    service_department_id = models.ForeignKey(
        'departments.ServiceDepartment',
        on_delete=models.RESTRICT,
        db_column='service_department_id'
    )

    base_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    sla_days = models.SmallIntegerField(default=7)
    
    description = models.TextField(blank=True, null=True)

    status = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service'

    def __str__(self):
        return self.name


class ServiceField(models.Model):

    id = models.BigAutoField(primary_key=True)

    service_id = models.ForeignKey(
        'services.Service',
        on_delete=models.CASCADE,
        db_column='service_id'
    )

    field_label = models.CharField(max_length=150)
    field_type = models.CharField(max_length=20)
    is_required = models.BooleanField(default=False)
    display_order = models.SmallIntegerField(default=0)

    options_json = models.JSONField(
        null=True,
        blank=True
    )

    conditional_logic = models.JSONField(
        null=True,
        blank=True,
        help_text="Controls when this field is visible."
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_field'

    def __str__(self):
        return self.field_label


class ServiceFeeComponent(models.Model):

    id = models.BigAutoField(primary_key=True)

    service_id = models.ForeignKey(
        'services.Service',
        on_delete=models.CASCADE,
        db_column='service_id',
        related_name='fee_components'
    )

    label = models.CharField(max_length=150)
    pricing_type = models.CharField(
        max_length=20,
        choices=[
            ('FIXED', 'Fixed'),
            ('PER_UNIT', 'Per Unit'),
        ],
        default='FIXED'
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    quantity_field_id = models.ForeignKey(
        'services.ServiceField',
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        db_column='quantity_field_id',
        related_name='+'
    )

    condition = models.JSONField(null=True, blank=True)
    display_order = models.SmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_fee_component'
        ordering = ['display_order', 'id']

    def clean(self):
        super().clean()
        errors = {}

        quantity_field_id = self.quantity_field_id_id
        if self.pricing_type == 'PER_UNIT' and quantity_field_id is None:
            errors['quantity_field_id'] = 'A quantity field is required for per-unit pricing.'
        elif self.pricing_type == 'FIXED' and quantity_field_id is not None:
            errors['quantity_field_id'] = 'A quantity field is not allowed for fixed pricing.'
        elif (
            quantity_field_id is not None
            and self.service_id_id is not None
            and self.quantity_field_id.service_id_id != self.service_id_id
        ):
            errors['quantity_field_id'] = 'The quantity field must belong to the same service.'

        if self.amount is not None and self.amount < 0:
            errors['amount'] = 'Amount must be greater than or equal to zero.'

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.label


class ServiceDocument(models.Model):

    id = models.BigAutoField(primary_key=True)

    service_id = models.ForeignKey(
        'services.Service',
        on_delete=models.CASCADE,
        db_column='service_id'
    )

    document_name = models.CharField(max_length=150)
    is_mandatory = models.BooleanField(default=True)
    group_key = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="Group key for 'Any One Required' documents (e.g. 'identity_proof')."
    )
    group_name = models.CharField(max_length=150, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_document'
        indexes = [
            models.Index(fields=['service_id', 'group_key'], name='idx_srv_doc_svc_group'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(group_key__isnull=True) | ~models.Q(group_key=''),
                name='chk_srv_doc_grp_key_not_empty',
            ),
            models.CheckConstraint(
                condition=models.Q(group_key__isnull=True) | models.Q(group_key=Lower('group_key')),
                name='chk_srv_doc_grp_key_lower',
            ),
        ]

    def clean(self):
        super().clean()
        if self.group_key:
            cleaned = str(self.group_key).strip().lower()
            self.group_key = cleaned if cleaned else None
            if self.group_key:
                self.is_mandatory = False
        else:
            self.group_key = None
            self.group_name = None

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.document_name
