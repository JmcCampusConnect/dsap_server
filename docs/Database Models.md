# Database Models

This reference describes the application models currently declared in `apps/*/models.py`. It records Django field types and model-level constraints; exact physical SQL types can vary with the configured database backend.

`null` describes whether the database column accepts `NULL`; `blank` describes form/validation behavior. Unless listed otherwise, fields are required, have no explicit default, and have no additional uniqueness constraint. All `BigAutoField` IDs are primary keys.

## Accounts (`accounts`)

### `Role` — table `role`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `name` | `CharField(50)` | Unique |
| `description` | `TextField` | `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `User` — table `user`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `username` | `CharField(100)` | Unique |
| `email` | `EmailField(150)` | Unique; `null=True`, `blank=True` |
| `password_hash` | `CharField(255)` | |
| `role_id` | `ForeignKey → Role` | Required; `db_column="role_id"`; `on_delete=RESTRICT` |
| `service_department_id` | `ForeignKey → ServiceDepartment` | `null=True`, `blank=True`; `db_column="service_department_id"`; `on_delete=RESTRICT` |
| `is_active` | `BooleanField` | Default `True` |
| `last_login` | `DateTimeField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `UserSession` — table `user_session`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `session_id` | `UUIDField` | Unique; default `uuid.uuid4`; `editable=False` |
| `user_id` | `ForeignKey → User` | Required; `db_column="user_id"`; `on_delete=CASCADE`; reverse name `sessions` |
| `tab_id_hash` | `CharField(64)` | |
| `refresh_token_hash` | `CharField(64)` | Unique |
| `previous_refresh_token_hash` | `CharField(64)` | `blank=True`; default `""` |
| `refresh_expires_at` | `DateTimeField` | |
| `absolute_expires_at` | `DateTimeField` | |
| `revoked_at` | `DateTimeField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |

Indexes: (`user_id`, `revoked_at`), `previous_refresh_token_hash`, and `absolute_expires_at`.

## Departments (`departments`)

### `ServiceDepartment` — table `service_department`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `code` | `CharField(20)` | Unique |
| `name` | `CharField(150)` | |
| `is_active` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `AcademicDepartment` — table `academic_department`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `code` | `CharField(20)` | |
| `stream` | `CharField(10)` | Choices: `SFM`, `SFW`, `Aided`; default `SFM` |
| `degree` | `CharField(50)` | |
| `branch` | `CharField(100)` | |
| `type` | `CharField(100)` | Choices: `UG`, `PG` |
| `category` | `CharField(100)` | Choices: `ARTS`, `SCIENCE` |
| `is_active` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Constraints and ordering: unique together on (`code`, `stream`); index on (`type`, `category`); ordered by `code`, `stream`.

## Students (`students`)

### `Student` — table `student`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `register_number` | `CharField(30)` | Unique |
| `name` | `CharField(100)` | |
| `dob` | `DateField` | `null=True`, `blank=True` |
| `user_id` | `OneToOneField → User` | Required; `db_column="user_id"`; `on_delete=RESTRICT` |
| `academic_department_id` | `ForeignKey → AcademicDepartment` | Required; `db_column="academic_department_id"`; `on_delete=RESTRICT` |
| `year_of_admission` | `CharField(9)` | |
| `section` | `CharField(10)` | `null=True`, `blank=True` |
| `stream` | `CharField(10)` | Choices: `SFM`, `SFW`, `AIDED`; default `SFM` |
| `mobile_number` | `CharField(15)` | |
| `status` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

## Services (`services`)

### `Service` — table `service`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `code` | `CharField(20)` | Unique |
| `name` | `CharField(200)` | |
| `service_department_id` | `ForeignKey → ServiceDepartment` | Required; `db_column="service_department_id"`; `on_delete=RESTRICT` |
| `base_fee` | `DecimalField(10, 2)` | Default `0` |
| `sla_days` | `SmallIntegerField` | Default `7` |
| `description` | `TextField` | `null=True`, `blank=True` |
| `is_active` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `ServiceField` — table `service_form_field`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `service_id` | `ForeignKey → Service` | Required; `db_column="service_id"`; `on_delete=CASCADE` |
| `field_label` | `CharField(150)` | |
| `field_type` | `CharField(20)` | |
| `is_required` | `BooleanField` | Default `False` |
| `display_order` | `SmallIntegerField` | Default `0` |
| `options_json` | `JSONField` | `null=True`, `blank=True` |
| `conditional_logic` | `JSONField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `ServiceFeeComponent` — table `service_fee`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `service_id` | `ForeignKey → Service` | Required; `db_column="service_id"`; `on_delete=CASCADE`; reverse name `fee_components` |
| `label` | `CharField(150)` | |
| `pricing_type` | `CharField(20)` | Choices: `FIXED`, `PER_UNIT`; default `FIXED` |
| `amount` | `DecimalField(10, 2)` | |
| `quantity_field_id` | `ForeignKey → ServiceField` | `null=True`, `blank=True`; `db_column="quantity_field_id"`; `on_delete=RESTRICT`; no reverse relation |
| `condition` | `JSONField` | `null=True`, `blank=True` |
| `display_order` | `SmallIntegerField` | Default `0` |
| `is_active` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Ordering: `display_order`, `id`. Model validation requires a quantity field for `PER_UNIT`, disallows one for `FIXED`, requires any quantity field to belong to the same service, and disallows negative amounts.

