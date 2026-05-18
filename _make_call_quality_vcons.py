#!/usr/bin/env python3
"""
Generate 5 metadata-only 2-party vCons + matching SIP/RTP pcaps, each
carrying a call_quality analysis with ITU-T / RFC 3611 voice-quality
metrics: MOS, R-Factor, concealed seconds, jitter buffer discards,
burst loss avg, codec impact (Ie).

Profiles span the quality spectrum from pristine to bad so the
"Call quality over time" chart on the dashboard has a useful range.

Outputs:
  vcon-21..25-*.json
  media/<slug>-trace.pcap
"""

import os, json, struct, hashlib, uuid, base64
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
NS   = uuid.UUID("11111111-2222-3333-4444-555555555555")


# -------------------------------------------------------------------
# draft-howe-vcon-sip-signaling helpers
# -------------------------------------------------------------------
# These helpers build the SIP signaling + STIR/SHAKEN data per the
# draft-howe-vcon-sip-signaling-00 layout:
#   * new optional parameters on Party Objects
#     (sip, stir, sip_contact, sip_user_agent, sip_display_name)
#   * new optional parameters on Dialog Objects
#     (sip_call_id, sip_from_tag, sip_to_tag, sip_cseq)
#   * Attachment Objects with `purpose` values from the draft
#     (sip-message-trace, stir-certificate, stir-verification-report)
#   * "sip-signaling" included in the vCon `extensions` array.

def b64u(b: bytes) -> str:
    """RFC 7515 / RFC 4648 base64url, no padding."""
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")

def b64u_json(obj) -> str:
    return b64u(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode("utf-8"))

def sip_identifiers(p):
    """Derive the SIP dialog identifiers from a profile. Kept aligned with
    the pcap generator so the call_id / tags in the vCon match the pcap."""
    return {
        "call_id":  f"{uuid.uuid5(NS, p['slug']+':callid')}",
        "from_tag": f"ft{p['idx']:02d}{uuid.uuid5(NS, p['slug']+':ft').hex[:6]}",
        "to_tag":   f"tt{p['idx']:02d}{uuid.uuid5(NS, p['slug']+':tt').hex[:6]}",
        "cseq":     314159,
        "branch":   f"z9hG4bK{uuid.uuid5(NS, p['slug']+':br').hex[:8]}",
    }

def passport_compact(p, attest_level):
    """Build a deterministic but realistic SHAKEN PASSporT (RFC 8588) as a
    JWS Compact Serialization string. Header + payload are real base64url
    JSON; the signature is a deterministic 64-byte digest stand-in.
    Producers MUST NOT trust this as a verifiable PASSporT — this is demo
    data — but the structure conforms to RFC 8225 / RFC 8588."""
    caller_tn = p["caller"]["tel"].replace("-", "").replace(" ", "")
    callee_tn = p["callee"]["tel"].replace("-", "").replace(" ", "")
    iat       = int(p["start"].timestamp())
    origid    = uuid.uuid5(NS, p["slug"]+":origid").hex[:26].upper()

    header = {
        "alg": "ES256",
        "ppt": "shaken",
        "typ": "passport",
        "x5u": "https://cert.stirshaken.alianza.example/sti-cert.pem",
    }
    payload = {
        "attest": attest_level,
        "dest":   {"tn": [callee_tn.lstrip("+")]},
        "iat":    iat,
        "orig":   {"tn": caller_tn.lstrip("+")},
        "origid": origid,
    }
    h_b64 = b64u_json(header)
    p_b64 = b64u_json(payload)
    sig   = hashlib.sha512((h_b64 + "." + p_b64).encode("ascii")).digest()[:64]
    return f"{h_b64}.{p_b64}.{b64u(sig)}"

def stir_cert_chain_pem(p):
    """Synthesize an illustrative PEM certificate chain for the SHAKEN
    signing key + STI-CA. Bodies are deterministic base64 noise — enough
    to make `application/pem-certificate-chain` render correctly in
    Wireshark / openssl-x509-style viewers without being a real cert."""
    seed_leaf = hashlib.sha512((p["slug"]+":leaf-cert").encode()).digest() * 8
    seed_ca   = hashlib.sha512((p["slug"]+":ca-cert").encode()).digest()   * 8
    def pem(label, raw):
        b = base64.b64encode(raw[:600]).decode("ascii")
        wrapped = "\n".join(b[i:i+64] for i in range(0, len(b), 64))
        return f"-----BEGIN {label}-----\n{wrapped}\n-----END {label}-----\n"
    return pem("CERTIFICATE", seed_leaf) + pem("CERTIFICATE", seed_ca)

