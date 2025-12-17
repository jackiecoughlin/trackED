# mini_tracker.py
"""
trackED — Full Tracker with internal vs external copy/paste detection

Features included:
- words added / words deleted (heuristic)
- paste events (pasted word count) + paste hashes
- copy events (selection word count) + copy hashes
- detect whether a paste likely came from inside the app (internal) or outside (external)
- active time via focus/blur + heartbeat
- typing_seconds and idle_seconds tracked via heartbeat + client typing debounce
- average time between deletions
- typing session detection + burst typing detection
- in-memory aggregates exposed at /stats

Run:
  pip install flask
  python mini_tracker.py
Open:
  http://127.0.0.1:5000
"""
from flask import Flask, request, jsonify, render_template_string
import time
from collections import deque

app = Flask(__name__)

HTML = r'''
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>trackED</title>
  <style>
    body{font-family:Arial;margin:20px}
    #editor{min-height:220px;border:1px solid #ccc;padding:10px;border-radius:6px}
    .stat{margin-top:10px}
    .small{color:#666;font-size:13px;margin-top:6px}
  </style>
</head>
<body>
  <h3>trackED</h3>
  <div id="editor" contenteditable="true">Type here...</div>

  <div class="stat">Words added: <span id="added">0</span></div>
  <div class="stat">Words deleted: <span id="deleted">0</span></div>
  <div class="stat">Paste count: <span id="pcount">0</span></div>
  <div class="stat">Internal paste count: <span id="pcount_internal">0</span></div>
  <div class="stat">External paste count: <span id="pcount_external">0</span></div>
  <div class="stat">Internal copy count: <span id="ccount_internal">0</span></div>
  <div class="stat">Copy count (total): <span id="ccount">0</span></div>
  <div class="stat">Active seconds: <span id="active">0</span></div>
  <div class="stat">Typing seconds: <span id="typing">0</span></div>
  <div class="stat">Idle seconds: <span id="idle">0</span></div>
  <div class="stat">Avg seconds between deletions: <span id="avgdel">0</span></div>
  <div class="stat">Burst count: <span id="burstcount">0</span></div>
  <div class="stat">Last burst: <span id="lastburst">none</span></div>
  <div class="small">This demo hashes copied/pasted text client-side (SHA-256) to detect internal vs external paste. No raw clipboard content is stored on the server — only hashes.</div>

<script>
/* Utility: compute SHA-256 hex of a string using SubtleCrypto */
async function sha256hex(str) {
  const enc = new TextEncoder();
  const data = enc.encode(str);
  const hashBuffer = await crypto.subtle.digest('SHA-256', data);
  const hashArray = Array.from(new Uint8Array(hashBuffer));
  return hashArray.map(b => b.toString(16).padStart(2,'0')).join('');
}

function nowMs(){ return Date.now(); }

function countWords(t){
  const s = (t||'').trim();
  if(!s) return 0;
  return s.split(/\s+/).filter(Boolean).length;
}

// DOM refs
const editor = document.getElementById('editor');
const elAdded = document.getElementById('added');
const elDeleted = document.getElementById('deleted');
const elPcount = document.getElementById('pcount');
const elPcountInternal = document.getElementById('pcount_internal');
const elPcountExternal = document.getElementById('pcount_external');
const elCcountInternal = document.getElementById('ccount_internal');
const elCcount = document.getElementById('ccount');
const elActive = document.getElementById('active');
const elTyping = document.getElementById('typing');
const elIdle = document.getElementById('idle');
const elAvgDel = document.getElementById('avgdel');
const elBurstCount = document.getElementById('burstcount');
const elLastBurst = document.getElementById('lastburst');

// local snapshot counters to display optimistically
let prev = editor.innerText || '';
let prevCount = countWords(prev);
let ignoreNextInput = false;

// typing session detection
let isTyping = false;
let typingTimeout = null;
const TYPING_DEBOUNCE_MS = 3000;

let session_start_ts = null;
let session_word_count = 0;

const BURST_WORDS = 20;
const BURST_SHORT_SECONDS = 60;
const BURST_SHORT_WORDS = 12;

// helper to POST events
function post(ev){
  // don't include large raw text fields here in demo
  fetch('/event', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify(ev)
  }).catch(()=>{ /* ignore errors in demo */ });
}

// start typing session
function startTypingSession(){
  if (!session_start_ts) session_start_ts = nowMs();
  isTyping = true;
  if (typingTimeout) clearTimeout(typingTimeout);
  typingTimeout = setTimeout(endTypingSession, TYPING_DEBOUNCE_MS);
}

// end typing session and send to server
function endTypingSession(){
  if (!session_start_ts) { isTyping = false; return; }
  const end_ts = nowMs();
  const duration_seconds = Math.round((end_ts - session_start_ts)/1000);
  const ev = {
    type: 'typing_session',
    start_ts: session_start_ts,
    end_ts: end_ts,
    duration_seconds: duration_seconds,
    words_typed: session_word_count,
    ts: nowMs()
  };
  post(ev);
  session_start_ts = null;
  session_word_count = 0;
  isTyping = false;
  typingTimeout = null;
}

// input handler
editor.addEventListener('input', (e)=>{
  startTypingSession();

  if(ignoreNextInput){
    prev = editor.innerText || '';
    prevCount = countWords(prev);
    ignoreNextInput = false;
    return;
  }

  const cur = editor.innerText || '';
  const curCount = countWords(cur);
  const delta = curCount - prevCount;

  if(delta > 0){
    session_word_count += delta;
    post({ type:'insert', ts: nowMs(), words_added: delta });
    elAdded.textContent = parseInt(elAdded.textContent || '0') + delta;
  } else if(delta < 0){
    post({ type:'delete', ts: nowMs(), words_deleted: -delta });
    elDeleted.textContent = parseInt(elDeleted.textContent || '0') + (-delta);
  }

  prev = cur;
  prevCount = curCount;
});

// copy: compute hash of selection and send copy event with hash
editor.addEventListener('copy', async (e) => {
  const sel = window.getSelection();
  const selected = sel ? sel.toString() : '';
  const selWords = countWords(selected);

  // compute hash only of selection (client-side) to detect internal copies
  let copy_hash = null;
  if (selected.length > 0) {
    try {
      copy_hash = await sha256hex(selected);
    } catch (err) {
      copy_hash = null;
    }
  }

  post({ type:'copy', ts: nowMs(), selection_words: selWords, copy_hash: copy_hash });
  elCcount.textContent = parseInt(elCcount.textContent || '0') + 1;
  if (copy_hash) elCcountInternal.textContent = parseInt(elCcountInternal.textContent || '0') + 1;
});

// paste: compute hash of pasted text (if available) and send with paste event
editor.addEventListener('paste', async (e) => {
  let pasted = '';
  if (e.clipboardData) pasted = e.clipboardData.getData('text/plain');
  else if (window.clipboardData) pasted = window.clipboardData.getData('Text');

  const pwords = countWords(pasted);
  const sel = window.getSelection();
  const selected = sel ? sel.toString() : '';
  const replaced = countWords(selected);

  let paste_hash = null;
  if (pasted.length > 0) {
    try {
      paste_hash = await sha256hex(pasted);
    } catch (err) {
      paste_hash = null;
    }
  }

  post({ type:'paste', ts: nowMs(), pasted_words: pwords, replaced_words: replaced, paste_hash: paste_hash });
  elPcount.textContent = parseInt(elPcount.textContent || '0') + 1;

  // We will let server decide whether this paste is internal or external by comparing hashes.
  // For UI optimism, we update internal/external counts later when server responds via /stats.

  // treat paste as typing moment
  startTypingSession();
  session_word_count += pwords;

  ignoreNextInput = true;
  setTimeout(()=>{ prev = editor.innerText || ''; prevCount = countWords(prev); }, 10);
});

// cut: treat as delete + copy (but copy_hash often not accessible after cut by clipboard policies)
editor.addEventListener('cut', async (e) => {
  // selection text
  const sel = window.getSelection();
  const selected = sel ? sel.toString() : '';
  const selWords = countWords(selected);

  // try compute hash for cut (may or may not reflect clipboard content depending on browser)
  let cut_hash = null;
  if (selected.length > 0) {
    try {
      cut_hash = await sha256hex(selected);
    } catch (err) {
      cut_hash = null;
    }
  }

  post({ type:'cut', ts: nowMs(), cut_words: selWords, cut_hash: cut_hash });
  // cut will result in input/delete; we don't double count here.
});

// heartbeat & active time
let focused = false;
let heartbeat = null;
const HEARTBEAT_INTERVAL_MS = 5000;

function sendHeartbeat(){
  post({
    type: 'heartbeat',
    ts: nowMs(),
    interval_seconds: HEARTBEAT_INTERVAL_MS/1000,
    typing: !!isTyping
  });

  // refresh stats for UI
  fetch('/stats').then(r=>r.json()).then(j=>{
    elActive.textContent = j.active_seconds || 0;
    elTyping.textContent = j.typing_seconds || 0;
    elIdle.textContent = j.idle_seconds || 0;
    elAvgDel.textContent = (j.avg_delete_interval||0).toFixed(2);
    elBurstCount.textContent = j.burst_count || 0;
    elLastBurst.textContent = (j.last_burst_summary && j.last_burst_summary.summary) || 'none';
    elPcountInternal.textContent = j.internal_paste_count || 0;
    elPcountExternal.textContent = j.external_paste_count || 0;
    elCcountInternal.textContent = j.internal_copy_count || 0;
  }).catch(()=>{});
}

editor.addEventListener('focus', ()=>{
  focused = true;
  if (!heartbeat) {
    heartbeat = setInterval(()=>{ if(focused) sendHeartbeat(); }, HEARTBEAT_INTERVAL_MS);
  }
  sendHeartbeat();
});

editor.addEventListener('blur', ()=>{
  focused = false;
  if (heartbeat) { clearInterval(heartbeat); heartbeat = null; }
  if (isTyping) endTypingSession();
  post({ type:'heartbeat', ts: nowMs(), interval_seconds: 0, typing: !!isTyping });
  post({ type:'blur', ts: nowMs() });
});

// initial stats load
fetch('/stats').then(r=>r.json()).then(j=>{
  elActive.textContent = j.active_seconds || 0;
  elTyping.textContent = j.typing_seconds || 0;
  elIdle.textContent = j.idle_seconds || 0;
  elAvgDel.textContent = (j.avg_delete_interval||0).toFixed(2);
  elBurstCount.textContent = j.burst_count || 0;
  elLastBurst.textContent = (j.last_burst_summary && j.last_burst_summary.summary) || 'none';
  elPcountInternal.textContent = j.internal_paste_count || 0;
  elPcountExternal.textContent = j.external_paste_count || 0;
  elCcountInternal.textContent = j.internal_copy_count || 0;
  elCcount.textContent = j.copy_count || 0;
}).catch(()=>{});
</script>
</body>
</html>
'''

