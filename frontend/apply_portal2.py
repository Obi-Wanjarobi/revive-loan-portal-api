"""Client Portal 2.0 front-end patch. Usage: python3 apply_portal2.py <live index.html> <out index.html>
Every anchor must appear exactly once, or the patch stops without writing anything."""
import sys

src, out = sys.argv[1], sys.argv[2]
s = open(src, encoding="utf-8").read()


def rep(old, new):
    global s
    n = s.count(old)
    assert n == 1, f"anchor found {n}x: {old[:70]!r}"
    s = s.replace(old, new)


# ---------- 1. sign-in card: code first, password second, no more "First time here"
rep('''<div class="auth-tab active" id="tab-login" onclick="showAuthForm('login')">Log in</div>
      <div class="auth-tab" id="tab-register" onclick="showAuthForm('register')">First time here</div>''',
    '''<div class="auth-tab active" id="tab-code" onclick="showAuthForm('code')">Sign in</div>
      <div class="auth-tab" id="tab-login" onclick="showAuthForm('login')">Password</div>
      <div class="auth-tab" id="tab-register" onclick="showAuthForm('register')" style="display:none">First time here</div>''')

rep('''<div class="auth-form active" id="form-login">''',
    '''<div class="auth-form active" id="form-code">
      <div id="code-step1">
        <div class="field"><label>Email on your loan</label><input type="email" id="code-email" autocomplete="email" inputmode="email" onkeydown="if(event.key==='Enter')p2SendCode()"/></div>
        <button class="auth-btn" id="code-send-btn" onclick="p2SendCode()">Email me a sign-in code</button>
        <div class="p2-hint">No password needed. We'll email you a 6-digit code. It opens every loan you've done with us.</div>
      </div>
      <div id="code-step2" style="display:none">
        <div class="p2-hint" id="code-sent-to" style="margin:0 0 12px"></div>
        <div class="field"><label>6-digit code</label><input type="text" id="code-code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123456" onkeydown="if(event.key==='Enter')p2VerifyCode()"/></div>
        <button class="auth-btn" id="code-verify-btn" onclick="p2VerifyCode()">Sign in</button>
        <div class="p2-links"><a href="#" onclick="p2SendCode(true);return false">Send a new code</a> · <a href="#" onclick="p2CodeBack();return false">Use a different email</a></div>
      </div>
      <div class="auth-msg" id="code-msg"></div>
      <div class="p2-hint" style="margin-top:14px">Trouble getting in? Call us at <a href="tel:9497350829">949-735-0829</a>.</div>
    </div>

    <div class="auth-form" id="form-login">''')

rep('''function showAuthForm(which){
  document.getElementById('tab-login')''',
    '''function showAuthForm(which){
  document.getElementById('tab-code').classList.toggle('active', which==='code');
  document.getElementById('form-code').classList.toggle('active', which==='code');
  document.getElementById('tab-login')''')

rep('''<h1>Track your loan</h1>''', '''<h1>Your loans, in one place</h1>''')

# ---------- 2. dashboard: loan switcher + promotions above the journey card
rep('''  <div class="journey-card">''',
    '''  <div id="p2-loans" class="p2-loans" style="display:none"></div>
  <div id="p2-promos" class="p2-promos" style="display:none"></div>

  <div class="journey-card">''')

rep('''<input type="file" id="doc-file" class="doc-file"/>''',
    '''<input type="file" id="doc-file" class="doc-file" accept=".pdf,.jpg,.jpeg,.png,.heic,.doc,.docx,.xls,.xlsx"/>''')
rep('''Max 20&nbsp;MB per file.''', '''Max 15&nbsp;MB per file. For an item on your checklist, use its Upload button so it's matched to that item.''')

