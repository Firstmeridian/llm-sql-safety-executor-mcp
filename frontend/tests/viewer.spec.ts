import {test,expect,type FrameLocator,type Page} from '@playwright/test';
import {spawn,type ChildProcessWithoutNullStreams} from 'node:child_process';
import {createHash} from 'node:crypto';
import {createInterface} from 'node:readline';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {McpUiToolResultNotificationSchema} from '@modelcontextprotocol/ext-apps';

type ClipboardState = {writes: string[]; rejectFirst: () => void};
declare global {
 interface Window {
  replyToDownload: (count: number, isError: boolean) => void;
  testClipboard: ClipboardState;
 }
}

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
let bridge:ChildProcessWithoutNullStreams,initial:any,identity:any,nextId=0;
const pending=new Map<number,{resolve:(value:any)=>void;reject:(error:Error)=>void}>();
function request(name:string,args:unknown={}):Promise<any>{const id=++nextId;return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});bridge.stdin.write(JSON.stringify({id,name,arguments:args})+'\n');});}
const errors:string[]=[];
const diagnostics=new WeakMap<Page,{messages:string[];errors:string[]}>();
test.afterEach(async({page},info)=>{
 if(info.status===info.expectedStatus)return;
 const view=page.frames().find(frame=>frame.url().endsWith('/viewer.html'));
 const report={ui:view?await view.locator('body').innerText().catch(()=>'<unavailable>'):'<no view>',...diagnostics.get(page)};
 console.log('Browser failure details: '+JSON.stringify(report));
 await info.attach('browser-details',{body:JSON.stringify(report,null,2),contentType:'application/json'});
});
test.beforeAll(async()=>{
 bridge=spawn(process.env.APPS_TEST_PYTHON??path.join(root,'.venv-v38/bin/python'),[path.join(root,'scripts/validation/apps_browser_bridge.py')],{cwd:root,stdio:['pipe','pipe','pipe']});
 bridge.stderr.on('data',chunk=>errors.push(String(chunk)));bridge.on('exit',code=>{for(const waiter of pending.values())waiter.reject(new Error('Python bridge exited '+code+': '+errors.join('').slice(-2000)));pending.clear();});
 createInterface({input:bridge.stdout}).on('line',line=>{const response=JSON.parse(line),waiter=pending.get(response.id);if(!waiter)return;pending.delete(response.id);if(response.error)waiter.reject(new Error(JSON.stringify(response.error)));else waiter.resolve(response.result);});
 identity=await request('__init__');initial=identity.initial;
 const viewer=await fetch('http://127.0.0.1:4173/viewer.html');
 expect(viewer.ok).toBe(true);
 const hash=(html:string)=>createHash('sha256').update(html).digest('hex');
 expect(hash(await viewer.text())).toBe(hash(identity.resource.contents[0].text));
 for(const result of [initial,identity.monthly_result])McpUiToolResultNotificationSchema.parse({method:'ui/notifications/tool-result',params:result});
 expect(initial.structuredContent.success).toBe(true);expect(initial.structuredContent.data[0].big_integer).toEqual({$type:'integer',value:'9007199254740993'});
});
test.afterAll(async()=>{if(bridge?.exitCode===null){await request('__close__');bridge.stdin.end();}});
async function openParameters(view: FrameLocator) {
 await expect(view.locator('#parameters')).toHaveJSProperty('open', false);
 await view.locator('#parameters summary').click();
}
test('bundled monthly sales Skill: month 1 → month 2 with native truth, chart and exports',async({page})=>{
 const {view,pageErrors,viewerMessages}=await mount(page,identity.monthly_result);
 expect(identity.monthly_result.structuredContent.data).toEqual(identity.monthly_truth['1']);
 await expect(view.locator('#metric-note')).toContainText('The average excludes missing amounts');
 await expect(view.locator('#empty-note')).toBeHidden();
 await expect(view.locator('#chart-details')).toHaveJSProperty('open',true);
 await expect(view.locator('#chart-type')).toHaveValue('line');await expect(view.locator('canvas')).toBeVisible();
 await expect(view.locator('thead th')).toHaveCount(3);
 for(const [index,label] of ['Date','Sales','Orders'].entries()){
  await expect(view.locator('thead th').nth(index).getByRole('button',{name:label,exact:true})).toBeVisible();
 }
 await openParameters(view);
 await view.locator('[name=month]').fill('2');await view.locator('#rerun').click();await expect(view.locator('tbody')).toContainText('2026-02-03');
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual(identity.monthly_truth['2']);
 await expect(view.locator('#chart-note')).toContainText('No aggregation');await view.locator('#csv').click();await expect(view.locator('#export-text')).toHaveValue(/2026-02-15/);expect(pageErrors).toEqual([]);expect(viewerMessages).toEqual([]);
 await page.locator('#viewer').screenshot({path:test.info().outputPath('monthly.png')});
});
async function mount(page:Page,value=initial,options:Record<string,unknown>={},handler?:(request:any)=>Promise<any>){
 const pageErrors:string[]=[];page.on('pageerror',error=>pageErrors.push(error.message));
 const viewerMessages:string[]=[];
 const messages:string[]=[];page.on('console',message=>{const text=message.text().slice(0,1200);if(message.location().url.endsWith('/viewer.html'))viewerMessages.push(text);if(messages.length<30)messages.push(text);});
 diagnostics.set(page,{messages,errors:pageErrors});
 // JSON text preserves literal special keys across Playwright's argument
 // serializer, which otherwise assigns __proto__ into ordinary objects.
 await page.exposeFunction('testCall',async (params:any)=>JSON.stringify(await (handler??(async(params:any)=>request(params.name,params.arguments)))(params)));
 await page.addInitScript(text=>{const {initial,options,tools}=JSON.parse(text);(window as any).testInitial=initial;(window as any).testOptions=options;(window as any).testTools=tools;},JSON.stringify({initial:value,options,tools:identity.tools}));
 await page.goto('http://127.0.0.1:4173');
 const view=page.frameLocator('#viewer');
 if(options.holdResult)await page.waitForFunction(()=>window.testReady);
 else if(!options.rejectInit)try{await expect(view.locator('#results')).toBeVisible();}catch(error){throw new Error(String(error)+'; browser errors: '+pageErrors.join('; ')+'; UI status: '+await view.locator('#connection-status').textContent()+'; UI error: '+await view.locator('#error').textContent()+'; messages: '+messages.join('\n'));}
 return {view,pageErrors,viewerMessages};
}
test('real stdio query → table/chart → parameter requery → export; failures retain old result',async({page})=>{
 const calls:any[]=[];const {view,pageErrors}=await mount(page,initial,{},async params=>{calls.push(params);return request(params.name,params.arguments);});
 await expect(view.locator('#title')).toHaveText('Browser sales');await expect(view.locator('#counts')).toContainText('returned: 3');
 await expect(view.locator('tbody')).toContainText('9007199254740993');
 await expect(view.locator('#chart-details')).toHaveJSProperty('open',false);
 await expect(view.locator('#chart-type')).toHaveValue('line');
 await view.locator('#chart-details summary').click();await expect(view.locator('canvas')).toBeVisible();
 await openParameters(view);
 await view.locator('[name=minimum]').fill('20');expect(calls).toHaveLength(0);await expect(view.locator('#stale')).toContainText('edited');
 await view.getByRole('button',{name:'Run query',exact:true}).click();await expect(view.locator('#counts')).toContainText('returned: 2');
 expect(calls).toHaveLength(1);expect(calls[0]).toMatchObject({name:'execute_query_skill',arguments:{skill_name:'browser-report',params:{minimum:'20'},connection_id:'browser'}});
 await view.locator('#chart-type').selectOption('bar');await view.locator('#chart-type').selectOption('scatter');await view.locator('#chart-x').selectOption('1');await expect(view.locator('#chart-note')).toContainText('No aggregation');
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toHaveLength(2);await expect(view.locator('#export-text')).toHaveValue(/9007199254740993/);
 await view.locator('[name=minimum]').fill('-1');await view.locator('#rerun').click();await expect(view.locator('#error')).toBeVisible();await expect(view.locator('#counts')).toContainText('returned: 2');await expect(view.locator('#stale')).toContainText('failed');
 await view.locator('[name=minimum]').fill('40');await view.locator('#rerun').click();await expect(view.locator('#counts')).toContainText('returned: 0');await expect(view.locator('tbody')).toContainText('No rows returned');await expect(view.locator('#export-output')).toBeHidden();await expect(view.locator('#export-text')).toHaveValue('');expect(pageErrors).toEqual([]);
});
test('late uncorrelated notifications cannot replace a requery response',async({page})=>{
 const {view}=await mount(page,initial,{},async params=>{const result=await request(params.name,params.arguments);await new Promise(resolve=>setTimeout(resolve,350));return result;});
 await openParameters(view);
 await view.locator('[name=minimum]').fill('20');await view.locator('#rerun').click();
 await page.evaluate(async()=>{await (window as any).testBridge.sendToolResult((window as any).testInitial);});
 await expect(view.locator('#counts')).toContainText('returned: 2');
 await page.evaluate(async()=>{await (window as any).testBridge.sendToolResult((window as any).testInitial);});
 await expect(view.locator('#counts')).toContainText('returned: 2');
});
test('ordinary query is viewer-only; missing tool capability disables requery',async({page})=>{
 const raw=await request('query',{sql:'SELECT month,revenue FROM sales ORDER BY month',connection_id:'browser'});
 const {view}=await mount(page,raw,{tools:false});await expect(view.locator('#parameters')).toBeHidden();await expect(view.locator('#counts')).toContainText('returned: 3');await expect(view.locator('#connection-status')).toContainText('does not allow tools');
});
test('missing host tool capability retains a usable viewer and disables the Skill submit',async({page})=>{
 const {view}=await mount(page,initial,{tools:false});await expect(view.locator('#rerun')).toBeDisabled();await view.locator('#search').fill('2026-02');await expect(view.locator('#counts')).toContainText('filtered: 1');
});
test('explicit Decimal column sorting preserves numeric order and original exported strings',async({page})=>{
 const value=structuredClone(initial);value.structuredContent.data=[{amount:'100.00'},{amount:'20.00'}];value.structuredContent.row_count=2;value._meta['sql-safety-executor/apps'].ui={columns:{amount:{label:'Amount',format:'decimal'}}};
 const {view}=await mount(page,value);await view.getByRole('button',{name:'Amount',exact:true}).click();await expect(view.locator('tbody tr').first()).toHaveText('20.00');
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#json').click();expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual([{amount:'20.00'},{amount:'100.00'}]);
});
test('MySQL-shaped result preserves exact values, details, and exports of hidden columns',async({page})=>{
 const value=structuredClone(initial);
 const longText='First line\n'+'Detailed customer note. '.repeat(110)+'Last line';
 const large={$type:'integer',value:'9007199254740993'};
 const binary={$type:'binary',encoding:'base64',data:'AQIDBA=='};
 const nonfinite={$type:'float',value:'Infinity'};
 const rows=[
  {customer_id:'00123',amount:'100.0010',balance:large,missing:null,empty:'',notes:longText,payload:{valid:false,nested:[null,0]},blob:binary,special:nonfinite},
  {customer_id:'00456',amount:'20.0000',balance:9007199254740991,missing:0,empty:'kept',notes:'short'},
 ];
 value.structuredContent={success:true,data:rows,row_count:2,total_rows:2,truncated:false,connection_id:'reporting',db_type:'mysql'};
 const context=value._meta['sql-safety-executor/apps'];
 context.connection_id='reporting';
 context.db_type='mysql';
 context.ui={
  columns:{customer_id:{label:'Customer ID'},amount:{label:'Amount'},notes:{label:'Notes'},payload:{label:'Payload'}},
  table:{priority_columns:['customer_id','amount','balance','missing','empty','notes','blob','special']},
 };
 const calls:unknown[]=[];
 const {view,pageErrors}=await mount(page,value,{},async params=>{calls.push(params);return value;});
 await expect(view.locator('#connection')).toContainText(/mysql/i);
 await expect(view.locator('tbody')).toContainText('00123');
 await expect(view.locator('tbody')).toContainText('9007199254740993');
 await expect(view.locator('tbody tr').first().locator('td').nth(3)).toHaveText('NULL');
 await expect(view.locator('tbody tr').first().locator('td').nth(4)).toContainText('""');
 await expect(view.locator('tbody')).toContainText(/binary|BLOB/i);
 await expect(view.locator('tbody')).toContainText(/∞|Infinity/);
 const detailButton=view.getByRole('button',{name:'View Notes details for row 1',exact:true});
 await detailButton.focus();
 await detailButton.press('Enter');
 await expect(view.getByRole('dialog',{name:/Notes/})).toBeVisible();
 await expect(view.locator('#cell-detail-text')).toContainText('First line');
 await expect(view.locator('#cell-detail-text')).toContainText('Last line');
 await view.locator('#cell-detail-close').click();
 await expect(view.locator('#cell-detail')).toBeHidden();
 await expect(detailButton).toBeFocused();

 await view.locator('#chart-details summary').click();
 await view.locator('#chart-type').selectOption('bar');
 await view.locator('#chart-x').selectOption({label:'Customer ID'});
 await view.locator('#chart-y').selectOption({label:'Amount'});
 await expect(view.locator('#chart-note')).toContainText('No plottable values');
 await expect(view.locator('canvas')).toBeHidden();
 await view.locator('#column-settings summary').click();
 await expect(view.getByRole('checkbox',{name:'Show Payload',exact:true})).not.toBeChecked();
 await view.getByRole('combobox',{name:'Format for Amount',exact:true}).selectOption('numeric');
 await expect(view.locator('canvas')).toBeVisible();
 await expect(view.locator('#chart-note')).toContainText('approximate');
 const amount=view.getByRole('button',{name:'Amount',exact:true});
 await amount.focus();
 await amount.press('Enter');
 await expect(amount).toBeFocused();
 await expect(view.locator('th[aria-sort]')).toHaveAttribute('aria-sort','ascending');
 await expect(view.locator('tbody tr').first()).toContainText('20.0000');
 await amount.press('Enter');
 await expect(amount).toBeFocused();
 await expect(view.locator('th[aria-sort]')).toHaveAttribute('aria-sort','descending');
 await expect(view.locator('tbody tr').first()).toContainText('100.0010');
 await view.getByRole('checkbox',{name:'Show Payload',exact:true}).check();
 await expect(view.getByRole('button',{name:'Payload',exact:true})).toBeVisible();
 await view.getByRole('checkbox',{name:'Show Payload',exact:true}).uncheck();
 await expect(view.getByRole('button',{name:'Payload',exact:true})).toHaveCount(0);
 await view.getByText('Export returned data',{exact:true}).click();
 await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual(rows);
 expect(calls).toEqual([]);
 expect(pageErrors).toEqual([]);
});
test('same-Skill requery keeps local display choices and clears the old filter',async({page})=>{
 const calls:unknown[]=[];
 const {view}=await mount(page,initial,{},async params=>{
  calls.push(params);
  return request(params.name,params.arguments);
 });
 await view.locator('#column-settings summary').click();
 await view.getByRole('checkbox',{name:'Show month',exact:true}).uncheck();
 await view.locator('#chart-details summary').click();
 await view.locator('#chart-type').selectOption('bar');
 await expect(view.locator('canvas')).toBeVisible();
 await view.locator('#page-size').selectOption('10');
 await view.locator('#search').fill('2026-01');
 await expect(view.locator('tbody tr')).toHaveCount(1);
 expect(calls).toHaveLength(0);

 await openParameters(view);
 await view.locator('[name=minimum]').fill('20');
 await view.locator('#rerun').click();
 await expect(view.locator('tbody tr')).toHaveCount(2);
 expect(calls).toHaveLength(1);
 expect(calls[0]).toMatchObject({name:'execute_query_skill',arguments:{skill_name:'browser-report',params:{minimum:'20'},connection_id:'browser'}});
 await expect(view.locator('#search')).toHaveValue('');
 await expect(view.locator('#page-size')).toHaveValue('10');
 await expect(view.getByRole('checkbox',{name:'Show month',exact:true})).not.toBeChecked();
 await expect(view.locator('#chart-details')).toHaveJSProperty('open',true);
 await expect(view.locator('#chart-type')).toHaveValue('bar');
 await view.locator('#chart-details summary').click();
 await expect(view.locator('canvas')).toBeHidden();
 await view.locator('#reset-display').click();
 await expect(view.getByRole('checkbox',{name:'Show month',exact:true})).toBeChecked();
 await expect(view.locator('#page-size')).toHaveValue('25');
});
test('narrow viewer applies initial and updated Host themes while keeping table scroll local',async({page})=>{
 await page.setViewportSize({width:320,height:760});
 await page.emulateMedia({colorScheme:'dark'});
 const value=structuredClone(initial);
 for(const row of value.structuredContent.data){
  for(let index=0;index<14;index++)row['metric_'+index]=index;
 }
 const calls:unknown[]=[];
 const color='rgb(248, 243, 230)';
 const {view,pageErrors}=await mount(page,value,{hostContext:{
  theme:'light',styles:{variables:{'--color-background-primary':color}},
 }},async params=>{calls.push(params);return value;});
 const root=view.locator('html');
 await expect(root).toHaveAttribute('data-theme','light');
 await expect(root).toHaveCSS('background-color',color);
 await expect.poll(()=>view.locator('#table-wrap').evaluate(node=>node.scrollWidth > node.clientWidth)).toBe(true);
 expect(await root.evaluate(node=>({width:window.innerWidth,overflow:node.scrollWidth > window.innerWidth + 1}))).toEqual({width:320,overflow:false});
 await openParameters(view);
 await view.locator('[name=minimum]').fill('12');
 await view.locator('#search').fill('2026');
 await view.locator('#chart-details summary').click();
 await expect(view.locator('canvas')).toBeVisible();

 await page.evaluate(()=>window.testBridge.setHostContext({theme:'dark',styles:{}}));
 await expect(root).toHaveAttribute('data-theme','dark');
 await expect(root).not.toHaveCSS('background-color',color);
 expect(await root.evaluate(node=>(node as HTMLElement).style.getPropertyValue('--color-background-primary'))).toBe('');
 await expect(view.locator('[name=minimum]')).toHaveValue('12');
 await expect(view.locator('#search')).toHaveValue('2026');
 await expect(view.locator('canvas')).toBeVisible();
 await page.emulateMedia({colorScheme:'dark',forcedColors:'active'});
 await expect.poll(()=>root.evaluate(()=>matchMedia('(forced-colors: active)').matches)).toBe(true);
 await view.locator('#column-settings summary').press('Tab');
 await expect(view.locator('#table-wrap')).toBeFocused();
 await expect(view.locator('#table-wrap')).not.toHaveCSS('outline-style','none');
 expect(calls).toEqual([]);
 expect(pageErrors).toEqual([]);
});
test('special columns, HTML, local pagination/filter/export and host download refusal',async({page})=>{
 const rows=Array.from({length:31},(_,i)=>JSON.parse(JSON.stringify({n:i,'data.x':'=1+2',text:i===0?'<img src=x onerror="window.polluted=true">':'row '+i}).replace('"data.x"','"__proto__"')));
 const value=structuredClone(initial);value.structuredContent={success:true,data:rows,row_count:31,total_rows:99,truncated:true,truncation_note:'Showing 31/99 fetched rows.'};delete value._meta['sql-safety-executor/apps'];
 const {view,pageErrors}=await mount(page,value,{download:true});await expect(view.locator('#scope')).toContainText('truncated');await expect(view.locator('thead')).toContainText('__proto__');await expect(view.locator('tbody img')).toHaveCount(0);
 await view.locator('#next').click();await expect(view.locator('#page')).toContainText('Page 2');
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#json').click();expect(JSON.parse(await view.locator('#export-text').inputValue())).toHaveLength(31);await expect(view.locator('#export-download-status')).toContainText('declined');await expect(view.locator('#export-status')).toContainText('JSON');await expect(view.locator('#copy')).toBeEnabled();expect(await page.evaluate(()=>(window as any).testDownloads.length)).toBe(1);
 await view.locator('#search').fill('row 3');await expect(view.locator('#counts')).toContainText('filtered: 2');await view.locator('#csv').click();expect(await view.locator('#export-text').inputValue()).toContain("'=1+2");expect(pageErrors).toEqual([]);
});
test('SQLite empty column name filters only that column and preserves the export key', async ({page}) => {
 const value = await request('query', {sql: 'SELECT * FROM empty_column_labels ORDER BY other', connection_id: 'browser'});
 const rows = [{'': 'match', other: 'alpha'}, {'': 'different', other: 'match'}];
 expect(value.structuredContent.data).toEqual(rows);
 const {view} = await mount(page, value);
 await expect(view.locator('thead').getByRole('button', {name: '(Empty column name)', exact: true})).toBeVisible();
 await view.locator('#filter-details summary').click();
 const filterColumn = view.locator('#filter-column');
 await filterColumn.selectOption({label: '(Empty column name)'});
 await view.locator('#filter').fill('match');
 await view.getByText('Export returned data', {exact: true}).click();
 await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual([rows[0]]);

 await filterColumn.selectOption({label: 'All columns'});
 await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual(rows);
});
test('typed bool, enum, large integer and omitted optional fields',async({page})=>{
 const value=structuredClone(initial);value._meta['sql-safety-executor/apps'].parameter_schema={empty:{type:'str',required:true},enabled:{type:'bool',required:false},region:{type:'str',required:false,enum:['','east']},large:{type:'int',required:true,enum:[{$type:'integer',value:'9007199254740993'}]}};value._meta['sql-safety-executor/apps'].parameters={empty:'',large:{$type:'integer',value:'9007199254740993'}};
 const calls:any[]=[];const {view}=await mount(page,value,{},async params=>{calls.push(params);return value;});
 await openParameters(view);
 await view.locator('#rerun').click();await expect.poll(()=>calls.length).toBe(1);expect(calls[0].arguments.params).toEqual({empty:'',large:'9007199254740993'});
 await view.getByRole('checkbox',{name:'Include enabled',exact:true}).check();await view.locator('[name=enabled]').selectOption('0');await view.getByRole('checkbox',{name:'Include region',exact:true}).check();await view.locator('[name=region]').selectOption('0');await view.locator('#rerun').click();await expect.poll(()=>calls.length).toBe(2);expect(calls[1].arguments.params).toEqual({empty:'',enabled:false,region:'',large:'9007199254740993'});
});
test('viewer work limits and mismatched chart declarations degrade visibly',async({page})=>{
 const value=structuredClone(initial);value.structuredContent.data=Array.from({length:5001},(_,i)=>({x:i,text:i===0?'long'.repeat(1000):'row '+i}));value.structuredContent.row_count=5001;value._meta['sql-safety-executor/apps'].ui.chart={type:'line',x:'absent',y:'revenue',initially_open:true};
 const {view,pageErrors}=await mount(page,value);await expect(view.locator('#scope')).toContainText('first 5000');
 await expect(view.locator('#chart-details')).toHaveJSProperty('open',false);
 await view.locator('#chart-details summary').click();await expect(view.locator('#chart-note')).toContainText('not in this result');
 await expect(view.getByRole('button',{name:'View text details for row 1',exact:true})).toBeVisible();
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#export-scope').selectOption('all');await view.locator('#json').click();await expect(view.locator('#export-status')).toContainText('Export limit');await expect(view.locator('#error')).toBeHidden();expect(pageErrors).toEqual([]);
});
test('host cancellation before the first response stops the waiting message',async({page})=>{
 const {view}=await mount(page,initial,{holdResult:true});
 await expect(view.locator('#connection')).toHaveText('Waiting for a query result.');
 await page.evaluate(()=>window.testBridge.sendToolCancelled({reason:'Cancelled'}));
 await expect(view.locator('#error')).toContainText('cancellation');
 await expect(view.locator('#connection')).toHaveText('No usable result received.');
 await expect(view.locator('#results')).toBeHidden();
});
test('first failure ends waiting; a later empty success and a failed refresh stay distinct',async({page})=>{
 const {view,pageErrors}=await mount(page,initial,{holdResult:true});
 await page.evaluate(()=>window.testBridge.sendToolResult({content:[],structuredContent:{success:false,error:'Read denied.'}}));
 const heading=view.locator('#connection');
 await expect(view.locator('#error')).toHaveText('Read denied.');
 await expect(heading).toHaveText('No usable result received.');
 await expect(view.locator('#results')).toBeHidden();
 await expect(view.locator('#stale')).toBeHidden();
 const empty=await request('query',{sql:'SELECT month FROM sales WHERE 1=0',connection_id:'browser'});
 expect(empty.structuredContent.success).toBe(true);
 await page.evaluate(value=>window.testBridge.sendToolResult(value),empty);
 await expect(view.locator('#error')).toBeHidden();
 await expect(heading).toContainText('browser');
 await expect(view.locator('tbody')).toContainText('No rows returned.');
 const alias=await heading.innerText();
 await page.evaluate(()=>window.testBridge.sendToolResult({isError:true,content:[{type:'text',text:'Next read failed.'}]}));
 await expect(view.locator('#error')).toHaveText('Next read failed.');
 await expect(view.locator('#stale')).toBeVisible();
 await expect(heading).toHaveText(alias);
 expect(pageErrors).toEqual([]);
});
test('initialization timeout reports failure',async({page})=>{
 const {view}=await mount(page,initial,{rejectInit:true});await expect(view.locator('#error')).toContainText('initialization failed',{timeout:15000});await expect(view.locator('#rerun')).toBeDisabled();
 await expect(view.locator('#connection')).toHaveText('No usable result received.');
});
test('initialization failure retains received rows; collapsing disconnected export releases only its cache',async({page})=>{
 const calls:unknown[]=[];const {view,pageErrors}=await mount(page,initial,{rejectInit:true},async params=>{calls.push(params);return initial;});
 // A deliberate pre-init result reaches the same disconnected cleanup after
 // handshake timeout; this does not simulate an actual Host transport closure.
 await page.evaluate(()=>{document.querySelector<HTMLIFrameElement>('#viewer')!.contentWindow!.postMessage({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:(window as any).testInitial},'*');});
 await expect(view.locator('#results')).toBeVisible();
 const summary=view.getByText('Export returned data',{exact:true});await summary.click();await view.locator('#json').click();
 const expected=await view.locator('#export-text').inputValue();expect(JSON.parse(expected)).toEqual(initial.structuredContent.data);
 await expect(view.locator('#error')).toContainText('initialization failed',{timeout:15000});await expect(view.locator('#chart-type')).toBeDisabled();
 await expect(view.locator('#export-text')).toHaveValue(expected);await summary.click();await expect(view.locator('#export-text')).toHaveValue('');await expect(view.locator('#export-output')).toBeHidden();
 await expect(view.locator('tbody tr')).toHaveCount(3);await summary.click();await view.locator('#json').click();await expect(view.locator('#export-text')).toHaveValue(expected);
 await expect(view.locator('#rerun')).toBeDisabled();expect(calls).toEqual([]);expect(pageErrors).toEqual([]);
});
test('heterogeneous rows cannot silently lose a column in CSV export',async({page})=>{
 const value=structuredClone(initial);value.structuredContent.data=Array.from({length:101},(_,i)=>({['column'+i]:i}));value.structuredContent.row_count=101;
 const {view}=await mount(page,value);await expect(view.locator('#scope')).toContainText('first 100 columns');await view.getByText('Export returned data',{exact:true}).click();await view.locator('#csv').click();await expect(view.locator('#export-status')).toContainText(/use JSON/i);await view.locator('#json').click();expect(JSON.parse(await view.locator('#export-text').inputValue())).toHaveLength(101);
});
test('each export replaces previous output and errors while keeping a query error visible',async({page})=>{
 const value=structuredClone(initial);
 const wideRow=Object.fromEntries(Array.from({length:101},(_,i)=>['column'+i,i]));
 value.structuredContent.data=[wideRow];value.structuredContent.row_count=1;
 const {view}=await mount(page,value,{},async()=>({isError:true,content:[{type:'text',text:'Query was denied.'}]}));
 await openParameters(view);
 await view.locator('#rerun').click();
 await expect(view.locator('#error')).toHaveText('Query was denied.');
 await view.getByText('Export returned data',{exact:true}).click();

 await view.locator('#csv').click();
 await expect(view.locator('#export-status')).toContainText(/use JSON/i);
 await expect(view.locator('#export-status')).toBeVisible();
 await expect(view.locator('#copy')).toBeDisabled();
 await view.locator('#json').click();
 await expect(view.locator('#export-status')).toContainText('JSON');
 await expect(view.locator('#export-status')).not.toContainText(/use JSON/i);
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toEqual([wideRow]);
 await expect(view.locator('#copy')).toBeEnabled();
 await view.locator('#csv').click();
 await expect(view.locator('#export-status')).toContainText(/use JSON/i);
 await expect(view.locator('#export-output')).toBeHidden();
 await expect(view.locator('#export-text')).toHaveValue('');
 await expect(view.locator('#copy')).toBeDisabled();
 await expect(view.locator('#error')).toBeVisible();
 await expect(view.locator('#error')).toHaveText('Query was denied.');
});
test('late Host download replies cannot replace feedback for a newer or cleared export',async({page})=>{
 const {view}=await mount(page,initial,{download:true});
 await page.evaluate(()=>{
  const pending=new Map<number,(response:{isError:boolean})=>void>();
  window.testBridge.ondownloadfile=params=>{
   const count=window.testDownloads.push(params);
   return new Promise<{isError:boolean}>(resolve=>{pending.set(count,resolve);});
  };
  window.replyToDownload=(count,isError)=>{
   pending.get(count)!({isError});pending.delete(count);
  };
 });
 const reply=async(count:number,isError:boolean)=>{
  await page.evaluate(async({count,isError})=>{
   window.replyToDownload(count,isError);
   for(let i=0;i<4;i++)await new Promise(resolve=>requestAnimationFrame(resolve));
  },{count,isError});
 };
 const downloadCount=()=>page.evaluate(()=>window.testDownloads.length);
 await view.getByText('Export returned data',{exact:true}).click();
 await view.locator('#csv').click();
 await expect.poll(downloadCount).toBe(1);
 await view.locator('#json').click();
 await expect.poll(downloadCount).toBe(2);
 await reply(2,false);
 await expect(view.locator('#export-download-status')).toContainText('accepted');
 await reply(1,true);
 await expect(view.locator('#export-download-status')).toContainText('accepted');
 await expect(view.locator('#export-status')).toContainText('JSON');
 await expect(view.locator('#error')).toBeHidden();

 await view.locator('#csv').click();
 await expect.poll(downloadCount).toBe(3);
 await view.locator('#export-scope').selectOption('all');
 await expect(view.locator('#export-status')).toBeEmpty();
 await expect(view.locator('#copy')).toBeDisabled();
 await expect(view.locator('#export-text')).toHaveValue('');
 await reply(3,true);
 await expect(view.locator('#export-download-status')).toBeEmpty();
 await expect(view.locator('#error')).toBeHidden();
});
test('search invalidates the copyable export before applying its debounced filter',async({page})=>{
 const {view}=await mount(page);
 await view.getByText('Export returned data',{exact:true}).click();
 await view.locator('#json').click();
 await expect(view.locator('#copy')).toBeEnabled();
 const immediate=await view.locator('#search').evaluate((search:HTMLInputElement)=>{
  search.value='2026-02';
  search.dispatchEvent(new Event('input',{bubbles:true}));
  return {
   copyDisabled:document.querySelector<HTMLButtonElement>('#copy')!.disabled,
   exportText:document.querySelector<HTMLTextAreaElement>('#export-text')!.value,
  };
 });
 expect(immediate).toEqual({copyDisabled:true,exportText:''});
 await view.locator('#json').click();
 expect(JSON.parse(await view.locator('#export-text').inputValue())).toHaveLength(1);
});
test('a late clipboard failure cannot replace feedback or focus for a newer export',async({page})=>{
 const {view}=await mount(page);
 const frame=page.frames().find(frame=>frame.url().endsWith('/viewer.html'))!;
 await frame.evaluate(()=>{
  const state:ClipboardState={writes:[],rejectFirst:()=>{}};
  window.testClipboard=state;
  Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
   writeText:(text:string)=>{
    const count=state.writes.push(text);
    if(count===1)return new Promise<void>((_,reject)=>{
     state.rejectFirst=()=>reject(new Error('Clipboard permission denied.'));
    });
    return Promise.resolve();
   },
  }});
 });
 const written=()=>frame.evaluate(()=>window.testClipboard.writes);
 await view.getByText('Export returned data',{exact:true}).click();
 await view.locator('#json').click();
 const json=await view.locator('#export-text').inputValue();
 await view.locator('#copy').click();
 expect(await written()).toEqual([json]);

 await view.locator('#csv').click();
 const csv=await view.locator('#export-text').inputValue();
 await expect(view.locator('#copy')).toBeDisabled();
 await frame.evaluate(async()=>{
  window.testClipboard.rejectFirst();
  await new Promise<void>(resolve=>queueMicrotask(resolve));
 });
 await expect(view.locator('#export-copy-status')).toBeEmpty();
 await expect(view.locator('#export-text')).not.toBeFocused();
 await expect(view.locator('#copy')).toBeEnabled();
 await view.locator('#copy').click();
 await expect(view.locator('#export-copy-status')).toContainText('copied');
 const copied=await written();
 expect(copied).toHaveLength(2);
 expect(copied[0]).toBe(json);
 expect(copied[1]).toContain('\r\n');
 expect(copied[1].replaceAll('\r\n','\n')).toBe(csv);
});
test('Host harness denies model-only tools before forwarding to Python',async({page})=>{
 const forwarded:any[]=[];await mount(page,initial,{},async params=>{forwarded.push(params);return initial;});
 const frame=page.frames().find(frame=>frame.url().endsWith('/viewer.html'))!;
 for(const name of ['query','reload_skills']){
  const response:any=await frame.evaluate(name=>new Promise(resolve=>{
   const id=name==='query'?991:992;const listener=(event:MessageEvent)=>{if(event.data?.id===id&&!event.data?.method){window.removeEventListener('message',listener);resolve(event.data);}};
   window.addEventListener('message',listener);window.parent.postMessage({jsonrpc:'2.0',id,method:'tools/call',params:{name,arguments:{}}},'*');
  }),name);
  expect(response.error).toBeTruthy();expect(response.error.message).toContain('not visible');
 }
 expect(forwarded).toEqual([]);
});
test('Host teardown responds repeatedly, clears retained data and stops size reporting',async({page})=>{
 const {view,pageErrors}=await mount(page);
 await view.getByText('Export returned data',{exact:true}).click();await view.locator('#json').click();
 await expect(view.locator('#export-text')).not.toHaveValue('');
 for(let i=0;i<2;i++)expect(await page.evaluate(async()=>await (window as any).testBridge.teardownResource({},{timeout:2000}))).toEqual({});
 await expect(view.locator('#connection-status')).toContainText('released at the host');
 await expect(view.locator('#results')).toBeHidden();await expect(view.locator('#parameters')).toBeHidden();
 await expect(view.locator('tbody tr')).toHaveCount(0);await expect(view.locator('#fields').locator('input,select')).toHaveCount(0);await expect(view.locator('#export-text')).toHaveValue('');await expect(view.locator('#rerun')).toBeDisabled();
 const count=await page.evaluate(()=>(window as any).testSizes.length);
 await page.frames().find(frame=>frame.url().endsWith('/viewer.html'))!.evaluate(()=>{document.body.style.minHeight='1900px';});
 await page.evaluate(async()=>{for(let i=0;i<4;i++)await new Promise(resolve=>requestAnimationFrame(resolve));});
 expect(await page.evaluate(()=>(window as any).testSizes.length)).toBe(count);expect(pageErrors).toEqual([]);
});
test('teardown stops local waiting and ignores a late query response',async({page})=>{
 let release!:()=>void,entered=false;
 const {view}=await mount(page,initial,{},async params=>{const result=await request(params.name,params.arguments);entered=true;await new Promise<void>(resolve=>{release=resolve;});return result;});
 await openParameters(view);
 await view.locator('[name=minimum]').fill('20');await view.locator('#rerun').click();await expect.poll(()=>entered).toBe(true);
 try{expect(await page.evaluate(async()=>await (window as any).testBridge.teardownResource({},{timeout:2000}))).toEqual({});}finally{release();}
 await expect(view.locator('#results')).toBeHidden();await expect(view.locator('tbody tr')).toHaveCount(0);
 await page.evaluate(async()=>{for(let i=0;i<4;i++)await new Promise(resolve=>requestAnimationFrame(resolve));});
 await expect(view.locator('#connection-status')).toContainText('released at the host');await expect(view.locator('#error')).toBeHidden();await expect(view.locator('tbody tr')).toHaveCount(0);
});
test('visibility changes retain the view; pagehide releases data as a fallback',async({page})=>{
 const {view}=await mount(page);const frame=page.frames().find(frame=>frame.url().endsWith('/viewer.html'))!;
 await frame.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'));});
 await expect(view.locator('#results')).toBeVisible();await expect(view.locator('#rerun')).toBeEnabled();
 await frame.evaluate(()=>{window.dispatchEvent(new Event('pagehide'));});
 await expect(view.locator('#results')).toBeHidden();await expect(view.locator('tbody tr')).toHaveCount(0);await expect(view.locator('#connection-status')).toContainText('leaving the page');await expect(view.locator('#rerun')).toBeDisabled();
});

