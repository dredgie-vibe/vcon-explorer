#!/usr/bin/env python3
"""
Rebuild index.json by scanning every vcon-*.json file in this directory.

Run this any time you add (or hand-edit) a vCon JSON file. The dashboard
(index.html) reads index.json on load and uses it as the manifest of
files to fetch.

    python3 _index.py
"""

import json, os, glob
from datetime import datetime, timezone

from _migrate_core05 import normalize_dir

HERE = os.path.dirname(os.path.abspath(__file__))

EXT_KNOWN = {
    "CC":               "Contact Center (draft-ietf-vcon-cc-extension-02)",
    "wtf_transcription": "World Transcription Format (draft-howe-vcon-wtf-extension-03)",
    # Legacy dashboard token; the -03 draft registers "wtf_transcription" instead.
    "WTF":              "Legacy alias for wtf_transcription (draft-howe-vcon-wtf-extension-03)",
    # Not in the current datatracker listing; kept until confirmed or dropped.
    "Consent":          "Consent attachment (draft-howe-vcon-consent — not in current listing)",
    # "SIP" is the legacy ad-hoc token used by vcon-18; "sip-signaling" is the
    # formal extension token registered by draft-howe-vcon-sip-signaling-00 §3.1.
    "SIP":              "SIP signaling (legacy token — draft-howe-vcon-sip-signaling; not in current listing)",
    "sip-signaling":    "SIP signaling + STIR/SHAKEN (draft-howe-vcon-sip-signaling; not in current listing)",
    # Lifecycle events live on SCITT (lifecycle-02); the vCon keeps receipt references only.
    "Lifecycle":        "SCITT lifecycle receipts (draft-howe-vcon-lifecycle-02)",
}

def iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def main():
    changed = normalize_dir(HERE)
    if changed:
        print(f"  migrated to core-05: {len(changed)} file(s)")
    files = sorted(glob.glob(os.path.join(HERE, "vcon-*.json")))
    rows = []
    for fp in files:
        try:
            v = json.load(open(fp))
        except Exception as e:
            print(f"  ! skipping {os.path.basename(fp)}: {e}")
            continue
        # JWE form detection: ciphertext + iv + tag at top level, no plaintext keys
        is_encrypted = "ciphertext" in v and "iv" in v and "tag" in v
        if is_encrypted:
            up = v.get("unprotected") or {}
            rows.append({
                "file":             os.path.basename(fp),
                "uuid":             up.get("vcon-uuid"),
                "subject":          None,
                "created_at":       up.get("vcon-created"),
                "extensions":       [],
                "must_support":     [],
                "party_count":      0, "dialog_count": 0,
                "analysis_count":   0, "attachment_count": 0,
                "category":         "encrypted",
                "form":             "encrypted",
            })
        else:
            rows.append({
                "file":             os.path.basename(fp),
                "uuid":             v.get("uuid"),
                "subject":          v.get("subject"),
                "created_at":       v.get("created_at"),
                "extensions":       v.get("extensions", []),
                "must_support":     v.get("must_support", []),
                "party_count":      len(v.get("parties",     [])),
                "dialog_count":     len(v.get("dialog",      [])),
                "analysis_count":   len(v.get("analysis",    [])),
                "attachment_count": len(v.get("attachments", [])),
                "category":         "extended" if v.get("extensions") else "standard",
                "form":             "unsigned",
            })

    out = {
        "schema":          "vcon-corpus-index/0.1",
        "generated_at":    iso_now(),
        "spec_references": [
            "draft-ietf-vcon-vcon-core-05",
            "draft-ietf-vcon-cc-extension-02",
            "draft-howe-vcon-wtf-extension-03",
            "draft-howe-vcon-consent-00 (not in current listing)",
            "draft-howe-vcon-sip-signaling-00 (not in current listing)",
            "draft-howe-vcon-lifecycle-02",
        ],
        "extensions_known": EXT_KNOWN,
        "count":            len(rows),
        "vcons":            rows,
    }
    with open(os.path.join(HERE, "index.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"Reindexed {len(rows)} vCon files -> index.json")

if __name__ == "__main__":
    main()
