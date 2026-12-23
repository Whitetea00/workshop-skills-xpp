import fs from 'node:fs/promises';
import path from 'node:path';

const [output, moduleName, renderDir] = process.argv.slice(2);
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const data = JSON.parse(Buffer.concat(chunks).toString('utf8'));
const { Workbook, SpreadsheetFile } = await import(moduleName);
const workbook = Workbook.create();
const palette = { header: '#285458', ink: '#203431', stripe: '#EDF5F2', rule: '#CFDFDB' };

function column(index) {
  let label = '';
  for (let n = index + 1; n; n = Math.floor((n - 1) / 26)) {
    label = String.fromCharCode(65 + (n - 1) % 26) + label;
  }
  return label;
}

function excelValue(value, format) {
  if (value === null || value === undefined || value === '') return null;
  if (format === 'date') {
    // Excel's date serial is UTC days since 1899-12-30 for these report dates.
    const day = Date.parse(value.slice(0, 10) + 'T00:00:00Z');
    return Number.isFinite(day) ? day / 86400000 + 25569 : value;
  }
  if (format && format !== '@' && typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value);
  if (typeof value !== 'string') return value;
  const limit = 32_760;
  const note = '\n… 完整记录见 SQLite 与原件';
  const text = value.length > limit ? value.slice(0, limit - note.length) + note : value;
  return text.trimStart().startsWith('=') ? "'" + text : text;
}

function lineCount(value, width) {
  if (typeof value !== 'string') return 1;
  return value.split('\n').reduce((count, line) => {
    const units = [...line].reduce((n, char) => n + (char.codePointAt(0) > 255 ? 2 : 1), 0);
    return count + Math.max(1, Math.ceil(units / (width - 2)));
  }, 0);
}

for (const { title, headers, widths, rows, formats } of data) {
  const sheet = workbook.worksheets.add(title);
  const last = column(headers.length - 1);
  const rowCount = rows.length + 1;
  const values = [headers, ...rows.map(row => row.map((value, i) => excelValue(value, formats[column(i)])))];
  sheet.showGridLines = false;
  const area = sheet.getRange(`A1:${last}${rowCount}`);
  area.values = values;
  area.format.font = { name: 'Arial', size: 10, color: palette.ink };
  area.format.verticalAlignment = 'top';
  area.format.wrapText = true;
  const header = sheet.getRange(`A1:${last}1`);
  header.format.fill = palette.header;
  header.format.font = { name: 'Arial', size: 10, color: '#FFFFFF', bold: true };
  header.format.verticalAlignment = 'center';
  header.format.rowHeight = 36;
  header.format.borders = { insideVertical: { style: 'thin', color: palette.rule } };
  widths.forEach((width, i) => {
    const col = column(i);
    sheet.getRange(`${col}1:${col}${rowCount}`).format.columnWidth = width;
  });
  if (rows.length) {
    for (const [col, format] of Object.entries(formats)) {
      sheet.getRange(`${col}2:${col}${rowCount}`).format.numberFormat = format === 'date' ? 'yyyy-mm-dd' : format;
    }
    rows.forEach((row, i) => {
      const line = sheet.getRange(`A${i + 2}:${last}${i + 2}`);
      if (i % 2) line.format.fill = palette.stripe;
      const height = Math.max(...row.map((value, j) => formats[column(j)] === 'date' ? 1 : lineCount(value, widths[j])));
      line.format.rowHeight = Math.min(409, 8 + height * 13.5);
    });
  }
  sheet.freezePanes.freezeRows(1);
}

workbook.recalculate();
if (renderDir) {
  await fs.mkdir(renderDir, { recursive: true });
  const checks = [];
  for (const { title, headers, rows } of data) {
    const lastCol = column(Math.min(5, headers.length) - 1);
    const range = `A1:${lastCol}${Math.min(rows.length + 1, 5)}`;
    checks.push((await workbook.inspect({
      kind: 'table', range: `${title}!${range}`, include: 'values,formulas',
      tableMaxRows: 5, tableMaxCols: 5, maxChars: 4000,
    })).ndjson);
    const preview = await workbook.render({ sheetName: title, range, format: 'png', scale: 1 });
    await fs.writeFile(path.join(renderDir, `${title}.png`), new Uint8Array(await preview.arrayBuffer()));
  }
  await fs.writeFile(path.join(renderDir, 'inspect.ndjson'), checks.join('\n'));
}

await fs.mkdir(path.dirname(output), { recursive: true });
const staging = await fs.mkdtemp(path.join(path.dirname(output), '.market-export-'));
try {
  const file = await SpreadsheetFile.exportXlsx(workbook);
  const pending = path.join(staging, 'market.xlsx');
  await file.save(pending);
  await fs.rename(pending, output);
} finally {
  await fs.rm(staging, { recursive: true, force: true });
}
console.log(output);
