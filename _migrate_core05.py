#!/usr/bin/env python3
"""
Normalise vCon sample files to draft-ietf-vcon-vcon-core-05 (vcon "0.5.0")
and the current extension drafts:

  - draft-ietf-vcon-vcon-core-05          top-level "vcon" value, sessions/events,
                                          attachment "purpose" (was "type"),
                                          dialog "originator" moved to Session Objects,
                                          party "timezone" removed (not a core parameter)
  - draft-ietf-vcon-cc-extension-02       skill stays a string (normative text)
  - draft-howe-vcon-wtf-extension-03      analysis type "wtf_transcription", body restructured
                                          (transcript / segments / speakers / metadata)
  - draft-howe-vcon-lifecycle-02          lifecycle events are SCITT entries, not vCon content;
                                          the vCon keeps only the receipt references

Idempotent: a file already in the new shape is left unchanged.
Run directly to normalise every vcon-*.json in this folder, or import
normalize_dir() from other scripts (the generators / _index.py do this).
"""
import copy
import glob
import json
import os
import sys

CORE_VERSION = "0.5.0"
HERE = os.path.dirname(os.path.abspath(__file__))

PARTY_EVENT_MAP = {
    "join": "join",
    "drop": "drop",
    "silent_join": "join",   # core-05 has no silent-join type; recorded as join
    "hold": "hold",
    "unhold": "unhold",
    "mute": "mute",
    "unmute": "unmute",
}

# core-05 transfer event types (Section "Transfer Event Types").
TRANSFER_TYPES = {"consultation-start", "blind-transfer",
                  "consultative-transfer", "transfer-abandoned"}


def _flatten_parties(value):
    if value is None:
        return []
    if isinstance(value, list):
        out = []
        for x in value:
            out.extend(_flatten_parties(x))
        return out
    return [value]


def _speaker_index(s):
    # "S0" -> 0 ; ints pass through
    if isinstance(s, str) and s[:1] == "S" and s[1:].isdigit():
        return int(s[1:])
    return s


def _wtf_v3(payload, parties, created_at):
    """Convert a legacy WTF/1.0 payload into the wtf-03 body shape."""
    segs_in = payload.get("segments", [])
    speakers_in = payload.get("speakers", [])
    quality = payload.get("quality") or {}
    conf = quality.get("overall_confidence")
    provider = payload.get("provider") or {}

    segments = []
    by_speaker = {}
    for i, seg in enumerate(segs_in):
        sid = _speaker_index(seg.get("speaker"))
        segments.append({
            "id": i,
            "start": seg["start"],
            "end": seg["end"],
            "text": seg["text"],
            "confidence": conf,
            "speaker": sid,
        })
        by_speaker.setdefault(sid, []).append(i)

    speakers = {}
    for sp in speakers_in:
        sid = _speaker_index(sp.get("speaker"))
        party_idx = sp.get("party")
        label = sp.get("role", "speaker")
        if party_idx is not None and party_idx < len(parties):
            label = parties[party_idx].get("name", label)
        speakers[str(sid)] = {
            "id": sid,
            "label": label,
            "segments": by_speaker.get(sid, []),
            "total_time": sp.get("talk_time_s"),
            "confidence": conf,
        }

    duration = max((s["end"] for s in segs_in), default=0)
    body = {
        "transcript": {
            "text": " ".join(s["text"] for s in segs_in),
            "language": "en-US",
            "duration": duration,
            "confidence": conf,
        },
        "segments": segments,
        "speakers": speakers,
        "metadata": {
            "created_at": created_at,
            "processed_at": created_at,
            "provider": str(provider.get("name", "")).lower(),
            "model": provider.get("model", ""),
            "audio": {"duration": duration},
            "options": {"language": provider.get("language", "")},
        },
        "quality": {
            "average_confidence": conf,
            "processing_warnings": [],
        },
    }
    redactions = [
        {"segment": i, "category": s["redaction"]}
        for i, s in enumerate(segs_in) if s.get("redaction")
    ]
    if redactions:
        body["extensions"] = {"redactions": redactions}
    return body


def _is_legacy(v):
    if v.get("vcon") != CORE_VERSION:
        return True
    if "must_support" in v or "group" in v:
        return True
    for p in v.get("parties", []):
        if "timezone" in p:
            return True
    for d in v.get("dialog", []):
        if "originator" in d or "party_history" in d:
            return True
    for a in v.get("attachments", []):
        if "type" in a:
            return True
    for a in v.get("analysis", []):
        if a.get("schema") == "WTF/1.0":
            return True
    for a in v.get("attachments", []):
        if a.get("mediatype") == "application/vcon-lifecycle+json":
            return True
    return False


