#!/usr/bin/env python3
"""
Generate the three AI experience demonstrations used by the Explorer:

  28  PCI   Post-Conversation Intelligence
  29  AIAC  AI-Assisted Conversation
  30  AIHC  AI-Handled Conversation

All three use one fictional scenario: a patient moves a cleaning from
Thursday 3 December 2026 to Tuesday 8 December 2026 at 2:15 pm at a
fictional dental practice. Names, numbers and addresses are invented.

Synthetic demonstration data only. Voices are espeak-ng demo voices, which
are robotic. They are used because no natural-voice speech service was
available when this was generated. Token counts, latencies and costs in the
AI parts are demonstration values, not measurements.

Requirements: espeak-ng (set ESPEAK_BIN, and ESPEAK_PATH to the folder that
contains espeak-ng-data if it is not on the default path), ffmpeg, numpy,
Pillow, reportlab.

    python3 _make_ai_demo.py

Outputs go to media/ (flat, so the viewer can resolve them by file name) and
to the three vcon-28/29/30 JSON files. This script does not touch index.json:
run _index.py afterwards.
"""

import os, json, subprocess, tempfile, wave, datetime as dt
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas as pdfcanvas

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.join(HERE, 'media')
ESPEAK = os.environ.get('ESPEAK_BIN', 'espeak-ng')
ESPEAK_PATH = os.environ.get('ESPEAK_PATH', '')
SR = 8000                      # telephone-band sampling rate
TMP = tempfile.mkdtemp(prefix='aidemo-')
PLACEHOLDER_HOST = 'https://media.vcon.example.net/'

# Demo voices. Distinct pitch and speed so listeners can tell them apart.
VOICES = {
    'caller':    {'voice': 'en-us+f2', 'pitch': 58, 'speed': 150},   # Dana Whitfield, same in all three
    'reception': {'voice': 'en-us+f3', 'pitch': 42, 'speed': 168},   # Lena Ortiz, PCI and AIAC
    'ai':        {'voice': 'en-us+m5', 'pitch': 34, 'speed': 176},   # AI receptionist, AIHC only
}

# ---- Shared scenario -----------------------------------------------------
PRACTICE = 'Bayside Family Dental'
PRACTICE_TEL = '+1-555-010-0140'
PATIENT = {'name': 'Dana Whitfield', 'dob': '1984-05-17', 'tel': '+1-555-010-0177', 'patient_id': 'PT-30418'}
RECEPTIONIST = 'Lena Ortiz'
PROVIDER = 'Dr. Okafor'
ORIG = {'appointment_id': 'AP-1203-0930', 'start': '2026-12-03T09:30:00-05:00', 'type': 'Cleaning and check-up'}
NEW = {'appointment_id': 'AP-1208-1415', 'start': '2026-12-08T14:15:00-05:00', 'end': '2026-12-08T15:15:00-05:00'}
ALT_SLOTS = [
    {'start': '2026-12-08T14:15:00-05:00', 'end': '2026-12-08T15:15:00-05:00', 'provider': PROVIDER},
    {'start': '2026-12-08T15:45:00-05:00', 'end': '2026-12-08T16:45:00-05:00', 'provider': PROVIDER},
    {'start': '2026-12-09T11:20:00-05:00', 'end': '2026-12-09T12:20:00-05:00', 'provider': PROVIDER},
]
REF = 'BFD-884213'
ADDRESS = 'Suite 210, 1180 Marina Way (fictional address)'
MODEL_HAIKU = {'model_id': 'claude-haiku-4-5', 'model_provider': 'anthropic', 'cli_name': None}
MODEL_SONNET = {'model_id': 'claude-sonnet-4-5', 'model_provider': 'anthropic', 'cli_name': None}

# ---- Audio helpers -------------------------------------------------------
def espeak_env():
    env = dict(os.environ)
    lib = os.environ.get('ESPEAK_LIB', '')
    if lib:
        env['LD_LIBRARY_PATH'] = lib + ':' + env.get('LD_LIBRARY_PATH', '')
    return env

def synth_turn(text, voice_key):
    """espeak-ng -> telephone-band 8 kHz mono int16 array."""
    v = VOICES[voice_key]
    raw = os.path.join(TMP, 'raw.wav')
    cmd = [ESPEAK] + ([f'--path={ESPEAK_PATH}'] if ESPEAK_PATH else []) + \
          ['-v', v['voice'], '-p', str(v['pitch']), '-s', str(v['speed']), '-w', raw, text]
    subprocess.run(cmd, check=True, env=espeak_env())
    tel = os.path.join(TMP, 'tel.wav')
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', raw,
                    '-af', 'highpass=f=300,lowpass=f=3400,volume=0.9',
                    '-ar', str(SR), '-ac', '1', '-sample_fmt', 's16', tel], check=True)
    with wave.open(tel, 'rb') as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.int32)

def build_call(turns):
    """turns: dicts with speaker, text, gap (silence before, s) or barge (overlaps previous).
    Returns (timeline, tracks, duration_s). Timeline items carry actual start/end times."""
    timeline, tracks = [], {}
    prev = None
    for t in turns:
        arr = synth_turn(t['text'], t['speaker'])
        dur = len(arr) / SR
        if prev is None:
            start = t.get('start', 0.5)
        elif t.get('barge'):
            start = prev['start'] + 0.6 * prev['dur']          # starts before the other party finishes
        else:
            start = prev['end'] + t.get('gap', 0.5)
        item = {'speaker': t['speaker'], 'text': t['text'], 'start': round(start, 2),
                'dur': round(dur, 2), 'end': round(start + dur, 2)}
        timeline.append(item)
        tracks.setdefault(t['speaker'], []).append((start, arr))
        prev = item
    total = max(i['end'] for i in timeline) + 1.0
    out = {}
    for name, parts in tracks.items():
        buf = np.zeros(int(total * SR) + SR, dtype=np.int32)
        for start, arr in parts:
            s = int(start * SR)
            buf[s:s + len(arr)] += arr
        out[name] = buf
    return timeline, out, total

def mix_and_write(tracks, total, base):
    """Writes combined and per-speaker m4a files plus peak data for the replay waveform."""
    n = int(total * SR) + SR
    rng = np.random.default_rng(7)
    combined = np.zeros(n, dtype=np.int32)
    for buf in tracks.values():
        combined[:len(buf)] += buf[:n]
    combined += rng.normal(0, 18, n).astype(np.int32)          # faint line hiss
    files = {'combined': base + '.m4a'}
    write_m4a(combined, os.path.join(MEDIA, base + '.m4a'))
    for name, buf in tracks.items():
        fname = f'{base}-{name}.m4a'
        write_m4a(buf[:n], os.path.join(MEDIA, fname))
        files[name] = fname
    peaks = {'bin_s': 0.25, 'duration_s': round(total, 2), 'tracks': {'combined': rms_bins(combined)}}
    for name, buf in tracks.items():
        peaks['tracks'][name] = rms_bins(buf[:n])
    with open(os.path.join(MEDIA, base + '.peaks.json'), 'w', encoding='utf-8') as f:
        json.dump(peaks, f)
    return files

