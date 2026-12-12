from typing import Any, Dict, List
from apps.documents.models import Document
from apps.services.models import ServiceDocument


def validate_request_document_requirements(request_obj) -> Dict[str, Any]:
    """
    Validates document requirements for a request considering:
    1. Individually mandatory documents (group_key IS NULL/empty and is_mandatory = True)
    2. Group-based mandatory documents (grouped by group_key: at least one required per group)
    3. Document verification status for department queue workflows
    """
    service = request_obj.service_id
    service_docs = list(
        ServiceDocument.objects.filter(service_id=service).order_by('id')
    )

    # 1. Categorize requirements
    individually_mandatory: List[ServiceDocument] = []
    groups: Dict[str, List[ServiceDocument]] = {}

    for doc in service_docs:
        normalized_group = (doc.group_key or "").strip().lower()
        if normalized_group:
            groups.setdefault(normalized_group, []).append(doc)
        elif doc.is_mandatory:
            individually_mandatory.append(doc)

    # 2. Query uploaded documents for this request
    uploaded_docs = list(
        Document.objects.filter(request_id=request_obj).values(
            'id',
            'service_document_id_id',
            'verification_status',
            'service_document_id__document_name',
        )
    )
    uploaded_service_doc_ids = {d['service_document_id_id'] for d in uploaded_docs}

    missing_items: List[str] = []
    missing_groups: List[Dict[str, Any]] = []

    # 3. Validate individually mandatory documents
    for doc in individually_mandatory:
        if doc.id not in uploaded_service_doc_ids:
            missing_items.append(doc.document_name)

    # 4. Validate group-based mandatory documents (Any One Required per group)
    for g_key, group_docs in groups.items():
        group_doc_ids = {d.id for d in group_docs}
        uploaded_in_group = group_doc_ids.intersection(uploaded_service_doc_ids)
        if not uploaded_in_group:
            doc_names = ", ".join(d.document_name for d in group_docs)
            missing_items.append(f"At least one document from group '{g_key}' ({doc_names})")
            missing_groups.append({
                'group_key': g_key,
                'document_names': [d.document_name for d in group_docs],
            })

    # 5. Verification status checks
    unverified_names: List[str] = []
    # If missing mandatory docs or groups, add them to unverified list for forwarding blockers
    for item in missing_items:
        unverified_names.append(item)

    # Check unverified uploaded files
    all_uploaded_verified = True
    for d in uploaded_docs:
        if d['verification_status'] != 'VERIFIED':
            all_uploaded_verified = False
            unverified_names.append(d['service_document_id__document_name'])

    is_submission_valid = len(missing_items) == 0
    is_forwarding_valid = is_submission_valid and all_uploaded_verified

    return {
        'is_submission_valid': is_submission_valid,
        'is_forwarding_valid': is_forwarding_valid,
        'missing_documents': missing_items,
        'missing_groups': missing_groups,
        'unverified_documents': unverified_names,
    }


def are_documents_verified(request_obj) -> bool:
    """
    Returns True if all required (mandatory and group-based) documents
    are uploaded and all uploaded documents are VERIFIED.
    """
    return validate_request_document_requirements(request_obj)['is_forwarding_valid']
