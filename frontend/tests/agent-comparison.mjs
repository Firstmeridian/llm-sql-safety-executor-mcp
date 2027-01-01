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