def build_sip_message_trace(p, sip_ids, slug):
    """sip-message-trace attachment (application/json) — INVITE / 100 /
    180 / 200 / ACK / BYE for dialog 0. Headers carry the Identity header
    when the caller has a populated `stir` party parameter."""
    caller_tn = p["caller"]["tel"].replace("-", "").replace(" ", "")
    callee_tn = p["callee"]["tel"].replace("-", "").replace(" ", "")
    caller_uri = f"sip:{caller_tn}@carrier.example"
    callee_uri = f"sip:{callee_tn}@northwind.example"
    t0     = p["start"]
    pdd_ms = p["quality"].get("pdd_ms", 450)
    ring_ms_total  = pdd_ms + 3420
    answer_offset  = ring_ms_total
    sip_sig = p["sip"]

    def ts(ms): return (t0 + timedelta(milliseconds=ms)).replace(microsecond=(ms%1)*1000).isoformat()

    invite_headers = {
        "From": f"\"{caller_tn}\" <{caller_uri}>;tag={sip_ids['from_tag']}",
        "To":   f"<{callee_uri}>",
        "Call-ID": sip_ids["call_id"],
        "CSeq":    f"{sip_ids['cseq']} INVITE",
        "Contact": f"<sip:{caller_tn}@{p['caller']['ip_str']}:5060>",
        "Max-Forwards": "70",
        "User-Agent":   p["caller"]["user_agent"],
        "Content-Type": "application/sdp",
    }
    if sip_sig.get("identity_header"):
        invite_headers["Identity"] = sip_sig["identity_header"]
    if sip_sig.get("p_asserted_identity"):
        invite_headers["P-Asserted-Identity"] = sip_sig["p_asserted_identity"]

    final_headers = {
        "From": f"\"{caller_tn}\" <{caller_uri}>;tag={sip_ids['from_tag']}",
        "To":   f"<{callee_uri}>;tag={sip_ids['to_tag']}",
        "Call-ID": sip_ids["call_id"],
        "CSeq":    f"{sip_ids['cseq']} INVITE",
        "Contact": f"<sip:{callee_tn}@{p['callee']['ip_str']}:5060>",
        "User-Agent": p["callee"]["user_agent"],
    }
    bye_headers = {
        "From": f"\"{caller_tn}\" <{caller_uri}>;tag={sip_ids['from_tag']}",
        "To":   f"<{callee_uri}>;tag={sip_ids['to_tag']}",
        "Call-ID": sip_ids["call_id"],
        "CSeq":    f"{sip_ids['cseq']+1} BYE",
    }
    bye_ok_headers = dict(bye_headers)

    trace = {
        "version":  "1.0",
        "call_id":  sip_ids["call_id"],
        "messages": [
            {"timestamp": ts(0), "direction": "sent",     "party": 0, "method": "INVITE",
             "headers":   invite_headers},
            {"timestamp": ts(12), "direction": "received", "party": 1,
             "status_code": 100, "status_text": "Trying",
             "headers":   {k: invite_headers[k] for k in ("From","To","Call-ID","CSeq")}},
            {"timestamp": ts(pdd_ms), "direction": "received", "party": 1,
             "status_code": 180, "status_text": "Ringing",
             "headers":   {k: final_headers[k] for k in ("From","To","Call-ID","CSeq","Contact")}},
            {"timestamp": ts(answer_offset), "direction": "received", "party": 1,
             "status_code": 200, "status_text": "OK",
             "headers":   final_headers},
            {"timestamp": ts(answer_offset + 10), "direction": "sent", "party": 0, "method": "ACK",
             "headers":   {k: final_headers[k] for k in ("From","To","Call-ID")} | {"CSeq": f"{sip_ids['cseq']} ACK"}},
            {"timestamp": ts(int(answer_offset + p["duration_s"]*1000)),
             "direction": "sent", "party": 0, "method": "BYE",
             "headers":   bye_headers},
            {"timestamp": ts(int(answer_offset + p["duration_s"]*1000) + 10),
             "direction": "received", "party": 1,
             "status_code": 200, "status_text": "OK",
             "headers":   bye_ok_headers},
        ],
    }
    return {
        "purpose":   "sip-message-trace",
        "dialog":    [0],
        "mediatype": "application/json",
        "encoding":  "json",
        "filename":  f"{slug}-sip-trace.json",
        "body":      json.dumps(trace, indent=2),
    }

def build_stir_certificate(p, slug):
    """stir-certificate attachment (application/pem-certificate-chain)
    bound to party 0 (the calling party whose `stir` parameter this
    chain validates)."""
    return {
        "purpose":   "stir-certificate",
        "party":     0,
        "dialog":    [0],
        "mediatype": "application/pem-certificate-chain",
        "encoding":  "none",
        "filename":  f"{slug}-stir-cert-chain.pem",
        "body":      stir_cert_chain_pem(p),
    }

def build_stir_verification_report(p, slug):
    """stir-verification-report attachment (application/json) — the
    result of running PASSporT verification against the Identity header."""
    sip_sig = p["sip"]
    caller_tn = p["caller"]["tel"].replace("-", "").replace(" ", "")
    callee_tn = p["callee"]["tel"].replace("-", "").replace(" ", "")
    report = {
        "verifier":    "Alianza STI-VS / shaken-verify-01.alianza.example",
        "timestamp":   (p["start"] + timedelta(milliseconds=120)).isoformat(),
        "result":      sip_sig["result"],           # verified | failed | no-signature | stale | certificate-error
        "attestation": sip_sig["attestation"],      # "A" | "B" | "C" | None
        "orig_tn":     caller_tn,
        "dest_tn":     [callee_tn],
    }
    # `attestation` MUST be omitted (not None) when there is no signature.
    if report["attestation"] is None:
        report.pop("attestation")
    if sip_sig.get("reason"):
        report["reason"] = sip_sig["reason"]
    return {
        "purpose":   "stir-verification-report",
        "party":     0,
        "dialog":    [0],
        "mediatype": "application/json",
        "encoding":  "json",
        "filename":  f"{slug}-stir-verification.json",
        "body":      json.dumps(report, indent=2),
    }

