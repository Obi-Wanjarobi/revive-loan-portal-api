// Client Portal 2.0 end-to-end: real page + real API (local SQLite) + real Chromium.
import { createRequire } from 'module'; const { chromium } = createRequire('/home/claude/.npm-global/lib/node_modules/')('playwright');
import fs from 'fs';

const SITE = 'http://127.0.0.1:8772/site.html';
const OUT = process.argv[2] || '/var/tmp';
const R = []; const ok = (n, c, x = '') => { R.push([n, !!c]); console.log((c ? 'PASS ' : 'FAIL ') + n + (x ? ' — ' + x : '')); };
const lastCode = (email) => {
  const lines = fs.existsSync('/var/tmp/p2codes.jsonl') ? fs.readFileSync('/var/tmp/p2codes.jsonl', 'utf8').trim().split('\n') : [];
  for (let i = lines.length - 1; i >= 0; i--) { try { const j = JSON.parse(lines[i]); if (j.email === email) return j.code; } catch {} }
  return null;
};
const waitCode = async (email, before) => { for (let i = 0; i < 50; i++) { const c = lastCode(email); if (c && c !== before) return c; await new Promise(r => setTimeout(r, 100)); } return null; };

const b = await chromium.launch();
for (const [label, vp] of [['desktop', { width: 1366, height: 900 }], ['phone', { width: 390, height: 844 }]]) {
  if (label === 'phone') await new Promise(r => setTimeout(r, 31000)); // server allows 1 code per email per 30 s
  const ctx = await b.newContext({ viewport: vp, deviceScaleFactor: 2 });
  const p = await ctx.newPage(); const errs = [];
  p.on('pageerror', e => errs.push(String(e)));
  await p.goto(SITE, { waitUntil: 'load' });
  await p.waitForTimeout(600);
  ok(`${label}: code form is the default`, await p.isVisible('#code-email') && await p.isVisible('#tab-code.active'));
  ok(`${label}: "First time here" hidden`, !(await p.isVisible('#tab-register')));
  ok(`${label}: password + admin tabs still there`, await p.isVisible('#tab-login') && await p.isVisible('#tab-admin'));
  await p.screenshot({ path: `${OUT}/p2-${label}-1-signin.png` });

  // bad email format
  await p.fill('#code-email', 'nope'); await p.click('#code-send-btn');
  ok(`${label}: bad email caught on page`, /Enter the email/.test(await p.textContent('#code-msg')));
  const before = lastCode('dana@example.org');
  await p.fill('#code-email', 'Dana@Example.org'); await p.click('#code-send-btn');
  await p.waitForSelector('#code-step2', { state: 'visible' });
  const code = await waitCode('dana@example.org', before);
  ok(`${label}: code emailed (captured)`, !!code);
  await p.fill('#code-code', '000001' === code ? '000002' : '000001'); await p.click('#code-verify-btn');
  await p.waitForTimeout(400);
  ok(`${label}: wrong code refused`, /didn't work|expired/.test(await p.textContent('#code-msg')));
  await p.fill('#code-code', code); await p.click('#code-verify-btn');
  await p.waitForSelector('#shell.active', { timeout: 8000 });
  await p.waitForTimeout(500);
  const cards = await p.$$eval('.p2-loan', els => els.map(e => e.textContent));
  ok(`${label}: sees both own loans, not the other person's`, cards.length === 2 && !cards.join(' ').includes('Elsewhere'), JSON.stringify(cards));
  ok(`${label}: active loan first`, /Harbor View/.test(cards[0] || '') && /Funded/.test(cards[1] || ''));
  ok(`${label}: promotion shown`, /Refi check-up/.test(await p.textContent('#p2-promos')));
  ok(`${label}: stage road at Conditions`, (await p.textContent('#stage-name')) === 'Conditions' && (await p.$$('.road-step.done')).length === 3);
  const [nN, nC] = label === 'desktop' ? [3, 2] : [2, 3];   // phone runs after the desktop upload + processor clear
  ok(`${label}: ${nN} needed, ${nC} cleared`, new RegExp(nN + ' needed from you').test(await p.textContent('#cond-open-tag')) && new RegExp(nC + ' of 5').test(await p.textContent('#cond-list')));
  await p.screenshot({ path: `${OUT}/p2-${label}-2-dashboard.png`, fullPage: true });

  if (label === 'desktop') {
    // upload against "Mortgage statement"
    const tmp = '/var/tmp/stmt.pdf'; fs.writeFileSync(tmp, '%PDF-1.4\n% test statement\n');
    const [chooser] = await Promise.all([p.waitForEvent('filechooser'), p.click('.cond-item:has-text("Mortgage statement") .p2-up')]);
    await chooser.setFiles(tmp);
    await p.waitForFunction(() => /Received/.test(document.getElementById('cond-list').textContent), null, { timeout: 8000 });
    ok('upload → item moves to Received', await p.isVisible('.cond-item.received:has-text("Mortgage statement")'));
    ok('still 2 cleared (upload never clears)', /2 of 5/.test(await p.textContent('#cond-list')) && /2 needed/.test(await p.textContent('#cond-open-tag')));
    ok('upload listed under Your documents', /Mortgage statement - stmt\.pdf/.test(await p.textContent('#docs-list')));
    const internal = await (await fetch('http://127.0.0.1:8771/internal/loans/R000801/documents', { headers: { 'x-internal-key': 'e2e-key' } })).json();
    ok('Pulse sees the file (portal → Pulse Drive pull list)', internal.some(d => d.filename === 'Mortgage statement - stmt.pdf' && d.uploaded_by_role === 'borrower'));
    // processor clears it in Pulse → next load shows cleared
    await fetch('http://127.0.0.1:8771/internal/loans/R000801/conditions', { method: 'POST', headers: { 'x-internal-key': 'e2e-key', 'content-type': 'application/json' },
      body: JSON.stringify([{ title: 'Mortgage statement', done: true }, { title: 'Homeowners insurance declarations', done: false }, { title: '2 months bank statements', done: false }, { title: 'Pay stubs (30 days)', done: true }, { title: 'Photo ID', done: true }]) });
    await p.reload({ waitUntil: 'load' }); await p.waitForSelector('#shell.active'); await p.waitForTimeout(500);
    ok('after processor clears: 3 of 5 cleared, stays signed in on reload', /3 of 5/.test(await p.textContent('#cond-list')));
    await p.screenshot({ path: `${OUT}/p2-desktop-3-after-upload.png`, fullPage: true });
    // switch to past loan
    await p.click('.p2-loan:has-text("Old Oak")');
    await p.waitForTimeout(300);
    ok('past loan opens: Funded, no upload buttons', (await p.textContent('#stage-name')) === 'Funded' && (await p.$$('.p2-up')).length === 0);
    // sign out → code form
    await p.click('#signout-btn'); await p.waitForTimeout(200);
    ok('sign out returns to sign-in', await p.isVisible('#auth-wrap') && !(await p.isVisible('#shell.active')));
    // invite link
    await p.goto(SITE + '?invite=R000801', { waitUntil: 'load' }); await p.waitForTimeout(300);
    ok('old invite link lands on code form', await p.isVisible('#code-email') && await p.isVisible('#tab-code.active'));
    await p.goto(SITE + '?e=dana%40example.org', { waitUntil: 'load' }); await p.waitForTimeout(300);
    ok('?e= link prefills email', (await p.inputValue('#code-email')) === 'dana@example.org');
    // old password sign-in still works (account made through the old register door)
    await fetch('http://127.0.0.1:8771/auth/register', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ loan_number: 'R000801', email: 'dana@example.org', password: 'Old-Pass-123!' }) });
    await p.click('#tab-login'); await p.fill('#login-email', 'dana@example.org'); await p.fill('#login-password', 'Old-Pass-123!'); await p.click('#login-btn');
    await p.waitForSelector('#shell.active', { timeout: 8000 }); await p.waitForTimeout(400);
    ok('old password sign-in still works and sees both loans', (await p.$$('.p2-loan')).length === 2);
  } else {
    const sw = await p.evaluate(() => document.documentElement.scrollWidth);
    ok('phone: no sideways page scroll', sw <= 390, 'scrollWidth=' + sw);
  }
  ok(`${label}: no page errors`, errs.length === 0, errs.join(' | '));
  await ctx.close();
}
await b.close();
const fail = R.filter(r => !r[1]).length;
console.log(`\n${R.length - fail}/${R.length} passed`);
process.exit(fail ? 1 : 0);
