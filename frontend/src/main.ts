import {App} from '@modelcontextprotocol/ext-apps';
import {Chart,BarController,BarElement,LineController,LineElement,PointElement,ScatterController,CategoryScale,LinearScale,Tooltip,Legend,type ChartOptions} from 'chart.js';
import {
  LIMITS, has, record, ownCell, isIntegerTag, cellText, columnSelection, columnPresentation,
  presentCell, filteredRows, chartData, exportJson, exportCsv, parameterValue,
  type Row, type QueryContext, type Param, type Ui, type ColumnPresentation, type FormatOverride,
} from './model.ts';
import {ViewLifecycle,startSizeReporter,type StopReason} from './lifecycle.ts';
import {ViewerTheme} from './theme.ts';
import './style.css';
Chart.register(BarController,BarElement,LineController,LineElement,PointElement,ScatterController,CategoryScale,LinearScale,Tooltip,Legend);
const get=<T extends HTMLElement>(id:string)=>document.getElementById(id) as T;
const input=(id:string)=>get<HTMLInputElement>(id);
const select=(id:string)=>get<HTMLSelectElement>(id);
const button=(id:string)=>get<HTMLButtonElement>(id);
function el<K extends keyof HTMLElementTagNameMap>(tag:K,text?:string){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;return node;}
function showError(message:string){get('error').textContent=message;get('error').hidden=false;}
function clearError(){get('error').hidden=true;}
let rows:Row[]=[],columns:string[]=[],current:Row|null=null,context:QueryContext|null=null,ui:Ui|undefined;
let filtered:Row[]=[],page=0,pageSize=25,sort:string|null=null,descending=false,ready=false,toolsAllowed=false,busy=false,generation=0,columnsLimited=false;
type ChartType = 'line' | 'bar' | 'scatter';
type ChartSelection = {type: ChartType; x: string; y: string};
let chart: Chart<ChartType> | null = null;
let activeChart: ChartSelection | null = null;
let chartEdited = false;
let chartPresetIssue = '';
let preparedExport: {text: string; label: string} | null = null;
let copyPending = false;
let exportDownload: AbortController | null = null;
let directMode=false;
let queryCall:AbortController|null=null,formEvents=new AbortController();
let searchTimer: number | undefined;
let visibleColumns: string[] = [];
let visibilityEdited = false;
let lastDetailButton: HTMLButtonElement | null = null;
const formats = new Map<string, ColumnPresentation>();
const formatOverrides = new Map<string, FormatOverride>();
const lifecycle=new ViewLifecycle();
const theme = new ViewerTheme();
const chartDetails = get<HTMLDetailsElement>('chart-details');
const valueDialog = get<HTMLDialogElement>('cell-detail');
const defaultPageSize = Number(select('page-size').value);
const fields=new Map<string,{include:HTMLInputElement|null;control:HTMLInputElement|HTMLSelectElement;spec:Param;enumValues?:unknown[]}>();
const app=new App({name:'sql-safety-executor-result-viewer',version:'1.0.0'},{},{autoResize:false});
function columnHint(column: string) {
  return ui?.columns && has(ui.columns, column) ? ui.columns[column] : undefined;
}
function selectedLabel(column: string) {
  const info = columnHint(column);
  const label = info?.label ?? (column === '' ? '(Empty column name)' : column);
  return label + (info?.unit ? ' (' + info.unit + ')' : '');
}
function contextFrom(result:Row):QueryContext|null{
  const meta=result._meta;
  const value=record(meta)?meta['sql-safety-executor/apps']:undefined;
  return record(value)&&value.version===1&&typeof value.skill_name==='string'&&typeof value.connection_id==='string'&&record(value.parameter_schema)&&record(value.parameters)?value as QueryContext:null;
}
function payloadFrom(result:Row):Row{
  if(record(result.structuredContent))return result.structuredContent;
  if(Array.isArray(result.content))for(const block of result.content){if(record(block)&&block.type==='text'&&typeof block.text==='string'){try{const data:unknown=JSON.parse(block.text);if(record(data))return data;}catch{ /* Not a JSON result. */ }}}
  throw new Error('The host did not provide a supported query result.');
}
function setBusy(value:boolean){busy=value;button('rerun').disabled=!ready||!toolsAllowed||busy;button('rerun').textContent=busy?'Query running…':'Run query';}
function updateConnectionStatus() {
  if (!ready) return;
  get('connection-status').textContent = !toolsAllowed ? 'Connected for viewing. This host does not allow tools from the UI.'
    : context ? 'Connected · Re-query available' : 'Connected';
}
function markStale(message:string){get('stale').hidden=current===null;get('stale').textContent=message;}
function readFailed(message: string, previous: string) {
  showError(message);
  if (current === null) get('connection').textContent = 'No usable result received.';
  else markStale(previous);
}
function paramsSummary():string{return context?JSON.stringify(context.parameters):'the original query';}
function acceptResult(result: Row) {
  if (!lifecycle.active) return;
  if (result.isError === true) {
    const block = Array.isArray(result.content) ? result.content.find(item => record(item) && item.type === 'text') : null;
    readFailed(record(block) ? cellText(block.text) : 'Tool request failed.',
      'Tool request failed. Displayed rows still belong to ' + paramsSummary() + '.');
    return;
  }
  let data: Row;
  try {
    data = payloadFrom(result);
  } catch (error) {
    readFailed(String(error), 'The last successful result remains displayed.');
    return;
  }
  if (data.success !== true) {
    readFailed(cellText(data.error ?? 'Query rejected or failed.'),
      'Query failed. Displayed rows still belong to ' + paramsSummary() + '.');
    return;
  }
  if (!Array.isArray(data.data) || !data.data.slice(0, LIMITS.rows).every(record)) {
    readFailed('Unsupported row data.', 'The last successful result remains displayed.');
    return;
  }

  clearError();
  cancelSearchUpdate();
  resetExport();
  closeCellDetail();
  const nextContext = contextFrom(result);
  const sameSkill = context !== null && nextContext !== null
    && context.skill_name === nextContext.skill_name && context.connection_id === nextContext.connection_id;
  const previousChart = sameSkill && chartEdited ? selectedChart() : null;
  const chartWasOpen = chartDetails.open;
  current = data;
  rows = data.data as Row[];
  context = nextContext;
  ui = context?.ui;
  const selected = columnSelection(rows);
  columns = selected.columns;
  columnsLimited = selected.limited;
  if (!sameSkill) {
    visibilityEdited = false;
    formatOverrides.clear();
  }
  visibleColumns = visibilityEdited ? visibleColumns.filter(column => columns.includes(column)) : [];
  if (visibleColumns.length === 0) {
    visibilityEdited = false;
    visibleColumns = initialColumns();
  }
  for (const column of formatOverrides.keys()) {
    if (!columns.includes(column)) formatOverrides.delete(column);
  }
  refreshFormats();
  sort = null;
  descending = false;
  page = 0;
  input('search').value = '';
  input('filter').value = '';

  get('title').textContent = ui?.title ?? (context ? 'Query Skill: ' + context.skill_name : 'SQL Result Viewer');
  const meta = record(result._meta) ? result._meta : {};
  const alias = context?.connection_id ?? meta.connection_id ?? data.connection_id;
  const backend = context?.db_type ?? meta.db_type ?? data.db_type;
  get('connection').textContent = [alias ? String(alias) : 'Connection not reported', backend ? String(backend) : ''].filter(Boolean).join(' · ');
  get('diagnostic-text').textContent = context
    ? ['Skill ' + context.skill_name, 'Version ' + context.skill_version, 'Definition ' + context.definition_signature].join('\n')
    : '';
  get('diagnostics').hidden = context === null;
  // Notes belong to this successful result. A local filter, zero rows that
  // fit the wire budget and a failed requery are not evidence of no activity.
  const empty = data.truncated === false && data.total_rows === 0 && data.row_count === 0 && rows.length === 0;
  const metricNote = typeof ui?.metric_note === 'string' ? ui.metric_note : '';
  const emptyNote = empty && typeof ui?.empty_note === 'string' ? ui.empty_note : '';
  for (const [id, note] of [['metric-note', metricNote], ['empty-note', emptyNote]]) {
    get(id).textContent = note;
    get(id).hidden = !note;
  }
  const summary = get('parameter-summary');
  summary.textContent = context ? 'Result parameters: ' + cellText(context.parameters) : '';
  summary.hidden = context === null;

  const notes: string[] = [];
  if (data.truncated === true) notes.push('Server output is truncated. ' + String(data.truncation_note ?? ''));
  if (rows.length > LIMITS.rows) notes.push('Viewer analysis is limited to the first ' + LIMITS.rows + ' returned rows; all-row export is disabled.');
  if (columnsLimited) notes.push('Viewer analysis uses the first ' + LIMITS.columns + ' columns. JSON export retains returned fields.');
  get('scope').textContent = notes.join(' ');
  get('scope').hidden = notes.length === 0;
  get('stale').hidden = true;
  get('results').hidden = false;
  updateConnectionStatus();
  fillColumns();
  renderColumnOptions();
  renderHeaders();
  renderForm();
  configureChart(sameSkill, previousChart, chartWasOpen);
  refreshRows();
}