### `ServiceDocument` — table `service_document`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `service_id` | `ForeignKey → Service` | Required; `db_column="service_id"`; `on_delete=CASCADE` |
| `document_name` | `CharField(150)` | |
| `is_mandatory` | `BooleanField` | Default `True` |
| `group_key` | `CharField(50)` | `null=True`, `blank=True`; optional group key for “Any One Required” document alternatives |
| `group_name` | `CharField(150)` | `null=True`, `blank=True`; optional display name for the group |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Constraints and behavior: index on (`service_id`, `group_key`); check constraints disallow an empty `group_key` and require it to be lowercase. On save, a truthy key is stripped and lowercased; a non-empty normalized key sets `is_mandatory=False`. A falsey key becomes `NULL` and clears `group_name`.

## Requests (`requests`)

### `Request` — table `request`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_number` | `CharField(30)` | Unique |
| `student_id` | `ForeignKey → Student` | Required; `db_column="student_id"`; `on_delete=RESTRICT` |
| `service_id` | `ForeignKey → Service` | Required; `db_column="service_id"`; `on_delete=RESTRICT` |
| `current_status` | `CharField(30)` | Default `DRAFT` |
| `current_step_id` | `ForeignKey → WorkflowStep` | `null=True`, `blank=True`; `db_column="current_step_id"`; `on_delete=RESTRICT` |
| `submitted_at` | `DateTimeField` | `null=True`, `blank=True` |
| `completed_at` | `DateTimeField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Indexes: (`student_id`, `current_status`) and (`service_id`, `current_status`).

### `RequestFieldValue` — table `request_form_value`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_id` | `ForeignKey → Request` | Required; `db_column="request_id"`; `on_delete=CASCADE` |
| `field_id` | `ForeignKey → ServiceField` | Required; `db_column="field_id"`; `on_delete=RESTRICT` |
| `field_value` | `TextField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `RequestFeeLine` — table `request_fee`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_id` | `ForeignKey → Request` | Required; `db_column="request_id"`; `on_delete=CASCADE`; reverse name `fee_lines` |
| `component_id` | `ForeignKey → ServiceFeeComponent` | `null=True`; `db_column="component_id"`; `on_delete=SET_NULL`; no reverse relation |
| `label` | `CharField(150)` | |
| `quantity` | `SmallIntegerField` | Default `1` |
| `unit_amount` | `DecimalField(10, 2)` | |
| `line_total` | `DecimalField(10, 2)` | |
| `created_at` | `DateTimeField` | `auto_now_add=True` |

## Documents (`documents`)

### `Document` — table `request_document`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_id` | `ForeignKey → Request` | Required; `db_column="request_id"`; `on_delete=CASCADE` |
| `service_document_id` | `ForeignKey → ServiceDocument` | Required; `db_column="service_document_id"`; `on_delete=RESTRICT` |
| `file_path` | `CharField(500)` | |
| `file_hash` | `CharField(64)` | |
| `verification_status` | `CharField(20)` | Default `PENDING` |
| `rejection_remarks` | `TextField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

## Workflow (`workflow`)

### `WorkflowStep` — table `service_workflow_step`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `service_id` | `ForeignKey → Service` | Required; `db_column="service_id"`; `on_delete=CASCADE` |
| `step_order` | `SmallIntegerField` | |
| `step_name` | `CharField(150)` | |
| `step_kind` | `CharField(20)` | Choices are defined by `WorkflowStepKinds`; default `CUSTOM` |
| `responsible_role_id` | `ForeignKey → Role` | Required; `db_column="responsible_role_id"`; `on_delete=RESTRICT` |
| `allowed_actions` | `JSONField` | Default `[]`; `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Constraint and ordering: unique together on (`service_id`, `step_order`); ordered by `step_order`, `id`.

