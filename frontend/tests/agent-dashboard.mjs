// Offline review of the archived comparison and this checkout's control run.
// This file does not build or modify the shipped MCP Apps viewer.
import {strict as assert} from 'node:assert';
import {pathToFileURL} from 'node:url';
import {chromium} from 'playwright';

const [archive, control] = process.argv.slice(2);
assert(archive && control, 'Expected the archive and local control HTML paths');
const browser = await chromium.launch({executablePath: process.env.APPS_TEST_CHROMIUM});
try {
  const page = await browser.newPage({locale:'en',offline:true});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => { if (!r.url().startsWith('file:')) errors.push(r.url()); });
  await page.goto(pathToFileURL(archive).href);
  const text = selector => page.locator(selector).innerText();
  assert.match(await text('#metrics'),/312\/380[\s\S]*338\/380/);
  assert.match(await text('#pairs'),/375 complete pairs/);
  assert.match(await text('#cost'),/0\.115096[\s\S]*1\.050000/);
  const count = await page.evaluate(() => {
    let count = 0;
    for (const task of document.querySelectorAll('#list button')) {
      task.click();
      const round = document.querySelector('#round');
      for (const opt of round.options) {
        round.value = opt.value;
        round.dispatchEvent(new Event('change'));
        if (!document.querySelector('#traces .attempt strong')) throw Error('Missing trace');
        count++;
      }
    }
    return count;
  });
  assert.equal(count,385);
  await page.getByRole('button',{name:'Interruptions 5'}).click();
  assert.equal(await page.locator('#list button').count(),5);
  await page.locator('[data-id="label"]').click();
  assert.match(await text('#traces'),/Interrupted/);
  await page.selectOption('#round','11');
  assert.match(await text('#traces'),/Independent replacement/);
  await page.click('#lang');
  assert.match(await text('#traces'),/独立补测/);
  assert.equal(await page.inputValue('#round'),'11');
  await page.click('#lang');
  await page.getByRole('button',{name:'API · wording on G'}).click();
  assert.match(await text('#metrics'),/23\/42[\s\S]*42\/42/);
  assert.match(await text('#pairs'),/42 complete pairs/);
  await page.getByRole('button',{name:'Codex CLI · D'}).click();
  assert.match(await text('#metrics'),/107\/120/);
  await page.getByRole('button',{name:'Scripted · G'}).click();
  assert.match(await text('#note'),/No model ran/);
  for (const width of [320,390,768,900,1280]) {
    await page.setViewportSize({width,height:720});
    for (const tab of await page.locator('#views button').all()) {
      await tab.click();
      for (let lang=0; lang<2; lang++) {
        await page.click('#lang');
        assert(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
      }
    }
  }
  await page.goto(pathToFileURL(control).href);
  assert.match(await text('#meta'),/en-v1/);
  assert.match(await text('#note'),/No model ran/);
  assert.match(await text('#metrics'),/38\/38[\s\S]*34\/34[\s\S]*4\/4/);
  assert.equal(await page.locator('#views button').count(),1);
  assert.deepEqual(errors,[]);
  console.log('Offline report OK: 385 round selections, four views, two languages and one English control.');
} finally {
  await browser.close();
}
