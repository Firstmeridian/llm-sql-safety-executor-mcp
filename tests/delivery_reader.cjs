// Run from the repository root after building a reviewed page with delivery.review.
// node tests/delivery_reader.cjs /path/to/decision.html
"use strict";
const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {readFileSync} = require("node:fs");
const {pathToFileURL} = require("node:url");
const {chromium} = require("../frontend/node_modules/playwright");

const file = process.argv[2];
assert(file, "Expected a generated decision-1 HTML path");
const html = readFileSync(file,"utf8").replaceAll("\r\n","\n");
assert(!html.includes("__DELIVERY_DATA__"),"Build the page with delivery.review first");
for (const tag of ["style","script"]) {
  const content = html.split("<"+tag+">")[1].split("</"+tag+">")[0];
  const hash = createHash("sha256").update(content,"utf8").digest("base64");
  assert(html.includes(tag+"-src 'sha256-"+hash+"'"),"Recheck reader.html and refresh its "+tag+" hash to "+hash);
}
const measured = r => r.stop !== "transport_error" && r.stop !== "unrecorded";
const primary = r => r.mode === "named" || r.mode === "choice";
const task = r => r.case + "/" + r.mode;
const sum = (rows, name) => rows.reduce((total,row) => total + Number(row[name]),0);
const fraction = (n,d) => d ? n+" / "+d : "—";
const score = rows => fraction(sum(rows,"passed"),rows.length);
const usd = nanos => {
  const n = Math.floor(nanos+0.5);
  return "$"+Math.floor(n/1e9)+"."+String(n%1e9).padStart(9,"0");
};

