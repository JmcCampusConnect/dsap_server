from django.db import models
from apps.workflow.constants import WorkflowStepKinds


class WorkflowStep(models.Model):

    id = models.BigAutoField(primary_key=True)

    service_id = models.ForeignKey(
        'services.Service',
        on_delete=models.CASCADE,
        db_column='service_id'
    )

    step_order = models.SmallIntegerField()
    step_name = models.CharField(max_length=150)
    step_kind = models.CharField(
        max_length=20,
        choices=[(kind, kind.title()) for kind in WorkflowStepKinds.all()],
        default=WorkflowStepKinds.CUSTOM,
    )

    responsible_role_id = models.ForeignKey(
        'accounts.Role',
        on_delete=models.RESTRICT,
        db_column='responsible_role_id'
    )

    allowed_actions = models.JSONField(
        default=list,
        blank=True,
        help_text="List of allowed action codes for this step, e.g. ['FORWARD', 'RETURN', 'COMPLETE', 'ISSUE']"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_workflow_step'
        unique_together = (('service_id', 'step_order'),)
        ordering = ['step_order', 'id']

    def __str__(self):
        try:
            service_repr = self.service_id.name if self.service_id else f"Service #{self.service_id_id}"
        except Exception:
            service_repr = f"Service #{self.service_id_id}"
        return f"{service_repr} - Step {self.step_order}: {self.step_name}"


class WorkflowHistory(models.Model):

    id = models.BigAutoField(primary_key=True)

    request_id = models.ForeignKey(
        'requests.Request',
        on_delete=models.CASCADE,
        db_column='request_id'
    )

    step_id = models.ForeignKey(
        'workflow.WorkflowStep',
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        db_column='step_id'
    )

    action_by_user_id = models.ForeignKey(
        'accounts.User',
        on_delete=models.RESTRICT,
        db_column='action_by_user_id'
    )

    action = models.CharField(max_length=30)

    remarks = models.TextField(
        null=True,
        blank=True
    )

    action_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'request_workflow_history'
        indexes = [
            models.Index(
                fields=['request_id', 'action_at'],
                name='workflow_hi_request_44400b_idx',
            ),
        ]

    def __str__(self):
        return f"{self.request_id} - {self.action}"