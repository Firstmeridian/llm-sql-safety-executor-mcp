// Exercise the public, self-contained study from disk. No database, client or API credentials.
import {strict as assert} from 'node:assert';
import {pathToFileURL} from 'node:url';
import {chromium} from 'playwright';

const [file] = process.argv.slice(2);
assert(file, 'Expected the study index.html path');
const browser = await chromium.launch({executablePath:process.env.APPS_TEST_CHROMIUM});
try {
  const page = await browser.newPage({locale:'zh-CN', offline:true});
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', r => { if (!r.url().startsWith('file:')) errors.push(r.url()); });
  await page.goto(pathToFileURL(file).href);
  const text = selector => page.locator(selector).innerText();
  const compact = s => s.replace(/\s+/g, '');
  const {tasks, cli, api, wheel, old, terms} = JSON.parse(await page.locator('#data').textContent());
  const matrix = page.locator('#matrix tbody tr');
  const records = page.locator('#records button');
  const dialog = page.locator('dialog#detail');
  assert.equal(await text('h1'), '取到数据后，报表交付了吗？');
  assert.equal(await text('#sha'), wheel);
  assert.equal(await matrix.count(), 8);
  assert.equal(await page.locator('#task option').count(), 8);
  assert.deepEqual(tasks['mixed-A'].expected.rows, [
    ['2026-04-01',3,163,81.5], ['2026-04-09',1,0,null],
    ['2026-04-10',1,0,0], ['2026-04-30',1,-37,-37],
  ]);
  assert.deepEqual(tasks['empty-A'].expected, {status:'empty',rows:[]});
  assert.deepEqual(tasks['partial-T'].expected, {status:'blocked',rows:null});
  for (const [i,row] of (await matrix.all()).entries()) {
    await row.locator('th button').click();
    const task = await page.inputValue('#task');
    assert.equal(task, Object.keys(tasks)[i]);
    await page.click('#context summary');
    assert.equal(await page.locator('#context details p').textContent(), tasks[task].prompt);
    assert.deepEqual(JSON.parse(await text('#context pre')), tasks[task].expected);
  }
  // A populated score must narrow the trace to exactly the group behind it.
  const score = matrix.nth(Object.keys(tasks).indexOf('mixed-A')).locator('td button').first();
  await score.click();
  assert.notEqual(await page.inputValue('#runner'), 'all');
  const [passed,total] = compact(await score.innerText()).split('/').map(Number);
  assert.equal(await records.count(), total);
  assert.deepEqual(await score.locator('progress').evaluate(bar => [bar.value, bar.max]), [passed,total]);
  await records.first().click();
  assert((await text('#heading')).includes(await page.inputValue('#runner')));
  assert.match(await text('#body'), /首次读取/);
  await page.click('#close');
  await page.selectOption('#result','pass');
  assert.equal(await records.count(), passed);
  await page.selectOption('#result','all');
  await page.selectOption('#runner','control');
  await records.first().click();
  assert.match(await text('#body'), /无模型原答/);
  await page.click('#close');

  await page.selectOption('#runner','cli');
  await page.selectOption('#task','unavailable-F');
  await page.selectOption('#result','pass');
  assert.equal(await records.count(), 0);
  assert((await text('#records')).trim(), 'The empty filter should explain why there are no runs');
  await page.selectOption('#result','fail');
  assert.equal(await records.count(), 1);
  await page.click('#lang');
  assert.equal(await text('h1'), 'Did the agent deliver the report?');
  assert.deepEqual(await Promise.all(['task','runner','result'].map(id => page.inputValue('#'+id))),
    ['unavailable-F','cli','fail']);
  await page.selectOption('#result','all');
  for (const name of ['unavailable-F','partial-T','empty-A','mixed-A']) {
    await page.selectOption('#task',name);
    assert.equal(await records.count(), 1);
    await records.click();
    assert(await dialog.isVisible());
    const received = cli.find(r => r.task === name).output;
    assert.deepEqual(await dialog.locator('h3').allTextContents(), ['Expected','Recorded']);
    assert.deepEqual((await dialog.locator('pre').allTextContents()).map(s => JSON.parse(s)),
      [tasks[name].expected,received], name);
    await page.keyboard.press('Escape');
    assert(!(await dialog.isVisible()));
  }

  for (const [button,target,counts] of [
    ['#rep','repeat.html',['39/42']], ['#main','primary.html',['121/139','115/139','9/24','3/115']],
  ]) {
    await page.click(button);
    const flow = compact(await text('#flow'));
    for (const ratio of counts) assert(flow.includes(ratio), 'Missing '+ratio+' in '+target);
    assert(new URL(await page.getAttribute('#more','href'), page.url()).pathname.endsWith('/'+target));
  }
  assert.match(await text('#setup h2'), /116 seconds/);
  for (const [id,n] of [['daily',20],['client',10]]) {
    const buttons = page.locator('#'+id+' button');
    assert.equal(await buttons.count(), n);
    await buttons.last().click();
    assert(await dialog.isVisible());
    const recorded = await dialog.locator('pre').last().innerText();
    if (id === 'daily') assert.equal(recorded, 'Original answer unavailable');
    else {
      const name = await buttons.last().innerText();
      const sample = old.trials.find(r => r.name === name);
      assert.equal(recorded, sample.output);
    }
    await page.click('#close');
    assert(!(await dialog.isVisible()));
  }
  const dollars = key => '$'+(api.reduce((s,r) => s+r[key],0)/1e9).toFixed(6);
  const followup = '$'+(terms.pairs.reduce((s,p) => s+p.after.cost_nanos,0)/1e9).toFixed(6);
  const changes = page.locator('#contrastTable tbody tr');
  assert.equal(await changes.count(), 10);
  assert.equal(await page.locator('#wording b').first().innerText(),'2/9');
  assert.equal(await page.locator('#wording b').last().innerText(),'9/9');
  for(const k of [0,1]){
    await changes.first().locator('button').nth(k).click();
    const observed = JSON.parse(await dialog.locator('pre').last().innerText());
    assert.deepEqual(observed,k?terms.pairs[0].after.output:api[terms.pairs[0].before-1].output);
    await page.click('#close');
  }
  assert.equal(await text('#bill'),
    'API conditions and probes '+api.length+' · '+dollars('cost_nanos')+' known usage, '+dollars('reserved_nanos')+' reserved.'+
    ' Separate wording follow-up, 10 runs '+followup+'.');
  await page.selectOption('#runner','all');
  for (const width of [1366,768,390,320]) {
    await page.setViewportSize({width,height:740});
    for (const language of ['en','zh']) {
      assert((await page.locator('html').getAttribute('lang')).startsWith(language));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        'Horizontal overflow at '+width+'px in '+language);
      await records.first().click();
      assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
      await page.click('#close');
      await page.click('#lang');
    }
  }
  assert.deepEqual(errors, []);
  console.log('Verified offline study, task and score selection, trial answers, history and both languages.');
} finally {
  await browser.close();
}