# ===========================
# SERVER-SIDE TRACKING LOGIC
# ===========================

# In-memory aggregates (demo). For production, persist per-user / per-doc.
AGG = {
    'words_added': 0,
    'words_deleted': 0,
    'paste_count': 0,
    'copy_count': 0,
    'active_seconds': 0,
    'typing_seconds': 0,
    'idle_seconds': 0,

    # deletion timing
    'last_delete_ts': None,
    'delete_intervals': [],
    'avg_delete_interval': 0,

    # typing sessions / bursts
    'typing_sessions_count': 0,
    'recent_typing_sessions': deque(maxlen=200),
    'burst_count': 0,
    'last_burst_summary': None,

    # internal vs external copy/paste tracking
    'internal_copy_count': 0,
    'internal_paste_count': 0,
    'external_paste_count': 0,
    'last_internal_copy_hash': None,  # stores latest internal copy hash (ms resolution)
}

# Burst thresholds (server-side)
BURST_WORDS_THRESHOLD = 20
BURST_SHORT_SECONDS = 60
BURST_SHORT_WORDS = 12

def is_burst_session(session):
    w = session.get('words_typed', 0)
    d = session.get('duration_seconds', 0)
    if w >= BURST_WORDS_THRESHOLD:
        return True
    if d <= BURST_SHORT_SECONDS and w >= BURST_SHORT_WORDS:
        return True
    return False

