/** A real browser must produce a file readable by the installed CLI without a server. */
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {chromium} from 'playwright';

const python=process.env.APPS_TEST_PYTHON;
assert(python,'Set APPS_TEST_PYTHON to the absolute Python path');
const dir=mkdtempSync(join(tmpdir(),'sql-settings-'));
const entry=join(dir,'setup.html');
const cli=(...args)=>execFileSync(python,['-I','-m','sql_safety_executor','config',...args],
  {cwd:dir,env:{...process.env,REPORT_PASSWORD:'synthetic-credential'},encoding:'utf-8'});
const browser=await chromium.launch({headless:true,executablePath:process.env.APPS_TEST_CHROMIUM});
try{
 cli('wizard','--output',entry);
 const context=await browser.newContext({locale:'zh-TW',offline:true,acceptDownloads:true});
 const page=await context.newPage(),failures=[];
 page.on('pageerror',error=>failures.push(error.message));
 page.on('console',msg=>{if(msg.type()==='error') failures.push(msg.text())});
 page.on('request',request=>{if(/^https?:/.test(request.url()))failures.push(request.url())});
 await page.goto(pathToFileURL(entry).href);
 assert.equal(await page.locator('html').getAttribute('lang'),'zh-Hans');
 assert.equal(await page.locator('#save').isDisabled(),true);
 await page.fill('#file','C:\\Trial folder\\我的订单.db');
 await page.fill('#tables','orders\ncustomer_notes\norders');
 assert(await page.locator('#save').isEnabled());
 for(const width of [320,390,745,840,1320]){
   await page.setViewportSize({width,height:820});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow at '+width);
 }
 await page.locator('#extra summary').click();
 await page.locator('#apps').check();
 await page.fill('#limit','12');
 async function save(engine){
   const [download]=await Promise.all([page.waitForEvent('download'),page.click('#save')]);
   assert.equal(download.suggestedFilename(),'server.toml');
   const file=join(dir,engine+'.toml');
   await download.saveAs(file);
   const source=readFileSync(file,'utf8');
   assert.equal(source,await page.locator('#output').textContent());
   assert(!source.includes('synthetic-credential'));
   const report=JSON.parse(cli('check','--config',file,'--json'));
   assert(report.ok && report.apps && report.connections.reporting.backend===engine);
   assert.deepEqual(report.connections.reporting.read_tables,['customer_notes','orders']);
   assert(!report.connections.reporting.mutation_gates_open);
   return source;
 }
 assert((await save('sqlite')).includes('result_rows = 12'));
 await page.click('#language');
 assert.equal(await page.locator('html').getAttribute('lang'),'en');
 await page.selectOption('#engine','mysql');
 await page.fill('#host','localhost');
 await page.fill('#database','orders');
 await page.fill('#user','reader');
 await page.fill('#env','not a name');
 assert(await page.locator('#save').isDisabled());
 assert(!await page.locator('#output').evaluate(e=>e.textContent.includes('sqlite')));
 await page.fill('#env','REPORT_PASSWORD');
 assert(!(await save('mysql')).includes('sqlite'));
 await page.fill('#tables','*');
 assert(await page.locator('#save').isDisabled());
 await page.click('#reset');
 assert.equal(await page.inputValue('#tables'),'');
 assert.deepEqual(failures,[]);
 console.log('Offline wizard passed. Both downloads validated by the same CLI.');
}finally{
 await browser.close();
 rmSync(dir,{recursive:true,force:true});
}