def write_m4a(arr, path):
    wav = os.path.join(TMP, 'out.wav')
    with wave.open(wav, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.clip(arr, -32768, 32767).astype('<i2').tobytes())
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', wav, '-c:a', 'aac', '-b:a', '24k', path], check=True)

def rms_bins(arr, bin_s=0.25):
    step = int(bin_s * SR)
    vals = []
    for i in range(0, len(arr), step):
        seg = arr[i:i + step].astype(np.float64)
        vals.append(float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0)
    m = max(vals) or 1.0
    return [round(v / m, 3) for v in vals]

# ---- Time helpers ----------------------------------------------------------
def at(start_iso, seconds):
    t = dt.datetime.fromisoformat(start_iso) + dt.timedelta(seconds=seconds)
    return t.isoformat(timespec='seconds')

def clock(seconds):
    s = int(seconds)
    return f'{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}'

def clock_ms(seconds):
    ms = int(round(seconds * 1000))
    return f'{ms // 3600000:02d}:{(ms % 3600000) // 60000:02d}:{(ms % 60000) // 1000:02d}.{ms % 1000:03d}'

def transcript_body(timeline, labels, call_start_iso):
    # One line per turn: [start-end] speaker: words. Times are relative to the start of the call.
    lines = []
    for item in timeline:
        lines.append(f"[{clock_ms(item['start'])}-{clock_ms(item['end'])}] {labels[item['speaker']]}: {item['text']}")
    return '\n'.join(lines)

def tokens_for(text, idx):
    words = len(text.split())
    return {'input': 1180 + 46 * idx, 'output': int(words * 1.35) + 9, 'total': None}

def token_block(text, idx):
    t = tokens_for(text, idx)
    t['total'] = t['input'] + t['output']
    return t

# ---- vCon element builders -------------------------------------------------
def party_human(name, tel):
    return {'name': name, 'tel': tel}

def party_agent(name, meta):
    agent = {'model_id': meta['model_id'], 'model_provider': meta['model_provider']}
    return {'name': name, 'type': 'bot', 'agent_meta': agent}

def dialog_recording(start_iso, duration, parties, filename, mediatype='audio/mp4', extra=None):
    d = {'type': 'recording', 'start': start_iso, 'duration': round(duration, 2), 'parties': parties,
         'mediatype': mediatype, 'filename': filename, 'url': PLACEHOLDER_HOST + filename,
         'disposition': 'answered', 'interaction_type': 'voice'}
    if extra: d.update(extra)
    return d

def dialog_text(start_iso, duration, party, body, meta=None, tokens=None, entry_id=None):
    d = {'type': 'text', 'start': start_iso, 'duration': round(duration, 2), 'parties': [party],
         'mediatype': 'text/plain', 'encoding': 'none', 'body': body}
    if meta:
        d['model_id'] = meta['model_id']
    if tokens:
        d['token_usage'] = tokens
    if entry_id:
        d['entry_id'] = entry_id
    return d

def ev_session_start(time, party, session, event_type, data, entry):
    return {'type': 'system-event', 'time': time, 'party': party, 'sessions': [session],
            'event_type': event_type, 'data': data, 'entry_id': entry}

def ev_tool_call(time, party, session, tool, args, call_id, entry):
    return {'type': 'tool-call', 'time': time, 'party': party, 'sessions': [session],
            'tool_name': tool, 'input': args, 'call_id': call_id, 'entry_id': entry}

def ev_tool_result(time, party, session, call_id, output, ok, entry, status=None):
    e = {'type': 'tool-result', 'time': time, 'party': party, 'sessions': [session],
         'output': output, 'call_id': call_id, 'status': status or ('success' if ok else 'error'),
         'entry_id': entry}
    if not ok:
        e['is_error'] = True
    return e

def ev_human(time, party, session, event_type, data, entry):
    return {'type': 'system-event', 'time': time, 'party': party, 'sessions': [session],
            'event_type': event_type, 'data': data, 'entry_id': entry}

def att(filename, mediatype, purpose, dialog, party, url=True, body=None):
    a = {'purpose': purpose, 'mediatype': mediatype, 'filename': filename, 'dialog': dialog, 'party': party}
    if url:
        a['url'] = PLACEHOLDER_HOST + filename
    if body is not None:
        a['body'] = body
    return a

def analysis(kind, body, dialog_idx, vendor='Anthropic', product='Claude Haiku 4.5', mediatype='text/plain'):
    return {'type': kind, 'dialog': dialog_idx, 'mediatype': mediatype, 'encoding': 'none',
            'vendor': vendor, 'product': product, 'body': body}

def json_body(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False)

# ---- Artefact writers ----------------------------------------------------
def fonts():
    reg = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
    bold = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
    mono = '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'
    return reg, bold, mono

def pdf_report(path, title, sections):
    c = pdfcanvas.Canvas(path, pagesize=A4)
    w, h = A4
    y = h - 60
    c.setFont('Helvetica-Bold', 15); c.drawString(50, y, title); y -= 22
    c.setFont('Helvetica', 9); c.setFillGray(0.35)
    c.drawString(50, y, 'SYNTHETIC DEMONSTRATION DOCUMENT. Fictional practice, patient and numbers.'); y -= 26
    c.setFillGray(0)
    for head, lines in sections:
        if y < 110:
            c.showPage(); y = h - 60
        c.setFont('Helvetica-Bold', 11); c.drawString(50, y, head); y -= 16
        c.setFont('Helvetica', 10)
        for ln in lines:
            if y < 70:
                c.showPage(); y = h - 60; c.setFont('Helvetica', 10)
            c.drawString(60, y, ln); y -= 14
        y -= 10
    c.save()

def screenshot(path, title, rows, footer):
    reg, bold, mono = fonts()
    W, H = 1100, 640
    img = Image.new('RGB', (W, H), (246, 248, 250))
    d = ImageDraw.Draw(img)
    f_b = ImageFont.truetype(bold, 20); f_r = ImageFont.truetype(reg, 16); f_s = ImageFont.truetype(reg, 13)
    d.rectangle([0, 0, W, 56], fill=(23, 71, 126))
    d.text((24, 16), title, font=f_b, fill=(255, 255, 255))
    d.rectangle([24, 80, W - 24, H - 80], fill=(255, 255, 255), outline=(185, 224, 247), width=2)
    y = 104
    for label, value, colour in rows:
        d.text((48, y), label, font=f_s, fill=(90, 100, 106))
        d.text((300, y - 2), value, font=f_r, fill=colour)
        y += 40
    d.rectangle([24, H - 60, W - 24, H - 24], fill=(254, 243, 214))
    d.text((40, H - 50), footer, font=f_s, fill=(90, 60, 5))
    d.text((W - 300, 16), 'SIMULATED SCREENSHOT', font=f_s, fill=(255, 255, 255))
    img.save(path)