test('business notes stay with the accepted result and distinguish filters and clipping from no activity',async({page})=>{
 const result=structuredClone(identity.monthly_result);
 result._meta['sql-safety-executor/apps'].ui.metric_note='<strong>All orders</strong>';
 const {view}=await mount(page,result);
 await expect(view.locator('#metric-note')).toHaveText('<strong>All orders</strong>');
 await expect(view.locator('#metric-note strong')).toHaveCount(0);
 await view.locator('#search').fill('never-a-matching-date');
 await expect(view.locator('tbody')).toContainText(/match/i);
 await expect(view.locator('#empty-note')).toBeHidden();
 const show=async(value:unknown)=>page.evaluate(params=>{
  document.querySelector<HTMLIFrameElement>('#viewer')!.contentWindow!.postMessage(
   {jsonrpc:'2.0',method:'ui/notifications/tool-result',params},'*');
 },value);
 Object.assign(result.structuredContent,{data:[],row_count:0,truncated:true,total_rows:5});
 await show(result);
 await expect(view.locator('tbody')).toContainText('No rows fit');
 await expect(view.locator('#empty-note')).toBeHidden();
 Object.assign(result.structuredContent,{truncated:false,total_rows:0});
 await show(result);
 await expect(view.locator('#empty-note')).toContainText('No orders');
 await show(initial);
 await expect(view.locator('#empty-note')).toHaveText('');
 await expect(view.locator('#metric-note')).toHaveText('');
});