def migrate(v):
    """Return a migrated copy of vCon dict v (or v itself if already current)."""
    if not _is_legacy(v):
        return v

    v = copy.deepcopy(v)
    parties = v.get("parties", [])
    dialogs = v.get("dialog", [])
    created_at = v.get("created_at", "")

    # --- parties: timezone is not a core-05 Party parameter
    for p in parties:
        p.pop("timezone", None)

    # --- analysis: WTF/1.0 -> wtf_transcription (wtf-03)
    extensions = list(v.get("extensions", []))
    for a in v.get("analysis", []):
        if a.get("schema") == "WTF/1.0":
            raw = a.get("body")
            payload = json.loads(raw) if isinstance(raw, str) else raw
            body = _wtf_v3(payload, parties, created_at)
            provider = payload.get("provider") or {}
            a["type"] = "wtf_transcription"
            a.pop("schema", None)
            a["vendor"] = str(provider.get("name", a.get("vendor", "")))
            a["product"] = provider.get("model", a.get("product", ""))
            a["mediatype"] = "application/json"
            a["encoding"] = "json"
            a["body"] = json.dumps(body)
            a.pop("filename", None)
    extensions = ["wtf_transcription" if e == "WTF" else e for e in extensions]
    if extensions:
        v["extensions"] = list(dict.fromkeys(extensions))

    # --- attachments: "type" -> "purpose"; lifecycle events move out of the vCon
    new_atts = []
    lifecycle_receipts = None
    for a in v.get("attachments", []):
        if a.get("mediatype") == "application/vcon-lifecycle+json":
            raw = a.get("body")
            lc = json.loads(raw) if isinstance(raw, str) else (raw or {})
            lifecycle_receipts = {
                "transparency_service": lc.get("transparency_service"),
                "receipts": [e.get("receipt") for e in lc.get("events", []) if e.get("receipt")],
            }
            continue
        if "type" in a:
            a["purpose"] = a.pop("type")
        new_atts.append(a)
    v["attachments"] = new_atts
    if lifecycle_receipts is not None:
        analysis = {
            "type": "scitt_receipts",
            "mediatype": "application/json",
            "vendor": "SCITT",
            "product": "Transparency Service",
            "encoding": "json",
            "body": json.dumps({
                **lifecycle_receipts,
                "note": "Lifecycle events are recorded on the SCITT ledger, not in the vCon "
                        "(draft-howe-vcon-lifecycle-02). Only receipt references are kept here.",
            }),
        }
        v.setdefault("analysis", []).append(analysis)

    # --- sessions and events (core-05)
    sessions = []
    session_of_dialog = {}
    events = []
    if dialogs:
        per_dialog = any(d.get("party_history") for d in dialogs)
        groups = [[i] for i in range(len(dialogs))] if per_dialog else [list(range(len(dialogs)))]
        for idxs in groups:
            contributors = []
            for i in idxs:
                contributors += _flatten_parties(dialogs[i].get("parties"))
            receivers = list(dict.fromkeys(x for x in contributors if x is not None))
            orig = next((dialogs[i]["originator"] for i in idxs
                         if dialogs[i].get("originator") is not None), None)
            if orig is not None:
                receivers = [orig] + [x for x in receivers if x != orig]
            starts = [dialogs[i]["start"] for i in idxs if dialogs[i].get("start")]
            s = {"start": min(starts) if starts else created_at,
                 "parties": receivers,
                 "dialog": idxs}
            sessions.append(s)
            for i in idxs:
                session_of_dialog[i] = len(sessions) - 1

        for i, d in enumerate(dialogs):
            for h in d.pop("party_history", None) or []:
                if h.get("event") in TRANSFER_TYPES:
                    ev = {
                        "type": h["event"],
                        "time": h["time"],
                        "party": h["party"],             # the Transferor
                        "sessions": [session_of_dialog[i]],  # original call
                        "transferee": h["transferee"],
                        "transfer_target": h["transfer_target"],
                    }
                    if h.get("target_dialog") is not None:
                        ev["target_session"] = session_of_dialog[h["target_dialog"]]
                    events.append(ev)
                    continue
                mapped = PARTY_EVENT_MAP.get(h.get("event"))
                if mapped is None:
                    continue
                events.append({
                    "type": mapped,
                    "time": h["time"],
                    "party": h["party"],
                    "sessions": [session_of_dialog[i]],
                })
            d.pop("originator", None)

        # A multi-segment call (sessions per dialog) gets a parent session that
        # references the segments as children: the complete customer interaction.
        if per_dialog and len(sessions) > 1:
            parent_parties = []
            for s in sessions:
                parent_parties += s["parties"]
            parent_parties = list(dict.fromkeys(parent_parties))
            first_orig = sessions[0]["parties"][0]
            parent_parties = [first_orig] + [p for p in parent_parties if p != first_orig]
            sessions.append({
                "start": sessions[0]["start"],
                "parties": parent_parties,
                "sessions": [
                    {"session": idx, "type": "child",
                     "description": f"segment {idx + 1}"}
                    for idx in range(len(sessions))
                ],
            })

    if sessions:
        v["sessions"] = sessions
    if events:
        v["events"] = events
    v["vcon"] = CORE_VERSION
    v.pop("must_support", None)
    v.pop("group", None)
    return v


def normalize_dir(folder=HERE):
    """Migrate every vcon-*.json (except JWE-encrypted files). Returns changed names."""
    changed = []
    for path in sorted(glob.glob(os.path.join(folder, "vcon-*.json"))):
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        if "protected" in v and "dialog" not in v:
            continue  # JWE envelope; inner payload is out of scope for this pass
        new = migrate(v)
        if new is not v:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(new, f, indent=2, ensure_ascii=False)
                f.write("\n")
            changed.append(os.path.basename(path))
    return changed


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else HERE
    names = normalize_dir(target)
    print(f"Migrated {len(names)} vCon files to core-05 ({CORE_VERSION}):")
    for n in names:
        print("  ", n)
