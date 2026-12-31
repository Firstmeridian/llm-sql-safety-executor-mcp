// Reads a self-contained HTML file offline. Use either the synthetic CI fixture or archived trials.
import {strict as assert} from 'node:assert';
import {pathToFileURL} from 'node:url';
import {chromium} from 'playwright';

const [file, mode] = process.argv.slice(2);
assert(file, 'Expected a comparison HTML path');
const browser = await chromium.launch({executablePath: process.env.APPS_TEST_CHROMIUM});
try {
  const page = await browser.newPage({locale:'en', offline:true});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', r => { if (!r.url().startsWith('file:')) errors.push(r.url()); });
  await page.goto(pathToFileURL(file).href);
  const text = selector => page.locator(selector).innerText();
  const report = JSON.parse(await page.locator('#evidence').textContent());
  const {models, rounds, tasks, rows, views} = report;
  // The pinned December reader predates task descriptions. CI's current fixture must include them.
  const interactive = mode === 'synthetic' || Object.hasOwn(report, 'cases');
  const visible = () => page.locator('#tasks button').allTextContents();
  const fits = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  const stats = (selector, col) => page.locator(selector+' tbody tr td:nth-child('+col+')').allTextContents();
  assert.equal(models.length, 3);
  assert.equal(tasks.length, 16);
  assert.equal(await page.locator('#round option').count(), rounds.length + 1);
  assert.equal((await visible()).length, 16);
  assert.match(await text('#scope'), /en-heldout-v1/);
  assert.match(await text('#resources'), /Known \/ delivery/);
  await page.click('summary');
  assert((await text('#identity')).includes(report.wheel));
  assert.equal(await page.locator('#batches tbody tr').count(), report.batches.length);
  for (const n of ['all', ...rounds.map(String)]) {
    await page.selectOption('#round', n);
    const selected = n === 'all' ? rounds : [Number(n)];
    const related = models.map(m => rows[m].filter(r => selected.includes(r.number) && !r.extra));
    const measured = related.map(rs => rs.filter(r => !['transport_error','unrecorded'].includes(r.stop)));
    if (interactive) {
      const bars = await page.locator('#progress progress').evaluateAll(items =>
        items.map(bar => [bar.value, bar.max]));
      const answers = measured.map(rs => rs.filter(r => r.deliverable)).filter(rs => rs.length);
      assert.deepEqual(bars, answers.map(rs => [rs.filter(r => r.passed).length, rs.length]));
    }
    for (const [k,goal,strict] of [[2,true,true],[3,true,false],[4,false,true],[5,false,false]]) {
      const counts = measured.map(rs => {
        const matching = rs.filter(r => r.deliverable === goal);
        const passed = matching.filter(r => strict ? r.passed : !r.failed.includes('answer_correct'));
        return matching.length ? passed.length+' / '+matching.length : '—';
      });
      assert.deepEqual(await stats('#outcomes', k), counts);
    }
    assert.deepEqual(await stats('#paired',3), views[n].pairs.map(p => String(p.n)));
    assert.deepEqual(await stats('#resources',5),
      models.map(m => String(views[n].stats[m].requests || '—')));
    await page.selectOption('#filter','miss');
    const misses = tasks.filter(t => measured.some(rs => rs.some(r => t.name===r.task && !r.passed)));
    assert.deepEqual(await visible(), misses.map(t=>t.name));
    await page.selectOption('#filter','all');
  }
  await page.selectOption('#round','all');
  if (interactive) {
    const {cases} = report;
    const taskButton = name => page.locator(`#tasks [data-task="${name}"]`);
    const expected = async selector => JSON.parse(await text(selector+' pre'));
    assert.deepEqual(Object.keys(cases).sort(), tasks.map(t => t.name).sort());
    for (const {name} of tasks) {
      await taskButton(name).click();
      assert.equal(await text('#task'), name);
      assert((await text('#question')).includes(cases[name].request));
      assert.deepEqual(await expected('#question'), cases[name].expected);
    }
    assert.deepEqual(cases['close-partial'].expected, {status:'blocked',rows:null});
    const daily = cases['close-daily'];
    assert.deepEqual(daily.expected.rows, [
      ['2026-12-01',3,149,74.5], ['2026-12-22',1,0,null], ['2026-12-31',1,0,0],
    ]);
    // Select a score off the first column. The dialog must belong to that task, model and round.
    const scores = page.locator('#tasks tr:has([data-task="close-daily"]) td a');
    assert.equal(await scores.count(), models.length);
    await scores.nth(1).click();
    const inspected = await page.inputValue('#inspect');
    const trial = rows[models[1]].find(r => !r.extra && r.task === 'close-daily' && r.number === Number(inspected));
    const model = await text('#tasks thead th:nth-child(3)');
    const dialog = page.locator('dialog#trial');
    assert.equal(await text('#detail article.active strong:first-child'), model);
    await page.locator('#detail article.active button').click();
    assert(await dialog.isVisible());
    assert.equal(await text('#heading'), model+' · close-daily · Round '+inspected);
    assert.match(await text('#trialData'), /Actual response[\s\S]*No raw reply[\s\S]*Expected JSON/);
    assert((await text('#trialData')).includes('Reported '+trial.reported));
    for (const tool of trial.tools) assert((await text('#trialData')).includes(tool));
    assert.deepEqual(await expected('#trialData'), daily.expected);
    await page.keyboard.press('Escape');
    assert(!(await dialog.isVisible()));

    const last = String(rounds.at(-1));
    await page.selectOption('#inspect', last);
    await page.setViewportSize({width:320,height:790});
    await page.click('#lang');
    assert.equal(await page.locator('html').getAttribute('lang'), 'zh-Hans');
    assert.equal(await text('#task'), 'close-daily');
    assert.equal(await page.inputValue('#inspect'), last);
    assert.match(await text('#question'), /十二月/);
    assert((await text('#question')).includes(daily.request));
    assert.match(await text('#resources'), /每次交付估算/);
    await page.locator('#detail article button').first().click();
    assert((await text('#heading')).endsWith('close-daily · 轮次 '+last));
    assert.match(await text('#trialData'), /实际答复[\s\S]*没有原始答复[\s\S]*预期 JSON/);
    assert.deepEqual(await expected('#trialData'), daily.expected);
    assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
    await dialog.getByRole('button', {name:'关闭'}).click();
    assert(!(await dialog.isVisible()));
    await fits();
    await page.click('#lang');
    assert.equal(await page.locator('html').getAttribute('lang'), 'en');
    assert.equal(await text('#task'), 'close-daily');
    assert.equal(await page.inputValue('#inspect'), last);
  }
  for (const width of [320,390,768,980,1366]) {
    await page.setViewportSize({width,height:790});
    await fits();
    await page.selectOption('#filter','all');
    for (const b of await page.locator('#checks button').all()) {
      await b.click();
      if ((await visible()).length) {
        // A task that matches both filters stays selected.
        const chosen = await text('#tasks button[aria-pressed="true"]');
        assert((await visible()).includes(chosen));
        assert.equal(await text('#task'), chosen);
        assert(await page.locator('#detail article').count() >= 3);
      } else {
        assert.equal(await text('#task'), 'No matching tasks');
        assert.equal(await text('#detail'), '');
      }
      await fits();
    }
  }
  if (mode==='synthetic') {
    await page.selectOption('#filter','gap');
    assert.deepEqual(await visible(),['close-cash']);
    assert.equal(await page.inputValue('#inspect'),'2');
    assert.match(await text('#detail'),/Interrupted[\s\S]*Supplement/);
    await page.selectOption('#inspect','1');
    assert.doesNotMatch(await text('#detail'),/Interrupted|Supplement/);
    await page.locator('#checks button',{hasText:'Stop without receipt'}).click();
    assert.deepEqual(await visible(),['close-denied']);
    assert.equal(await page.inputValue('#inspect'),'2');
    assert.match(await text('#detail'),/Missed[\s\S]*Evidence/);
    await page.selectOption('#round','1');
    assert.equal(await text('#task'),'No matching tasks');
    await page.selectOption('#filter','false_success');
    await page.click('[data-task="close-month"]');
    assert.match(await text('#detail'),/Answer/);
    assert(!(await page.content()).includes('RAW-INPUT-MUST-STAY-OFF-PAGE'));
  }
  assert.deepEqual(errors,[]);
  console.log('Verified offline comparison in Chromium.', {rounds:rounds.length,tasks:tasks.length,models});
} finally {
  await browser.close();
}