# ---------- 3. styles
rep('''</style>''', '''
/* ===== CLIENT PORTAL 2.0 ===== */
.p2-hint{font-size:12px;color:var(--gray);margin-top:10px;line-height:1.5}
.p2-hint a,.p2-links a{color:var(--blue);font-weight:600;text-decoration:none}
.p2-links{font-size:12px;margin-top:12px;text-align:center;color:var(--gray2)}
.p2-loans{display:flex;gap:10px;overflow-x:auto;padding:2px 2px 10px;margin-bottom:14px;-webkit-overflow-scrolling:touch}
.p2-loan{flex:0 0 auto;min-width:200px;max-width:260px;text-align:left;background:var(--white);border:1px solid var(--bdr);border-radius:12px;padding:11px 14px;cursor:pointer;font-family:inherit;color:var(--navy)}
.p2-loan:hover{border-color:var(--blue)}
.p2-loan.on{border-color:var(--navy);box-shadow:0 0 0 2px var(--mist2)}
.p2-loan .a{font-size:13px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.p2-loan .m{font-size:11px;color:var(--gray);margin-top:3px}
.p2-loan .st{display:inline-block;font-size:10px;font-weight:700;padding:2px 8px;border-radius:12px;margin-top:6px;background:var(--mist);color:var(--blue)}
.p2-loan .st.f{background:var(--gbg);color:var(--grn)}
.p2-sec{font-size:10px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:var(--gray2);align-self:center;flex:0 0 auto;padding:0 2px}
.p2-promos{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-bottom:16px}
.p2-promo{background:linear-gradient(135deg,var(--navy2),var(--navy3));color:#fff;border-radius:12px;padding:14px 16px}
.p2-promo .t{font-family:var(--display);font-size:16px;font-weight:600}
.p2-promo .b{font-size:12px;opacity:.85;margin-top:4px}
.p2-promo a{display:inline-block;margin-top:10px;font-size:12px;font-weight:700;color:var(--navy);background:#fff;border-radius:8px;padding:6px 12px;text-decoration:none}
.p2-progress{height:8px;background:#F0F2F5;border-radius:6px;overflow:hidden;margin:2px 0 12px}
.p2-progress i{display:block;height:100%;background:var(--grn);border-radius:6px;transition:width .4s}
.p2-ptxt{font-size:12px;color:var(--gray);margin-bottom:6px}
.cond-item .p2-up{margin-left:auto;flex:0 0 auto;font-size:11px;font-weight:700;border:1px solid var(--blue);color:var(--blue);background:var(--white);border-radius:8px;padding:5px 10px;cursor:pointer;font-family:inherit}
.cond-item .p2-up:hover{background:var(--mist)}
.cond-item.received .cond-box{border-color:var(--amber);background:var(--abg)}
.p2-rtag{display:inline-block;font-size:10px;font-weight:700;color:var(--amber);background:var(--abg);padding:2px 8px;border-radius:12px;margin-left:6px;vertical-align:1px}
.cond-item.received .d{color:var(--amber)}
@media (max-width:760px){ .p2-loan{min-width:170px} .cond-item{flex-wrap:wrap} .cond-item .p2-up{margin-left:27px} }
</style>''')

