from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsStudent
from apps.services.fee_calculator import calculate_fee
from apps.services.models import Service


class ServiceFeeQuoteView(APIView):
    permission_classes = [IsAuthenticated, IsStudent]

    def post(self, request, service_id):
        service = get_object_or_404(
            Service.objects.filter(status=True),
            pk=service_id,
        )

        raw_answers = request.data.get("answers") if isinstance(request.data, dict) else None
        if not isinstance(raw_answers, dict):
            return Response(
                {"answers": "This field is required and must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            answers = {int(field_id): value for field_id, value in raw_answers.items()}
        except (TypeError, ValueError):
            return Response(
                {"answers": "Keys must be service field IDs."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        total, lines = calculate_fee(service, answers)
        return Response({
            "total": format(total, ".2f"),
            "lines": [
                {
                    "label": line["label"],
                    "quantity": line["quantity"],
                    "unit_amount": format(line["unit_amount"], ".2f"),
                    "line_total": format(line["line_total"], ".2f"),
                }
                for line in lines
            ],
        })
