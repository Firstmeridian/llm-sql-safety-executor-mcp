import test from 'node:test';
import assert from 'node:assert/strict';
import {ViewLifecycle,startSizeReporter} from '../src/lifecycle.ts';
import {columnNames,columnSelection,columnPresentation,presentCell,filteredRows,chartData,exportCsv,exportJson,cellText,LIMITS} from '../src/model.ts';
test('special column names and HTML remain inert data',()=>{
 const rows=[JSON.parse('{"__proto__":"<img src=x onerror=alert(1)>","constructor":"value","data.x":2}')];
 assert.deepEqual(columnNames(rows),['__proto__','constructor','data.x']);
 assert.equal(filteredRows(rows,columnNames(rows),'onerror',undefined,'',null,false).length,1);
 assert.equal(({} as Record<string,unknown>).polluted,undefined);
});
test('mixed integers sort without precision loss and exports retain tags',()=>{
 const rows=[{n:{$type:'integer',value:'9007199254740993'}},{n:2},{n:10},{n:{$type:'integer',value:'-9007199254740993'}}];
 assert.deepEqual(filteredRows(rows,['n'],'',undefined,'','n',false).map(r=>cellText(r.n)),['-9007199254740993','2','10','9007199254740993']);
 assert.deepEqual(JSON.parse(exportJson(rows)),rows);
 const mixed=[{n:-1.5},{n:{$type:'integer',value:'-9007199254740993'}},{n:2.5}];
 assert.deepEqual(filteredRows(mixed,['n'],'',undefined,'','n',false).map(r=>cellText(r.n)),['-9007199254740993','-1.5','2.5']);
});
test('missing special-name cells never use inherited values',()=>{
 const rows=[JSON.parse('{"constructor":"present","__proto__":3}'),{}];
 assert.equal(filteredRows(rows,['constructor'],'function',undefined,'',null,false).length,0);
 assert.equal(exportCsv(rows,['constructor','__proto__']),'"constructor","__proto__"\r\n"present","3"\r\n"",""\r\n');
 assert.deepEqual(chartData(rows,'constructor','__proto__',false).labels,['present','']);
});
test('a column named by the empty string can be filtered independently', () => {
 const rows = [{'': 'match', other: 'alpha'}, {'': 'different', other: 'match'}];
 const columns = columnNames(rows);
 assert.deepEqual(filteredRows(rows, columns, '', '', 'match', null, false), [rows[0]]);
 assert.deepEqual(filteredRows(rows, columns, '', undefined, 'match', null, false), rows);
});
test('CSV quotes fields/headings and changes dangerous text only',()=>{
 const result=exportCsv([{'=header':'=1+2',text:'a,"b"\nc',negative:-5}],['=header','text','negative']);
 assert.equal(result,'"\'=header","text","negative"\r\n"\'=1+2","a,""b""\nc","-5"\r\n');
});
test('JSON export counts brackets and complete separators at the text limit', () => {
 const emptyValue = {value: ''};
 const singleValue = 'x'.repeat(LIMITS.exportChars - JSON.stringify([emptyValue]).length);
 assert.equal(exportJson([{value: singleValue}]).length, LIMITS.exportChars);
 assert.equal(exportJson([]), '[]');

 const regularRow = {value: 'x'.repeat(786)};
 const rows = Array.from({length: LIMITS.rows - 1}, () => regularRow);
 const fixedSize = 2 + rows.length * (JSON.stringify(regularRow).length + 2)
  + JSON.stringify(emptyValue).length;
 const finalValue = '🙂' + 'x'.repeat(LIMITS.exportChars - fixedSize - 2);
 assert.equal(exportJson([...rows, {value: finalValue}]).length, LIMITS.exportChars);
 assert.throws(() => exportJson([...rows, {value: finalValue + 'x'}]), /viewer text limit/);
});
test('CSV export applies the text limit to headers and fully escaped rows', () => {
 const protectedHeader = '="🙂"' + 'x'.repeat(LIMITS.exportChars - '"\'=""🙂"""\r\n'.length);
 assert.equal(exportCsv([], [protectedHeader]).length, LIMITS.exportChars);
 assert.throws(() => exportCsv([], [protectedHeader + 'x']), /viewer text limit/);

 const value = 'x'.repeat(LIMITS.exportChars - '"value"\r\n""""\r\n'.length) + '"';
 assert.equal(exportCsv([{value}], ['value']).length, LIMITS.exportChars);
 assert.throws(() => exportCsv([{value: value + 'x'}], ['value']), /viewer text limit/);
});
test('explicit decimal formats sort precisely and keep invalid values in one final bucket',()=>{
 const values=['100.00','20.00','-0.001','0','0.0001','-9007199254740993.0001','9007199254740993.0002','9007199254740993.0001','1e-999999','2e999999','invalid','1e999999999'];
 const rows=values.map(n=>({n}));
 const sorted=filteredRows(rows,['n'],'',undefined,'','n',false,'decimal').map(r=>r.n);
 assert.deepEqual(sorted,['-9007199254740993.0001','-0.001','0','1e-999999','0.0001','20.00','100.00','9007199254740993.0001','9007199254740993.0002','2e999999','1e999999999','invalid']);
 const descending=filteredRows(rows,['n'],'',undefined,'','n',true,'decimal').map(r=>r.n);
 assert.deepEqual(descending.slice(0,10),sorted.slice(0,10).reverse());
 assert.equal(filteredRows([{n:'100.00'},{n:'20.00'}],['n'],'',undefined,'','n',false)[0].n,'100.00');
});
test('local filter and graph use all filtered rows rather than page slices',()=>{
 const rows=Array.from({length:51},(_,i)=>({x:i,y:i%2?'2.500':null}));
 const selected=filteredRows(rows,['x','y'],'','y','2.500',null,false);
 const formats={x:columnPresentation(rows,'x'),y:columnPresentation(rows,'y','decimal')};
 assert.equal(selected.length,25);assert.equal(chartData(selected,'x','y',true,formats).points.length,25);
 assert.equal(JSON.parse(exportJson(selected)).length,25);
});
test('charts do not plot tagged/nonfinite/binary/unsafe integers and preserve null gaps',()=>{
 const rows=[
  {x:'a',y:{$type:'integer',value:'9007199254740993'}},
  {x:'b',y:null},
  {x:'c',y:'1.2300'},
  {x:'d',y:{$type:'binary',encoding:'base64',data:'YWJj'}},
  {x:'e',y:{$type:'float',value:'Infinity'}},
  {x:'f',y:'1e-324'},
  {x:'g',y:'9007199254740992'},
  {x:'h',y:'1.00000000000000001'},
  {x:'i',y:'00.00'},
 ];
 const formats={x:columnPresentation(rows,'x'),y:columnPresentation(rows,'y','decimal')};
 const data=chartData(rows,'x','y',false,formats);
 assert.deepEqual(data.points.map(point=>point.y),[null,null,1.23,null,null,null,null,1,0]);
 assert.deepEqual(data.labels,rows.map(row=>row.x));
 assert.equal(data.skipped,6);
 assert.equal(data.plotted,3);
 assert.equal(data.approximated,2);
 assert.equal(rows[2].y,'1.2300');
});
test('raw numeric-looking identifiers are text until the user or Skill explicitly opts in',()=>{
 const rows=[{code:'120',measure:'100.0010'},{code:'00123',measure:'20.00'}];
 const automatic=columnPresentation(rows,'measure');
 assert.equal(automatic.kind,'text');
 assert.deepEqual(
  filteredRows(rows,['code','measure'],'',undefined,'','measure',false,automatic).map(row=>row.measure),
  ['100.0010','20.00'],
 );
 assert.equal(chartData(rows,'code','measure',false).plotted,0);
 const formats={x:columnPresentation(rows,'code'),y:columnPresentation(rows,'measure',undefined,'numeric')};
 const sorted=filteredRows(rows,['code','measure'],'',undefined,'','measure',false,formats.y);
 assert.deepEqual(sorted.map(row=>row.measure),['20.00','100.0010']);
 assert.deepEqual(chartData(sorted,'code','measure',false,formats).labels,['00123','120']);
 assert.equal(chartData(sorted,'code','measure',true,formats).plotted,0);
 assert.equal(columnPresentation(rows,'measure','decimal','text').numericStrings,false);
 assert.deepEqual(JSON.parse(exportJson(rows)),rows);
 assert.equal(exportCsv(rows,['code','measure']),'"code","measure"\r\n"120","100.0010"\r\n"00123","20.00"\r\n');
});
test('sorting uses one column interpretation and keeps invalid and absent cells last',()=>{
 const native=Number(1000000000000000128n);
 const rows=[
  {n:null},
  {n:native},
  {},
  {n:{$type:'integer',value:'1000000000000000110'}},
  {n:{$type:'float',value:'NaN'}},
  {n:false},
  {n:0},
 ];
 const sortable=columnPresentation(rows,'n','decimal');
 assert.deepEqual(
  filteredRows(rows,['n'],'',undefined,'','n',true,sortable).map(row=>row.n),
  [native,rows[3].n,0,rows[4].n,false,null,undefined],
 );
 const mixed=[{n:2},{n:'15'},{n:10},{n:null},{}];
 const mixedFormat=columnPresentation(mixed,'n');
 assert.equal(mixedFormat.kind,'mixed');
 assert.deepEqual(
  filteredRows(mixed,['n'],'',undefined,'','n',false,mixedFormat).map(row=>row.n),
  [10,'15',2,null,undefined],
 );
});
test('only explicit calendar dates are parsed and invalid dates remain below valid ones',()=>{
 const rows=[{d:'2024-10-01'},{d:'2024-02-29'},{d:'2023-02-29'},{d:'2024-01-01\n'},{d:null}];
 const calendar=columnPresentation(rows,'d','date');
 assert.deepEqual(
  filteredRows(rows,['d'],'',undefined,'','d',false,calendar).map(row=>row.d),
  ['2024-02-29','2024-10-01','2023-02-29','2024-01-01\n',null],
 );
 const timestamp='2024-02-29T10:11:12.123456-05:30';
 assert.deepEqual(presentCell(timestamp,columnPresentation([],'t','datetime')),{text:timestamp,kind:'text'});
 assert.equal(presentCell('2024-02-29',calendar).kind,'date');
 assert.equal(presentCell('2023-02-29',calendar).kind,'text');
});
test('typed previews distinguish absent/empty values and lazily bound complex details',()=>{
 const format=columnPresentation([],'value');
 const preview=(value:unknown)=>presentCell(value,format);
 assert.deepEqual([null,undefined,'',false,0].map(value=>presentCell(value,{kind:'mixed',numericStrings:false}).kind),
  ['null','missing','empty','boolean','number']);
 assert.deepEqual(preview('00123'),{text:'00123',kind:'text'});
 assert.deepEqual(preview('{"id":1}'),{text:'{"id":1}',kind:'text'});
 const json={html:'<img src=x onerror=alert(1)>',long:'x'.repeat(LIMITS.searchChars+10)};
 assert.equal(preview(json).kind,'json');
 assert.match(preview(json).detail!(),/^\{"html":"<img/);
 assert.match(preview(json).detail!(),/\[display shortened\]$/);
 assert.deepEqual(JSON.parse(preview([0,false]).detail!()),[0,false]);
 assert.equal(preview({$type:'binary',encoding:'base64',data:'QQ=='}).text,'Binary · 1 byte');
 assert.equal(preview({$type:'binary',encoding:'base64',data:'AAA\n'}).kind,'json');
 assert.deepEqual(preview({$type:'float',value:'-Infinity'}),{text:'-Infinity',kind:'nonfinite'});
 assert.equal(preview('first line\nsecond line').detail!(),'first line\nsecond line');
});
test('viewer operations are bounded and all-row export refuses excess',()=>{
 const rows=Array.from({length:LIMITS.rows+1},(_,x)=>({x}));
 assert.equal(filteredRows(rows,['x'],'',undefined,'',null,false).length,LIMITS.rows);
 assert.throws(()=>exportJson(rows),/Export limit/);assert.equal(chartData(rows,'x','x',true).points.length,LIMITS.chartPoints);
});
test('union of heterogeneous row keys triggers the column limit',()=>{
 const rows=Array.from({length:101},(_,i)=>({['column'+i]:i}));
 assert.equal(columnSelection(rows).limited,true);assert.equal(columnSelection(rows).columns.length,100);
 assert.equal(columnSelection(rows.slice(0,100)).limited,false);
});
test('bridge disconnect aborts local calls once; later Host teardown disposes DOM listeners',()=>{
 const lifecycle=new ViewLifecycle();let stopped=0,disposed=0;
 lifecycle.addCleanup(()=>stopped++);lifecycle.addFinalCleanup(()=>disposed++);
 const pending=lifecycle.beginCall()!;
 assert.equal(lifecycle.stop('bridge-disconnected'),true);assert.equal(pending.signal.aborted,true);
 assert.equal(lifecycle.domSignal.aborted,false);assert.equal(lifecycle.disposed,false);assert.equal(lifecycle.beginCall(),null);
 assert.equal(lifecycle.stop('bridge-disconnected'),false);assert.equal(stopped,1);assert.equal(disposed,0);
 assert.equal(lifecycle.stop('host-teardown'),true);assert.equal(lifecycle.domSignal.aborted,true);assert.equal(disposed,1);
 assert.equal(lifecycle.stop('pagehide'),false);assert.equal(stopped,1);assert.equal(disposed,1);
});
test('completed calls are detached and late resource registration is cleaned immediately',()=>{
 const lifecycle=new ViewLifecycle(),completed=lifecycle.beginCall()!;lifecycle.finishCall(completed);
 let released=0;lifecycle.addCleanup(()=>{throw new Error('resource already unavailable');});lifecycle.addCleanup(()=>released++);
 lifecycle.stop('pagehide');assert.equal(completed.signal.aborted,false);assert.equal(released,1);
 lifecycle.addCleanup(()=>released++);lifecycle.addFinalCleanup(()=>released++);assert.equal(released,3);
});
function sizeFixture(send:()=>Promise<void>=async()=>{}){
 const frames=new Map<number,()=>void>();let next=0,disconnects=0;let queue=()=>{};let size={width:300,height:100};const sent:unknown[]=[],errors:unknown[]=[];
 const stop=startSizeReporter({measure:()=>size,observe:callback=>{queue=callback;return()=>disconnects++;},schedule:callback=>{frames.set(++next,callback);return next;},cancel:handle=>{frames.delete(handle);},send:async value=>{sent.push(value);await send();},onError:error=>errors.push(error)});
 return {stop,frames,sent,errors,queue:()=>queue(),resize:()=>{size={width:300,height:150};queue();},disconnects:()=>disconnects,tick:()=>{const batch=[...frames.values()];frames.clear();batch.forEach(callback=>callback());}};
}
test('size cleanup cancels the queued frame and rejects later observer callbacks',()=>{
 const view=sizeFixture();const queued=[...view.frames.values()][0];assert.equal(view.frames.size,1);
 view.stop();view.stop();view.queue();queued();assert.equal(view.frames.size,0);assert.equal(view.sent.length,0);assert.equal(view.disconnects(),1);
});
test('size notifications coalesce changes and do not repeat unchanged dimensions',async()=>{
 const view=sizeFixture();view.queue();view.queue();assert.equal(view.frames.size,1);view.tick();await Promise.resolve();
 view.queue();view.tick();assert.equal(view.sent.length,1);view.resize();view.resize();view.tick();assert.equal(view.sent.length,2);view.stop();
});
test('size send rejection is handled, including a rejection after cleanup',async()=>{
 const failing=sizeFixture(async()=>{throw new Error('bridge unavailable');});failing.tick();await new Promise(resolve=>setImmediate(resolve));assert.equal(failing.errors.length,1);failing.stop();
 let reject!:(error:Error)=>void;const late=sizeFixture(()=>new Promise((_,failure)=>{reject=failure;}));late.tick();late.stop();reject(new Error('late bridge rejection'));await new Promise(resolve=>setImmediate(resolve));assert.equal(late.errors.length,0);
});
