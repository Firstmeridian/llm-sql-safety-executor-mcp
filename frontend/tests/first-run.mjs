/** Exercise the standalone observation sheet. These are simulated entries, never participant data. */
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chromium} from 'playwright';

const entry = new URL('../../docs/validation/v3.9/FIRST_RUN.html', import.meta.url);
const html = readFileSync(entry, 'utf8');
assert.doesNotMatch(html, /1,?709\.93|1,?349\.98|sample-monthly-sales|execute_query_skill|list_skills/);
assert.doesNotMatch(html, /localStorage|sessionStorage|indexedDB|<textarea|<iframe|sendBeacon|fetch\(/i);
const browser = await chromium.launch({headless:true, executablePath:process.env.APPS_TEST_CHROMIUM});
try {
  const context = await browser.newContext({locale:'zh-TW', offline:true, acceptDownloads:true});
  const page = await context.newPage(), failures = [];
  page.on('pageerror', error => failures.push(error.message));
  page.on('console', msg => { if (msg.type() === 'error') failures.push(msg.text()); });
  page.on('request', request => { if (request.url() !== entry.href) failures.push(request.url()); });
  const text = selector => page.locator(selector).innerText();
  const preview = async () => JSON.parse(await page.locator('#preview').textContent());
  const select = (id, value) => page.selectOption('#' + id, value);
  const mark = id => page.click('[data-stage="' + id + '"]');
  async function layout(name) {
    for (const width of [320, 390, 745, 768, 955, 1320]) {
      await page.setViewportSize({width, height:820});
      const errors = await page.evaluate(() => {
        const issues = [];
        if (document.documentElement.scrollWidth > innerWidth) issues.push('page overflow');
        for (const el of document.querySelectorAll('button, input, select, summary, pre, li')) {
          const box = el.getBoundingClientRect();
          if (!box.width) continue;
          if (box.left < -1 || box.right > innerWidth + 1 || el.scrollWidth > el.clientWidth + 1)
            issues.push(el.id || el.tagName);
          if (el.matches('button, summary') && box.height < 40) issues.push('small touch target');
        }
        return issues;
      });
      assert.deepEqual(errors, [], name+' at '+width+'px');
      if (process.env.PILOT_SHOTS && [390,1320].includes(width)) {
        await page.evaluate(() => window.scrollTo(0,0));
        await page.screenshot({path:process.env.PILOT_SHOTS+'/'+name+'-'+width+'.png',fullPage:true});
      }
    }
  }
  async function download() {
    const [file] = await Promise.all([page.waitForEvent('download'), page.click('#save')]);
    assert.equal(file.suggestedFilename(), 'sql-safety-first-run.json');
    const raw = readFileSync(await file.path(), 'utf8');
    assert.equal(raw, await page.locator('#preview').textContent());
    assert.doesNotMatch(raw,/[/\\]home|file:|https?:|\.whl|\.toml|userAgent|timestamp|synthetic-secret/);
    return JSON.parse(raw);
  }

  await page.clock.install({time:new Date('2026-01-01T00:00:00Z')});
  await page.clock.pauseAt(new Date('2026-01-01T00:00:01Z'));
  await page.goto(entry.href);
  assert.equal(await page.locator('html').getAttribute('lang'), 'zh-Hans');
  assert.equal(await page.inputValue('#route'), 'offline');
  assert.equal(await page.inputValue('#client'), 'local');
  assert(await page.isHidden('#report'));
  assert(await page.isHidden('#answers'));
  await layout('start');
  await page.click('#instructions summary');
  assert.match(await text('#install'), /--no-index --find-links=wheelhouse --require-hashes -r runtime\.txt/);
  assert.match(await text('#install'), /--no-index --no-deps wheelhouse\/llm_sql_safety_executor_mcp-3\.9\.0b1-py3-none-any\.whl/);
  assert.match(await text('#routeHint'), /SHA256SUMS/);
  assert.match(await text('#verify'), /sha256sum -c SHA256SUMS/);
  assert.equal(await page.locator('#install code').count(),5);
  assert.equal(await page.locator('#demo code').count(),3);
  assert(await page.isHidden('#connection'));
  await select('client','vscode');
  await select('shell','pwsh');
  assert.match(await text('#host'), /Scripts\/python\.exe .*--format vscode/);
  await select('route','online');
  assert.doesNotMatch(await text('#install'), /--no-index/);
  await select('route','source');
  assert.match(await text('#check'), /uv sync .*--locked .*--python 3\.12\.14/);
  await select('shell','bash');
  assert.match(await text('#install'), /source\/\.venv\/bin\/python/);
  await select('route','offline');
  await page.click('#language');
  assert.equal(await page.locator('html').getAttribute('lang'), 'en');
  assert.equal(await page.inputValue('#client'), 'vscode');
  assert.match(await text('#instructions'), /SQLite/);
  await layout('guide');
  await page.click('#instructions summary');
  await page.click('#start');
  await mark('python_ready');
  await page.clock.fastForward(32000);
  await mark('installed');
  await mark('installed');
  await page.clock.fastForward(6000);
  await mark('installed');
  await page.click('#language');
  assert.equal(await text('#elapsed'), '00:00:38');
  assert.equal(await page.locator('li.marked').count(), 2);
  await mark('configured');
  await page.clock.fastForward(9000);
  await mark('temporary_verified');
  await mark('snippet_ready');
  await layout('timer');
  await page.click('#end');
  assert(await page.isDisabled('#save'));
  await select('participant','simulation');
  await select('outcome','interrupted');
  await select('obstacle','client');
  await page.fill('#help_count','1');
  await page.fill('#edited_files','0');
  await page.click('#more summary');
  await select('python_prepared','ready');
  await select('sqlite','3.53.1');
  await select('help_topic','client');
  const partial = await download();
  assert.deepEqual(partial, {
    schema:'first-run/1',target_version:'3.9.0b1',timing:'timer',
    route:'offline',client:'vscode',participant:'simulation',outcome:'interrupted',obstacle:'client',
    help_count:1,edited_files:0,help_topic:'client',python_prepared:'ready',sqlite:'3.53.1',
    elapsed_seconds:{materials_ready:null,python_ready:0,installed:38,configured:38,
      temporary_verified:47,snippet_ready:47,client_discovered:null,first_answer:null,total:47}
  });
  await page.click('#times summary');
  await page.fill('#total','43');
  assert(await page.isDisabled('#save'));
  assert(await page.isVisible('#invalid'));
  await page.fill('#total','53');
  assert.equal((await preview()).timing,'edited_timer');
  await page.click('#language');
  assert.equal(await page.inputValue('#outcome'),'interrupted');
  await page.check('#authorized');
  await select('origin','temporary');
  await select('february','failed');
  await page.fill('#january_orders','17');
  await page.fill('#january_revenue','28.549');
  assert(await page.isDisabled('#save'));
  await page.fill('#january_revenue','28.5');
  await page.click('#json summary');
  assert.deepEqual((await download()).public_demo, {
    origin:'temporary',february:'failed',january_orders:17,january_revenue:'28.50'
  });
  await layout('review');
  await page.uncheck('#authorized');
  assert(!('public_demo' in await download()));
  assert(await page.isHidden('#answers'));
  assert.equal(await page.inputValue('#january_revenue'),'');
  assert.equal(await page.inputValue('#february'),'');
  page.once('dialog', dialog => dialog.accept());
  await Promise.all([page.waitForEvent('load'),page.click('#reset')]);
  assert(await page.isVisible('#start'));
  await page.click('#manual');
  assert.equal(await page.inputValue('#outcome'),'');
  assert(!(await page.isChecked('#authorized')));
  await select('outcome','gave_up');
  await page.fill('#installed','-1');
  assert(await page.isDisabled('#save'));
  await page.fill('#installed','65');
  await page.fill('#help_count','0');
  let manual = await download();
  assert.equal(manual.timing,'manual');
  assert.equal(manual.elapsed_seconds.total,null);
  assert.equal(manual.elapsed_seconds.installed,65);
  assert.equal(manual.elapsed_seconds.python_ready,null);
  assert.equal(manual.help_count,0);
  assert.equal(manual.outcome,'gave_up');
  await page.reload();
  await page.click('#manual');
  await select('outcome','not_started');
  manual = await download();
  assert.equal(manual.outcome,'not_started');
  assert(Object.values(manual.elapsed_seconds).every(value => value === null));
  assert.deepEqual(failures,[]);
  console.log('Offline first-run sheet passed. Simulated attempts only.');
} finally {
  await browser.close();
}
