"""Human approval in action: an outreach agent drafts an email but may not send it on its own.

Run it, then open the dashboard's Approvals page and approve or reject. The script waits for you.

    python examples/approval_demo.py
"""

from nigraan import ApprovalDenied, Nigraan

ng = Nigraan()


@ng.guarded("send_email", risk="high", reason="First email to a new lead", timeout=600,
            payload_from=lambda to, subject, body: {"to": to, "subject": subject, "preview": body[:200]})
def send_email(to: str, subject: str, body: str) -> str:
    # a real agent would call Gmail or SMTP here
    return f"sent to {to}"


with ng.run("outreach_followup", input="Follow up with the lead from the AI Connect event") as run:
    with ng.llm("draft_email", model="gemini-2.5-flash") as call:
        body = "Assalam o Alaikum, thank you for visiting our stall at AI Connect. Could we book a short call this week?"
        call.record(output=body, tokens_in=640, tokens_out=60)
    print("Waiting for a decision on the dashboard (Approvals page)...")
    try:
        result = send_email("lead@example.com", "Following up from AI Connect", body)
        run.output = result
        print("Approved:", result)
    except ApprovalDenied as denied:
        run.output = "email not sent"
        print("Not sent:", denied)

ng.flush()
