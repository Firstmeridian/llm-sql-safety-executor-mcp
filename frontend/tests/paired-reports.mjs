// Inspect every attempt in the offline monthly comparison. No network or model.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {gunzipSync} from "node:zlib";
import {chromium} from "playwright";

const entry=process.argv[2]?new URL("file://"+process.argv[2]):new URL("../../docs/validation/v3.9/reader/pairs.html",import.meta.url);
const browser=await chromium.launch({executablePath:process.env.APPS_TEST_CHROMIUM});
try {
  const pages=["monthly-cli","grain-cli","monthly-compare","monthly-control","grain-control"];
  const events=[];
  const page=await browser.newPage({locale:"zh-TW",offline:true});
  page.on("pageerror",e=>events.push(e.message));
  page.on("console",m=>{if(m.type()==="error")events.push(m.text());});
  page.on("request",r=>{if(r.url()!==entry.href)events.push(r.url());});
  await page.goto(entry.href);
  const {batches,tasks}=JSON.parse(await page.locator("#data").textContent());
  if(!process.argv[2]){
    const raw=readFileSync(new URL("../evidence/pairs-20270102/batches.json.gz",entry));
    assert.deepEqual(batches,JSON.parse(gunzipSync(raw)));
    for(const path of await page.locator("a").evaluateAll(a=>a.map(item=>item.href)))
      assert(readFileSync(new URL(path)).length>0);
  }
  const line=selector=>page.locator(selector).innerText();
  assert.match(await line("#title"),/一行/);
  assert.match(await line("#detail h2"),/#6/);
  const score=rows=>rows.filter(r=>r.passed).length+" / "+rows.length;
  const significant=rows=>rows.filter(r=>r.stop==="completed");
  for(const lang of ["zh-Hans","en"]){
    assert.equal(await page.locator("html").getAttribute("lang"),lang);
    for(const [idx,key] of pages.entries()){
      await page.locator("#tabs button").nth(idx).click();
      const {rows,meta}=batches[key];
      assert.equal(await page.locator("#records button").count(),rows.length);
      if(meta.runner!=="api"){
        const tasknames=Object.keys(tasks).filter(t=>rows.some(r=>r.task===t));
        const arms=key.startsWith("grain")?["original","grain"]:["short","shipped"];
        const nums=tasknames.flatMap(t=>arms.map(a=>score(significant(rows.filter(r=>r.task===t&&r.arm===a)))));
        assert.deepEqual(await page.locator(".bar b").allTextContents(),nums);
      } else {
        assert.equal(await page.locator(".bar").count(),0);
        assert.match(await line("#bars"),/0\.70/);
      }
      for(const [i,r] of rows.entries()){
        const ref=tasks[r.task];
        await page.locator("#records button").nth(i).click();
        assert.match(await line("#detail h2"),new RegExp("^#"+(i+1)+" "));
        const prompt=r.arm==="grain"?ref.reminded:ref.prompt;
        assert.equal(await page.locator("#detail .prompt").textContent(),prompt);
        const output=await page.locator("#detail pre").allTextContents();
        const formatted=a=>a.status+"\n"+(a.rows===null?"null":a.rows.map(x=>JSON.stringify(x)).join("\n"));
        assert.equal(output[0],formatted(ref.answer));
        if(r.output)assert.equal(output[1],formatted(r.output));
        else assert.match(output[1],/脚本|未保留|缺失|not retained|missing|Scripted/);
        const peer=rows.findIndex(p=>p.task===r.task && p.repeat===r.repeat && p.arm!==r.arm);
        if(peer!==-1){
          await page.locator("#detail button").click();
          assert.match(await line("#detail h2"),new RegExp("^#"+(peer+1)+" "));
        } else assert.equal(await page.locator("#detail button").count(),0);
      }
      await page.selectOption("#task",rows[0].task);
      assert.equal(await page.locator("#records button").count(),rows.filter(r=>r.task===rows[0].task).length);
      await page.setViewportSize({width:360,height:800});
      const width=await page.evaluate(()=>document.body.scrollWidth);
      assert(width<=360,key+" "+lang+" "+width);
      await page.setViewportSize({width:1160,height:850});
    }
    await page.click("#language");
  }
  assert.deepEqual(events,[]);
  console.log("Verified each paired task, answer, missing reply, peer link, filter and score in two languages.");
} finally { await browser.close(); }