# -------------------------------------------------------------------
# pcap helpers (SIP + RTP packets, IPv4 + UDP + Ethernet)
# -------------------------------------------------------------------
def ip_csum(hdr: bytes) -> int:
    s = 0
    for i in range(0, len(hdr), 2):
        w = (hdr[i] << 8) | (hdr[i+1] if i+1 < len(hdr) else 0)
        s += w
    s = (s >> 16) + (s & 0xffff); s += s >> 16
    return (~s) & 0xffff

def build_pkt(src_mac, dst_mac, src_ip, dst_ip, sport, dport, payload, ident):
    eth = struct.pack("!6s6sH", dst_mac, src_mac, 0x0800)
    udp_len = 8 + len(payload)
    udp_hdr = struct.pack("!HHHH", sport, dport, udp_len, 0)
    total_len = 20 + udp_len
    no_csum = struct.pack("!BBHHHBBH4s4s",
        0x45, 0x00, total_len, ident & 0xffff, 0, 64, 17, 0, src_ip, dst_ip)
    csum = ip_csum(no_csum)
    ip_hdr = struct.pack("!BBHHHBBH4s4s",
        0x45, 0x00, total_len, ident & 0xffff, 0, 64, 17, csum, src_ip, dst_ip)
    return eth + ip_hdr + udp_hdr + payload

def sip_msg(line, *headers, body=""):
    crlf = "\r\n"
    h = list(headers) + [f"Content-Length: {len(body.encode())}"]
    return (line + crlf + crlf.join(h) + crlf + crlf + body).encode("utf-8")

def rtp_packet(seq, ts, ssrc, payload_type, payload_size=160):
    # Version=2, padding=0, ext=0, CC=0, Marker=0, PT=payload_type
    b1 = 0x80
    b2 = payload_type & 0x7f
    return struct.pack("!BBHII", b1, b2, seq, ts, ssrc) + b"\x00" * payload_size