function initialColumns() {
  const declared = ui?.table?.priority_columns;
  const priorities = Array.isArray(declared) ? declared.filter(column => columns.includes(column)) : [];
  return priorities.length ? priorities : [...columns];
}

function refreshColumnFormat(column: string) {
  formats.set(column, columnPresentation(rows, column, columnHint(column)?.format, formatOverrides.get(column)));
}

function refreshFormats() {
  formats.clear();
  for (const column of columns) refreshColumnFormat(column);
}

function populateColumns(target: HTMLSelectElement, allowAll = false) {
  target.replaceChildren();
  if (allowAll) {
    const all = el('option', 'All columns');
    all.value = '';
    target.append(all);
  } else {
    const placeholder = el('option', 'Choose a column');
    placeholder.value = '';
    target.append(placeholder);
  }
  columns.forEach((name, index) => {
    const option = el('option', selectedLabel(name));
    option.value = String(index);
    target.append(option);
  });
}

function fillColumns() {
  populateColumns(select('filter-column'), true);
  populateColumns(select('chart-x'));
  populateColumns(select('chart-y'));
  const noColumns = columns.length === 0;
  get('column-settings').hidden = noColumns;
  select('chart-type').disabled = noColumns || !lifecycle.active;
  select('chart-x').disabled = noColumns || !lifecycle.active;
  select('chart-y').disabled = noColumns || !lifecycle.active;
}

