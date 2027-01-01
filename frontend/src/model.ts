/** Pure view transformations. The received protocol values remain immutable. */
export type Row = Record<string, unknown>;
export type Param = { type?: 'int' | 'float' | 'str' | 'bool'; required?: boolean; min?: unknown; max?: unknown; enum?: unknown[]; description?: string };
export type Ui = {
  title?: string;
  metric_note?: string;
  empty_note?: string;
  columns?: Record<string, {label?: string; format?: string; unit?: string}>;
  table?: {priority_columns?: string[]};
  chart?: {type: 'line'|'bar'|'scatter'; x: string; y: string; initially_open?: boolean};
  form?: {order?: string[]};
};
export type QueryContext = {version: number;skill_name: string;skill_version: string;definition_signature: string;parameter_schema: Record<string, Param>;parameters: Row;ui?: Ui;connection_id: string;db_type?: string};
export const LIMITS = Object.freeze({rows: 5000, columns: 100, cellChars: 2000, searchChars: 20000, chartPoints: 2000, exportChars: 4_000_000, parameters: 100});
export const has = (obj: object, key: string): boolean => Object.prototype.hasOwnProperty.call(obj, key);
export const ownCell = (row: Row, column: string): unknown => has(row,column)?row[column]:undefined;
export function record(value: unknown): value is Row { return !!value && typeof value === 'object' && !Array.isArray(value); }
export function isIntegerTag(value: unknown): value is {$type: 'integer'; value: string} { return record(value) && value.$type === 'integer' && typeof value.value === 'string' && /^-?\d+$/.test(value.value); }
export function cellText(value: unknown, max: number = LIMITS.cellChars): string {
  const text = value === null ? 'NULL' : value === undefined ? '' : isIntegerTag(value) ? value.value : typeof value === 'object' ? JSON.stringify(value) : String(value);
  return text.length > max ? text.slice(0, max) + '… [display shortened]' : text;
}
export function columnSelection(rows: Row[]): {columns:string[];limited:boolean} {
  const names = new Set<string>();
  for (const row of rows.slice(0, LIMITS.rows)) {
    for (const key in row) {if(!has(row,key)||names.has(key))continue;if(names.size===LIMITS.columns)return {columns:[...names],limited:true};names.add(key);}
  }
  return {columns:[...names],limited:false};
}
export function columnNames(rows:Row[]):string[]{return columnSelection(rows).columns;}

export type FormatOverride = 'auto' | 'text' | 'numeric';
export type ColumnPresentation = {
  kind: 'text' | 'numeric' | 'date' | 'boolean' | 'mixed';
  numericStrings: boolean;
};
type CellPresentation = {
  text: string;
  kind: 'number' | 'text' | 'date' | 'boolean' | 'null' | 'missing' | 'empty' | 'json' | 'binary' | 'nonfinite';
  detail?: () => string;
};

function nonFiniteText(value: unknown): string | null {
  if (typeof value === 'number' && !Number.isFinite(value)) return String(value);
  if (!record(value) || value.$type !== 'float') return null;
  return value.value === 'NaN' || value.value === 'Infinity' || value.value === '-Infinity'
    ? value.value
    : null;
}

export function columnPresentation(
  rows: Row[], column: string, hint?: string, override: FormatOverride = 'auto',
): ColumnPresentation {
  if (override === 'text') return {kind: 'text', numericStrings: false};
  if (override === 'numeric' || hint === 'decimal' || hint === 'integer') {
    return {kind: 'numeric', numericStrings: true};
  }
  if (hint === 'date') return {kind: 'date', numericStrings: false};
  if (hint === 'text' || hint === 'datetime') return {kind: 'text', numericStrings: false};

  let kind: ColumnPresentation['kind'] | undefined;
  for (let index = 0; index < Math.min(rows.length, LIMITS.rows); index++) {
    const value = ownCell(rows[index], column);
    if (value == null) continue;
    let observed: ColumnPresentation['kind'] = 'mixed';
    if (typeof value === 'number' || isIntegerTag(value) || nonFiniteText(value) !== null) observed = 'numeric';
    if (typeof value === 'boolean') observed = 'boolean';
    if (typeof value === 'string') observed = 'text';
    if (kind !== undefined && kind !== observed) return {kind: 'mixed', numericStrings: false};
    kind = observed;
  }
  return {kind: kind ?? 'text', numericStrings: false};
}