def apply_event(e):
    t = e.get('type')

    if t == 'insert':
        AGG['words_added'] += int(e.get('words_added', 0))

    elif t == 'delete':
        AGG['words_deleted'] += int(e.get('words_deleted', 0))
        now_ts = e.get('ts')
        if now_ts is not None:
            if AGG['last_delete_ts'] is not None:
                interval = (now_ts - AGG['last_delete_ts']) / 1000.0
                AGG['delete_intervals'].append(interval)
                AGG['avg_delete_interval'] = sum(AGG['delete_intervals']) / len(AGG['delete_intervals'])
            AGG['last_delete_ts'] = now_ts

    elif t == 'paste':
        AGG['paste_count'] += 1
        pasted_words = int(e.get('pasted_words', 0))
        AGG['words_added'] += pasted_words

        # Detect internal vs external: compare paste_hash with last_internal_copy_hash
        paste_hash = e.get('paste_hash')
        last_copy_hash = AGG.get('last_internal_copy_hash')
        if paste_hash and last_copy_hash and paste_hash == last_copy_hash:
            AGG['internal_paste_count'] += 1
        else:
            AGG['external_paste_count'] += 1

    elif t == 'copy':
        AGG['copy_count'] += 1
        copy_hash = e.get('copy_hash')
        if copy_hash:
            # treat as internal copy and store latest hash
            AGG['internal_copy_count'] += 1
            AGG['last_internal_copy_hash'] = copy_hash
        # else: copy without content/hash (maybe empty selection), still counted in copy_count

    elif t == 'cut':
        # cut: treat as delete + (possible) internal copy
        cut_words = int(e.get('cut_words', 0))
        AGG['words_deleted'] += cut_words
        cut_hash = e.get('cut_hash')
        if cut_hash:
            AGG['internal_copy_count'] += 1
            AGG['last_internal_copy_hash'] = cut_hash

    elif t == 'heartbeat':
        interval = float(e.get('interval_seconds', 0))
        typing = bool(e.get('typing', False))
        if interval > 0:
            AGG['active_seconds'] += int(interval)
            if typing:
                AGG['typing_seconds'] += int(interval)
            else:
                AGG['idle_seconds'] += int(interval)

    elif t == 'typing_session':
        try:
            words = int(e.get('words_typed', 0))
            duration = int(e.get('duration_seconds', 0))
        except Exception:
            words = 0
            duration = 0
        session = {
            'start_ts': e.get('start_ts'),
            'end_ts': e.get('end_ts'),
            'duration_seconds': duration,
            'words_typed': words,
        }
        AGG['typing_sessions_count'] += 1
        AGG['recent_typing_sessions'].appendleft(session)

        if is_burst_session(session):
            AGG['burst_count'] += 1
            AGG['last_burst_summary'] = {
                'start_ts': session['start_ts'],
                'end_ts': session['end_ts'],
                'duration_seconds': session['duration_seconds'],
                'words_typed': session['words_typed'],
            }

    elif t == 'blur':
        # client may send blur; nothing special here
        pass