### `WorkflowHistory` — table `request_workflow_history`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_id` | `ForeignKey → Request` | Required; `db_column="request_id"`; `on_delete=CASCADE` |
| `step_id` | `ForeignKey → WorkflowStep` | `null=True`, `blank=True`; `db_column="step_id"`; `on_delete=RESTRICT` |
| `action_by_user_id` | `ForeignKey → User` | Required; `db_column="action_by_user_id"`; `on_delete=RESTRICT` |
| `action` | `CharField(30)` | |
| `remarks` | `TextField` | `null=True`, `blank=True` |
| `action_at` | `DateTimeField` | `auto_now_add=True` |

Index: (`request_id`, `action_at`).

## Payments (`payments`)

### `Payment` — table `payment`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `request_id` | `OneToOneField → Request` | Required; `db_column="request_id"`; `on_delete=RESTRICT` |
| `amount` | `DecimalField(10, 2)` | |
| `payment_status` | `CharField(20)` | Choices: `PENDING`, `SUCCESS`, `ISSUE`; default `PENDING` |
| `amount_received` | `DecimalField(10, 2)` | `null=True`, `blank=True` |
| `payment_date` | `DateField` | `null=True`, `blank=True` |
| `receipt_number` | `CharField(100)` | `null=True`, `blank=True` |
| `verified_by` | `ForeignKey → User` | `null=True`, `blank=True`; `on_delete=SET_NULL`; reverse name `verified_payments` |
| `verified_at` | `DateTimeField` | `null=True`, `blank=True` |
| `remarks` | `TextField` | `blank=True` |
| `rejection_reason` | `TextField` | `blank=True` |
| `paid_at` | `DateTimeField` | `null=True`, `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

### `PaymentVerificationLog` — table `payment_verification_log`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `payment` | `ForeignKey → Payment` | Required; `on_delete=RESTRICT`; reverse name `verification_history` |
| `request` | `ForeignKey → Request` | Required; `on_delete=RESTRICT`; reverse name `payment_verification_history` |
| `action` | `CharField(10)` | Choices: `Confirm`, `Reject` |
| `amount_received` | `DecimalField(10, 2)` | `null=True`, `blank=True` |
| `payment_date` | `DateField` | `null=True`, `blank=True` |
| `receipt_number` | `CharField(100)` | `null=True`, `blank=True` |
| `remarks` | `TextField` | `blank=True` |
| `reason` | `TextField` | `blank=True` |
| `acted_by` | `ForeignKey → User` | Required; `on_delete=RESTRICT`; reverse name `payment_verification_actions` |
| `acted_at` | `DateTimeField` | `auto_now_add=True` |

Index: (`payment`, `acted_at`). Conditional uniqueness: non-empty `receipt_number` values must be unique case-insensitively.

## Notifications (`notifications`)

### `NotificationTemplate` — table `notification_template`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `name` | `CharField(150)` | Unique |
| `description` | `TextField` | `blank=True`; default `""` |
| `channel` | `CharField(10)` | Choices: `EMAIL`, `SMS`; default `EMAIL` |
| `subject` | `CharField(200)` | `blank=True`; default `""` |
| `template_body` | `TextField` | |
| `is_active` | `BooleanField` | Default `True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |
| `updated_at` | `DateTimeField` | `auto_now=True` |

Ordering: `name`, `id`.

### `InAppNotification` — table `notification_log`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `recipient_id` | `ForeignKey → User` | Required; `db_column="recipient_id"`; `on_delete=CASCADE`; reverse name `in_app_notifications` |
| `request_id` | `ForeignKey → Request` | `null=True`, `blank=True`; `db_column="request_id"`; `on_delete=CASCADE`; reverse name `in_app_notifications` |
| `event_identifier` | `CharField(100)` | Source event identifier |
| `category` | `CharField(10)` | Choices: `DIRECT`, `UPDATE` |
| `actor_name` | `CharField(150)` | Sender display name |
| `verb` | `CharField(100)` | Action text |
| `title` | `CharField(200)` | Notification heading |
| `status_label` | `CharField(60)` | `blank=True`; default `""` |
| `message` | `TextField` | `blank=True`; default `""` |
| `requires_action` | `BooleanField` | Default `False` |
| `read_at` | `DateTimeField` | `null=True`, `blank=True`; `NULL` means unread |
| `created_at` | `DateTimeField` | `auto_now_add=True` |

Unique together on (`recipient_id`, `event_identifier`); index on (`recipient_id`, `read_at`). Stored independently from email notification history.

## Audit (`audit`)

### `AuditLog` — table `audit_log`