function renderColumnOptions() {
  const options = get('column-options');
  options.replaceChildren();
  const fragment = document.createDocumentFragment();
  columns.forEach((column, index) => {
    const row = el('div');
    row.className = 'column-option';
    const label = el('label');
    const visibility = el('input');
    visibility.type = 'checkbox';
    visibility.dataset.columnIndex = String(index);
    visibility.setAttribute('aria-label', 'Show ' + selectedLabel(column));
    visibility.checked = visibleColumns.includes(column);
    visibility.disabled = visibility.checked && visibleColumns.length === 1;
    label.append(visibility, el('span', selectedLabel(column)));

    const format = el('select');
    format.dataset.columnIndex = String(index);
    format.setAttribute('aria-label', 'Format for ' + selectedLabel(column));
    for (const [value, text] of [['auto', 'Default'], ['text', 'Text'], ['numeric', 'Exact number']]) {
      const option = el('option', text);
      option.value = value;
      format.append(option);
    }
    format.value = formatOverrides.get(column) ?? 'auto';
    row.append(label, format);
    fragment.append(row);
  });
  options.append(fragment);
}

function selectionColumn(target: HTMLSelectElement) {
  return target.value === '' ? undefined : columns[Number(target.value)];
}

function updateCounts() {
  const total = typeof current?.total_rows === 'number' ? current.total_rows : undefined;
  const counts = [];
  if (total !== undefined && total !== rows.length) counts.push('Server fetched: ' + total);
  counts.push('returned: ' + rows.length);
  if (rows.length > LIMITS.rows) counts.push('analyzable: ' + LIMITS.rows);
  counts.push('filtered: ' + filtered.length);
  const pageRows = Math.min(pageSize, Math.max(0, filtered.length - page * pageSize));
  if (pageRows !== filtered.length) counts.push('current page: ' + pageRows);
  if (visibleColumns.length < columns.length) counts.push('columns shown: ' + visibleColumns.length + '/' + columns.length);
  if (sort !== null && !visibleColumns.includes(sort)) counts.push('sorted by: ' + selectedLabel(sort));
  get('counts').textContent = counts.join(' · ');
}

function renderHeaders() {
  const head = get<HTMLTableElement>('table').tHead!;
  head.replaceChildren();
  if (!visibleColumns.length) return;
  const header = el('tr');
  for (const column of visibleColumns) {
    const th = el('th');
    th.scope = 'col';
    const sortButton = el('button', selectedLabel(column));
    sortButton.type = 'button';
    sortButton.dataset.sortColumn = String(columns.indexOf(column));
    const indicator = el('span');
    indicator.className = 'sort-indicator';
    indicator.setAttribute('aria-hidden', 'true');
    sortButton.append(indicator);
    th.append(sortButton);
    header.append(th);
  }
  head.append(header);
  updateSortHeaders();
}

function updateSortHeaders() {
  const head = get<HTMLTableElement>('table').tHead!;
  for (const heading of head.querySelectorAll('th')) {
    const control = heading.querySelector('button')!;
    const indicator = control.querySelector('span')!;
    if (columns[Number(control.dataset.sortColumn)] === sort) {
      heading.setAttribute('aria-sort', descending ? 'descending' : 'ascending');
      indicator.textContent = descending ? ' ↓' : ' ↑';
    } else {
      heading.removeAttribute('aria-sort');
      indicator.textContent = ' ↕';
    }
  }
}

function closeCellDetail() {
  if (valueDialog.open) valueDialog.close();
  get('cell-detail-title').textContent = '';
  get('cell-detail-text').textContent = '';
  lastDetailButton = null;
}