@app.route('/')
def index():
    return render_template_string(HTML)

@app.route('/event', methods=['POST'])
def event():
    j = request.get_json(force=True)
    if not j:
        return jsonify({'ok': False}), 400
    apply_event(j)
    return jsonify({'ok': True})

@app.route('/stats')
def stats():
    # prepare last burst summary nicely
    lb = AGG.get('last_burst_summary')
    if lb:
        lb_summary = {
            'start_ts': lb['start_ts'],
            'end_ts': lb['end_ts'],
            'duration_seconds': lb['duration_seconds'],
            'words_typed': lb['words_typed'],
            'summary': f"{lb['words_typed']} words in {lb['duration_seconds']}s"
        }
    else:
        lb_summary = None

    recent_sessions = list(AGG['recent_typing_sessions'])

    return jsonify({
        'words_added': AGG['words_added'],
        'words_deleted': AGG['words_deleted'],
        'paste_count': AGG['paste_count'],
        'copy_count': AGG['copy_count'],
        'active_seconds': AGG['active_seconds'],
        'typing_seconds': AGG['typing_seconds'],
        'idle_seconds': AGG['idle_seconds'],
        'avg_delete_interval': AGG['avg_delete_interval'],
        'typing_sessions_count': AGG['typing_sessions_count'],
        'recent_typing_sessions': recent_sessions,
        'burst_count': AGG['burst_count'],
        'last_burst_summary': lb_summary,
        'internal_copy_count': AGG['internal_copy_count'],
        'internal_paste_count': AGG['internal_paste_count'],
        'external_paste_count': AGG['external_paste_count'],
    })

if __name__ == '__main__':
    app.run(debug=True)