PATIENT_EMAIL = 'dana.whitfield@customer.example.net'
EMAIL_BODY = ("Hi Dana,\n\n"
  "Your cleaning with {prov} has moved from Thursday 3 December at 9:30 AM to:\n\n"
  "    Tuesday 8 December 2026, 2:15 PM to 3:15 PM\n"
  "    {practice}, {addr}\n\n"
  "Reference: {ref}\n"
  "Please arrive ten minutes early for check-in and bring your insurance card.\n\n"
  "Your appointment confirmation and a calendar invitation are attached.\n"
  "Questions? Call {tel}.\n\n"
  "{practice}\n\n"
  "This is a synthetic demonstration message. No real patient or practice is involved.\n")

def write_eml(name, sender, to, subject, when_iso, msg_id, body, attachments):
    from email.message import EmailMessage
    from email.utils import format_datetime
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = to
    msg['Subject'] = subject
    msg['Date'] = format_datetime(dt.datetime.fromisoformat(when_iso))
    msg['Message-ID'] = f'<{msg_id}>'
    msg.set_content(body)
    for fname, data, maintype, subtype in attachments:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=fname)
    with open(os.path.join(MEDIA, name), 'wb') as f:
        f.write(bytes(msg))

def ics_text(uid, summary, start_local, end_local, description):
    return '\r\n'.join([
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Bayside Demo//Synthetic//EN',
        'BEGIN:VEVENT', f'UID:{uid}', 'DTSTAMP:20261201T000000Z',
        f'DTSTART;TZID=America/New_York:{start_local}', f'DTEND;TZID=America/New_York:{end_local}',
        f'SUMMARY:{summary}', f'LOCATION:{PRACTICE}, {ADDRESS}',
        f'DESCRIPTION:{description}', 'STATUS:CONFIRMED', 'END:VEVENT', 'END:VCALENDAR', ''])

def sms_text(body):
    return body

def write_json(name, obj):
    with open(os.path.join(MEDIA, name), 'w', encoding='utf-8') as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)

def write_text(name, text):
    with open(os.path.join(MEDIA, name), 'w', encoding='utf-8', newline='') as f:
        f.write(text)

# ============================================================================
# 28  PCI - Post-Conversation Intelligence
# ============================================================================
PCI_CALL = '2026-11-24T10:12:04-05:00'
PCI_SCRIPT = [
    {'speaker': 'reception', 'text': 'Thank you for calling Bayside Family Dental. This is Lena. How can I help you today?', 'start': 0.6},
    {'speaker': 'caller', 'text': "Hi Lena, it's Dana Whitfield. I have a cleaning booked for Thursday the third of December at nine thirty, and I need to move it.", 'gap': 0.6},
    {'speaker': 'reception', 'text': 'Of course, Dana. Let me find that. Can you confirm your date of birth for me?', 'gap': 0.8},
    {'speaker': 'caller', 'text': "It's the seventeenth of May, nineteen eighty-four.", 'gap': 0.7},
    {'speaker': 'reception', 'text': 'Thank you. I have you here. Would Tuesday the eighth of December work?', 'gap': 1.6},
    {'speaker': 'caller', 'text': 'Tuesday could work. Do you have anything in the afternoon?', 'gap': 1.1},
    {'speaker': 'reception', 'text': 'I have two fifteen with Dr. Okafor, or three forty-five.', 'gap': 0.6},
    {'speaker': 'caller', 'text': 'Two fifteen, please.', 'gap': 0.7},
    {'speaker': 'reception', 'text': 'Great. I have moved you to Tuesday the eighth at two fifteen with Dr. Okafor. Your reference is B F D, eight eight four two one three.', 'gap': 0.9},
    {'speaker': 'caller', 'text': 'Perfect. Do I need to bring anything?', 'gap': 0.8},
    {'speaker': 'reception', 'text': 'Just your insurance card. Please arrive ten minutes early to check in.', 'gap': 0.5},
    {'speaker': 'caller', 'text': 'Thanks, Lena. Bye.', 'gap': 0.6},
    {'speaker': 'reception', 'text': "You're welcome, Dana. Have a good day.", 'gap': 0.5},
]
PCI_LABELS = {'caller': 'Dana Whitfield (caller)', 'reception': 'Lena Ortiz (receptionist)'}