function renderPage() {
  if (lifecycle.disposed) return;
  page = Math.min(page, Math.max(0, Math.ceil(filtered.length / pageSize) - 1));
  const body = get<HTMLTableElement>('table').tBodies[0];
  const content = document.createDocumentFragment();
  const first = page * pageSize;
  const pageColumns = visibleColumns.map(column => ({column, index: columns.indexOf(column), format: formats.get(column)!}));
  filtered.slice(first, first + pageSize).forEach((row, index) => {
    const tr = el('tr');
    for (const {column, index: columnIndex, format} of pageColumns) {
      const preview = presentCell(ownCell(row, column), format);
      const td = el('td');
      td.dataset.kind = preview.kind;
      if (preview.kind === 'number') td.classList.add('numeric');
      if (preview.kind === 'null') td.classList.add('null');
      td.append(el('span', preview.text));
      if (preview.detail !== undefined) {
        const open = el('button', 'Details');
        open.type = 'button';
        open.className = 'cell-detail-button';
        open.dataset.detailColumn = String(columnIndex);
        open.dataset.detailRow = String(first + index);
        open.setAttribute('aria-label', 'View ' + selectedLabel(column) + ' details for row ' + (first + index + 1));
        td.append(open);
      }
      tr.append(td);
    }
    content.append(tr);
  });
  if (!filtered.length) {
    const empty = rows.length ? 'No returned rows match this local filter.'
      : current?.truncated === true ? 'No rows fit within the server output limit.' : 'No rows returned.';
    const tr = el('tr'), td = el('td', empty);
    td.colSpan = Math.max(visibleColumns.length, 1);
    tr.append(td);
    content.append(tr);
  }
  body.replaceChildren(content);
  get('table-wrap').scrollTop = 0;
  get('page').textContent = 'Page ' + (page + 1) + ' / ' + Math.max(1, Math.ceil(filtered.length / pageSize));
  button('prev').disabled = page === 0;
  button('next').disabled = (page + 1) * pageSize >= filtered.length;
  updateCounts();
}

function refreshRows() {
  const filterColumn = selectionColumn(select('filter-column'));
  filtered = filteredRows(rows, columns, input('search').value, filterColumn, input('filter').value, sort, descending,
    sort === null ? undefined : formats.get(sort));
  renderPage();
  renderChart();
}

function cancelSearchUpdate() {
  window.clearTimeout(searchTimer);
  searchTimer = undefined;
}

function applyFilter() {
  cancelSearchUpdate();
  page = 0;
  resetExport();
  refreshRows();
}

function applyPendingFilter() {
  if (searchTimer !== undefined) applyFilter();
}

function renderForm(){
  formEvents.abort();formEvents=new AbortController();
  const section=get('parameters'),container=get('fields');container.replaceChildren();fields.clear();section.hidden=context===null;
  if(!context)return;
  const names=Object.keys(context.parameter_schema),ordered=[...new Set([...(ui?.form?.order??[]).filter(name=>has(context!.parameter_schema,name)),...names])];
  if(ordered.length>LIMITS.parameters){showError('This Skill exceeds the viewer parameter limit; use the existing conversation workflow.');section.hidden=true;return;}
  ordered.forEach((name,index)=>{
    const spec=context!.parameter_schema[name],wrapper=el('div');wrapper.className='field';const label=el('label',name+(spec.required?' *':''));
    let control:HTMLInputElement|HTMLSelectElement;
    if(spec.enum || spec.type==='bool'){
      control=el('select');const values=spec.enum??[false,true];values.forEach((value,i)=>{const option=el('option',parameterValue(value));option.value=String(i);control.append(option);});
      const actual=has(context!.parameters,name)?context!.parameters[name]:undefined;const selected=values.findIndex(value=>parameterValue(value)===parameterValue(actual));control.value=selected>=0?String(selected):'0';
    }else{
      control=el('input');control.type='text';control.maxLength=20000;if(spec.type==='int')control.inputMode='numeric';if(spec.type==='float')control.inputMode='decimal';control.value=has(context!.parameters,name)?parameterValue(context!.parameters[name]):'';
    }
    control.id='param-'+index;control.name=name;control.required=!!spec.required&&(spec.type==='int'||spec.type==='float');label.htmlFor=control.id;label.append(control);wrapper.append(label);
    if(spec.description)wrapper.append(el('small',spec.description));
    if(spec.min!==undefined||spec.max!==undefined)wrapper.append(el('small','Range: '+cellText(spec.min??'unbounded')+' … '+cellText(spec.max??'unbounded')));
    let include:HTMLInputElement|null=null;
    if(!spec.required){const includeLabel=el('label','Include parameter');includeLabel.className='include';include=el('input');include.type='checkbox';include.checked=has(context!.parameters,name);include.setAttribute('aria-label','Include '+name);includeLabel.prepend(include);wrapper.prepend(includeLabel);control.disabled=!include.checked;include.addEventListener('change',()=>{control.disabled=!include!.checked;markStale('Parameters have been edited. Displayed rows still belong to '+paramsSummary()+'.');},{signal:formEvents.signal});}
    control.addEventListener('input',()=>markStale('Parameters have been edited. Displayed rows still belong to '+paramsSummary()+'.'),{signal:formEvents.signal});
    fields.set(name,{include,control,spec,enumValues:spec.enum??(spec.type==='bool'?[false,true]:undefined)});container.append(wrapper);
  });
  setBusy(busy);
}
function collectParams():Row{
  const parameters:Row=Object.create(null);
  for(const [name,field]of fields){
    if(field.include&&!field.include.checked)continue;
    let value:unknown=field.enumValues?field.enumValues[Number(field.control.value)]:field.control.value;
    if(!field.enumValues && (field.spec.type==='int'||field.spec.type==='float')){
      const raw=String(value).trim();
      if(field.spec.type==='int'&&!/^[+-]?\d+$/.test(raw))throw new Error(name+': enter an integer.');
      if(field.spec.type==='float'&&(!raw||(!Number.isFinite(Number(raw))&&!/^(?:[+-]?(?:infinity|inf)|nan)$/i.test(raw))))throw new Error(name+': enter a number.');
      // Int stays a string for the existing Python coercion; no JS rounding.
      value=raw;
    }
    if(isIntegerTag(value)||(record(value)&&value.$type==='float'))value=value.value;
    Object.defineProperty(parameters,name,{value,enumerable:true});
  }
  return parameters;
}
async function runQuery(){
  if(!context||!ready||!toolsAllowed||busy||!lifecycle.active)return;
  let params:Row;try{params=collectParams();}catch(error){showError(error instanceof Error?error.message:String(error));return;}
  const call=lifecycle.beginCall();if(!call)return;queryCall=call;
  directMode=true;const requested=context,requestGeneration=++generation;clearError();setBusy(true);markStale('Query running. Displayed rows still belong to '+paramsSummary()+'.');
  try{
    const result=await app.callServerTool({name:'execute_query_skill',arguments:{skill_name:requested.skill_name,params,connection_id:requested.connection_id}},{signal:call.signal});
    if(generation!==requestGeneration||!lifecycle.active)return;
    acceptResult(result as Row);
  }catch(error){if(generation===requestGeneration&&lifecycle.active){showError(error instanceof Error?error.message:String(error));markStale('Query failed or disconnected. Displayed rows still belong to '+paramsSummary()+'.');}}
  finally{lifecycle.finishCall(call);if(queryCall===call)queryCall=null;if(generation===requestGeneration&&lifecycle.active)setBusy(false);}
}
button('rerun').addEventListener('click',()=>void runQuery(),{signal:lifecycle.domSignal});
get<HTMLFormElement>('query-form').addEventListener('submit',event=>event.preventDefault(),{signal:lifecycle.domSignal});
get('fields').addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target instanceof HTMLInputElement){event.preventDefault();void runQuery();}},{signal:lifecycle.domSignal});
for (const id of ['search', 'filter']) {
  input(id).addEventListener('input', () => {
    resetExport();
    cancelSearchUpdate();
    searchTimer = window.setTimeout(applyFilter, 120);
  }, {signal: lifecycle.domSignal});
}
select('filter-column').addEventListener('change', applyFilter, {signal: lifecycle.domSignal});
button('prev').addEventListener('click', () => {
  applyPendingFilter();
  page = Math.max(0, page - 1);
  renderPage();
}, {signal: lifecycle.domSignal});
button('next').addEventListener('click', () => {
  applyPendingFilter();
  page++;
  renderPage();
}, {signal: lifecycle.domSignal});
select('page-size').addEventListener('change', () => {
  applyPendingFilter();
  pageSize = Number(select('page-size').value);
  page = 0;
  renderPage();
}, {signal: lifecycle.domSignal});