function binaryBytes(value: unknown): number | null {
  if (!record(value) || value.$type !== 'binary' || value.encoding !== 'base64') return null;
  if (typeof value.data !== 'string' || value.data.length % 4 !== 0 ||
    value.data.trimEnd() !== value.data || !/^[A-Za-z0-9+/]*={0,2}$/.test(value.data)) return null;
  const padding = value.data.endsWith('==') ? 2 : value.data.endsWith('=') ? 1 : 0;
  return value.data.length / 4 * 3 - padding;
}

export function presentCell(value: unknown, column: ColumnPresentation): CellPresentation {
  if (value === null) return {text: 'NULL', kind: 'null'};
  if (value === undefined) return {text: '—', kind: 'missing'};
  if (value === '') return {text: '""', kind: 'empty'};

  const nonFinite = nonFiniteText(value);
  if (nonFinite !== null) return {text: nonFinite, kind: 'nonfinite'};
  const bytes = binaryBytes(value);
  const detail = () => cellText(value, LIMITS.searchChars);
  if (bytes !== null) {
    return {text: `Binary · ${bytes} ${bytes === 1 ? 'byte' : 'bytes'}`, kind: 'binary', detail};
  }
  if (Array.isArray(value)) {
    return {text: `JSON array · ${value.length} items`, kind: 'json', detail};
  }
  if (record(value) && !isIntegerTag(value)) {
    return {text: 'JSON object', kind: 'json', detail};
  }
  if (typeof value === 'boolean') return {text: String(value), kind: 'boolean'};

  const text = isIntegerTag(value) ? value.value : String(value);
  let kind: CellPresentation['kind'] = 'text';
  if (column.kind !== 'text' && (typeof value === 'number' || isIntegerTag(value) ||
    (column.numericStrings && decimalKey(value) !== null))) kind = 'number';
  if (column.kind === 'date' && isDate(value)) kind = 'date';
  if (text.length > 160 || text.includes('\n')) {
    const firstLine = text.slice(0, 160).split('\n', 1)[0];
    return {text: firstLine + '…', kind, detail};
  }
  return {text, kind};
}

type DecimalKey = {negative: boolean; magnitude: number; digits: string};
function decimalKey(value: unknown): DecimalKey | null {
  let text = '';
  if (isIntegerTag(value)) text = value.value;
  else if (typeof value === 'string') {
    if (value.length > 512) return null;
    text = value.trim();
  } else if (typeof value === 'number' && Number.isFinite(value)) {
    // For a finite integral double, BigInt preserves the exact integer JS holds,
    // even where Number's shortest decimal spelling would round its last digits.
    text = Number.isInteger(value) ? BigInt(value).toString() : String(value);
  }
  // Database DECIMAL/BIGINT values are much smaller than this. Exponent length
  // and mantissa length are bounded; comparison never expands powers of ten.
  if (text.length > 512) return null;
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match || (match[5] ?? '').length > 7) return null;
  const exponent = Number(match[5] ?? 0);
  if (Math.abs(exponent) > 1_000_000) return null;
  const fraction = match[3] ?? match[4] ?? '';
  const digits = ((match[2] ?? '') + fraction).replace(/^0+/, '');
  if (!digits) return {negative: false, magnitude: -Infinity, digits: '0'};
  return {
    negative: match[1] === '-',
    magnitude: digits.length + exponent - fraction.length,
    digits: digits.replace(/0+$/, ''),
  };
}
function compareDecimals(left: DecimalKey, right: DecimalKey): number {
  if (left.negative !== right.negative) return left.negative ? -1 : 1;
  let result: number;
  if (left.magnitude !== right.magnitude) {
    result = left.magnitude < right.magnitude ? -1 : 1;
  } else {
    const width = Math.max(left.digits.length, right.digits.length);
    const x = left.digits.padEnd(width, '0');
    const y = right.digits.padEnd(width, '0');
    result = x < y ? -1 : x > y ? 1 : 0;
  }
  return left.negative ? -result : result;
}