def build_pci():
    timeline, tracks, total = build_call(PCI_SCRIPT)
    base = '28-pci-call'
    files = mix_and_write(tracks, total, base)
    call_end = at(PCI_CALL, total - 1.0)
    proc = at(PCI_CALL, total + 118)           # AI processing starts about two minutes after the call ends
    body_tx = transcript_body(timeline, PCI_LABELS, PCI_CALL)
    summary = ('Patient moved a Thursday 3 December 9:30 cleaning to Tuesday 8 December at 2:15 pm with Dr. Okafor. '
               'Identity was confirmed with date of birth. The receptionist gave the reference and reminded the patient '
               'to bring an insurance card and arrive ten minutes early.')
    appt = {'action': 'reschedule', 'patient_id': PATIENT['patient_id'], 'from': ORIG['start'], 'to': NEW['start'],
            'provider': PROVIDER, 'reference': REF}
    pms_req = {'method': 'PATCH', 'path': f"/patients/{PATIENT['patient_id']}/appointments/{ORIG['appointment_id']}",
               'body': {'start': NEW['start'], 'end': NEW['end'], 'provider': PROVIDER, 'reference': REF, 'source': 'call-recording'}}
    pms_fail = {'status': 503, 'error': 'upstream_timeout', 'message': 'Scheduling service did not respond in time'}
    pms_ok = {'status': 200, 'appointment_id': NEW['appointment_id'], 'record_version': 7, 'audit_id': 'AUD-55721', 'reference': REF}

    write_json('28-pci-pms-update.json', {'request': pms_req, 'attempts': [
        {'attempt': 1, 'response': pms_fail}, {'attempt': 2, 'response': pms_ok}]})
    pdf_report(os.path.join(MEDIA, '28-pci-call-quality-report.pdf'), 'AI call quality report (demonstration)', [
        ('Call', [f'Practice: {PRACTICE}', f'Call start: {PCI_CALL}', f'Duration: {clock(total - 1)}',
                  'Parties: caller (human), receptionist (human)']),
        ('Conversation (derived from timestamps)', [f'Speaking turns: {len(timeline)}',
                  'Silence and talk time are derived from the recording timestamps, not from a quality probe.']),
        ('Audio quality', ['No network or RTP measurements were recorded for this call.',
                  'Quality scores are therefore not reported. Absence of a score is not a score of zero.']),
        ('Outcome', ['Appointment moved to Tuesday 8 December 2026 at 14:15 with Dr. Okafor.',
                  f'Reference {REF}. Patient management update: second attempt succeeded after one timeout.']),
    ])
    screenshot(os.path.join(MEDIA, '28-pci-pms-screen.png'), 'Patient record: appointments',
               [('Patient', 'Dana Whitfield  (PT-30418)', (23, 71, 126)),
                ('Previous', 'Thu 3 Dec 2026, 09:30, cleaning', (90, 100, 106)),
                ('Updated', 'Tue 8 Dec 2026, 14:15, Dr. Okafor', (22, 131, 109)),
                ('Reference', REF, (23, 71, 126)),
                ('Record version', '7  (audit AUD-55721)', (90, 100, 106))],
               'Simulated screen for the post-call demonstration. Not a real system.')

    parties = [party_human(PATIENT['name'], PATIENT['tel']),
               party_human(RECEPTIONIST, PRACTICE_TEL),
               party_agent('Post-call analysis agent', MODEL_HAIKU)]
    dialog = [
        dialog_recording(PCI_CALL, total - 1, [0, 1], files['combined'], extra={'campaign': 'general-inbound', 'interaction_id': 'INT-PCI-28'}),
        dialog_recording(PCI_CALL, total - 1, [0], files['caller'], extra={'track': 'caller'}),
        dialog_recording(PCI_CALL, total - 1, [1], files['reception'], extra={'track': 'receptionist'}),
        dialog_text(at(PCI_CALL, total + 150), 26.0, 2, summary, MODEL_HAIKU, token_block(summary, 1), 'pci-e10'),
    ]
    sessions = [
        {'start': PCI_CALL, 'duration': round(total - 1, 2), 'parties': [0, 1], 'dialog': [0, 1, 2]},
        {'start': proc, 'duration': 240.0, 'parties': [2], 'dialog': [3], 'agent_session_id': 'pci-proc-20261124-0001',
         'format': 'autonomous'},
    ]
    ev = []
    t = proc
    ev.append(ev_session_start(t, 2, 1, 'processing-start', {'trigger': 'call-ended'}, 'pci-e1'))
    ev.append(ev_tool_call(at(proc, 3), 2, 1, 'speech_to_text', {'recording': files['combined'], 'diarize': True}, 'pci-c1', 'pci-e2'))
    ev.append(ev_tool_result(at(proc, 14), 2, 1, 'pci-c1', {'segments': len(timeline), 'speakers': 2}, True, 'pci-e3'))
    ev.append(ev_tool_call(at(proc, 16), 2, 1, 'classify_intent', {'transcript_ref': 'analysis:transcript'}, 'pci-c2', 'pci-e4'))
    ev.append(ev_tool_result(at(proc, 22), 2, 1, 'pci-c2', {'intent': 'reschedule_appointment'}, True, 'pci-e5'))
    ev.append(ev_tool_call(at(proc, 24), 2, 1, 'extract_appointment', {'fields': ['original', 'new', 'provider']}, 'pci-c3', 'pci-e6'))
    ev.append(ev_tool_result(at(proc, 33), 2, 1, 'pci-c3', {'original': ORIG, 'new': NEW, 'provider': PROVIDER}, True, 'pci-e7'))
    ev.append(ev_tool_call(at(proc, 35), 2, 1, 'analyze_sentiment', {'transcript_ref': 'analysis:transcript'}, 'pci-c4', 'pci-e8'))
    ev.append(ev_tool_result(at(proc, 41), 2, 1, 'pci-c4', {'label': 'neutral-positive'}, True, 'pci-e9'))
    ev.append(ev_tool_call(at(proc, 118), 2, 1, 'patient_management_update', pms_req, 'pci-c5', 'pci-e11'))
    ev.append(ev_tool_result(at(proc, 148), 2, 1, 'pci-c5', pms_fail, False, 'pci-e12', status='error'))
    ev.append(ev_tool_call(at(proc, 181), 2, 1, 'patient_management_update', pms_req, 'pci-c6', 'pci-e13'))
    ev.append(ev_tool_result(at(proc, 189), 2, 1, 'pci-c6', pms_ok, True, 'pci-e14', status='completed'))
    ev.append(ev_tool_call(at(proc, 196), 2, 1, 'generate_quality_report', {'format': 'pdf', 'call': 'call-28'}, 'pci-c7', 'pci-e15'))
    ev.append(ev_tool_result(at(proc, 214), 2, 1, 'pci-c7', {'attachment': '28-pci-call-quality-report.pdf'}, True, 'pci-e16'))
    ev.append(ev_session_start(at(proc, 220), 2, 1, 'processing-end', {'outputs': 6}, 'pci-e17'))
    analysis_list = [
        analysis('transcript', body_tx, [0]),
        analysis('summary', summary, [0], vendor='Anthropic', product='Claude Haiku 4.5'),
        analysis('sentiment', 'Neutral to positive. Patient was courteous and accepted the first workable slot.', [0]),
        analysis('topic', 'appointment rescheduling (primary); insurance and arrival instructions (secondary)', [0]),
        analysis('appointment_details', json_body({'original': ORIG, 'new': NEW, 'provider': PROVIDER, 'reference': REF}), [0], mediatype='application/json'),
        analysis('action_items', json_body([
            {'owner': 'receptionist', 'item': 'Confirm the move in the patient management system', 'status': 'done'},
            {'owner': 'patient', 'item': 'Bring insurance card', 'status': 'open'},
            {'owner': 'patient', 'item': 'Arrive ten minutes early on 8 December', 'status': 'open'}]), [0], mediatype='application/json'),
    ]
    attachments = [
        att('28-pci-call-quality-report.pdf', 'application/pdf', 'call-quality-report', [0], 2),
        att('28-pci-pms-update.json', 'application/json', 'pms-update', [0], 2),
        att('28-pci-pms-screen.png', 'image/png', 'simulated-screenshot', [0], 2),
    ]
    attachments[1]['body'] = json_body(json.load(open(os.path.join(MEDIA, '28-pci-pms-update.json'), encoding='utf-8')))
    attachments[1].pop('url', None)
    return build_vcon('28', 'PCI', 'Post-conversation intelligence: rescheduling a dental cleaning', PCI_CALL,
                      parties, dialog, sessions, ev, analysis_list, attachments, timeline)