get('column-options').addEventListener('change', event => {
  const control = event.target;
  if (!(control instanceof HTMLInputElement || control instanceof HTMLSelectElement)) return;
  const column = columns[Number(control.dataset.columnIndex)];
  if (column === undefined) return;
  if (control instanceof HTMLInputElement) {
    visibilityEdited = true;
    const shown = new Set(visibleColumns);
    if (control.checked) shown.add(column);
    else shown.delete(column);
    const order = new Set([...initialColumns(), ...columns]);
    visibleColumns = [...order].filter(name => shown.has(name));
    for (const input of get('column-options').querySelectorAll<HTMLInputElement>('input')) {
      input.disabled = input.checked && visibleColumns.length === 1;
    }
    renderHeaders();
    renderPage();
  } else {
    const override = control.value as FormatOverride;
    if (override === 'auto') formatOverrides.delete(column);
    else formatOverrides.set(column, override);
    refreshColumnFormat(column);
    if (sort === column) resetExport();
    refreshRows();
  }
}, {signal: lifecycle.domSignal});

button('reset-display').addEventListener('click', () => {
  visibilityEdited = false;
  visibleColumns = initialColumns();
  formatOverrides.clear();
  refreshFormats();
  pageSize = defaultPageSize;
  select('page-size').value = String(defaultPageSize);
  page = 0;
  chartEdited = false;
  configureChart(false, null, false);
  renderColumnOptions();
  renderHeaders();
  resetExport();
  refreshRows();
}, {signal: lifecycle.domSignal});