function isDate(value: unknown): value is string {
  if (typeof value !== 'string' || value.length !== 10) return false;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const monthDays = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return year > 0 && month >= 1 && month <= 12 && day >= 1 && day <= monthDays[month - 1];
}

type SortKey =
  | {rank: 0; value: DecimalKey | string | number}
  | {rank: 1; value: string}
  | {rank: 2 | 3};

function sortKey(value: unknown, presentation: ColumnPresentation): SortKey {
  if (value === null) return {rank: 2};
  if (value === undefined) return {rank: 3};
  if (presentation.kind === 'numeric') {
    const decimal = typeof value !== 'string' || presentation.numericStrings ? decimalKey(value) : null;
    if (decimal) return {rank: 0, value: decimal};
    return {rank: 1, value: cellText(value, LIMITS.searchChars)};
  }
  if (presentation.kind === 'date') {
    if (isDate(value)) return {rank: 0, value};
    return {rank: 1, value: cellText(value, LIMITS.searchChars)};
  }
  if (presentation.kind === 'boolean' && typeof value === 'boolean') {
    return {rank: 0, value: value ? 1 : 0};
  }
  return {rank: 0, value: cellText(value, LIMITS.searchChars)};
}

function compareSortKeys(left: SortKey, right: SortKey, descending: boolean): number {
  if (left.rank !== right.rank) return left.rank - right.rank;
  if (left.rank === 1 && right.rank === 1) return left.value.localeCompare(right.value);
  if (left.rank !== 0 || right.rank !== 0) return 0;
  const a = left.value;
  const b = right.value;
  let comparison: number;
  if (typeof a === 'object' && typeof b === 'object') comparison = compareDecimals(a, b);
  else if (typeof a === 'number' && typeof b === 'number') comparison = a - b;
  else comparison = String(a).localeCompare(String(b));
  return descending ? -comparison : comparison;
}

export function filteredRows(
  rows: Row[], columns: string[], search: string, filterColumn: string | undefined, filter: string,
  sort: string | null, descending: boolean, sortFormat?: string | ColumnPresentation,
): Row[] {
  const needle = search.toLocaleLowerCase();
  const contains = filter.toLocaleLowerCase();
  const result = rows.slice(0, LIMITS.rows).filter(row => {
    const inColumn = (column: string, term: string) =>
      cellText(ownCell(row, column), LIMITS.searchChars).toLocaleLowerCase().includes(term);
    if (needle && !columns.some(column => inColumn(column, needle))) return false;
    if (!contains) return true;
    if (filterColumn !== undefined) return inColumn(filterColumn, contains);
    return columns.some(column => inColumn(column, contains));
  });
  if (sort === null) return result;
  const presentation = typeof sortFormat === 'object' ? sortFormat : columnPresentation(rows, sort, sortFormat);
  // Cache parsed keys for this sort. A comparator can visit each row many times.
  return result.map(row => ({row, key: sortKey(ownCell(row, sort), presentation)}))
    .sort((a, b) => compareSortKeys(a.key, b.key, descending))
    .map(entry => entry.row);
}

function chartNumber(value: unknown, presentation: ColumnPresentation): {value: number; approximate: boolean} | null {
  if (presentation.kind !== 'numeric' && presentation.kind !== 'mixed') return null;
  if (typeof value === 'number') {
    return chartSafe(value) ? {value, approximate: false} : null;
  }
  if (typeof value !== 'string' || !presentation.numericStrings) return null;
  const key = decimalKey(value);
  if (key === null) return null;
  const number = Number(value);
  if (!chartSafe(number) || (number === 0 && key.magnitude !== -Infinity)) return null;
  // A fractional decimal converted for Chart.js may lose precision. A fractional
  // source can also round to an integer, including either side of a unit boundary.
  const numberKey = decimalKey(number);
  const approximate = !Number.isInteger(number) || (numberKey !== null && compareDecimals(key, numberKey) !== 0);
  return {value: number, approximate};
}