# ============================================================================
# 29  AIAC - AI-Assisted Conversation
# ============================================================================
AIAC_CALL = '2026-11-25T10:12:04-05:00'
AIAC_SCRIPT = [
    {'speaker': 'reception', 'text': 'Thank you for calling Bayside Family Dental, this is Lena. How can I help?', 'start': 0.6},
    {'speaker': 'caller', 'text': "Hi Lena, it's Dana Whitfield. I need to move my cleaning on Thursday the third, the nine thirty one.", 'gap': 0.6},
    {'speaker': 'reception', 'text': 'Sure, Dana. Let me pull that up. Can I have your date of birth?', 'gap': 0.7},
    {'speaker': 'caller', 'text': 'Seventeenth of May, nineteen eighty-four.', 'gap': 0.6},
    {'speaker': 'reception', 'text': 'Thanks. Okay, I have you. What day were you thinking of?', 'gap': 0.8},
    {'speaker': 'caller', 'text': 'Would next Tuesday work? The eighth?', 'gap': 1.2},
    {'speaker': 'reception', 'text': 'Let me check Tuesday for you. One moment.', 'gap': 0.5},
    {'speaker': 'reception', 'text': 'Okay. I have two fifteen with Dr. Okafor, or three forty-five.', 'gap': 3.4},
    {'speaker': 'caller', 'text': 'Two fifteen is good.', 'gap': 0.8},
    {'speaker': 'reception', 'text': 'Shall I confirm that for you?', 'gap': 0.5},
    {'speaker': 'caller', 'text': 'Yes, please.', 'gap': 0.9},
    {'speaker': 'reception', 'text': 'Done. You will get a confirmation text now. Anything else I can help with?', 'gap': 0.6},
    {'speaker': 'caller', 'text': "No, that's everything. Thanks, Lena.", 'gap': 0.7},
    {'speaker': 'reception', 'text': 'Have a good day, Dana.', 'gap': 0.5},
]
AIAC_LABELS = {'caller': 'Dana Whitfield (caller)', 'reception': 'Lena Ortiz (receptionist)'}