get('table').addEventListener('click', event => {
  if (!(event.target instanceof HTMLElement)) return;
  const control = event.target.closest('button');
  if (!control) return;
  if (control.dataset.sortColumn !== undefined) {
    applyPendingFilter();
    const column = columns[Number(control.dataset.sortColumn)];
    descending = sort === column && !descending;
    sort = column;
    resetExport();
    updateSortHeaders();
    refreshRows();
  } else if (control.dataset.detailColumn !== undefined) {
    const column = columns[Number(control.dataset.detailColumn)];
    const row = filtered[Number(control.dataset.detailRow)];
    if (column === undefined || !row) return;
    const detail = presentCell(ownCell(row, column), formats.get(column)!).detail;
    if (!detail || valueDialog.open) return;
    lastDetailButton = control;
    get('cell-detail-title').textContent = selectedLabel(column);
    get('cell-detail-text').textContent = detail();
    valueDialog.showModal();
    button('cell-detail-close').focus();
  }
}, {signal: lifecycle.domSignal});
button('cell-detail-close').addEventListener('click', () => valueDialog.close(), {signal: lifecycle.domSignal});
valueDialog.addEventListener('close', () => {
  get('cell-detail-title').textContent = '';
  get('cell-detail-text').textContent = '';
  lastDetailButton?.focus();
  lastDetailButton = null;
}, {signal: lifecycle.domSignal});

function selectedChart(): ChartSelection | null {
  const type = select('chart-type').value;
  const x = selectionColumn(select('chart-x'));
  const y = selectionColumn(select('chart-y'));
  return (type === 'line' || type === 'bar' || type === 'scatter') && x !== undefined && y !== undefined
    ? {type, x, y} : null;
}

function selectChart(next: ChartSelection | null) {
  select('chart-type').value = next?.type ?? 'none';
  select('chart-x').value = next ? String(columns.indexOf(next.x)) : '';
  select('chart-y').value = next ? String(columns.indexOf(next.y)) : '';
}

function chartProjection({type, x, y}: ChartSelection, source: Row[]) {
  return chartData(source, x, y, type === 'scatter', {x: formats.get(x)!, y: formats.get(y)!});
}

function configureChart(sameSkill: boolean, previous: ChartSelection | null, wasOpen: boolean) {
  const previousStillValid = previous !== null && columns.includes(previous.x) && columns.includes(previous.y);
  const declared = ui?.chart;
  const matchingPreset = declared && columns.includes(declared.x) && columns.includes(declared.y) ? declared : null;
  chartPresetIssue = declared && !matchingPreset
    ? 'Declared chart columns are not in this result. Use the table or select available columns.'
    : '';
  if (previousStillValid) selectChart(previous);
  else if (!sameSkill || !chartEdited || previous !== null) selectChart(matchingPreset);
  else selectChart(null);
  chartEdited = sameSkill && chartEdited && (previousStillValid || previous === null);
  chartDetails.open = sameSkill ? wasOpen
    : matchingPreset?.initially_open === true && chartProjection(matchingPreset, rows).plotted > 0;

  if (!chartDetails.open) renderChart();
}

function destroyChart() {
  chart?.destroy();
  chart = null;
  activeChart = null;
  get('chart-wrap').hidden = true;
}

function chartOptions({x, y}: ChartSelection, palette: ReturnType<ViewerTheme['chartPalette']>): ChartOptions<ChartType> {
  const axis = (column: string) => ({
    grid: {color: palette.border},
    ticks: {color: palette.muted},
    title: {display: true, text: selectedLabel(column), color: palette.text},
  });
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    plugins: {
      legend: {display: false},
      tooltip: {backgroundColor: palette.panel, titleColor: palette.text, bodyColor: palette.text, borderColor: palette.border, borderWidth: 1},
    },
    scales: {x: axis(x), y: axis(y)},
  };
}

function renderChart() {
  const note = get('chart-note');
  if (!lifecycle.active || !chartDetails.open) {
    destroyChart();
    if (!lifecycle.active) note.textContent = 'Chart resources released. Returned rows remain available in the table.';
    else if (chartPresetIssue) note.textContent = chartPresetIssue;
    return;
  }
  const selection = selectedChart();
  const summary = 'Filtered returned rows across all pages. No aggregation.';
  if (!selection) {
    destroyChart();
    note.textContent = chartPresetIssue || 'Choose a chart type and two columns. ' + summary;
    return;
  }

  const projection = chartProjection(selection, filtered);
  const scatter = selection.type === 'scatter';
  const lines = [projection.plotted + ' plotted · ' + projection.skipped + ' skipped or missing.', summary];
  if (!scatter) lines.push('Ordered, equally spaced categories.');
  if (projection.approximated) lines.push('Points using potentially approximate decimal conversion: ' + projection.approximated + '.');
  if (projection.limited) lines.push('Plot limited to the first ' + LIMITS.chartPoints + ' filtered rows.');
  if (!projection.plotted) lines.push('No plottable values for the selected columns.');
  note.textContent = lines.join(' ');
  if (!projection.plotted) {
    destroyChart();
    return;
  }

  const canvas = get<HTMLCanvasElement>('chart');
  canvas.setAttribute('aria-label', selection.type + ' chart of ' + selectedLabel(selection.y)
    + ' by ' + selectedLabel(selection.x) + '. ' + projection.plotted + ' points.');
  canvas.setAttribute('aria-describedby', 'chart-note');
  const palette = theme.chartPalette(canvas);
  const data = {
    labels: scatter ? undefined : projection.labels,
    datasets: [{
      label: selectedLabel(selection.y),
      data: scatter ? projection.points : projection.points.map(point => point.y),
      spanGaps: false,
      backgroundColor: palette.accent,
      borderColor: palette.accent,
      borderWidth: 2,
    }],
  };
  if (chart && activeChart?.type === selection.type) {
    chart.data = data;
    chart.options = chartOptions(selection, palette);
    chart.update('none');
  } else {
    destroyChart();
    get('chart-wrap').hidden = false;
    chart = new Chart(canvas, {type: selection.type, data, options: chartOptions(selection, palette)});
  }
  activeChart = selection;
}