# ---------- 4. logic (function declarations placed before boot, so these versions win)
P2_JS = r'''
/* ===== CLIENT PORTAL 2.0 — code sign-in, every loan, upload per checklist item ===== */
var P2 = { data:null, sel:null, pendingCond:null };
function p2Msg(t, type){ setMsg('code-msg', t, type); }
async function p2SendCode(again){
  var em = (document.getElementById('code-email').value || '').trim();
  if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(em)){ p2Msg('Enter the email your loan officer has on file.', 'error'); return; }
  var b = document.getElementById('code-send-btn'); b.disabled = true; p2Msg('', '');
  try{
    var r = await fetch(API_BASE + '/auth/code/start', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({email: em}) });
    var d = await r.json().catch(function(){ return {}; });
    if(!r.ok) throw new Error(d.detail || 'Something went wrong. Please try again.');
    document.getElementById('code-step1').style.display = 'none';
    document.getElementById('code-step2').style.display = '';
    document.getElementById('code-sent-to').innerHTML = 'If <b>' + esc(em) + '</b> is on one of your loans, a code is on its way. Check your inbox (and spam folder).';
    if(again) p2Msg('New code sent.', 'ok');
    setTimeout(function(){ var c = document.getElementById('code-code'); if(c) c.focus(); }, 50);
  }catch(e){ p2Msg(e.message, 'error'); }
  finally{ b.disabled = false; }
}
function p2CodeBack(){
  document.getElementById('code-step2').style.display = 'none';
  document.getElementById('code-step1').style.display = '';
  document.getElementById('code-code').value = ''; p2Msg('', '');
}
async function p2VerifyCode(){
  var em = (document.getElementById('code-email').value || '').trim();
  var code = (document.getElementById('code-code').value || '').replace(/\D/g, '');
  if(code.length !== 6){ p2Msg('Enter the 6-digit code from the email.', 'error'); return; }
  var b = document.getElementById('code-verify-btn'); b.disabled = true; p2Msg('', '');
  try{
    var r = await fetch(API_BASE + '/auth/code/verify', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({email: em, code: code}) });
    var d = await r.json().catch(function(){ return {}; });
    if(!r.ok) throw new Error(d.detail || "That code didn't work.");
    localStorage.setItem('revive_portal_token', d.access_token);
    localStorage.removeItem('revive_admin_token');
    await loadDashboard();
  }catch(e){ p2Msg(e.message, 'error'); }
  finally{ b.disabled = false; }
}

async function loadDashboard(){
  var token = localStorage.getItem('revive_portal_token');
  if(!token){ showAuthForm('code'); return; }
  try{
    var r = await fetch(API_BASE + '/me/portal', { headers:{ 'Authorization':'Bearer ' + token } });
    if(r.status === 401){ portalLogout(); return; }
    var d = await r.json();
    if(!r.ok) throw new Error(d.detail || 'Could not load your loans.');
    P2.data = d;
    if(!d.loans || !d.loans.length){
      portalLogout();
      showAuthForm('code');
      p2Msg("We couldn't find an open or funded loan for this email. Call us at 949-735-0829.", 'error');
      return;
    }
    var keep = P2.sel && d.loans.some(function(l){ return l.loan_number === P2.sel; });
    if(!keep){ P2.sel = d.loans[0].loan_number; }
    p2Render();
  }catch(e){
    document.getElementById('auth-wrap').style.display = 'block';
    document.getElementById('shell').classList.remove('active');
    showAuthForm('code');
    p2Msg(e.message, 'error');
  }
}
function p2Loan(){ var d = P2.data || {loans:[]}; return d.loans.filter(function(l){ return l.loan_number === P2.sel; })[0] || d.loans[0]; }
function p2Select(n){ P2.sel = n; p2Render(); try{ window.scrollTo({top:0, behavior:'smooth'}); }catch(e){} }

function p2Render(){
  var d = P2.data, L = p2Loan(); if(!L) return;
  // reuse the existing screen for stage road, metrics, officer, details, activity
  renderDashboard({
    borrower_name: d.name, loan_number: L.loan_number, property_address: L.property_address,
    loan_type: L.loan_type, loan_amount: L.loan_amount, rate: L.rate, stage: L.stage,
    est_closing_date: L.est_closing_date, date_submitted: null, rate_lock_expires: null, ltv: null,
    conditions: [], activity: (L.activity || []).map(function(a){ return {text:a.text, created_at:a.at}; })
  });
  document.querySelector('#shell .greeting p').textContent = L.funded ? 'This loan has funded. Thank you for choosing Revive Capital.' : "Here's where your loan stands right now.";
  // loan switcher (only when there is more than one)
  var box = document.getElementById('p2-loans');
  if(d.loans.length > 1){
    var act = d.loans.filter(function(l){ return !l.funded; }), past = d.loans.filter(function(l){ return l.funded; });
    function card(l){
      var meta = [l.loan_type, l.loan_amount ? money(l.loan_amount) : ''].filter(Boolean).join(' · ');
      return '<button class="p2-loan' + (l.loan_number === L.loan_number ? ' on' : '') + '" onclick="p2Select(\'' + esc(l.loan_number) + '\')">' +
        '<div class="a">' + esc(l.property_address || l.loan_number) + '</div><div class="m">' + esc(meta || l.loan_number) + '</div>' +
        '<span class="st' + (l.funded ? ' f' : '') + '">' + esc(l.funded ? 'Funded' : (l.stage || 'In progress')) + (l.funded || !l.remaining ? '' : ' · ' + l.remaining + ' needed') + '</span></button>';
    }
    box.innerHTML = (act.length ? '<span class="p2-sec">In progress</span>' + act.map(card).join('') : '') +
                    (past.length ? '<span class="p2-sec">Past loans</span>' + past.map(card).join('') : '');
    box.style.display = 'flex';
  } else { box.style.display = 'none'; box.innerHTML = ''; }
  // promotions
  var pb = document.getElementById('p2-promos'), pr = d.promotions || [];
  pb.innerHTML = pr.map(function(p){
    var ok = p.cta_url && /^(https:\/\/|tel:|mailto:)/.test(p.cta_url);
    return '<div class="p2-promo"><div class="t">' + esc(p.title) + '</div>' + (p.body ? '<div class="b">' + esc(p.body) + '</div>' : '') +
      (ok ? '<a href="' + esc(p.cta_url) + '" target="_blank" rel="noopener">' + esc(p.cta_label || 'Learn more') + '</a>' : '') + '</div>';
  }).join('');
  pb.style.display = pr.length ? 'grid' : 'none';
  p2Conds(L);
  var dp = document.getElementById('docs-panel'); if(dp){ dp.style.display = ''; loadDocs(); }
}

function p2Conds(L){
  var cs = L.conditions || [];
  var need = cs.filter(function(c){ return c.status === 'needed'; }),
      rec  = cs.filter(function(c){ return c.status === 'received'; }),
      clr  = cs.filter(function(c){ return c.status === 'cleared'; });
  var tag = document.getElementById('cond-open-tag');
  tag.textContent = need.length ? (need.length + ' needed from you') : (rec.length ? 'Being reviewed' : 'Nothing needed from you');
  tag.className = 'tag' + (need.length ? '' : ' ok');
  tag.style.display = cs.length ? 'inline-flex' : 'none';
  document.querySelector('#cond-list').previousElementSibling.querySelector('h3').textContent = L.funded ? 'Conditions' : 'Your checklist';
  function row(c, cls, extra, detail, btn){
    return '<div class="cond-item ' + cls + '"><div class="cond-box"></div><div class="cond-txt"><div class="t">' + esc(c.title) + (extra || '') + '</div>' +
      (detail ? '<div class="d">' + esc(detail) + '</div>' : '') + '</div>' + (btn || '') + '</div>';
  }
  var canUp = !L.funded && !!localStorage.getItem('revive_portal_token') && !localStorage.getItem('revive_admin_token');
  function upBtn(c, label){ return canUp ? '<button class="p2-up" onclick="p2PickFor(\'' + esc(c.id) + '\')">' + label + '</button>' : ''; }
  var h = '';
  if(cs.length){
    var pctDone = Math.round(100 * clr.length / cs.length);
    h += '<div class="p2-ptxt"><b>' + clr.length + ' of ' + cs.length + '</b> cleared' + (rec.length ? ' · ' + rec.length + ' being reviewed' : '') + '</div><div class="p2-progress"><i style="width:' + pctDone + '%"></i></div>';
  }
  if(need.length) h += '<div class="cond-group-h">Needed from you (' + need.length + ')</div>' + need.map(function(c){ return row(c, '', '', c.detail, upBtn(c, 'Upload')); }).join('');
  if(rec.length)  h += '<div class="cond-group-h">Received — your processor is reviewing (' + rec.length + ')</div>' + rec.map(function(c){ return row(c, 'received', '<span class="p2-rtag">Received</span>', 'Received ' + fmtDate(c.received_at) + '. We\'ll check it off once it\'s approved.', upBtn(c, 'Send another')); }).join('');
  if(clr.length)  h += '<div class="cond-group-h">Cleared (' + clr.length + ')</div>' + clr.map(function(c){ return row(c, 'done', '', '', ''); }).join('');
  document.getElementById('cond-list').innerHTML = cs.length ? h : '<div class="empty-note">No conditions yet. Your loan officer will add them here as they come up.</div>';
}

function p2PickFor(cid){
  P2.pendingCond = cid;
  var f = document.getElementById('p2-cond-file');
  if(!f){
    f = document.createElement('input'); f.type = 'file'; f.id = 'p2-cond-file'; f.style.display = 'none';
    f.accept = '.pdf,.jpg,.jpeg,.png,.heic,.doc,.docx,.xls,.xlsx';
    f.addEventListener('change', function(){ var file = f.files && f.files[0]; f.value = ''; if(file) p2Upload(file, P2.pendingCond, null); });
    document.body.appendChild(f);
  }
  f.click();
}

var DOC_MAX_BYTES = 15 * 1024 * 1024;
async function p2Upload(file, condId, docType){
  var token = localStorage.getItem('revive_portal_token'), L = p2Loan();
  if(!token || !L){ portalLogout(); return false; }
  if(file.size > DOC_MAX_BYTES){ docMsg('That file is over 15 MB. Please upload a smaller file.', 'warn'); alertCond('That file is over 15 MB.'); return false; }
  docMsg('Uploading ' + file.name + '…', '');
  try{
    var fd = new FormData(); fd.append('file', file);
    if(condId) fd.append('condition_id', condId);
    if(docType) fd.append('doc_type', docType);
    var r = await fetch(API_BASE + '/me/loans/' + encodeURIComponent(L.loan_number) + '/documents', { method:'POST', headers:{ 'Authorization':'Bearer ' + token }, body: fd });
    if(r.status === 401){ portalLogout(); return false; }
    var d = await r.json().catch(function(){ return {}; });
    if(!r.ok) throw new Error(d.detail || 'Upload failed. Please try again.');
    docMsg('✓ Uploaded ' + file.name + (condId ? '. Marked as received.' : ''), 'ok');
    await loadDashboard();
    return true;
  }catch(e){ docMsg(e.message, 'warn'); alertCond(e.message); return false; }
}
function alertCond(t){ var el = document.getElementById('cond-list'); if(!el) return; var n = document.createElement('div'); n.className = 'doc-msg warn'; n.textContent = t; el.insertBefore(n, el.firstChild); setTimeout(function(){ if(n.parentNode) n.parentNode.removeChild(n); }, 6000); }

async function loadDocs(){
  var token = localStorage.getItem('revive_portal_token'), wrap = document.getElementById('docs-list'), L = p2Loan();
  if(!token || !wrap || !L) return;
  try{
    var r = await fetch(API_BASE + '/me/loans/' + encodeURIComponent(L.loan_number) + '/documents', { headers:{ 'Authorization':'Bearer ' + token } });
    if(r.status === 401){ portalLogout(); return; }
    var docs = await r.json(); if(!Array.isArray(docs)) docs = [];
    var tag = document.getElementById('docs-count-tag');
    if(docs.length){ tag.style.display = 'inline-flex'; tag.textContent = docs.length + (docs.length === 1 ? ' file' : ' files'); } else { tag.style.display = 'none'; }
    wrap.innerHTML = docs.length ? docs.map(function(x){
      var meta = [x.doc_type, 'You', fmtDate(x.created_at)].filter(Boolean).join(' • ');
      return '<div class="doc-item"><div class="doc-ic">📄</div><div class="doc-info"><div class="doc-name">' + esc(x.filename) + '</div><div class="doc-meta">' + esc(meta) + '</div></div></div>';
    }).join('') : '<div class="empty-note">No documents uploaded yet.</div>';
  }catch(e){ wrap.innerHTML = '<div class="empty-note">Could not load your documents right now.</div>'; }
}
async function uploadDoc(){
  var fi = document.getElementById('doc-file'), file = fi.files && fi.files[0], dt = document.getElementById('doc-type').value;
  if(!file){ docMsg('Choose a file to upload.', 'warn'); return; }
  var b = document.getElementById('doc-up-btn'); b.disabled = true;
  try{ if(await p2Upload(file, null, dt)){ fi.value = ''; document.getElementById('doc-type').value = ''; } }
  finally{ b.disabled = false; }
}

function applyInviteParam(){
  var e = location.search.match(/[?&]e=([^&]+)/), inv = location.search.match(/[?&]invite=([^&]+)/);
  if(!e && !inv) return false;
  document.getElementById('auth-wrap').style.display = 'block';
  document.getElementById('shell').classList.remove('active');
  showAuthForm('code');
  if(e){ var f = document.getElementById('code-email'); if(f) f.value = decodeURIComponent(e[1].replace(/\+/g, ' ')).trim(); }
  setTimeout(function(){ var f = document.getElementById('code-email'); if(f && !f.value) f.focus(); }, 50);
  return true;
}
'''
rep('''// On load, resume whichever session has a stored token''', P2_JS + '''
// On load, resume whichever session has a stored token''')

# boot: with no token, show the code form (old code called loadDashboard, which just returned)
rep('''} else {
  loadDashboard();
}
</script>''', '''} else {
  showAuthForm('code');
}
</script>''')

# ---------- 5. admin invite text: no account to create any more
rep("""    'When the page opens, choose "First time here", confirm your loan number (' + loannum + ') and the email address on file with your loan officer, then create a password.\\n\\n' +""",
    """    'When the page opens, enter the email address this message was sent to and tap "Email me a sign-in code". There is no password to remember, and you will see every loan you have with us.\\n\\n' +""")

open(out, "w", encoding="utf-8").write(s)
print("ok", len(s))