def build_aiac():
    timeline, tracks, total = build_call(AIAC_SCRIPT)
    base = '29-aiac-call'
    files = mix_and_write(tracks, total, base)
    T = lambda i: timeline[i]['start']                  # start of turn i
    E = lambda i: timeline[i]['end']                    # end of turn i
    cp = AIAC_CALL
    body_tx = transcript_body(timeline, AIAC_LABELS, cp)
    rec_intent = 'Caller wants to move Thu 3 Dec 09:30 cleaning to next week.'
    rec_avail = 'Tue 8 Dec 14:15 (Dr. Okafor) and Tue 8 Dec 15:45 are open. Wed 9 Dec 11:20 is also open.'
    rec_reply = 'Suggested reply: "I have two fifteen or three forty-five on Tuesday with Dr. Okafor."'
    rec_approval = 'Approval needed: receptionist must confirm before the booking is written.'
    avail_ok = {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11'], 'slots': ALT_SLOTS}
    avail_fail = {'status': 504, 'error': 'timeout', 'message': 'Calendar service did not respond in 6 seconds'}
    lookup_out = {'patient_id': PATIENT['patient_id'], 'name': PATIENT['name'], 'dob': PATIENT['dob'],
                  'upcoming': [ORIG], 'match': 'name+dob'}
    resched_req = {'appointment_id': ORIG['appointment_id'], 'new_start': NEW['start'], 'new_end': NEW['end'],
                   'provider': PROVIDER, 'approved_by': RECEPTIONIST, 'reference': REF}
    resched_out = {'status': 'completed', 'appointment_id': NEW['appointment_id'], 'reference': REF}
    sms_body = (f"{PRACTICE}: Hi Dana, your cleaning is moved to Tue 8 Dec at 2:15 PM with Dr. Okafor. "
                f"Ref {REF}. Please arrive 10 minutes early. Reply C to cancel.")

    write_json('29-aiac-patient-lookup.json', {'request': {'name': PATIENT['name'], 'dob': PATIENT['dob']}, 'response': lookup_out})
    write_json('29-aiac-calendar-availability.json', {'attempts': [
        {'attempt': 1, 'request': {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11']}, 'response': avail_fail},
        {'attempt': 2, 'request': {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11']}, 'response': avail_ok}]})
    write_text('29-aiac-sms.txt', sms_body)
    pdf_report(os.path.join(MEDIA, '29-aiac-appointment-confirmation.pdf'), 'Appointment confirmation (demonstration)', [
        ('Patient', [PATIENT['name'], f"Patient ID {PATIENT['patient_id']}"]),
        ('Appointment', [f"Cleaning and check-up with {PROVIDER}", 'Tuesday 8 December 2026, 14:15 to 15:15',
                         f'Reference {REF}', f'{PRACTICE}, {ADDRESS}', f'Phone {PRACTICE_TEL}']),
        ('Instructions', ['Bring your insurance card.', 'Please arrive ten minutes early to check in.']),
        ('Booked by', ['Booking approved by the receptionist during the call. The AI assistant made no booking on its own.']),
    ])
    screenshot(os.path.join(MEDIA, '29-aiac-copilot-recommend.png'), 'Copilot: recommendations',
               [('Intent', 'Reschedule (confidence shown in tool output)', (23, 71, 126)),
                ('Patient', 'Dana Whitfield, PT-30418', (90, 100, 106)),
                ('Option 1', 'Tue 8 Dec 14:15, Dr. Okafor', (13, 148, 136)),
                ('Option 2', 'Tue 8 Dec 15:45, Dr. Okafor', (13, 148, 136)),
                ('Action', 'Waiting for receptionist approval', (154, 90, 10))],
               'Simulated copilot screen for the demonstration. The patient never sees this screen.')
    screenshot(os.path.join(MEDIA, '29-aiac-copilot-approval.png'), 'Copilot: booking',
               [('Action', 'Reschedule AP-1203-0930 to AP-1208-1415', (23, 71, 126)),
                ('Approved by', RECEPTIONIST, (13, 148, 136)),
                ('Status', 'Booked. Confirmation text queued.', (13, 148, 136)),
                ('Reference', REF, (90, 100, 106))],
               'Simulated copilot screen for the demonstration. Receptionist approval is recorded before the booking.')

    parties = [party_human(PATIENT['name'], PATIENT['tel']),
               party_human(RECEPTIONIST, PRACTICE_TEL),
               party_agent('Bayside Copilot (listening)', MODEL_HAIKU)]
    dialog = [
        dialog_recording(cp, total - 1, [0, 1], files['combined'], extra={'interaction_id': 'INT-AIAC-29'}),
        dialog_recording(cp, total - 1, [0], files['caller'], extra={'track': 'caller'}),
        dialog_recording(cp, total - 1, [1], files['reception'], extra={'track': 'receptionist'}),
    ]
    rec_entries = [
        (T(5), 'Intent detected: caller asks to move a cleaning to next week.', rec_intent, 4),
        (T(7) + 0.5, 'Availability found for Tuesday.', rec_avail, 6),
        (T(9) + 0.2, 'Suggested reply for the receptionist.', rec_reply, 7),
        (E(10) + 0.2, 'Approval requested before the booking.', rec_approval, 9),
    ]
    for i, (tm, _, body, _) in enumerate(rec_entries):
        dialog.append(dialog_text(at(cp, tm), 2.0, 2, body, MODEL_HAIKU, token_block(body, 3 + i), f'aiac-r{i+1}'))
    sessions = [
        {'start': cp, 'duration': round(total - 1, 2), 'parties': [0, 1], 'dialog': [0, 1, 2]},
        {'start': cp, 'duration': round(total - 1, 2), 'parties': [2], 'dialog': [3, 4, 5, 6],
         'agent_session_id': 'aiac-copilot-20261125-0001', 'format': 'interactive'},
    ]
    ev = []
    ev.append(ev_session_start(cp, 2, 1, 'session-start', {'mode': 'live-assist'}, 'aiac-e1'))
    ev.append(ev_tool_call(at(cp, T(2)), 2, 1, 'patient_lookup', {'name': PATIENT['name'], 'dob': PATIENT['dob']}, 'aiac-c1', 'aiac-e2'))
    ev.append(ev_tool_result(at(cp, T(2) + 1.8), 2, 1, 'aiac-c1', lookup_out, True, 'aiac-e3'))
    ev.append(ev_tool_call(at(cp, T(5) + 0.3), 2, 1, 'calendar_availability', {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11']}, 'aiac-c2', 'aiac-e4'))
    ev.append(ev_tool_result(at(cp, T(5) + 6.4), 2, 1, 'aiac-c2', avail_fail, False, 'aiac-e5', status='error'))
    ev.append(ev_tool_call(at(cp, T(5) + 7.2), 2, 1, 'calendar_availability', {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11']}, 'aiac-c3', 'aiac-e6'))
    ev.append(ev_tool_result(at(cp, T(5) + 9.0), 2, 1, 'aiac-c3', avail_ok, True, 'aiac-e7'))
    ev.append(ev_human(at(cp, E(10) + 0.4), 1, 0, 'human-approval', {'approved_by': RECEPTIONIST, 'action': 'reschedule', 'appointment': NEW['appointment_id']}, 'aiac-e8'))
    ev.append(ev_tool_call(at(cp, E(10) + 0.8), 2, 1, 'reschedule_appointment', resched_req, 'aiac-c4', 'aiac-e9'))
    ev.append(ev_tool_result(at(cp, E(10) + 2.2), 2, 1, 'aiac-c4', resched_out, True, 'aiac-e10', status='completed'))
    ev.append(ev_tool_call(at(cp, E(11) + 1.0), 2, 1, 'send_sms', {'to': PATIENT['tel'], 'body': sms_body}, 'aiac-c5', 'aiac-e11'))
    ev.append(ev_tool_result(at(cp, E(11) + 2.8), 2, 1, 'aiac-c5', {'message_id': 'SMS-77120', 'status': 'delivered'}, True, 'aiac-e12', status='completed'))
    ev.append(ev_tool_call(at(cp, E(11) + 3.0), 2, 1, 'create_calendar_invite', {'appointment_id': NEW['appointment_id'], 'format': 'ics'}, 'aiac-c7', 'aiac-e15'))
    ev.append(ev_tool_result(at(cp, E(11) + 3.3), 2, 1, 'aiac-c7', {'attachment': '29-aiac-invite.ics'}, True, 'aiac-e16', status='completed'))
    ev.append(ev_tool_call(at(cp, E(11) + 3.4), 2, 1, 'send_email', {'to': PATIENT_EMAIL, 'subject': 'Your cleaning is moved to Tuesday 8 December', 'attachments': ['29-aiac-appointment-confirmation.pdf', '29-aiac-invite.ics']}, 'aiac-c6', 'aiac-e13'))
    ev.append(ev_tool_result(at(cp, E(11) + 5.0), 2, 1, 'aiac-c6', {'message_id': f'<{REF}-aiac@bayside-demo.example>', 'status': 'delivered'}, True, 'aiac-e14', status='completed'))
    analysis_list = [
        analysis('transcript', body_tx, [0]),
        analysis('summary', 'Caller moved a Thursday cleaning to Tuesday 8 December at 2:15 pm. The copilot surfaced availability; the receptionist offered the options and approved the booking. A confirmation text, calendar invitation and email followed.', [0]),
        analysis('recommendations', json_body([{'at': clock(T(5)), 'text': rec_intent}, {'at': clock(T(7) + 0.5), 'text': rec_avail},
                                              {'at': clock(T(9) + 0.2), 'text': rec_reply}]), [3, 4, 5], mediatype='application/json'),
    ]
    aiac_ics = ics_text(f'{REF}-aiac@bayside-demo.example', f'Cleaning and check-up with {PROVIDER}',
                        '20261208T141500', '20261208T151500',
                        f'Reference {REF}. Arrive ten minutes early. Bring your insurance card. Synthetic demonstration invite.')
    write_text('29-aiac-invite.ics', aiac_ics)
    aiac_pdf = open(os.path.join(MEDIA, '29-aiac-appointment-confirmation.pdf'), 'rb').read()
    write_eml('29-aiac-confirmation-email.eml', f'{PRACTICE} <appointments@bayside-demo.example>',
              f'{PATIENT["name"]} <{PATIENT_EMAIL}>', 'Your cleaning is moved to Tuesday 8 December',
              at(cp, E(11) + 3.4), f'{REF}-aiac@bayside-demo.example',
              EMAIL_BODY.format(prov=PROVIDER, practice=PRACTICE, addr=ADDRESS, ref=REF, tel=PRACTICE_TEL),
              [('29-aiac-appointment-confirmation.pdf', open(os.path.join(MEDIA, '29-aiac-appointment-confirmation.pdf'), 'rb').read(), 'application', 'pdf'),
               ('29-aiac-invite.ics', aiac_ics.encode('utf-8'), 'text', 'calendar')])
    attachments = [
        att('29-aiac-patient-lookup.json', 'application/json', 'tool-response', [0], 2),
        att('29-aiac-calendar-availability.json', 'application/json', 'tool-response', [0], 2),
        att('29-aiac-copilot-recommend.png', 'image/png', 'simulated-screenshot', [3, 4], 2),
        att('29-aiac-copilot-approval.png', 'image/png', 'simulated-screenshot', [6], 2),
        att('29-aiac-appointment-confirmation.pdf', 'application/pdf', 'appointment-confirmation', [0], 2),
        att('29-aiac-sms.txt', 'text/plain', 'sms-confirmation', [0], 2, url=True),
        att('29-aiac-invite.ics', 'text/calendar', 'calendar-invitation', [0], 2),
        att('29-aiac-confirmation-email.eml', 'message/rfc822', 'confirmation-email', [0], 2),
    ]
    return build_vcon('29', 'AIAC', 'AI-assisted conversation: a receptionist booking with a live copilot', AIAC_CALL,
                      parties, dialog, sessions, ev, analysis_list, attachments, timeline)

# ============================================================================
# 30  AIHC - AI-Handled Conversation
# ============================================================================
AIHC_CALL = '2026-11-26T10:12:04-05:00'
AIHC_SCRIPT = [
    {'speaker': 'ai', 'text': 'Thank you for calling Bayside Family Dental. I am an automated AI assistant, and this call may be recorded. How can I help you?', 'start': 0.8},
    {'speaker': 'caller', 'text': 'Hi, I need to move my appointment on Thursday.', 'gap': 0.9},
    {'speaker': 'ai', 'text': 'I can help with that. First, can you tell me your full name and date of birth?', 'gap': 0.8},
    {'speaker': 'caller', 'text': 'Dana Whitfield. Seventeenth of May, nineteen eighty-four.', 'gap': 0.6},
    {'speaker': 'ai', 'text': "Thank you, Dana. I've verified your identity. I can see your cleaning on Thursday the third of December at nine thirty with Dr. Okafor. Would you like to move it?", 'gap': 0.9},
    {'speaker': 'caller', 'text': 'Yes, to next week if you have something.', 'gap': 0.9},
    {'speaker': 'ai', 'text': 'I have Tuesday the eighth at two fifteen, or Wednesday the ninth at eleven twenty. Which would you like?', 'gap': 0.8},
    {'speaker': 'caller', 'text': 'Tuesday at two fifteen.', 'barge': True},
    {'speaker': 'ai', 'text': 'Got it. To confirm: I will move your cleaning from Thursday the third of December at nine thirty to Tuesday the eighth of December at two fifteen, with Dr. Okafor. Shall I make that change?', 'gap': 0.9},
    {'speaker': 'caller', 'text': 'Yes, please.', 'gap': 2.8},
    {'speaker': 'ai', 'text': 'Thank you. Your appointment is updated. I will send you a text confirmation and a calendar invitation. Is there anything else I can help with?', 'gap': 0.9},
    {'speaker': 'caller', 'text': "No, that's everything. Thanks.", 'gap': 0.8},
    {'speaker': 'ai', 'text': 'Thanks for calling Bayside Family Dental, Dana. Goodbye.', 'gap': 0.7},
]
AIHC_LABELS = {'caller': 'Dana Whitfield (caller)', 'ai': 'AI receptionist (automated)'}

def build_aihc():
    timeline, tracks, total = build_call(AIHC_SCRIPT)
    base = '30-aihc-call'
    files = mix_and_write(tracks, total, base)
    cp = AIHC_CALL
    T = lambda i: timeline[i]['start']
    E = lambda i: timeline[i]['end']
    body_tx = transcript_body(timeline, AIHC_LABELS, cp)
    lookup_req = {'phone': PATIENT['tel'], 'name': PATIENT['name'], 'dob': PATIENT['dob']}
    lookup_out = {'patient_id': PATIENT['patient_id'], 'verified': True, 'method': 'name+dob'}
    appt_out = {'appointment_id': ORIG['appointment_id'], 'start': ORIG['start'], 'provider': PROVIDER, 'type': ORIG['type']}
    avail_req = {'provider': PROVIDER, 'date_range': ['2026-12-07', '2026-12-11'], 'duration_min': 60}
    avail_out = {'slots': ALT_SLOTS[:1] + [ALT_SLOTS[2]]}
    resched_req = {'appointment_id': ORIG['appointment_id'], 'new_start': NEW['start'], 'new_end': NEW['end'],
                   'provider': PROVIDER, 'reference': REF, 'caller_confirmed': True}
    resched_out = {'status': 'completed', 'appointment_id': NEW['appointment_id'], 'reference': REF}
    sms_body = (f"{PRACTICE}: Dana, your cleaning is moved to Tue 8 Dec at 2:15 PM with Dr. Okafor. "
                f"Ref {REF}. Please arrive 10 minutes early. Reply C to cancel.")
    ics = ics_text(f'{REF}@bayside-demo.example', f'Cleaning and check-up with {PROVIDER}',
                   '20261208T141500', '20261208T151500',
                   f'Reference {REF}. Arrive ten minutes early. Bring your insurance card. Synthetic demonstration invite.')

    write_json('30-aihc-patient-lookup.json', {'request': lookup_req, 'response': lookup_out})
    write_json('30-aihc-existing-appointment.json', {'request': {'patient_id': PATIENT['patient_id']}, 'response': appt_out})
    write_json('30-aihc-calendar-availability.json', {'request': avail_req, 'response': avail_out})
    write_json('30-aihc-reschedule.json', {'request': resched_req, 'response': resched_out})
    write_text('30-aihc-invite.ics', ics)
    write_text('30-aihc-sms.txt', sms_body)
    pdf_report(os.path.join(MEDIA, '30-aihc-appointment-confirmation.pdf'), 'Appointment confirmation (demonstration)', [
        ('Patient', [PATIENT['name'], f"Patient ID {PATIENT['patient_id']}"]),
        ('Appointment', [f"Cleaning and check-up with {PROVIDER}", 'Tuesday 8 December 2026, 14:15 to 15:15',
                         f'Reference {REF}', f'{PRACTICE}, {ADDRESS}', f'Phone {PRACTICE_TEL}']),
        ('Changed from', ['Thursday 3 December 2026, 09:30 (AP-1203-0930)']),
        ('Booked by', ['Automated AI receptionist. The caller confirmed the change verbally before the booking was written.']),
    ])

    parties = [party_human(PATIENT['name'], PATIENT['tel']),
               party_agent('AI receptionist (automated voice)', MODEL_SONNET)]
    dialog = [
        dialog_recording(cp, total - 1, [0, 1], files['combined'], extra={'interaction_id': 'INT-AIHC-30', 'disclosure': 'AI disclosure given at start of call'}),
        dialog_recording(cp, total - 1, [0], files['caller'], extra={'track': 'caller'}),
        dialog_recording(cp, total - 1, [1], files['ai'], extra={'track': 'ai-generated'}),
    ]
    ai_turn_idx = []
    for i, item in enumerate(timeline):
        if item['speaker'] != 'ai':
            continue
        ai_turn_idx.append(len(dialog))
        dialog.append(dialog_text(at(cp, item['start']), item['dur'], 1, item['text'], MODEL_SONNET,
                                  token_block(item['text'], i), f'aihc-t{i}'))
    ev = []
    sess_ev = 0
    ev.append(ev_session_start(cp, 1, 0, 'call-answered', {'channel': 'voice', 'disclosure': True}, 'aihc-e1'))
    ev.append(ev_tool_call(at(cp, E(3) + 0.3), 1, 0, 'patient_lookup', lookup_req, 'aihc-c1', 'aihc-e2'))
    ev.append(ev_tool_result(at(cp, E(3) + 1.2), 1, 0, 'aihc-c1', lookup_out, True, 'aihc-e3'))
    ev.append(ev_tool_call(at(cp, E(4) + 0.2), 1, 0, 'get_appointment', {'patient_id': PATIENT['patient_id']}, 'aihc-c2', 'aihc-e4'))
    ev.append(ev_tool_result(at(cp, E(4) + 0.9), 1, 0, 'aihc-c2', appt_out, True, 'aihc-e5'))
    ev.append(ev_tool_call(at(cp, E(5) + 0.2), 1, 0, 'query_availability', avail_req, 'aihc-c3', 'aihc-e6'))
    ev.append(ev_tool_result(at(cp, E(5) + 1.5), 1, 0, 'aihc-c3', avail_out, True, 'aihc-e7'))
    ev.append(ev_tool_call(at(cp, E(9) + 0.3), 1, 0, 'reschedule_appointment', resched_req, 'aihc-c4', 'aihc-e8'))
    ev.append(ev_tool_result(at(cp, E(9) + 1.6), 1, 0, 'aihc-c4', resched_out, True, 'aihc-e9', status='completed'))
    ev.append(ev_tool_call(at(cp, E(10) + 0.4), 1, 0, 'create_calendar_invite', {'appointment_id': NEW['appointment_id'], 'format': 'ics'}, 'aihc-c5', 'aihc-e10'))
    ev.append(ev_tool_result(at(cp, E(10) + 1.1), 1, 0, 'aihc-c5', {'attachment': '30-aihc-invite.ics'}, True, 'aihc-e11', status='completed'))
    ev.append(ev_tool_call(at(cp, E(10) + 1.5), 1, 0, 'send_sms', {'to': PATIENT['tel'], 'body': sms_body}, 'aihc-c6', 'aihc-e12'))
    ev.append(ev_tool_result(at(cp, E(10) + 2.9), 1, 0, 'aihc-c6', {'message_id': 'SMS-77131', 'status': 'delivered'}, True, 'aihc-e13', status='completed'))
    ev.append(ev_tool_call(at(cp, E(10) + 3.3), 1, 0, 'send_email', {'to': PATIENT_EMAIL, 'subject': 'Your cleaning is moved to Tuesday 8 December', 'attachments': ['30-aihc-appointment-confirmation.pdf', '30-aihc-invite.ics']}, 'aihc-c7', 'aihc-e15'))
    ev.append(ev_tool_result(at(cp, E(10) + 4.6), 1, 0, 'aihc-c7', {'message_id': f'<{REF}-aihc@bayside-demo.example>', 'status': 'delivered'}, True, 'aihc-e16', status='completed'))
    ev.append(ev_session_start(at(cp, E(12)), 1, 0, 'call-ended', {'initiated_by': 'caller'}, 'aihc-e14'))
    summary = ('Automated receptionist verified the caller and moved a Thursday 3 December cleaning to Tuesday 8 December '
               'at 2:15 pm with Dr. Okafor after the caller confirmed. Confirmation text, calendar invitation and email were sent.')
    analysis_list = [
        analysis('transcript', body_tx, [0], vendor='Anthropic', product='Claude Sonnet 4.5'),
        analysis('summary', summary, [0], vendor='Anthropic', product='Claude Sonnet 4.5'),
    ]
    sessions = [{'start': cp, 'duration': round(total - 1, 2), 'parties': [0, 1],
                 'dialog': [0, 1, 2] + ai_turn_idx, 'agent_session_id': 'aihc-voice-20261126-0001', 'format': 'autonomous'}]
    write_eml('30-aihc-confirmation-email.eml', f'{PRACTICE} <appointments@bayside-demo.example>',
              f'{PATIENT["name"]} <{PATIENT_EMAIL}>', 'Your cleaning is moved to Tuesday 8 December',
              at(cp, E(10) + 3.3), f'{REF}-aihc@bayside-demo.example',
              EMAIL_BODY.format(prov=PROVIDER, practice=PRACTICE, addr=ADDRESS, ref=REF, tel=PRACTICE_TEL),
              [('30-aihc-appointment-confirmation.pdf', open(os.path.join(MEDIA, '30-aihc-appointment-confirmation.pdf'), 'rb').read(), 'application', 'pdf'),
               ('30-aihc-invite.ics', ics.encode('utf-8'), 'text', 'calendar')])
    attachments = [
        att('30-aihc-patient-lookup.json', 'application/json', 'tool-response', [0], 1),
        att('30-aihc-existing-appointment.json', 'application/json', 'tool-response', [0], 1),
        att('30-aihc-calendar-availability.json', 'application/json', 'tool-request-response', [0], 1),
        att('30-aihc-reschedule.json', 'application/json', 'tool-request-response', [0], 1),
        att('30-aihc-invite.ics', 'text/calendar', 'calendar-invitation', [0], 1),
        att('30-aihc-appointment-confirmation.pdf', 'application/pdf', 'appointment-confirmation', [0], 1),
        att('30-aihc-sms.txt', 'text/plain', 'sms-confirmation', [0], 1),
        att('30-aihc-confirmation-email.eml', 'message/rfc822', 'confirmation-email', [0], 1),
    ]
    return build_vcon('30', 'AIHC', 'AI-handled conversation: an automated receptionist rescheduling a cleaning', AIHC_CALL,
                      parties, dialog, sessions, ev, analysis_list, attachments, timeline)

# ---- Assemble and write --------------------------------------------------
def build_vcon(num, kind, subject, created, parties, dialog, sessions, events, analyses, attachments, timeline):
    # Attachments that point at inline bodies have no url; those that point at files keep the placeholder host.
    vcon = {
        'vcon': '0.5.0',
        'uuid': None,
        'created_at': created,
        'subject': subject,
        'parties': parties,
        'dialog': dialog,
        'analysis': analyses,
        'attachments': attachments,
        'sessions': sessions,
        'events': events,
        'extensions': ['ai_agent'],
    }
    vcon['uuid'] = {'28': '4f1c0a28-7d2e-4b19-9a6c-28c0ffee0028',
                    '29': '4f1c0a29-7d2e-4b19-9a6c-29c0ffee0029',
                    '30': '4f1c0a30-7d2e-4b19-9a6c-30c0ffee0030'}[num]
    path = os.path.join(HERE, f'vcon-{num}-ai-{kind.lower()}.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(vcon, f, indent=2, ensure_ascii=False)
        f.write('\n')
    return path

OLD_AI_SAMPLES = ['vcon-28-ai-receptionist.json', 'vcon-29-ai-assisted-call.json',
                  'vcon-30-ai-multiagent.json', 'vcon-31-ai-governance.json']

def main():
    os.makedirs(MEDIA, exist_ok=True)
    for old in OLD_AI_SAMPLES:
        p = os.path.join(HERE, old)
        if os.path.exists(p):
            try:
                os.remove(p)
                print('removed', old)
            except OSError:
                print('could not remove', old, '- delete it by hand; the new examples replace it')
    outs = [build_pci(), build_aiac(), build_aihc()]
    for o in outs:
        print('wrote', os.path.basename(o))

if __name__ == '__main__':
    main()