def write_pcap(path, packets):
    """packets: list of (timestamp_seconds_float, packet_bytes)"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHIIII",
            0xa1b2c3d4, 2, 4, 0, 0, 65535, 1))
        for ts, pkt in packets:
            ts_s = int(ts); ts_u = int(round((ts - ts_s) * 1_000_000))
            f.write(struct.pack("<IIII", ts_s, ts_u, len(pkt), len(pkt)))
            f.write(pkt)

# -------------------------------------------------------------------
# Codec table (RTP payload types and SDP rtpmap)
# -------------------------------------------------------------------
CODECS = {
    "G711U":  {"pt": 0,   "rtpmap": "PCMU/8000",     "ptime_ms": 20, "samples": 160},
    "G722":   {"pt": 9,   "rtpmap": "G722/8000",     "ptime_ms": 20, "samples": 160},
    "G729":   {"pt": 18,  "rtpmap": "G729/8000",     "ptime_ms": 20, "samples": 20},
    "OPUS":   {"pt": 111, "rtpmap": "opus/48000/2",  "ptime_ms": 20, "samples": 80},
}

# -------------------------------------------------------------------
# Build a SIP+RTP capture for one call
# -------------------------------------------------------------------
def generate_pcap(profile, out_path):
    p = profile
    codec = CODECS[p["codec"]]
    caller_mac = bytes.fromhex("aa11bb22cc{:02x}".format(p["idx"]))
    callee_mac = bytes.fromhex("dd44ee55ff{:02x}".format(p["idx"]))
    caller_ip  = bytes(p["caller"]["ip"])
    callee_ip  = bytes(p["callee"]["ip"])
    sip_port_caller, sip_port_callee = 5060, 5060
    rtp_port_caller, rtp_port_callee = 49170 + p["idx"]*2, 51022 + p["idx"]*2

    call_id = f"{uuid.uuid5(NS, p['slug']+':callid')}"
    from_tag = f"ft{p['idx']:02d}{uuid.uuid5(NS, p['slug']+':ft').hex[:6]}"
    to_tag   = f"tt{p['idx']:02d}{uuid.uuid5(NS, p['slug']+':tt').hex[:6]}"
    branch   = f"z9hG4bK{uuid.uuid5(NS, p['slug']+':br').hex[:8]}"

    caller_tel = p["caller"]["tel"].replace("-","").replace(" ","")
    callee_tel = p["callee"]["tel"].replace("-","").replace(" ","")
    caller_uri = f"sip:{caller_tel}@carrier.example"
    callee_uri = f"sip:{callee_tel}@northwind.example"

    SDP_OFFER = (
        f"v=0\r\no=caller 1 1 IN IP4 {p['caller']['ip_str']}\r\ns=Voice quality demo\r\n"
        f"c=IN IP4 {p['caller']['ip_str']}\r\nt=0 0\r\n"
        f"m=audio {rtp_port_caller} RTP/AVP {codec['pt']}\r\n"
        f"a=rtpmap:{codec['pt']} {codec['rtpmap']}\r\na=ptime:{codec['ptime_ms']}\r\na=sendrecv\r\n"
    )
    SDP_ANSWER = (
        f"v=0\r\no=callee 2 2 IN IP4 {p['callee']['ip_str']}\r\ns=Voice quality demo\r\n"
        f"c=IN IP4 {p['callee']['ip_str']}\r\nt=0 0\r\n"
        f"m=audio {rtp_port_callee} RTP/AVP {codec['pt']}\r\n"
        f"a=rtpmap:{codec['pt']} {codec['rtpmap']}\r\na=ptime:{codec['ptime_ms']}\r\na=sendrecv\r\n"
    )

    via_caller = f"Via: SIP/2.0/UDP {p['caller']['ip_str']}:5060;branch={branch}"
    common_to  = f"To: <{callee_uri}>"
    common_to_with_tag = f"To: <{callee_uri}>;tag={to_tag}"
    common_from = f'From: "{caller_tel}" <{caller_uri}>;tag={from_tag}'
    common_callid = f"Call-ID: {call_id}"
    contact_caller = f"Contact: <sip:{caller_tel}@{p['caller']['ip_str']}:5060>"
    contact_callee = f"Contact: <sip:{callee_tel}@{p['callee']['ip_str']}:5060>"

    invite = sip_msg(f"INVITE {callee_uri} SIP/2.0",
        via_caller, "Max-Forwards: 70",
        common_from, common_to, common_callid,
        "CSeq: 314159 INVITE", contact_caller,
        "Content-Type: application/sdp", body=SDP_OFFER)

    trying = sip_msg("SIP/2.0 100 Trying",
        via_caller, common_from, common_to, common_callid, "CSeq: 314159 INVITE")

    ringing = sip_msg("SIP/2.0 180 Ringing",
        via_caller, common_from, common_to_with_tag, common_callid,
        contact_callee, "CSeq: 314159 INVITE")

    ok_invite = sip_msg("SIP/2.0 200 OK",
        via_caller, common_from, common_to_with_tag, common_callid,
        "CSeq: 314159 INVITE", contact_callee,
        "Content-Type: application/sdp", body=SDP_ANSWER)

    ack = sip_msg(f"ACK {callee_uri} SIP/2.0",
        via_caller.replace(branch, branch+"-ack"),
        "Max-Forwards: 70",
        common_from, common_to_with_tag, common_callid, "CSeq: 314159 ACK")

    bye = sip_msg(f"BYE {callee_uri} SIP/2.0",
        via_caller.replace(branch, branch+"-bye"),
        "Max-Forwards: 70",
        common_from, common_to_with_tag, common_callid, "CSeq: 314160 BYE")

    bye_ok = sip_msg("SIP/2.0 200 OK",
        via_caller.replace(branch, branch+"-bye"),
        common_from, common_to_with_tag, common_callid, "CSeq: 314160 BYE")

    # Build the timeline
    t0 = p["start"].timestamp()
    duration = p["duration_s"]
    pkts = []
    def c2s(t, payload, ident):
        pkts.append((t, build_pkt(caller_mac, callee_mac, caller_ip, callee_ip,
                                   sip_port_caller, sip_port_callee, payload, ident)))
    def s2c(t, payload, ident):
        pkts.append((t, build_pkt(callee_mac, caller_mac, callee_ip, caller_ip,
                                   sip_port_callee, sip_port_caller, payload, ident)))
    def c2s_rtp(t, payload, ident):
        pkts.append((t, build_pkt(caller_mac, callee_mac, caller_ip, callee_ip,
                                   rtp_port_caller, rtp_port_callee, payload, ident)))
    def s2c_rtp(t, payload, ident):
        pkts.append((t, build_pkt(callee_mac, caller_mac, callee_ip, caller_ip,
                                   rtp_port_callee, rtp_port_caller, payload, ident)))

    # Post-Dial Delay (INVITE → first 180 Ringing). If a profile carries
    # a `pdd_ms` in its quality body, the pcap timeline is shifted so the
    # 180 Ringing actually lands at that offset — making the metric
    # observable in Wireshark, not just asserted in the analysis block.
    # Timings are kept in integer milliseconds so the resulting packet
    # timestamps are bit-stable across regenerations (no float dust).
    pdd_ms_int    = p["quality"].get("pdd_ms", 450)
    answer_ms_int = pdd_ms_int + 3420         # preserve original ring→answer gap

    base = 0x4000 + p["idx"]*0x100
    c2s(t0 + 0.000,                          invite,    base+0x01)
    s2c(t0 + 0.012,                          trying,    base+0x81)
    s2c(t0 + pdd_ms_int    / 1000.0,         ringing,   base+0x82)
    s2c(t0 + answer_ms_int / 1000.0,         ok_invite, base+0x83)
    c2s(t0 + (answer_ms_int + 10) / 1000.0,  ack,       base+0x02)

    # ~12 RTP packets covering ~240 ms of media to keep the file small,
    # with deliberate seq gaps reflecting the loss pattern advertised in
    # the call_quality analysis.  This is illustrative — a quality probe
    # in the wild would compute these numbers from a longer capture.
    rtp_start = t0 + (answer_ms_int + 30) / 1000.0
    rtp_period = codec["ptime_ms"] / 1000.0
    rtp_count = 24
    loss_pattern = p["loss_pattern"]   # set of seq numbers to skip
    ssrc_caller = 0xCAFE0000 | p["idx"]
    ssrc_callee = 0xDEAD0000 | p["idx"]

    for i in range(rtp_count):
        seq_caller = i + 1
        seq_callee = i + 1
        ts = rtp_start + i * rtp_period
        if seq_caller not in loss_pattern:
            c2s_rtp(ts, rtp_packet(seq_caller, codec["samples"]*i, ssrc_caller, codec["pt"], 16),
                    base + 0x10 + i)
        # callee always sends (loss in this direction is rarer in our fake data)
        s2c_rtp(ts + 0.0005,
                rtp_packet(seq_callee, codec["samples"]*i, ssrc_callee, codec["pt"], 16),
                base + 0x90 + i)

    c2s(t0 + duration, bye,    base+0x03)
    s2c(t0 + duration + 0.01, bye_ok, base+0x84)

    # Sort by timestamp (RTP packets may bracket SIP)
    pkts.sort(key=lambda x: x[0])
    write_pcap(out_path, pkts)
    return os.path.getsize(out_path), len(pkts)

# -------------------------------------------------------------------
# Profiles
# -------------------------------------------------------------------
def loc(name, region, country):
    return {"locality": name, "region": region, "country": country}

PROFILES = [
    {
        "idx": 1,
        "slug": "21-quality-santaclarita-scottsdale-pristine",
        "subject": "Santa Clarita CA → Scottsdale AZ — pristine line",
        "caller": {"name":"Mariana Velasco",  "tel":"+1-661-555-0142", "ip":[198,51,100,10],
                   "ip_str":"198.51.100.10",  "civic": loc("Santa Clarita","CA","US"),
                   "tz":"America/Los_Angeles",
                   "user_agent":"Alianza-CCaaS-Edge/4.2.1 (sbc-core-01.alianza.example)"},
        "callee": {"name":"Trent Halverson",  "tel":"+1-480-555-0188", "ip":[203,0,113,10],
                   "ip_str":"203.0.113.10",   "civic": loc("Scottsdale","AZ","US"),
                   "tz":"America/Phoenix",
                   "user_agent":"PolycomVVX-VVX_450-UA/6.4.6.1923"},
        "start":      datetime(2026, 5, 4, 17, 12,  0, tzinfo=timezone.utc),
        "duration_s": 392.7,
        "codec":      "G722",
        "loss_pattern": set(),  # no loss
        "sip": {
            "result":             "verified",
            "attestation":        "A",
            "p_asserted_identity":"<sip:+16615550142@alianza.example>;party=calling",
            "verstat_friendly":   "TN-Validation-Passed-A",
        },
        "quality": {
            "mos": 4.42, "r_factor": 92.0,
            "concealed_seconds": 0.0,
            "jitter_buffer_discards": 3,
            "burst_loss_avg_packets": 0.0,
            "codec_impact_ie": 5,
            "codec": "G.722/16000",
            "jitter_ms": 4.1,
            "avg_loss_pct": 0.05,
            "latency_ms_round_trip": 36,
            "samples_total": 19635,
            "rating": "excellent",
        },
    },
    {
        "idx": 2,
        "slug": "22-quality-nyc-boston-good",
        "subject": "Manhattan NY → Boston MA — good narrowband",
        "caller": {"name":"Devorah Greenwald", "tel":"+1-212-555-0301", "ip":[198,51,100,20],
                   "ip_str":"198.51.100.20",   "civic": loc("New York","NY","US"),
                   "tz":"America/New_York",
                   "user_agent":"CiscoIPPhone-8845/14.2.1"},
        "callee": {"name":"Marcus O'Connell",  "tel":"+1-617-555-0719", "ip":[203,0,113,20],
                   "ip_str":"203.0.113.20",    "civic": loc("Boston","MA","US"),
                   "tz":"America/New_York",
                   "user_agent":"Yealink-T58W/91.15.0.55"},
        "start":      datetime(2026, 5, 5, 14, 33, 18, tzinfo=timezone.utc),
        "duration_s": 184.2,
        "codec":      "G711U",
        "loss_pattern": {7, 13},
        "sip": {
            "result":             "verified",
            "attestation":        "B",
            "p_asserted_identity":"<sip:+12125550301@alianza.example>;party=calling",
            "verstat_friendly":   "TN-Validation-Passed-B",
        },
        "quality": {
            "mos": 4.08, "r_factor": 84.6,
            "concealed_seconds": 1.2,
            "jitter_buffer_discards": 22,
            "burst_loss_avg_packets": 1.4,
            "codec_impact_ie": 0,
            "codec": "G.711µ/8000",
            "jitter_ms": 11.8,
            "avg_loss_pct": 0.4,
            "latency_ms_round_trip": 58,
            "samples_total": 9210,
            "rating": "good",
        },
    },
    {
        "idx": 3,
        "slug": "23-quality-chicago-denver-degraded",
        "subject": "Chicago IL → Denver CO — degraded (jitter+loss)",
        "caller": {"name":"Solomon Patel",   "tel":"+1-312-555-0466", "ip":[198,51,100,30],
                   "ip_str":"198.51.100.30", "civic": loc("Chicago","IL","US"),
                   "tz":"America/Chicago",
                   "user_agent":"Alianza-CCaaS-Edge/4.2.1 (sbc-core-02.alianza.example)"},
        "callee": {"name":"Camila Riviera",  "tel":"+1-720-555-0210", "ip":[203,0,113,30],
                   "ip_str":"203.0.113.30",  "civic": loc("Denver","CO","US"),
                   "tz":"America/Denver",
                   "user_agent":"Bria5/5.6.4 (Windows)"},
        "start":      datetime(2026, 5, 6,  9, 47,  5, tzinfo=timezone.utc),
        "duration_s": 612.4,
        "codec":      "OPUS",
        "loss_pattern": {3, 4, 9, 10, 17, 21, 22},
        "sip": {
            "result":             "verified",
            "attestation":        "A",
            "p_asserted_identity":"<sip:+13125550466@alianza.example>;party=calling",
            "verstat_friendly":   "TN-Validation-Passed-A",
        },
        "quality": {
            "mos": 3.52, "r_factor": 70.1,
            "concealed_seconds": 8.3,
            "jitter_buffer_discards": 87,
            "burst_loss_avg_packets": 2.8,
            "codec_impact_ie": 4,
            "codec": "Opus/16000",
            "jitter_ms": 41.2,
            "avg_loss_pct": 2.1,
            "latency_ms_round_trip": 92,
            "pdd_ms": 2840,
            "pdd_threshold_ms": 2000,
            "samples_total": 30620,
            "rating": "fair",
        },
    },
    {
        "idx": 4,
        "slug": "24-quality-london-tokyo-latency",
        "subject": "London → Tokyo — high-latency international",
        "caller": {"name":"Niamh Ó Briain",   "tel":"+44-20-7946-0123", "ip":[198,51,100,40],
                   "ip_str":"198.51.100.40", "civic": loc("London","England","GB"),
                   "tz":"Europe/London",
                   "user_agent":"BT-Cloud-Voice/3.8.2 (GBR-LON-IBX)"},
        "callee": {"name":"Aiko Tanaka",       "tel":"+81-3-5555-1234",  "ip":[203,0,113,40],
                   "ip_str":"203.0.113.40",   "civic": loc("Tokyo","Tokyo","JP"),
                   "tz":"Asia/Tokyo",
                   "user_agent":"NTT-IP-Phone/2.1.7"},
        "start":      datetime(2026, 5, 7, 11,  4, 12, tzinfo=timezone.utc),
        "duration_s": 248.0,
        "codec":      "G729",
        "loss_pattern": {5, 11, 18},
        "sip": {
            # International inbound — no STIR/SHAKEN: the UK originating
            # carrier does not participate in the US ATIS-1000074 framework,
            # so the INVITE arrives without an Identity header.
            "result":             "no-signature",
            "attestation":        None,
            "p_asserted_identity":None,
            "reason":             "INVITE received without Identity header (international origination)",
            "verstat_friendly":   "No-TN-Validation",
        },
        "quality": {
            "mos": 2.91, "r_factor": 58.4,
            "concealed_seconds": 5.1,
            "jitter_buffer_discards": 34,
            "burst_loss_avg_packets": 2.0,
            "codec_impact_ie": 11,
            "codec": "G.729/8000",
            "jitter_ms": 22.5,
            "avg_loss_pct": 1.0,
            "latency_ms_round_trip": 248,
            "samples_total": 12400,
            "rating": "poor",
        },
    },
    {
        "idx": 5,
        "slug": "25-quality-atlanta-miami-burst-loss",
        "subject": "Atlanta GA → Miami FL — heavy burst loss",
        "caller": {"name":"Tyrese Rutherford", "tel":"+1-404-555-0922", "ip":[198,51,100,50],
                   "ip_str":"198.51.100.50",   "civic": loc("Atlanta","GA","US"),
                   "tz":"America/New_York",
                   "user_agent":"Sangoma-S705/2.4.6 (sangoma-pbx-04.alianza.example)"},
        "callee": {"name":"Renata Aguilar",    "tel":"+1-305-555-0501", "ip":[203,0,113,50],
                   "ip_str":"203.0.113.50",    "civic": loc("Miami","FL","US"),
                   "tz":"America/New_York",
                   "user_agent":"Grandstream-GXP2170/1.0.11.108"},
        "start":      datetime(2026, 5, 8, 21, 19, 41, tzinfo=timezone.utc),
        "duration_s": 158.7,
        "codec":      "G722",
        "loss_pattern": {2,3,4,5, 11,12,13, 19,20,21,22},
        "sip": {
            # Identity header present, but verification failed at the
            # terminating SBC — the leaf certificate is signed by a CA
            # outside the configured STI-PA trust list.
            "result":             "failed",
            "attestation":        "B",
            "p_asserted_identity":"<sip:+14045550922@alianza.example>;party=calling",
            "reason":             "Certificate chain rejected: issuer not in STI-PA trust list",
            "verstat_friendly":   "TN-Validation-Failed",
        },
        "quality": {
            "mos": 2.41, "r_factor": 47.8,
            "concealed_seconds": 19.4,
            "jitter_buffer_discards": 142,
            "burst_loss_avg_packets": 6.7,
            "codec_impact_ie": 5,
            "codec": "G.722/16000",
            "jitter_ms": 38.4,
            "avg_loss_pct": 4.1,
            "latency_ms_round_trip": 71,
            "samples_total": 7935,
            "rating": "bad",
        },
    },
]

# -------------------------------------------------------------------
# Build vCons + pcaps
# -------------------------------------------------------------------
def iso(dt):
    return dt.replace(microsecond=0).isoformat()

def make_party(p):
    return {
        "name":         p["name"],
        "tel":          p["tel"],
        "civicaddress": p["civic"],
        "timezone":     p["tz"],
    }

def fake_hash(b: bytes) -> str:
    return "sha512-" + hashlib.sha512(b).hexdigest()

def build_cdr(p, pcap_filename):
    """
    Construct a softswitch-style Call Detail Record (the kind a CSCF / B2BUA
    would hand to a downstream BSS / mediation system for rating + billing).

    The schema below blends ITU-T Q.825-style billing fields with the
    SIP-specific identifiers a softswitch typically emits.  It is carried
    as an analysis block (type "call_detail_record") so it stays bound
    to dialog 0 alongside the call_quality record.
    """
    start_dt = p["start"]
    dur      = p["duration_s"]
    pdd_ms   = p["quality"].get("pdd_ms", 450)
    ring_ms  = pdd_ms + 3420                  # mirror the pcap generator
    answer_dt  = start_dt + timedelta(milliseconds=ring_ms)
    release_dt = answer_dt + timedelta(seconds=dur)

    a_num = p["caller"]["tel"].replace("-", "").replace(" ", "")
    b_num = p["callee"]["tel"].replace("-", "").replace(" ", "")

    # Jurisdiction heuristic — only good enough for the demo.
    cc_a = a_num[1:].lstrip("0")[:1] if a_num.startswith("+") else ""
    cc_b = b_num[1:].lstrip("0")[:1] if b_num.startswith("+") else ""
    intl = a_num[:3] != b_num[:3] and (a_num[:2] != b_num[:2])
    # crude but readable — anything not "+1..." vs "+1..." counts as international
    a_in_us = a_num.startswith("+1")
    b_in_us = b_num.startswith("+1")
    if a_in_us and b_in_us:
        # use area codes for inter/intra-state hint
        jurisdiction = "INTERSTATE" if a_num[2:5] != b_num[2:5] else "INTRASTATE"
    elif a_in_us != b_in_us:
        jurisdiction = "INTERNATIONAL"
    else:
        jurisdiction = "INTERNATIONAL"

    rate_per_minute = {
        "INTRASTATE":    0.0050,
        "INTERSTATE":    0.0085,
        "INTERNATIONAL": 0.1800,
    }[jurisdiction]
    billable_seconds = int(round(dur))
    billing_minutes  = (billable_seconds + 59) // 60     # ceil to next full minute
    charge_amount    = round(billing_minutes * rate_per_minute, 4)

    call_id   = f"{uuid.uuid5(NS, p['slug']+':callid')}"
    cdr_id    = f"{uuid.uuid5(NS, p['slug']+':cdr')}"
    corr_id   = f"{uuid.uuid5(NS, p['slug']+':corr')}"

    # Carrier identifiers — illustrative.
    ingress = {
        "trunk_group":  f"TG-INGRESS-{p['caller']['ip_str'].split('.')[-1]:>03s}",
        "carrier":      "Alianza CCaaS Ingress",
        "carrier_ocn":  "9876",
        "src_ip":       p["caller"]["ip_str"],
    }
    egress = {
        "trunk_group":  f"TG-EGRESS-{p['callee']['ip_str'].split('.')[-1]:>03s}",
        "carrier":      "Bandwidth.com" if jurisdiction != "INTERNATIONAL" else "iBasis",
        "carrier_ocn":  "0982" if jurisdiction != "INTERNATIONAL" else "—",
        "dst_ip":       p["callee"]["ip_str"],
    }

    cdr_body = {
        "cdr_version":         "softswitch-cdr/1.0",
        "record_type":         "STOP",                       # billing-ready record
        "record_id":           cdr_id,
        "switch_id":           "sbc-core-01.alianza.example",
        "sip_call_id":         call_id,
        "correlation_id":      corr_id,

        # Parties
        "calling_number":      a_num,
        "called_number":       b_num,
        "charge_number":       a_num,
        "calling_presentation":"ALLOWED",
        "calling_screening":   "NETWORK_PROVIDED",
        "calling_nature":      "INTERNATIONAL" if not a_in_us else "NATIONAL",
        "called_nature":       "INTERNATIONAL" if not b_in_us else "NATIONAL",

        # Timestamps
        "setup_time":          iso(start_dt),
        "alerting_time":       iso(start_dt + timedelta(milliseconds=pdd_ms)),
        "answer_time":         iso(answer_dt),
        "release_time":        iso(release_dt),
        "duration_seconds":    billable_seconds,
        "pdd_ms":              pdd_ms,
        "ring_ms":             ring_ms - pdd_ms,

        # Disposition
        "disposition":         "ANSWERED",
        "sip_response":        200,
        "q850_cause":          16,        # 16 = Normal Call Clearing
        "q850_cause_text":     "Normal Call Clearing",
        "release_party":       "CALLER",

        # Route
        "ingress_trunk":       ingress["trunk_group"],
        "ingress_carrier":     ingress["carrier"],
        "ingress_carrier_ocn": ingress["carrier_ocn"],
        "ingress_src_ip":      ingress["src_ip"],
        "egress_trunk":        egress["trunk_group"],
        "egress_carrier":      egress["carrier"],
        "egress_carrier_ocn":  egress["carrier_ocn"],
        "egress_dst_ip":       egress["dst_ip"],
        "route_label":         f"R-{jurisdiction[:3]}-{p['codec']}",
        "lrn":                 b_num if b_in_us else None,
        "jurisdiction":        jurisdiction,

        # Rating / charging
        "rated":               True,
        "rate_plan":           "STD-2026-Q2",
        "rate_per_minute_usd": rate_per_minute,
        "billing_minutes":     billing_minutes,
        "billable_seconds":    billable_seconds,
        "charge_amount_usd":   charge_amount,
        "currency":            "USD",
        "charge_indicator":    "CHARGED",

        # Technical / media
        "codec":               p["quality"]["codec"],
        "media_path":          "PROXIED",
        "transport":           "UDP",
        "pcap_filename":       pcap_filename,
    }

    return {
        "type":      "call_detail_record",
        "dialog":    [0],
        "vendor":    "Alianza Softswitch",
        "product":   "SBC-Core / CDR-Mediation",
        "schema":    "softswitch-cdr/1.0",
        "mediatype": "application/json",
        "encoding":  "json",
        "filename":  f"{p['slug']}-cdr.json",
        "body":      json.dumps(cdr_body, indent=2),
    }


def main():
    outputs = []
    for p in PROFILES:
        # 1. pcap
        pcap_filename = f"{p['slug']}-trace.pcap"
        pcap_path = os.path.join(HERE, "media", pcap_filename)
        size, npkts = generate_pcap(p, pcap_path)
        with open(pcap_path,"rb") as f:
            pcap_hash = fake_hash(f.read())

        # 2. SIP signaling + STIR/SHAKEN data (draft-howe-vcon-sip-signaling-00)
        sip_ids = sip_identifiers(p)
        sip_sig = p["sip"]
        attest  = sip_sig["attestation"]   # "A" | "B" | "C" | None
        # PASSporT compact JWS — only populated when the call carried a
        # signed Identity header. (The London→Tokyo international call
        # has no PASSporT at all.)
        passport_jws = passport_compact(p, attest) if attest else None
        # Compact-form Identity header value (per RFC 8224 §4.1 the
        # `info` parameter references the cert URL and `ppt=shaken`):
        identity_header_value = (
            f'{passport_jws};info=<https://cert.stirshaken.alianza.example/sti-cert.pem>;alg=ES256;ppt=shaken'
            if passport_jws else None
        )
        # Make the computed Identity header available to the message-trace
        # builder so the INVITE row carries it verbatim.
        p["sip"]["identity_header"] = identity_header_value

        # 3. vCon — parties get the new SIP/STIR parameters, dialog gets
        # the SIP dialog identifiers, and the SIP/STIR attachments sit
        # alongside the pcap.
        def make_party_with_sip(party_def, idx):
            tn = party_def["tel"].replace("-", "").replace(" ", "")
            base = {
                "name":            party_def["name"],
                "tel":             party_def["tel"],
                "sip":             f"sip:{tn}@alianza.example",
                "sip_contact":     f"sip:{tn}@{party_def['ip_str']}:5060",
                "sip_user_agent":  party_def["user_agent"],
                "sip_display_name":party_def["name"],
                "civicaddress":    party_def["civic"],
                "timezone":        party_def["tz"],
            }
            # Calling party gets the PASSporT in its `stir` parameter
            # (compact JWS form, per draft-howe-vcon-sip-signaling §7.1
            # and RFC 8225). The terminating party never has a PASSporT.
            if idx == 0 and passport_jws:
                base["stir"] = passport_jws
            return base

        parties = [make_party_with_sip(p["caller"], 0),
                   make_party_with_sip(p["callee"], 1)]

        dialog = {
            "type":          "recording",
            "start":         iso(p["start"]),
            "duration":      p["duration_s"],
            "parties":       [0, 1],
            "originator":    0,
            "mediatype":     "audio/x-wav",
            "disposition":   "answered",
            "metadata_only": True,
            # draft-howe-vcon-sip-signaling §5: SIP dialog identifiers.
            "sip_call_id":   sip_ids["call_id"],
            "sip_from_tag":  sip_ids["from_tag"],
            "sip_to_tag":    sip_ids["to_tag"],
            "sip_cseq":      sip_ids["cseq"],
        }

        # SIP/STIR attachments. The certificate attachment is only
        # included when a signature was actually presented (verified or
        # failed) — `no-signature` skips it.
        sip_attachments = [build_sip_message_trace(p, sip_ids, p["slug"])]
        if sip_sig["result"] != "no-signature":
            sip_attachments.append(build_stir_certificate(p, p["slug"]))
        sip_attachments.append(build_stir_verification_report(p, p["slug"]))

        vcon = {
            "vcon": "0.0.2",
            "uuid": str(uuid.uuid5(NS, p["slug"])),
            "created_at": iso(p["start"] + timedelta(minutes=3)),
            "subject":    p["subject"],
            "parties":    parties,
            "dialog":     [dialog],
            "analysis": [
                {
                    "type":      "call_quality",
                    "dialog":    [0],
                    "vendor":    "Cygnus Voice Quality Probe",
                    "product":   "VQProbe v3.4 (RFC 3611 / G.107 E-model)",
                    "schema":    "RFC3611-XR / G.107-Emodel",
                    "mediatype": "application/json",
                    "encoding":  "json",
                    "filename":  f"{p['slug']}-quality.json",
                    "body":      json.dumps(p["quality"], indent=2),
                },
                build_cdr(p, pcap_filename),
            ],
            "attachments": sip_attachments + [{
                "type":         "sip_pcap",
                "mediatype":    "application/vnd.tcpdump.pcap",
                "filename":     pcap_filename,
                "dialog":       [0],
                "url":          f"https://media.vcon.example.net/{pcap_filename}",
                "content_hash": pcap_hash,
                "alg":          "SHA-512",
            }],
            "extensions": ["sip-signaling"],
        }

        # write JSON
        json_filename = f"vcon-{p['slug']}.json"
        with open(os.path.join(HERE, json_filename), "w") as f:
            json.dump(vcon, f, indent=2)
        verstat = sip_sig["verstat_friendly"]
        outputs.append((json_filename, pcap_filename, size, npkts, p["quality"]["mos"], verstat))
        print(f"  wrote {json_filename:50s}  pcap {size:5d}b ({npkts:2d} pkts)  MoS {p['quality']['mos']:.2f}  STIR {verstat}")

    print(f"\nGenerated {len(outputs)} vCons + {len(outputs)} pcaps.")
    print("Now run:  python3 _index.py   to refresh index.json")

if __name__ == "__main__":
    main()