function refreshTheme() {
  if (!lifecycle.active) return;
  theme.apply(app.getHostContext());
  if (chart && activeChart) {
    const palette = theme.chartPalette(get<HTMLCanvasElement>('chart'));
    chart.data.datasets[0].backgroundColor = palette.accent;
    chart.data.datasets[0].borderColor = palette.accent;
    chart.options = chartOptions(activeChart, palette);
    chart.update('none');
  }
}

for (const id of ['chart-type', 'chart-x', 'chart-y']) {
  select(id).addEventListener('change', () => {
    chartEdited = true;
    chartPresetIssue = '';
    applyPendingFilter();
    renderChart();
  }, {signal: lifecycle.domSignal});
}
chartDetails.addEventListener('toggle', () => {
  if (!chartDetails.open || !chart) renderChart();
}, {signal: lifecycle.domSignal});

function resetExport() {
  preparedExport = null;
  exportDownload?.abort();
  exportDownload = null;
  get<HTMLTextAreaElement>('export-text').value = '';
  get('export-output').hidden = true;
  button('copy').disabled = true;
  const status = get('export-status');
  status.removeAttribute('data-error');
  status.textContent = '';
  get('export-copy-status').textContent = '';
  get('export-download-status').textContent = '';
}

async function exportData(kind: 'csv' | 'json') {
  if (lifecycle.disposed || !current) return;
  applyPendingFilter();
  resetExport();
  const all = select('export-scope').value === 'all';
  const selected = all ? rows : filtered;
  const label = kind.toUpperCase() + ' export of ' + (all ? 'all returned rows' : 'current filtered rows');
  const status = get('export-status');
  let exportResult: NonNullable<typeof preparedExport>;
  try {
    if (kind === 'csv' && columnsLimited) {
      throw new Error('CSV exceeds the Viewer column limit. Use JSON to retain all fields.');
    }
    const text = kind === 'csv' ? exportCsv(selected, columns) : exportJson(selected);
    exportResult = {text, label};
  } catch (error) {
    status.setAttribute('data-error', '');
    status.textContent = label + ' failed. ' + (error instanceof Error ? error.message : String(error));
    return;
  }

  preparedExport = exportResult;
  get<HTMLTextAreaElement>('export-text').value = exportResult.text;
  get('export-output').hidden = false;
  button('copy').disabled = copyPending;
  status.textContent = exportResult.label + ' prepared (' + selected.length + ' rows).';

  if (!ready || !app.getHostCapabilities()?.downloadFile) return;
  const call = lifecycle.beginCall();
  if (!call) return;
  exportDownload = call;
  const downloadStatus = get('export-download-status');
  try {
    const response = await app.downloadFile({contents: [{
      type: 'resource',
      resource: {
        uri: 'file:///query-result.' + kind,
        mimeType: kind === 'json' ? 'application/json' : 'text/csv',
        text: exportResult.text,
      },
    }]}, {signal: call.signal});
    if (preparedExport !== exportResult || !lifecycle.active) return;
    downloadStatus.textContent = response.isError ? 'Host declined or cancelled the download. Export text remains available.'
      : 'Host accepted the download request. Export text remains available.';
  } catch {
    if (preparedExport === exportResult && lifecycle.active) {
      downloadStatus.textContent = 'Host download failed or is unavailable. Export text remains available.';
    }
  } finally {
    lifecycle.finishCall(call);
    if (exportDownload === call) exportDownload = null;
  }
}
button('csv').addEventListener('click',()=>void exportData('csv'),{signal:lifecycle.domSignal});button('json').addEventListener('click',()=>void exportData('json'),{signal:lifecycle.domSignal});
select('export-scope').addEventListener('change', resetExport, {signal: lifecycle.domSignal});
const exportDetails=get('export-output').closest('details')!;
exportDetails.addEventListener('toggle',()=>{if(!exportDetails.open&&!lifecycle.active&&!lifecycle.disposed)resetExport();},{signal:lifecycle.domSignal});
button('copy').addEventListener('click', async () => {
  const exportResult = preparedExport;
  const control = button('copy');
  if (!exportResult || lifecycle.disposed || control.disabled) return;
  const status = get('export-copy-status');
  status.textContent = '';
  copyPending = true;
  control.disabled = true;
  try {
    await navigator.clipboard.writeText(exportResult.text);
    if (preparedExport === exportResult) status.textContent = 'Export text copied.';
  } catch {
    if (preparedExport !== exportResult) return;
    get<HTMLTextAreaElement>('export-text').select();
    status.textContent = 'Clipboard unavailable. The text is selected for manual copying.';
  } finally {
    copyPending = false;
    control.disabled = !preparedExport;
  }
}, {signal: lifecycle.domSignal});
lifecycle.addCleanup(() => {
  destroyChart();
  get('chart-note').textContent = 'Chart resources released. Returned rows remain available in the table.';
});
lifecycle.addFinalCleanup(()=>{
  cancelSearchUpdate();
  resetExport();
  closeCellDetail();
  formEvents.abort();fields.clear();
  rows=[];filtered=[];columns=[];current=null;context=null;ui=undefined;queryCall=null;
  visibleColumns=[];formats.clear();formatOverrides.clear();
  get('column-options').replaceChildren();
  get('fields').replaceChildren();const table=get<HTMLTableElement>('table');table.tHead!.replaceChildren();table.tBodies[0].replaceChildren();
  for(const id of ['filter-column','chart-x','chart-y'])select(id).replaceChildren();
  for(const id of ['connection','scope','stale','counts','page','error','chart-note','metric-note','empty-note','parameter-summary','diagnostic-text'])get(id).textContent='';
  input('search').value='';input('filter').value='';
  for (const id of ['parameters','parameter-summary','metric-note','empty-note','diagnostics','results','error','scope','stale']) get(id).hidden=true;
  get('title').textContent='SQL Result Viewer';
  app.ontoolresult=undefined;app.ontoolcancelled=undefined;
});
function stopView(reason:StopReason){
  const wasQuerying=busy;if(!lifecycle.stop(reason))return;
  generation++;ready=false;toolsAllowed=false;queryCall=null;setBusy(false);
  formEvents.abort();
  get('fields').querySelectorAll<HTMLInputElement|HTMLSelectElement>('input,select').forEach(control=>{control.disabled=true;});
  for(const id of ['chart-type','chart-x','chart-y'])select(id).disabled=true;
  if (reason === 'bridge-disconnected') {
    if (current === null) get('connection').textContent = 'No usable result received.';
    get('connection-status').textContent = current === null ? 'Host bridge disconnected.'
      : 'Host bridge disconnected. Returned rows remain available locally.';
  } else {
    get('connection-status').textContent = reason === 'host-teardown'
      ? "View released at the host's request." : 'View released after leaving the page.';
  }
  if(wasQuerying&&current)markStale('This view stopped waiting for the read; database interruption is unconfirmed. Displayed rows still belong to '+paramsSummary()+'.');
}
window.addEventListener('pagehide',()=>{stopView('pagehide');void app.close().catch(()=>{});},{once:true});
// Host notifications initialize this view. Once a user has submitted a query,
// only its correlated callServerTool response may replace the displayed result.
app.ontoolresult=result=>{if(directMode||!lifecycle.active)return;generation++;setBusy(false);acceptResult(result as Row);};
app.ontoolcancelled=()=>{
  if (!lifecycle.active) return;
  generation++;
  queryCall?.abort();
  queryCall = null;
  setBusy(false);
  readFailed('Host reported tool cancellation.',
    'This view stopped waiting; database interruption is unconfirmed. The last successful result remains displayed.');
};
app.addEventListener('hostcontextchanged', refreshTheme);
const colorScheme = window.matchMedia('(prefers-color-scheme: dark)');
const forcedColors = window.matchMedia('(forced-colors: active)');
for (const query of [colorScheme, forcedColors]) query.addEventListener('change', refreshTheme);
lifecycle.addCleanup(() => {
  app.removeEventListener('hostcontextchanged', refreshTheme);
  for (const query of [colorScheme, forcedColors]) query.removeEventListener('change', refreshTheme);
});
app.onteardown=()=>{stopView('host-teardown');return {};};
app.onclose=()=>stopView('bridge-disconnected');
app.onerror=error=>{if(lifecycle.active)showError('Host connection error: '+error.message);};
async function connect(){
  try{
    await app.connect(undefined,{timeout:10000});if(!lifecycle.active)return;
    ready=true;toolsAllowed=!!app.getHostCapabilities()?.serverTools;
    refreshTheme();
    updateConnectionStatus();
    setBusy(false);
    lifecycle.addCleanup(startSizeReporter({
      measure:()=>{const root=document.documentElement,previous=root.style.height;let height:number;try{root.style.height='max-content';height=Math.ceil(root.getBoundingClientRect().height);}finally{root.style.height=previous;}return {width:Math.ceil(window.innerWidth),height};},
      observe:queue=>{const observer=new ResizeObserver(queue);observer.observe(document.documentElement);observer.observe(document.body);return ()=>observer.disconnect();},
      schedule:callback=>requestAnimationFrame(callback),cancel:handle=>cancelAnimationFrame(handle),send:size=>app.sendSizeChanged(size),
      onError:error=>{if(lifecycle.active)showError('View size update failed: '+(error instanceof Error?error.message:String(error)));},
    }));
  }
  catch(error){if(lifecycle.disposed)return;stopView('bridge-disconnected');showError('UI initialization failed: '+(error instanceof Error?error.message:String(error)));get('connection-status').textContent='Use the existing text/JSON result in your host.';}
}
void connect();