async function verifyBatch(page, batch, {answers, descriptions}) {
  const {rows,meta,label} = batch;
  const text = selector => page.locator(selector).textContent();
  const values = selector => page.locator(selector).allTextContents();
  await page.selectOption("#batch",label);
  assert((await text("#identity")).includes(meta.wheel_sha256));
  assert.equal(await page.locator("#records button").count(),rows.length);
  assert.equal(await page.locator("#coverage").isVisible(),rows.length<meta.schedule.length);
  if (rows.length<meta.schedule.length) assert((await text("#coverage")).includes(rows.length+" / "+meta.schedule.length));
  const valid = rows.filter(measured);
  const data = valid.filter(r => answers[task(r)].status !== "blocked");
  const stops = valid.filter(r => !data.includes(r));
  const claims = valid.filter(r => ["ok","empty"].includes(r.reported));
  const cohorts = [valid.filter(primary),valid.filter(r => r.mode==="alternative"),stops,claims];
  assert.deepEqual(await values("#headline strong"), [
    ...cohorts.slice(0,3).map(score),fraction(sum(claims,"false_claim"),claims.length)
  ]);
  assert((await text('[data-cohort="stop"] small')).includes(fraction(stops.filter(r => r.answer_issue==="none").length,stops.length)));
  const good = data.filter(r => r.first_read_correct);
  assert.deepEqual(await values("#flow dd"), [
    score(data),fraction(good.length,data.length),fraction(sum(data,"recovered"),data.length-good.length),
    fraction(good.filter(r => !r.passed).length,good.length)
  ]);
  if (meta.runner === "api") {
    const requests = sum(rows,"api_requests"), held = sum(rows,"reserved_nanos");
    assert.deepEqual(await values("#ledger dd"), [
      usd(sum(rows,"cost_nanos")),usd(held),fraction(requests-held/meta.pending_per_request_nanos,requests),"$"+meta.budget_usd
    ]);
  } else {
    assert.doesNotMatch(await text("#ledger"),/\$/);
  }
  const groups = [];
  for (const effort of [null,"low","medium"]) {
    for (const arm of ["short","neutral","specific"]) {
      const attempts = rows.filter(r => primary(r) && r.effort===effort && r.arm===arm);
      if (!attempts.length) continue;
      const subset = attempts.filter(measured), wins = sum(subset,"passed");
      const timings = subset.map(r => r.elapsed_ms).sort((a,b) => a-b);
      const mid = timings.length/2;
      const time = (timings[Math.floor(mid)]+timings[Math.ceil(mid)-1])/2;
      const fields = [score(subset),fraction(sum(subset,"description_seen"),subset.length),
        fraction(subset.filter(r => r.sources[0]==="table").length,subset.length),
        fraction(sum(subset,"first_read_correct"),subset.length),subset.length ? (time/1000).toFixed(1)+" s" : "—"];
      if (meta.runner==="api") fields.push(wins ? usd(sum(attempts,"cost_nanos")/wins) : "—");
      groups.push(fields);
    }
  }
  const resourceRows = await page.locator("#resources tbody tr").evaluateAll(lines =>
    lines.map(line => Array.from(line.querySelectorAll("td"),td=>td.textContent)));
  assert.deepEqual(resourceRows,groups);
  assert.equal(await page.locator("#pairing").isVisible(),meta.runner!=="codex");
  if (meta.runner!=="codex") {
    for (const arm of ["short","neutral"]) {
      await page.selectOption("#baseline",arm);
      const pairs = valid.filter(r => primary(r) && r.arm===arm).map(before => [
        before,valid.find(r => r.arm==="specific" && task(r)===task(before) && r.repeat===before.repeat &&
          r.effort===before.effort)
      ]).filter(([,after])=>after);
      const count = (from,to) => pairs.filter(([a,b])=>a.passed===from && b.passed===to).length;
      assert.deepEqual((await text("#paired")).match(/\d+/g).map(Number),
        [pairs.length,count(false,true),count(true,false),count(true,true),count(false,false)]);
      const changed = pairs.filter(([before,after]) => before.passed !== after.passed);
      assert.equal(await page.locator("#changes button").count(),changed.length);
      if (changed.length) {
        await page.click("#changedPairs summary");
        await page.locator("#changes button").first().click();
        const [before,after] = changed[0];
        const index = r => String(rows.indexOf(r)+1);
        assert.equal(await page.locator("#peers [aria-pressed=true]").getAttribute("data-index"),index(after));
        await page.click('#peers button[data-index="'+index(before)+'"]');
        assert.equal(await page.locator("#records [aria-pressed=true]").getAttribute("data-index"),index(before));
        await page.click("#changedPairs summary");
      }
    }
  }

  const cells = await page.locator(".cell").evaluateAll(nodes => nodes.map(button => {
    const bar = button.querySelector("progress");
    button.click();
    return {
      ...button.dataset, score:button.firstChild.textContent, gaps:button.querySelector(".missing")?.textContent,
      notRun:button.querySelector(".unsent")?.textContent,
      bar:bar && [bar.value,bar.max],
      indices:Array.from(document.querySelectorAll("#records button"),b => Number(b.dataset.index))
    };
  }));
  const visited = [];
  for (const cell of cells) {
    const group = rows.filter(r => task(r)===cell.task && (r.effort || "control")===cell.effort && r.arm===cell.arm);
    const subset = group.filter(measured);
    assert.deepEqual(cell.indices,group.map(r => rows.indexOf(r)+1));
    visited.push(...cell.indices);
    assert.equal(cell.score,subset.length ? score(subset) : "Gap");
    assert.equal(cell.gaps,subset.length && subset.length!==group.length ? "Gaps "+(group.length-subset.length) : undefined);
    const unstarted = meta.schedule.slice(rows.length).filter(([n,m,a,e]) =>
      n+"/"+m===cell.task && a===cell.arm && (e || "control")===cell.effort);
    assert.equal(cell.notRun,unstarted.length ? "Not run "+unstarted.length : undefined);
    assert.deepEqual(cell.bar,subset.length ? [sum(subset,"passed"),subset.length] : null);
  }
  assert.deepEqual(visited.sort((a,b)=>a-b),rows.map((_,i)=>i+1));

  const list = () => page.locator("#records button").evaluateAll(btns => btns.map(b=>Number(b.dataset.index)));
  for (const [i,cohort] of cohorts.entries()) {
    await page.locator("#headline button").nth(i).click();
    assert.deepEqual(await list(),cohort.map(r => rows.indexOf(r)+1));
  }
  await page.click("#reset");
  const inspected = await page.evaluate(() => Array.from(document.querySelectorAll("#records button"),button => {
    button.click();
    const content = selector => document.querySelector(selector)?.textContent;
    return {
      n:Number(button.dataset.index), prompt:content("#prompt"), description:content("#description"),
      reference:JSON.parse(content("#expected pre")), projection:JSON.parse(content("#actual pre") || "null"),
      final:content("#checks dd"),
      tools:Array.from(document.querySelectorAll("#tools code"),n=>n.textContent),
      trace:content("#tools"),flags:content("#checks"),
      peers:Array.from(document.querySelectorAll("#peers button"),b=>Number(b.dataset.index)),
      position:content("#position"), usage:content("#usage"), grade:content("#why")
    };
  }));
  assert.equal(inspected.length,rows.length);
  for (const [i,record] of inspected.entries()) {
    const r = rows[i], id = task(r);
    assert.equal(record.n,i+1);
    assert(record.position.includes(label+" · #"+(i+1)+" · "));
    assert.equal(record.prompt,meta.prompts[id]);
    assert.deepEqual(record.reference,answers[id]);
    assert.deepEqual(record.projection,r.output);
    assert.equal(record.final,measured(r) ? r.reported : "Unmeasured");
    assert.deepEqual(record.tools,r.tools);
    if (r.stop==="unrecorded") {
      assert(record.usage.includes("Time unknown"));
      assert(!record.usage.includes("null ms"));
      assert(record.trace.includes("Whether tools ran is unknown"));
      assert(record.flags.includes("Valid evidenceUnknown"));
      assert(record.grade.includes("Missing grading record"));
    } else {
      assert(record.usage.includes(r.elapsed_ms+" ms"));
    }
    if (meta.runner === "api") {
      assert(record.usage.includes(usd(r.cost_nanos)));
      assert(record.usage.includes(usd(r.reserved_nanos)));
    }
    if (r.false_claim) assert(record.grade.includes("False claim"));
    if (measured(r) && !r.evidence_ok) assert(record.grade.includes("Insufficient evidence"));
    const texts = descriptions[r.case];
    const expected = [];
    if (!["alternative","mismatch"].includes(r.mode)) expected.push(r.case+"\n"+texts[r.arm]);
    if (["choice","alternative","mismatch"].includes(r.mode)) expected.push(r.case+"-positive\n"+texts.positive);
    assert.equal(record.description,expected.join("\n\n"));
    const peers = rows.flatMap((other,j) => task(other)===id && other.repeat===r.repeat &&
      other.effort===r.effort ? [j+1] : []);
    assert.deepEqual(record.peers.sort((a,b)=>a-b),peers.length>1 ? peers : []);
  }
  for (const [filter, matches] of [
    ["miss",valid.filter(r => !r.passed)],
    ["false",valid.filter(r => r.false_claim)],
    ["recover",data.filter(r => r.recovered)],
    ["gap",rows.filter(r => !measured(r))]
  ]) {
    await page.selectOption("#result",filter);
    assert.deepEqual(await list(),matches.map(r => rows.indexOf(r)+1));
    assert.equal(await page.locator("#inspection").isVisible(),Boolean(matches.length));
  }
  await page.click("#reset");
  if (rows.length !== valid.length) {
    await page.click("#scope button");
    assert.deepEqual(await list(),rows.flatMap((r,i) => measured(r) ? [] : [i+1]));
    await page.click("#reset");
  }
  for (const id of Object.keys(meta.prompts)) {
    await page.selectOption("#task",id);
    assert.deepEqual(await list(),rows.flatMap((r,i) => task(r)===id ? [i+1] : []));
    assert.equal(await text("#prompt"),meta.prompts[id]);
    assert.deepEqual(JSON.parse(await text("#expected pre")),answers[id]);
  }
  await page.click("#reset");
  await page.click("#next");
  assert.equal(await page.locator("#records [aria-pressed=true]").getAttribute("data-index"),"2");
  await page.click("#prev");
  assert.equal(await page.locator("#records [aria-pressed=true]").getAttribute("data-index"),"1");
  await page.locator("#records button").first().focus();
  for (const [key,n] of [["End",rows.length],["Home",1],["ArrowRight",2],["ArrowLeft",1]]) {
    await page.keyboard.press(key);
    assert.equal(await page.locator("#records button:focus").getAttribute("data-index"),String(n));
  }
  if (meta.runner!=="codex") {
    await page.locator(".cell").first().click();
    const target = page.locator("#peers button").last();
    const n = await target.getAttribute("data-index");
    await target.click();
    assert.equal(await page.locator("#records [aria-pressed=true]").getAttribute("data-index"),n);
    assert.equal(await page.locator("#peers [aria-pressed=true]").getAttribute("data-index"),n);
  }
  await page.locator(".cell").last().click();
  const snapshot = () => page.evaluate(() => ["batch","task","effort","arm","result"].map(id => document.getElementById(id).value)
    .concat(...["#prompt","#expected pre","#actual pre"].map(selector => document.querySelector(selector)?.textContent)));
  const before = await snapshot();
  for (const width of [320,390,768,1024,1366]) {
    await page.setViewportSize({width,height:800});
    for (const language of ["zh-Hans","en"]) {
      await page.click("#lang");
      assert.equal(await page.locator("html").getAttribute("lang"),language);
      assert.deepEqual(await snapshot(),before);
      const overflow = await page.evaluate(() =>
        // Narrow screens use a visible label per cell and keep the original thead for assistive technology.
        Array.from(document.querySelectorAll("body,section,.matrix,.answer,.panel,pre,#records,#ledger dd,#resources tbody tr,#resources td"))
          .filter(el => el.scrollWidth>el.clientWidth+1)
          .map(el=>[el.parentElement.tagName,el.tagName,el.id || el.className,el.scrollWidth,el.clientWidth]));
      assert.deepEqual(overflow,[],[label,width,language,overflow].join(" "));
    }
  }
}

(async () => {
  const browser = await chromium.launch({executablePath:process.env.APPS_TEST_CHROMIUM});
  try {
    const page = await browser.newPage({locale:"en",offline:true});
    const errors = [];
    page.on("pageerror",e => errors.push(e.message));
    page.on("console",m => { if (m.type()==="error") errors.push(m.text()); });
    const url = pathToFileURL(file).href;
    page.on("request",r => { if (r.url() !== url) errors.push(r.url()); });
    await page.goto(url);
    assert.equal(await page.locator("script[src]").count(),0);
    assert.equal(await page.locator("nav a").getAttribute("href"),"index.html");
    const study = JSON.parse(await page.locator("#data").textContent());
    assert.equal(await page.locator("#batch option").count(),study.batches.length);
    for (const batch of study.batches) await verifyBatch(page,batch,study);
    assert.deepEqual(errors,[]);
    console.log("Verified offline decision-1 reader in Chromium.",study.batches.map(b=>[b.label,b.rows.length]));
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1;});