function chartSafe(value: number): boolean {
  return Number.isFinite(value) && (!Number.isInteger(value) || Number.isSafeInteger(value));
}

export function chartData(
  rows: Row[], x: string, y: string, scatter: boolean,
  formats?: {x: ColumnPresentation; y: ColumnPresentation},
) {
  const xFormat = formats?.x ?? columnPresentation(rows, x);
  const yFormat = formats?.y ?? columnPresentation(rows, y);
  const points: {x: number; y: number | null}[] = [];
  const labels: string[] = [];
  let skipped = 0;
  let plotted = 0;
  let approximated = 0;
  for (const row of rows.slice(0, LIMITS.chartPoints)) {
    const horizontal = ownCell(row, x);
    const vertical = chartNumber(ownCell(row, y), yFormat);
    const horizontalNumber = scatter ? chartNumber(horizontal, xFormat) : null;
    if (vertical === null || (scatter && horizontalNumber === null)) {
      skipped++;
      if (scatter) continue;
    } else {
      plotted++;
      if (vertical.approximate || horizontalNumber?.approximate) approximated++;
    }
    labels.push(cellText(horizontal, 120));
    points.push({x: horizontalNumber?.value ?? points.length, y: vertical?.value ?? null});
  }
  return {points, labels, skipped, plotted, approximated, limited: rows.length > LIMITS.chartPoints};
}
export function exportJson(rows: Row[]): string {
  if (rows.length > LIMITS.rows) {
    throw new Error(`Export limit: ${LIMITS.rows} returned rows. Narrow the query in the existing workflow.`);
  }
  const separator = ',\n';
  const parts: string[] = [];
  let size = 2; // Opening and closing brackets.
  for (const row of rows) {
    const part = JSON.stringify(row);
    size += part.length + (parts.length === 0 ? 0 : separator.length);
    if (size > LIMITS.exportChars) throw new Error('Export exceeds the viewer text limit. Narrow the query.');
    parts.push(part);
  }
  return '[' + parts.join(separator) + ']';
}
const csvSizeError = 'Export exceeds the viewer text limit.';

function csvField(value: unknown, remaining: number): string {
  // Quote every field and protect untrusted text, including column headings.
  let text = cellText(value, Infinity);
  if (text.length + 2 > remaining) throw new Error(csvSizeError);
  if (typeof value === 'string' && /^[\s\u0000]*[=+\-@＝＋－＠\t\r\n]/u.test(value)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function exportCsv(rows: Row[], columns: string[]): string {
  if (rows.length > LIMITS.rows) throw new Error(`Export limit: ${LIMITS.rows} returned rows.`);
  const separator = ',';
  const lineEnding = '\r\n';
  const lineOverhead = Math.max(0, columns.length - 1) * separator.length + lineEnding.length;
  const lines: string[] = [];
  let size = 0;
  const count = (length: number) => {
    size += length;
    if (size > LIMITS.exportChars) throw new Error(csvSizeError);
  };
  const appendLine = (valueAt: (column: string) => unknown) => {
    count(lineOverhead);
    const fields = columns.map(column => {
      const field = csvField(valueAt(column), LIMITS.exportChars - size);
      count(field.length);
      return field;
    });
    lines.push(fields.join(separator));
  };
  appendLine(column => column);
  for (const row of rows) appendLine(column => ownCell(row, column));
  return lines.join(lineEnding) + lineEnding;
}
export function parameterValue(value:unknown):string {
  if(isIntegerTag(value))return value.value;
  if(record(value)&&value.$type==='float'&&typeof value.value==='string')return value.value;
  return value===undefined?'':String(value);
}
