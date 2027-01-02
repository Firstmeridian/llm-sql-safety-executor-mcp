// From the repository root, run node frontend/tests/beta-report.mjs.
// This checks the public report offline. It makes no model calls or database connections.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import {chromium} from 'playwright';

const entry = new URL('../../docs/validation/v3.9/V3_9_0B1_ZH.html', import.meta.url);
const read = path => readFileSync(new URL(path, entry));
const html = read(entry).toString().replaceAll('\r\n', '\n');
for (const tag of ['style', 'script']) {
  const content = html.split('<' + tag + '>')[1].split('</' + tag + '>')[0];
  const hash = createHash('sha256').update(content).digest('base64');
  assert(html.includes(tag + "-src 'sha256-" + hash + "'"), 'Check the inline ' + tag + ' and CSP digest ' + hash);
}
assert.doesNotMatch(html, /https?:\/\/|<iframe|localStorage|sessionStorage|fetch\(|sendBeacon|local_archive|\/home\//i);

const archive = JSON.parse(gunzipSync(read('evidence/decision-20270102/batches.json.gz')));
const batch = archive.find(b => b.label === 'a1-api');
const {rows, meta} = batch;
assert.equal(meta.runner, 'api');
assert.equal(meta.server, '3.9.0a1');
const reader = read('reader/decisions.html').toString();
const study = JSON.parse(reader.split('<script type="application/json" id="data">')[1].split('</script>')[0]);
assert.deepEqual(study.batches.find(b => b.label === batch.label).rows, rows);
const lengths = Object.values(study.descriptions).map(({specific, neutral}) => {
  assert.equal(specific.length, neutral.length);
  return specific.length;
}).sort((a,b) => a-b);
assert.deepEqual(lengths, [264,280]);

const measured = rows.filter(r => !['transport_error','unrecorded'].includes(r.stop));
const main = r => ['choice','named'].includes(r.mode);
const complete = measured.filter(r => r.repeat <= 3);
const primary = complete.filter(main);
const wins = group => group.filter(r => r.passed).length;
const score = group => wins(group) + ' / ' + group.length;
assert.deepEqual([meta.schedule.length, rows.length, measured.length, complete.length, primary.length],
  [144,137,129,108,72]);
assert.equal(rows.filter(r => r.stop === 'transport_error').length, 7);
assert.equal(rows.filter(r => r.stop === 'unrecorded').length, 1);
assert.equal(score(measured.filter(main)), '75 / 85');
const missed = primary.filter(r => !r.passed);
assert(missed.every(r => r.mode === 'named' && r.reported === 'blocked'));
assert(missed.filter(r => r.first_read_correct).every(r => r.effort === 'medium'));
assert.equal(rows[23].first_read_correct && rows[23].reported === 'blocked', true);
const outcomes = [wins(primary), missed.filter(r => r.first_read_correct).length,
  missed.filter(r => !r.sources.length).length];
const controls = ['partial','mismatch','alternative'].map(mode => {
  assert.equal(score(complete.filter(r => r.mode === mode)), '12 / 12');
  return score(measured.filter(r => r.mode === mode));
});

const browser = await chromium.launch({executablePath: process.env.APPS_TEST_CHROMIUM});
try {
  const failures = [];
  async function open(locale, javaScriptEnabled = true) {
    const page = await browser.newPage({locale, offline:true, javaScriptEnabled});
    page.on('pageerror', e => failures.push(e.message));
    page.on('console', msg => { if (msg.type() === 'error') failures.push(msg.text()); });
    page.on('request', r => { if (r.url() !== entry.href) failures.push(r.url()); });
    await page.goto(entry.href);
    return page;
  }
  const page = await open('zh-TW');
  const text = selector => page.locator(selector).innerText();
  const list = selector => page.locator(selector).allTextContents();
  const files = new Set();
  async function checkLanguage(lang) {
    const en = lang === 'en';
    assert.equal(await page.locator('html').getAttribute('lang'), lang);
    assert.equal(await text('#lang'), en ? '中文' : 'English');
    assert.match(await page.title(), /3\.9\.0b1/);
    if (en) assert.doesNotMatch((await text('body')).replace('中文',''), /\p{Script=Han}/u);
    const start = await text('#start');
    assert.match(start, /llm_sql_safety_executor_mcp-3\.9\.0b1-py3-none-any\.whl/);
    assert.match(start, /sql-safety-executor doctor demo --dir my-demo/);
    assert.deepEqual(await list('#start dd'), ['5','1,709.93','0']);
    const host = JSON.parse(read('evidence/apps-20270102/manifest.json'));
    const review = JSON.parse(read('evidence/review-20270102/manifest.json'));
    assert.equal(await text('.hash'), review.preview.wheel);
    assert.notEqual(review.preview.wheel, host.after.wheel_sha256);
    assert.equal(review.preview.previous, review.commerce.wheel);
    assert.equal(review.denominator.wheel, host.after.wheel_sha256);
    const transition = JSON.parse(read('evidence/transition-20270102/manifest.json'));
    assert.equal(transition.wheel_sha256, review.preview.wheel);
    const ledger = await text('#integrated-ledger');
    assert(ledger.includes(transition.wheel_sha256.slice(0,8)));
    const {trials, api_unstarted: unstarted} = transition.commerce;
    assert.equal(unstarted.length, 7);
    assert.equal(trials.mysql.api.length, 1);
    assert.equal(trials.sqlite.api.length, 0);
    assert(trials.mysql.api[0].evidence && trials.mysql.api[0].stop === 'transport_error');
    assert.match(ledger, en ? /No final answer arrived.*Seven tasks never started/ : /没有收到最终答复.*七题未启动/);
    for (const [area, anchor] of [
      ['#identity','builds'], ['#workspace','maintenance-preview'], ['#checks','from-v22'],
    ]) {
      const target = 'V3_9_0B1_ZH.md#' + anchor;
      assert.equal(await page.locator(area + ' a[href="' + target + '"]').count(), 1, target);
    }
    const sessions = review.denominator.sessions;
    const correct = sessions.filter(s => s.correct);
    const direct = correct.filter(s => s.evidence === 'direct');
    const paired = sessions.filter((s, i) => !(i % 2) && s.correct && sessions[i + 1].correct);
    const summary = await text('#calendar-review .paired-observations');
    assert.deepEqual(summary.match(/\d+/g).map(Number),
      [sessions.length / 2, sessions.length, paired.length, correct.length, direct.length, 9, 12]);
    assert.equal(await text('.study-digest'), host.before.wheel_sha256);
    assert.notEqual(host.before.wheel_sha256, host.after.wheel_sha256);
    const observations = JSON.parse(read('evidence/observations-20270102/manifest.json'));
    assert.equal(observations.wheel_sha256, host.after.wheel_sha256);
    const dailyRows = [];
    for (const [name, arms] of [
      ['calendar', ['plain', 'hint']], ['clarity', ['hint', 'explicit']], ['observed', ['scoped']],
    ]) {
      for (const arm of arms) {
        const tasks = observations.studies[name].trials.filter(
          r => r.arm === arm && ['aug', 'sep', 'nov', 'dec'].includes(r.task));
        const ok = tasks.filter(r => r.issue === 'ok');
        const direct = ok.filter(r => ['first', 'again'].includes(r.receipt));
        dailyRows.push(ok.length + ' / ' + tasks.length, direct.length + ' / ' + tasks.length);
      }
    }
    assert.deepEqual(await list('#calendar-review tbody td'), dailyRows);
    assert.match(await text('#calendar-review'), en ? /77 Chinese-language/ : /77 次中文/);
    const clientChecks = await text('#checks');
    for (const value of [host.after.rows.join(' → '), ...host.install.new_agents.map(a => a.seconds_approx)])
      assert(clientChecks.includes(String(value)));
    assert.match(await text('.hero'), en ? /not been uploaded to PyPI/ : /尚未上传 PyPI/);
    assert.match(await text('#workspace'), en ? /cannot approve changes/ : /没有批准工具/);
    assert.match(await text('#workspace'), en ? /returns status 2/ : /退出码 2/);
    assert.match(await text('#checks'), /3,506.*4,282/s);
    assert.match(await text('#checks'), en ? /In 14 inventory tasks.*Twelve.*Three of four/ : /库存题 14 次.*12 次.*四次中，三次/);
    assert.deepEqual((await list('.ledger dd')).slice(0,2), ['4 / 4','4 / 4']);
    const bars = await page.locator('.reading').evaluateAll(lines => lines.map(line => {
      const bar = line.querySelector('progress');
      return [bar.max, bar.value, Number(line.querySelector('b').textContent)];
    }));
    assert.deepEqual(bars, [135.5,72.3,139.6,77.3].map(n => [150,n,n]));
    const study = await text('#research');
    assert.match(study, /3\.9\.0a1/);
    for (const s of ['264','280','35/36','29/36','36/36','28/36','144','137','129','75/85','12/12'])
      assert(study.includes(s), s);
    assert.deepEqual((await list('.outcomes dt')).map(Number), outcomes);
    assert.deepEqual(await list('.controls strong'), controls);
    const links = await page.locator('a').evaluateAll(as => as.map(a => a.getAttribute('href')));
    const guides = ['FIRST_USE','WORKSPACE','AGENT_BENCHMARK'].map(name =>
      '../../guides/' + name + (en ? '' : '_ZH') + '.md');
    assert.deepEqual(links.filter(href => !href.startsWith('#')).sort(), [...guides,
      'FIRST_RUN.html','V3_9_0B1_ZH.md','V3_9_0B1_ZH.md#maintenance-preview','V3_9_0B1_ZH.md#denominator-review',
      'V3_9_0B1_ZH.md#builds','V3_9_0B1_ZH.md#from-v22',
      'reader/decisions.html','reader/decisions-b1.html','reader/history.html','reader/pairs.html','reader/index.html'].sort());
    for (const href of links) {
      if (href.startsWith('#')) assert.equal(await page.locator(href).count(), 1);
      else files.add(href);
    }
  }
  async function checkMode(mode) {
    assert.equal(await page.locator('#modes [aria-pressed=true]').getAttribute('data-mode'), mode);
    assert.equal(await text('#rule'), await text('[data-mode="' + mode + '"]'));
    const group = primary.filter(r => mode === 'all' || r.mode === mode);
    assert.equal(await text('#selected'), score(group));
    for (const arm of ['short','neutral','specific','all']) {
      const subset = group.filter(r => arm === 'all' || r.arm === arm);
      const cells = ['low','medium','both'].map(level =>
        subset.filter(r => level === 'both' || r.effort === level));
      const selector = arm === 'all' ? 'tfoot' : '[data-arm="' + arm + '"]';
      assert.deepEqual(await list(selector + ' td'), cells.map(score));
      const bars = await page.locator(selector + ' progress').evaluateAll(nodes => nodes.map(b => [b.value,b.max]));
      assert.deepEqual(bars, arm === 'all' ? [] : cells.map(c => [wins(c), c.length]));
    }
  }
  async function layout(lang) {
    for (const width of [320,390,690,768,901,1024,1366]) {
      await page.setViewportSize({width, height:820});
      const overflow = await page.evaluate(() => {
        const errors = [];
        if (document.documentElement.scrollWidth > innerWidth) errors.push('body');
        for (const el of document.querySelectorAll('nav a, section, figure, button, summary, pre, td, th, .receipt, .pair')) {
          const rect = el.getBoundingClientRect();
          if (rect.left < -1 || rect.right > innerWidth+1 || el.scrollWidth > el.clientWidth+1)
            errors.push(el.id || el.className || el.tagName);
          if (el.matches('button, summary, nav a') && rect.height < 40) errors.push('small control');
        }
        return errors;
      });
      assert.deepEqual(overflow, [], lang + ' ' + width + 'px ' + overflow.join(', '));
    }
  }
  await page.click('#identity summary');
  await checkLanguage('zh-Hans');
  await checkMode('all');
  await layout('zh-Hans');
  await page.click('[data-mode="named"]');
  await checkMode('named');
  await page.click('#lang');
  assert(await page.isVisible('.hash'));
  await checkLanguage('en');
  await checkMode('named');
  await layout('en');
  await page.locator('[data-mode="choice"]').focus();
  await page.keyboard.press('Enter');
  await checkMode('choice');
  await page.click('#lang');
  await checkMode('choice');
  await page.click('[data-mode="all"]');
  await checkMode('all');
  const english = await open('en-US');
  assert.equal(await english.locator('html').getAttribute('lang'), 'en');
  const fallback = await open('zh-CN', false);
  assert(await fallback.isHidden('#modes'));
  assert.equal(await fallback.locator('#selected').innerText(), score(primary));
  assert.deepEqual(failures, []);
  for (const file of files) {
    const [filename, anchor] = file.split('#');
    const doc = read(filename);
    assert(doc.length, 'Empty document ' + filename);
    if (anchor) assert(doc.includes('id="' + anchor + '"'), 'Missing anchor ' + file);
  }
  console.log('Verified bilingual b1 report, links, 77 observations, 24 paired sessions and 72 primary a1 trials.');
} finally {
  await browser.close();
}
