from rest_framework import serializers

from apps.departments.models import ServiceDepartment


class ServiceDepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceDepartment
        fields = [
            "id",
            "code",
            "name",
            "is_active",
        ]
        read_only_fields = ["id"]

    def validate_code(self, value):
        """
        Ensure department code is unique.
        """

        queryset = ServiceDepartment.objects.filter(code=value)

        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)

        if queryset.exists():
            raise serializers.ValidationError(
                "Department code already exists."
            )

        return value

    def create(self, validated_data):
        department = ServiceDepartment.objects.create(**validated_data)

        # TODO:
        # Auto-create the first Service once the
        # business rules (default code/name) are confirmed.

        return department
    
    def update(self, instance, validated_data):
        request = self.context.get('request')
        user = request.user if request else None
        
        # If user is NOT System Admin, restrict fields
        if user and not user.is_system_admin():
            # Department admins can only update profile fields.
            allowed_fields = {
                'name',
            }
            for field in list(validated_data.keys()):
                if field not in allowed_fields:
                    validated_data.pop(field, None)
                    
        # Proceed with update
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        return instance
