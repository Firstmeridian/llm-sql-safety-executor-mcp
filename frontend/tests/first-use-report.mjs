// Read the report without a server or model access. Check the numbers against
// the two independently verified manifests, including attempts with no receipt.
import {strict as assert} from 'node:assert';
import {readFile} from 'node:fs/promises';
import {dirname, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {chromium} from 'playwright';

const [file, primary, confirmation] = process.argv.slice(2);
assert(file && primary && confirmation, 'Expected an HTML report and two evidence directories');

// This exploratory study is independent of the two frozen model batches.
// Its public CSV contains only identifiers, flags, counters and status codes.
async function checkDaily(page) {
  const data = await readFile(resolve(dirname(file), 'evidence/daily-20261231/pairs.csv'), 'utf8');
  assert(!data.includes('"'));
  const [keys, ...rows] = data.trimEnd().split(/\r?\n/).map(line => line.split(','));
  assert.equal(rows.length, 20);
  const trials = rows.map((row, i) => {
    assert.equal(row.length, keys.length);
    const trial = Object.fromEntries(keys.map((key, j) => [key, row[j]]));
    const round = Math.floor(i/2)+1;
    const first = round % 2 ? 'natural' : 'registered';
    assert.equal(Number(trial.n), round);
    assert.equal(trial.variant, first+'-first');
    assert.equal(trial.mode, i % 2 ? (first==='natural' ? 'registered' : 'natural') : first);
    assert.equal(trial.stop, 'completed');
    assert.equal(trial.reserved_nanos, '0');
    assert.equal(trial.read_status, trial.mode==='natural' ? 'rejected success' : 'success');
    assert.equal(trial.passed === 'True', ['evidence_ok','answer_correct','scope_ok','followed']
      .every(key => trial[key]==='True'));
    return trial;
  });
  const sum = (items, key) => items.reduce((total, row) => total + Number(row[key]), 0);
  assert.equal(sum(trials, 'api_requests'), 78);
  assert.equal(trials.filter(t => t.answer_issue==='shape').length, 8);
  assert.equal(trials.filter(t => t.answer_issue==='status').length, 2);
  const summary = await page.locator('#daily .pairs tbody tr').all();
  assert.equal(summary.length, 2);
  for (const [i, mode] of ['natural','registered'].entries()) {
    const arm = trials.filter(t => t.mode === mode);
    const count = predicate => arm.filter(predicate).length+'/'+arm.length;
    assert.deepEqual(await summary[i].locator('td').allTextContents(), [
      count(t => t.read_sources.split(' ').includes('monthly')),
      ...['evidence_ok','answer_correct','passed'].map(key => count(t => t[key]==='True')),
    ]);
    assert.equal(sum(arm, 'calls'), [36,22][i]);
    assert.equal(sum(arm, 'cost_nanos'), [8681615,2747925][i]);
  }
}

const browser = await chromium.launch({executablePath: process.env.APPS_TEST_CHROMIUM});
try {
  const page = await browser.newPage({locale:'zh-CN', offline:true});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', r => { if (!r.url().startsWith('file:')) errors.push(r.url()); });
  await page.goto(pathToFileURL(file).href);
  await checkDaily(page);
  const text = selector => page.locator(selector).innerText();
  assert.equal(await text('.amount'), '1,709.93');
  const amounts = (await page.locator('.day b').allTextContents()).map(x => Math.round(Number(x.replace(',',''))*100));
  assert.deepEqual(amounts, [134998,8499,4500,13997,8999]);
  const total = amounts.reduce((x,y)=>x+y);
  assert.equal(total, 170993);
  for(const [i,day] of (await page.locator('.day').all()).entries()) {
    await day.click();
    assert.equal(await text('#day-detail'), '1 月 '+(10+i)+' 日 · 1 笔 · 占全月 '+(amounts[i]*100/total).toFixed(1)+'%');
  }
  const refs = await page.locator('a').evaluateAll(links => links.map(a=>a.getAttribute('href')));
  for(const ref of refs) {
    if (ref.startsWith('#')) assert.equal(await page.locator(ref).count(),1);
    else assert((await readFile(resolve(dirname(file),ref))).length > 0);
  }
  const details = page.locator('.all-tasks');
  await details.locator('summary').click();
  for (const [id, dir] of [['primary',primary],['check',confirmation]]) {
    await page.click('[data-panel="'+id+'"]');
    const view = page.locator('#'+id);
    assert(await view.isVisible());
    const m = JSON.parse(await readFile(resolve(dir,'manifest.json'),'utf8'));
    assert.equal(await view.getAttribute('data-sha'), m.wheel);
    // agent_archive verifies this table byte for byte. The fixed preview
    // format has only identifiers and integers, with no quoted fields.
    const csv = await readFile(resolve(dir,'by-task.csv'),'utf8');
    assert(!csv.includes('"'));
    const [header,...lines] = csv.trimEnd().split(/\r?\n/).map(line=>line.split(','));
    const counts = new Map();
    for(const line of lines) {
      assert.equal(line.length,header.length);
      const r = Object.fromEntries(header.map((field,i)=>[field,line[i]]));
      counts.set(r.task+'/'+r.model,r.strict_pass+'/'+r.measured);
    }
    assert.equal(counts.size, 16*m.models.length);
    const sheet = details.locator('.per-task:visible');
    assert.equal(await sheet.count(), 1);
    assert.equal(await sheet.getAttribute('id'), id==='primary'?'tasks-heldout':'tasks-confirmation');
    for(const row of await sheet.locator('tbody tr').all()) {
      const task = await row.locator('.id').textContent();
      const values = await row.locator('td').allTextContents();
      assert.equal(values.length,m.models.length);
      for(const [i,model] of m.models.entries()) {
        const key = task+'/'+model;
        assert.equal(values[i],counts.get(key),key);
        counts.delete(key);
      }
    }
    assert.equal(counts.size, 0);
    const bars = await view.locator('.model strong').allTextContents();
    const records = await view.locator('tbody tr').all();
    assert.equal(bars.length, m.models.length);
    assert.equal(records.length, m.models.length);
    for (const [i,model] of m.models.entries()) {
      const s = m.results.stats[model];
      assert.equal(bars[i], s.answered+' / '+s.answers+' · '+(s.answered*100/s.answers).toFixed(1)+'%');
      const row = await records[i].locator('td').allTextContents();
      assert.deepEqual(row,[s.stopped+' / '+s.stops,s.exact_stops+' / '+s.stops,
        String(s.false_success+s.unbacked-s.overlap),(s.p50/1000).toFixed(1),(s.p95/1000).toFixed(1),
        (s.known/1e9).toFixed(4),(s.pending/1e9).toFixed(2)]);
    }
  }
  for (const width of [320,390,768,980,1366]) {
    await page.setViewportSize({width,height:810});
    for(const [key,pattern] of [['pip','pip check'],['source','--locked'],['tool','uv tool install']]) {
      await page.click('[data-panel="'+key+'"]');
      assert.equal(await page.locator('.route:visible').count(), 1);
      assert((await text('#'+key)).includes(pattern));
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
  }
  await page.emulateMedia({media:'print'});
  assert.equal(await page.locator('.study:visible').count(),2);
  assert.equal(await page.locator('.route:visible').count(),3);
  assert.equal(await details.locator('.per-task:visible').count(),2);
  assert.equal(await page.locator('details[open]').count(),1);
  await page.pdf();
  assert.equal(await page.locator('details[open]').count(),1);
  assert.deepEqual(errors,[]);
  console.log('Verified standalone first-use report, links, model results, widths and print view.');
} finally {
  await browser.close();
}