| Field | Type | Options / meaning |
|---|---|---|
| `id` | `BigAutoField` | Implicit primary key |
| `app_label` | `CharField(100)` | `null=True`, `blank=True` |
| `model_name` | `CharField(100)` | `null=True`, `blank=True` |
| `object_id` | `CharField(100)` | `null=True`, `blank=True` |
| `object_repr` | `CharField(200)` | `blank=True` |
| `action` | `CharField(50)` | Choices: `CREATE`, `UPDATE`, `ACTIVATE`, `DEACTIVATE`, `DELETE`, `VIEW`, `LOGIN`, `LOGOUT`, `LOGOUT_ALL`, `REFRESH`, `REFRESH_REUSE_DETECTED`, `SESSION_REVOKED`, `UPLOAD`, `EXPORT`, `IMPORT` |
| `changes` | `JSONField` | Default `{}`; `blank=True` |
| `user_id` | `CharField(100)` | `null=True`, `blank=True`; stored identifier, not a foreign key |
| `user_name` | `CharField(200)` | `null=True`, `blank=True` |
| `ip_address` | `GenericIPAddressField` | `null=True`, `blank=True` |
| `user_agent` | `TextField` | `blank=True` |
| `request_path` | `CharField(500)` | `blank=True` |
| `created_at` | `DateTimeField` | `auto_now_add=True` |

Indexes: `created_at`, `model_name`, `user_id`, and `action`. Ordered newest first by `created_at`.

## Relationship Summary

| Source | Relationship | Target | Delete behavior |
|---|---|---|---|
| `User.role_id` | many-to-one | `Role` | `RESTRICT` |
| `User.service_department_id` | many-to-one, optional | `ServiceDepartment` | `RESTRICT` |
| `UserSession.user_id` | many-to-one | `User` | `CASCADE` |
| `Student.user_id` | one-to-one | `User` | `RESTRICT` |
| `Student.academic_department_id` | many-to-one | `AcademicDepartment` | `RESTRICT` |
| `Service.service_department_id` | many-to-one | `ServiceDepartment` | `RESTRICT` |
| `ServiceField.service_id` | many-to-one | `Service` | `CASCADE` |
| `ServiceFeeComponent.service_id` | many-to-one | `Service` | `CASCADE` |
| `ServiceFeeComponent.quantity_field_id` | many-to-one, optional | `ServiceField` | `RESTRICT` |
| `ServiceDocument.service_id` | many-to-one | `Service` | `CASCADE` |
| `Request.student_id` | many-to-one | `Student` | `RESTRICT` |
| `Request.service_id` | many-to-one | `Service` | `RESTRICT` |
| `Request.current_step_id` | many-to-one, optional | `WorkflowStep` | `RESTRICT` |
| `RequestFieldValue.request_id` | many-to-one | `Request` | `CASCADE` |
| `RequestFieldValue.field_id` | many-to-one | `ServiceField` | `RESTRICT` |
| `RequestFeeLine.request_id` | many-to-one | `Request` | `CASCADE` |
| `RequestFeeLine.component_id` | many-to-one, optional | `ServiceFeeComponent` | `SET_NULL` |
| `Document.request_id` | many-to-one | `Request` | `CASCADE` |
| `Document.service_document_id` | many-to-one | `ServiceDocument` | `RESTRICT` |
| `WorkflowStep.service_id` | many-to-one | `Service` | `CASCADE` |
| `WorkflowStep.responsible_role_id` | many-to-one | `Role` | `RESTRICT` |
| `WorkflowHistory.request_id` | many-to-one | `Request` | `CASCADE` |
| `WorkflowHistory.step_id` | many-to-one, optional | `WorkflowStep` | `RESTRICT` |
| `WorkflowHistory.action_by_user_id` | many-to-one | `User` | `RESTRICT` |
| `Payment.request_id` | one-to-one | `Request` | `RESTRICT` |
| `Payment.verified_by` | many-to-one, optional | `User` | `SET_NULL` |
| `PaymentVerificationLog.payment` | many-to-one | `Payment` | `RESTRICT` |
| `PaymentVerificationLog.request` | many-to-one | `Request` | `RESTRICT` |
| `PaymentVerificationLog.acted_by` | many-to-one | `User` | `RESTRICT` |
| `InAppNotification.recipient_id` | many-to-one | `User` | `CASCADE` |
| `InAppNotification.request_id` | many-to-one, optional | `Request` | `CASCADE` |

`RESTRICT` prevents deletion while referenced; `CASCADE` deletes related rows; `SET_NULL` preserves the referencing row and clears its nullable FK. A many-to-one relation permits multiple source rows to reference one target.

## Scope Notes

- The application defines 21 model classes in the apps listed above. The `reports`, `profile`, `department_queue`, and `dashboard` apps currently declare no models.
- Django framework-owned models (for example auth permissions, sessions, and token blacklist tables) are not included.
- `apps.students.fields.EncryptedTextField` is a custom `TextField` subclass, but no current model field uses it.
