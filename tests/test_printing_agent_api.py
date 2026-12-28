import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.documents.services import ingest_uploaded_file
from apps.orders.models import Order
from apps.orders.services import create_customer_order, transition_order_status
from apps.printing.models import PrintJob
from apps.printing.services import (
    PrintWorkflowError,
    queue_print_jobs_for_order,
    register_or_issue_agent_credentials,
    staff_verify_and_retry_job,
    transition_print_job,
)


@pytest.mark.django_db
def test_unapproved_orders_blocked_and_duplicate_print_prevented(client, shop_factory, make_pdf_bytes):
    owner, shop = shop_factory()
    device, raw_token = register_or_issue_agent_credentials(shop=shop, device_name="PC1", actor=owner)

    pdf = SimpleUploadedFile("job.pdf", make_pdf_bytes(2), content_type="application/pdf")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="s3", uploaded_file=pdf)
    order = create_customer_order(
        shop=shop,
        customer_session_token="s3",
        customer_name="Neha",
        payment_method=Order.PaymentMethod.CASH,
        item_configs=[{"document_id": str(doc.id), "paper_size": "A4", "color_mode": "bw", "copies": 1}],
    )

    # Pending unapproved order CANNOT be queued for automatic/manual printing
    with pytest.raises(PrintWorkflowError):
        queue_print_jobs_for_order(order)

    # Accept order -> queue job
    transition_order_status(order, new_status=Order.Status.ACCEPTED, staff_user=owner)
    jobs = queue_print_jobs_for_order(order, trigger_mode=PrintJob.TriggerMode.MANUAL, actor_label="owner")
    assert len(jobs) == 1
    job = jobs[0]

    # Calling queue again does NOT create a duplicate job
    assert queue_print_jobs_for_order(order) == []

    # Agent sends heartbeat & claims job
    headers = {"HTTP_X_AGENT_ID": device.device_identifier, "HTTP_AUTHORIZATION": f"Bearer {raw_token}"}
    hb = client.post(
        "/api/agent/heartbeat/",
        data={"printers": [{"name": "Canon G2030 series", "is_online": True, "supports_color": True}]},
        content_type="application/json",
        **headers,
    )
    assert hb.status_code == 200
    assert shop.printers.filter(name="Canon G2030 series").exists()

    claim = client.get("/api/agent/jobs/next/", **headers)
    assert claim.status_code == 200
    assert len(claim.json()["jobs"]) == 1

    # Download document bytes
    dl = client.get(f"/api/agent/jobs/{job.id}/document/", **headers)
    assert dl.status_code == 200

    # Simulate uncertain outcome (printer disconnected after spooling)
    st = client.post(
        f"/api/agent/jobs/{job.id}/status/",
        data={"status": "needs_verification", "message": "USB cable unplugged mid-job"},
        content_type="application/json",
        **headers,
    )
    assert st.status_code == 200
    job.refresh_from_db()
    assert job.status == PrintJob.Status.NEEDS_VERIFICATION
    assert not job.can_retry_safely

    # Even now, blind queuing is blocked until staff verifies physical outcome!
    assert queue_print_jobs_for_order(order) == []

    # Staff verifies physical pages did NOT come out -> safely creates retry attempt v2
    retry_job = staff_verify_and_retry_job(job, staff_user=owner, did_physical_print_succeed=False)
    assert retry_job.attempt_number == 2
    assert retry_job.status == PrintJob.Status.QUEUED

    # Token rotation works seamlessly
    rot = client.post("/api/agent/rotate-token/", **headers)
    assert rot.status_code == 200
    new_token = rot.json()["device_token"]
    assert new_token != raw_token
    hb2 = client.post(
        "/api/agent/heartbeat/",
        data={"printers": []},
        content_type="application/json",
        HTTP_X_AGENT_ID=device.device_identifier,
        HTTP_AUTHORIZATION=f"Bearer {new_token}",
    )
    assert hb2.status_code == 200
