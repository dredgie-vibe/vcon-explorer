#!/usr/bin/env python3
"""
Generate four AI Agent samples for the ai_agent extension
(draft-birkholz-vcon-ai-agent-extension-00), written in vCon core-05 shape:

  vcon-28-ai-receptionist.json   AI-handled inbound call, appointment booking
  vcon-29-ai-assisted-call.json  Human call with real-time AI assistant and CRM lookup
  vcon-30-ai-multiagent.json     Triage agent consults and transfers to a billing agent
  vcon-31-ai-governance.json     Failed tool call, redaction, integrity and file attribution

Session objects carry the agent session data; Event Objects use the
core-05 transfer types where a transfer happens. Run _index.py afterwards.

Note: the ai_agent draft still says "session" (singular) in places where
core-05 says "sessions" (array). These samples follow core-05.
"""
raise SystemExit("OBSOLETE: the AI samples now come from _make_ai_demo.py. Do not run this script.")
import hashlib
import json
import os
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
NS = uuid.UUID("11111111-2222-3333-4444-555555555555")  # same namespace as _generate.py


def did(slug):
    return str(uuid.uuid5(NS, slug))


def sha512(text):
    return "sha512-" + hashlib.sha512(text.encode()).hexdigest()


def at(base, seconds):
    """ISO-8601 timestamp `seconds` after base (a datetime string prefix)."""
    from datetime import datetime, timedelta, timezone
    b = datetime.fromisoformat(base).replace(tzinfo=timezone.utc)
    return (b + timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


def recording(slug, start, duration, parties, originator_first=True, **extra):
    d = {
        "type": "recording", "start": start, "duration": duration,
        "parties": parties, "mediatype": "audio/x-wav",
        "filename": f"{slug}.wav",
        "url": f"https://media.vcon.example.net/{slug}.wav",
        "content_hash": sha512(slug), "alg": "SHA-512",
        "disposition": "answered",
    }
    d.update(extra)
    return d


def message(slug, idx, start, party, body, *, entry_id, parent_id=None,
            model_id=None, token_usage=None):
    d = {
        "type": "text", "start": start, "parties": party, "mediatype": "text/plain",
        "body": body, "encoding": "none",
        "entry_id": entry_id,
    }
    if parent_id:
        d["parent_id"] = parent_id
    if model_id:
        d["model_id"] = model_id
    if token_usage:
        d["token_usage"] = token_usage
    return d


def event(kind, time, sessions, party, **fields):
    e = {"type": kind, "time": time, "sessions": sessions, "party": party}
    e.update(fields)
    return e


def analysis(atype, dialogs, vendor, product, body, mediatype="application/json"):
    return {
        "type": atype, "dialog": dialogs, "mediatype": mediatype,
        "vendor": vendor, "product": product, "encoding": "json",
        "body": json.dumps(body) if not isinstance(body, str) else body,
    }


def vcon(slug, created, subject, parties, dialog, sessions, events=None,
         analysis_=None, extensions=None, **top):
    v = {
        "vcon": "0.5.0",
        "uuid": did(slug),
        "created_at": created,
        "subject": subject,
        "extensions": extensions or ["ai_agent"],
        "parties": parties,
        "dialog": dialog,
        "sessions": sessions,
    }
    if events:
        v["events"] = events
    if analysis_:
        v["analysis"] = analysis_
    v.update(top)
    return v


def agent_party(name, model_id, provider, cli_name, cli_version, **extra):
    p = {"name": name, "type": "bot",
         "agent_meta": {"model_id": model_id, "model_provider": provider,
                        "cli_name": cli_name, "cli_version": cli_version}}
    p.update(extra)
    return p


# ---------------------------------------------------------------------------
# 28 — AI receptionist: inbound call, appointment booking
# ---------------------------------------------------------------------------
def v28():
    slug = "28-ai-receptionist"
    t0 = "2026-11-20T15:02:10"
    parties = [
        {"name": "Dana Whitfield", "tel": "+1-512-555-0172", "type": "human"},
        agent_party("AI Receptionist — Harbor Dental", "claude-sonnet-4-5", "anthropic",
                    "voice-agent-runtime", "2.3.1", tel="+1-512-555-0100"),
    ]
    dialog = [
        recording(slug, at(t0, 0), 214.0, [0, 1]),
        message(slug, 1, at(t0, 4), [1],
                "Harbor Dental, this is the scheduling assistant. How can I help?",
                entry_id="e1", model_id="claude-sonnet-4-5",
                token_usage={"input": 1210, "output": 22, "cached": 980, "total": 1232, "cost": 0.0021}),
        message(slug, 2, at(t0, 9), [0],
                "I need a cleaning next Monday, ideally late morning.",
                entry_id="e2", parent_id="e1"),
        message(slug, 3, at(t0, 15), [1],
                "Let me check Dr. Park's availability for Monday.",
                entry_id="e3", parent_id="e2", model_id="claude-sonnet-4-5",
                token_usage={"input": 1560, "output": 48, "cached": 1210, "reasoning": 120, "total": 1728, "cost": 0.0030}),
        message(slug, 4, at(t0, 96), [1],
                "Dr. Park has 9:30 or 11:00 on Monday 24 November. Which do you prefer?",
                entry_id="e6", parent_id="e5", model_id="claude-sonnet-4-5",
                token_usage={"input": 1890, "output": 35, "cached": 1500, "total": 1925, "cost": 0.0033}),
        message(slug, 5, at(t0, 128), [1],
                "Booked: cleaning with Dr. Park, Monday 24 November at 11:00. You will get a text confirmation.",
                entry_id="e8", parent_id="e7", model_id="claude-sonnet-4-5",
                token_usage={"input": 2104, "output": 41, "cached": 1700, "total": 2145, "cost": 0.0038}),
    ]
    sessions = [{
        "start": at(t0, 0), "duration": 214.0, "parties": [0, 1], "dialog": [0, 1, 2, 3, 4, 5],
        "agent_session_id": "rcpt-7f3a21", "format": "interactive",
        "environment": {"working_dir": "/srv/receptionist",
                        "vcs": {"type": "git", "revision": "a1b2c3d", "branch": "main",
                                "repository": "https://git.example.net/harbor/receptionist"},
                        "sandboxes": []},
    }]
    events = [
        event("tool-call", at(t0, 97), [0], 1, tool_name="check_availability",
              input={"date": "2026-11-24", "provider": "Dr. Park"}, call_id="c1",
              entry_id="e4", parent_id="e3"),
        event("tool-result", at(t0, 98), [0], 1, output={"slots": ["09:30", "11:00"]},
              call_id="c1", status="completed", is_error=False, entry_id="e5", parent_id="e4"),
        event("tool-call", at(t0, 126), [0], 1, tool_name="book_appointment",
              input={"slot": "2026-11-24T11:00", "provider": "Dr. Park", "patient": "Dana Whitfield"},
              call_id="c2", entry_id="e7", parent_id="e6"),
        event("tool-result", at(t0, 127), [0], 1, output={"confirmation": "HD-55102"},
              call_id="c2", status="completed", is_error=False, entry_id="e8", parent_id="e7"),
        event("system-event", at(t0, 213), [0], 1, event_type="call_ended",
              data={"reason": "caller_hangup"}, entry_id="e9", parent_id="e8"),
    ]
    return vcon(
        slug, at(t0, 220), "AI receptionist — cleaning booked (Dana Whitfield)",
        parties, dialog, sessions, events,
        extensions=["ai_agent"],
        recording_agent={"name": "voice-recorder", "version": "1.9.0"},
        vcs={"type": "git", "revision": "a1b2c3d", "branch": "main",
             "repository": "https://git.example.net/harbor/receptionist"},
    )


# ---------------------------------------------------------------------------
# 29 — Human call with real-time AI assistance and a CRM lookup
# ---------------------------------------------------------------------------
def v29():
    slug = "29-ai-assisted-call"
    t0 = "2026-11-21T10:14:00"
    parties = [
        {"name": "Ruth Okafor", "tel": "+1-415-555-0188", "type": "human", "role": "customer"},
        {"name": "Maria Ortiz", "tel": "+1-737-555-0909", "type": "human", "role": "agent",
         "mailto": "maria.ortiz@helix.example"},
        agent_party("Real-time Assist", "claude-haiku-4-5", "anthropic",
                    "agent-assist-runtime", "1.4.0", role="ai-assistant"),
    ]
    dialog = [
        recording(slug, at(t0, 0), 615.0, [0, 1], interaction_type="voice",
                  interaction_id="INT-AI-29", skill="billing-tier2",
                  campaign="inbound-billing"),
        message(slug, 1, at(t0, 40), [2],
                "Suggestion: account is gold tier with two open tickets. Confirm the duplicate charge first.",
                entry_id="a1", model_id="claude-haiku-4-5",
                token_usage={"input": 2400, "output": 58, "cached": 1900, "total": 2458, "cost": 0.0009}),
        message(slug, 2, at(t0, 330), [2],
                "Ticket HX-2291 is linked to the same charge. Offer the credit and close both.",
                entry_id="a2", parent_id="a1", model_id="claude-haiku-4-5",
                token_usage={"input": 2980, "output": 40, "cached": 2400, "total": 3020, "cost": 0.0011}),
    ]
    sessions = [{
        "start": at(t0, 0), "duration": 615.0, "parties": [0, 1, 2], "dialog": [0, 1, 2],
        "agent_session_id": "assist-44c9e1", "format": "interactive",
        "environment": {"working_dir": "/srv/agent-assist", "sandboxes": []},
    }]
    events = [
        event("tool-call", at(t0, 42), [0], 2, tool_name="crm_lookup",
              input={"phone": "+1-415-555-0188"}, call_id="k1", entry_id="a0"),
        event("tool-result", at(t0, 43), [0], 2,
              output={"account": "ACME-4471", "tier": "gold", "open_tickets": 2},
              call_id="k1", status="completed", is_error=False, entry_id="a0r", parent_id="a0"),
        event("reasoning", at(t0, 44), [0], 2, content="Caller has two open tickets; the disputed charge matches HX-2291.",
              subject="account-context", entry_id="a0x", parent_id="a0r"),
    ]
    return vcon(
        slug, at(t0, 620), "Billing call with real-time AI assist (ACME-4471)",
        parties, dialog, sessions, events,
        extensions=["ai_agent", "CC"],
        recording_agent={"name": "contact-center-recorder", "version": "7.2.0"},
    )


# ---------------------------------------------------------------------------
# 30 — Multi-agent: triage consults a billing agent, then transfers the caller
# ---------------------------------------------------------------------------
def v30():
    slug = "30-ai-multiagent"
    t0 = "2026-11-22T09:30:00"
    parties = [
        {"name": "Karim Haddad", "tel": "+1-312-555-0147", "type": "human"},
        agent_party("Triage Agent", "claude-haiku-4-5", "anthropic", "telco-agent-runtime", "3.0.2"),
        agent_party("Billing Agent", "claude-sonnet-4-5", "anthropic", "telco-agent-runtime", "3.0.2"),
    ]
    dialog = [
        recording(slug, at(t0, 0), 300.0, [0, 1]),                     # original call
        message(slug, 1, at(t0, 20), [1], "Thanks for calling. What can I help with today?",
                entry_id="t1", model_id="claude-haiku-4-5",
                token_usage={"input": 900, "output": 20, "total": 920, "cost": 0.0003}),
        message(slug, 2, at(t0, 170), [1], "Billing question detected. I'm bringing in our billing agent.",
                entry_id="t2", parent_id="t1", model_id="claude-haiku-4-5",
                token_usage={"input": 1500, "output": 30, "reasoning": 60, "total": 1590, "cost": 0.0005}),
        message(slug, 3, at(t0, 185), [2, 1],
                "Account A-7731 shows a duplicate roaming charge. Confirming the fix with the caller.",
                entry_id="b1", parent_id="t2", model_id="claude-sonnet-4-5",
                token_usage={"input": 2300, "output": 52, "cached": 1200, "total": 2352, "cost": 0.0042}),
        message(slug, 4, at(t0, 240), [2], "Roaming charge reversed. Anything else for you today?",
                entry_id="b2", parent_id="b1", model_id="claude-sonnet-4-5",
                token_usage={"input": 2600, "output": 28, "cached": 2100, "total": 2628, "cost": 0.0030}),
    ]
    sessions = [
        {"start": at(t0, 0), "duration": 300.0, "parties": [0, 1], "dialog": [0, 1, 2],
         "agent_session_id": "triage-9a1", "format": "autonomous"},   # 0: original call
        {"start": at(t0, 175), "duration": 20.0, "parties": [1, 2], "dialog": [3],
         "agent_session_id": "consult-9a2", "format": "autonomous"},  # 1: consultation (caller on hold)
        {"start": at(t0, 195), "duration": 105.0, "parties": [2, 0], "dialog": [4],
         "agent_session_id": "billing-9a3", "format": "autonomous"},  # 2: target call with caller
        {"start": at(t0, 0), "duration": 300.0, "parties": [0, 1, 2],
         "sessions": [{"session": 0, "type": "child", "description": "triage"},
                      {"session": 1, "type": "child", "description": "consultation"},
                      {"session": 2, "type": "child", "description": "billing"}]},  # 3: whole interaction
    ]
    events = [
        event("consultation-start", at(t0, 172), [0], 1, transfer_target=2, consultation=1),
        event("consultative-transfer", at(t0, 195), [0], 1, transferee=0, transfer_target=2,
              consultation=1, target_session=2),
        event("tool-call", at(t0, 186), [1], 2, tool_name="lookup_account",
              input={"account": "A-7731"}, call_id="l1", entry_id="b0", parent_id="t2"),
        event("tool-result", at(t0, 187), [1], 2, output={"duplicate_charge": True, "amount_usd": 18.40},
              call_id="l1", status="completed", is_error=False, entry_id="b0r", parent_id="b0"),
        event("reasoning", at(t0, 170), [0], 1, content="Billing intent with a possible duplicate charge; consult the billing agent before transfer.",
              subject="routing", entry_id="t1x", parent_id="t1"),
    ]
    return vcon(
        slug, at(t0, 310), "Multi-agent call: triage → billing (A-7731 roaming credit)",
        parties, dialog, sessions, events,
        extensions=["ai_agent"],
        recording_agent={"name": "telco-recorder", "version": "2.0.0"},
    )


# ---------------------------------------------------------------------------
# 31 — Governance: failed tool call, redaction, integrity and file attribution
# ---------------------------------------------------------------------------
def v31():
    slug = "31-ai-governance"
    t0 = "2026-11-23T16:45:00"
    body_redacted = "Card ending [REDACTED:PCI] was declined. I can update the billing address on file."
    body_turn = "I have updated the address mapping for your account."
    parties = [
        {"name": "Priya Raman", "tel": "+1-202-555-0133", "type": "human", "role": "customer"},
        agent_party("Support Agent", "claude-sonnet-4-5", "anthropic", "support-agent", "4.0.0", role="agent"),
        {"name": "Owen Kearns", "mailto": "owen.kearns@helix.example", "type": "human", "role": "supervisor"},
    ]
    dialog = [
        recording(slug, at(t0, 0), 402.0, [0, 1], interaction_type="voice",
                  interaction_id="INT-GOV-31", skill="payments-tier1"),
        message(slug, 1, at(t0, 60), [1], body_redacted,
                entry_id="g1", model_id="claude-sonnet-4-5",
                token_usage={"input": 3100, "output": 44, "cached": 2500, "total": 3144, "cost": 0.0050}),
        message(slug, 2, at(t0, 300), [1], body_turn,
                entry_id="g2", parent_id="g1", model_id="claude-sonnet-4-5",
                token_usage={"input": 3400, "output": 26, "cached": 2900, "total": 3426, "cost": 0.0055}),
    ]
    sessions = [{
        "start": at(t0, 0), "duration": 402.0, "parties": [0, 1, 2], "dialog": [0, 1, 2],
        "agent_session_id": "support-5c0e88", "format": "interactive",
        "environment": {"working_dir": "/srv/support-agent",
                        "vcs": {"type": "git", "revision": "9f8e7d6", "branch": "release/2026-11",
                                "repository": "https://git.example.net/helix/support-agent"},
                        "sandboxes": ["/srv/sandbox/support-5c0e88"]},
    }]
    events = [
        event("tool-call", at(t0, 240), [0], 1, tool_name="update_billing_address",
              input={"account": "A-19", "address_key": "billing.primary"}, call_id="u1",
              entry_id="g3", parent_id="g2"),
        event("tool-result", at(t0, 245), [0], 1, output={"error": "CRM timeout after 5000ms"},
              call_id="u1", status="error", is_error=True, entry_id="g3r", parent_id="g3"),
        event("tool-call", at(t0, 252), [0], 1, tool_name="update_billing_address",
              input={"account": "A-19", "address_key": "billing.primary"}, call_id="u2",
              entry_id="g4", parent_id="g3r"),
        event("tool-result", at(t0, 254), [0], 1, output={"updated": True},
              call_id="u2", status="completed", is_error=False, entry_id="g4r", parent_id="g4"),
        event("system-event", at(t0, 255), [0], 1, event_type="policy_check",
              data={"policy": "pci-redaction", "result": "applied", "segments": 1},
              entry_id="g5", parent_id="g4r"),
        event("system-event", at(t0, 300), [0], 2, event_type="human_review_requested",
              data={"reason": "failed tool call retried"}, entry_id="g6", parent_id="g5"),
    ]
    analysis_ = [
        analysis("redaction_log", [1], "Helix", "Redactor v2",
                 [{"start": 0, "end": 5, "category": "PCI", "reason": "card-number-spoken"}]),
        analysis("integrity_evidence", [0, 1, 2], "Helix", "Evidence v1", {
            "dialog_hashes": {"0": sha512("recording-31"), "1": sha512(body_redacted),
                              "2": sha512(body_turn)},
            "alg": "SHA-512",
            "note": "Hashes of the dialog content as stored; check against the SCITT receipt for this vCon.",
        }),
    ]
    file_attr = {
        "files": [{
            "path": "config/billing-address-map.yaml",
            "conversations": [{
                "url": "https://git.example.net/helix/support-agent/commit/9f8e7d6",
                "contributor": {"type": "ai", "model_id": "claude-sonnet-4-5"},
                "ranges": [{"start_line": 12, "end_line": 19,
                            "content_hash": sha512("billing.primary:A-19"),
                            "content_hash_alg": "sha-512"}],
            }],
        }],
    }
    return vcon(
        slug, at(t0, 410), "AI action audit — failed CRM update, retried, PCI redacted",
        parties, dialog, sessions, events, analysis_,
        extensions=["ai_agent", "CC"],
        recording_agent={"name": "contact-center-recorder", "version": "7.2.0"},
        vcs={"type": "git", "revision": "9f8e7d6", "branch": "release/2026-11",
             "repository": "https://git.example.net/helix/support-agent"},
        file_attribution=file_attr,
    )


def main():
    for name, build in [
        ("vcon-28-ai-receptionist.json", v28),
        ("vcon-29-ai-assisted-call.json", v29),
        ("vcon-30-ai-multiagent.json", v30),
        ("vcon-31-ai-governance.json", v31),
    ]:
        path = os.path.join(HERE, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(build(), f, indent=2, ensure_ascii=False)
            f.write("\n")
        print("wrote", name)


if __name__ == "__main__":
    main()
