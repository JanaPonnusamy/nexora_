// Stock Analysis edits written back into the loaded Excel file (owner
// 2026-12-22: "edit values store in Excel, keep a column for checked rows,
// auto save every row"). The sheet gets four columns of its own -- found by
// header, added after the last column the first time:
//   MediQ Order Qty   the Order box
//   MediQ Checked     ✓ for a row the buyer confirmed (Enter / tick)
//   AI Qty, AI Label  the order qty engine's suggestion
// Loading the file again reads MediQ Order Qty and MediQ Checked back.
// Desktop app only: the file is written through the Electron export bridge
// (window.nexoraDesktop.writeExportFile) at the path it was opened from.
import ExcelJS from 'exceljs';

export const SYNC_HEADS = {
  qty: 'MediQ Order Qty',
  checked: 'MediQ Checked',
  ai: 'AI Qty',
  label: 'AI Label',
};
const norm = (h) => String(h || '').toLowerCase().replace(/[^a-z]/g, '');
export const SYNC_KEYS = new Set(Object.values(SYNC_HEADS).map(norm));
export const CHECK_MARK = '✓';

export function canWriteBack() {
  return typeof window !== 'undefined' && Boolean(window.nexoraDesktop?.writeExportFile);
}

function toBase64(buf) {
  const bytes = new Uint8Array(buf);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function fromBase64(b64) {
  const s = atob(b64);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i += 1) out[i] = s.charCodeAt(i);
  return out.buffer;
}

// The workbook at `path` again after the app was restarted (the list itself
// is kept in browser storage, the workbook is not).
export async function reopenWorkbook(path) {
  const read = window.nexoraDesktop?.whatsapp?.readFiles;
  if (!path || !read) return null;
  const [file] = await read([path]);
  if (!file?.base64) return null;
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(fromBase64(file.base64));
  return wb;
}

function columnFor(ws, headerRow, title) {
  const row = ws.getRow(headerRow);
  let last = 0;
  for (let c = 1; c <= Math.max(row.cellCount, ws.columnCount); c += 1) {
    const v = row.getCell(c).value;
    if (v !== null && v !== undefined && String(v).trim() !== '') last = c;
    if (norm(v) === norm(title)) return c;
  }
  const c = last + 1;
  const cell = row.getCell(c);
  cell.value = title;
  cell.font = { bold: true, color: { argb: 'FFFFFFFF' } };
  cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF0E7490' } };
  cell.alignment = { horizontal: 'center', vertical: 'middle', wrapText: true };
  ws.getColumn(c).width = 14;
  return c;
}

const num = (v) => (v === '' || v === null || v === undefined || Number.isNaN(Number(v)) ? null : Number(v));

// Writes every row's figures into the sheet and saves the file. A backup of
// the file as it was opened is written once per session next to it.
export async function writeBack({ opened, list, plans }) {
  const ws = opened.wb.getWorksheet(list.sheet);
  if (!ws || !list.headerRow) throw new Error('The sheet is not in the opened workbook.');
  if (opened.original && !opened.backedUp) {
    const backup = opened.path.replace(/(\.xlsx|\.xlsm)$/i, '') + '.mediq-backup.xlsx';
    await window.nexoraDesktop.writeExportFile(backup, toBase64(opened.original));
    opened.backedUp = true;
  }
  const col = Object.fromEntries(Object.entries(SYNC_HEADS).map(([k, t]) => [k, columnFor(ws, list.headerRow, t)]));
  for (const r of list.rows) {
    const rn = r.excel?.rowNumber;
    if (!rn) continue;
    const row = ws.getRow(rn);
    const plan = r.product_code != null ? plans[r.product_code] : null;
    row.getCell(col.qty).value = num(r.qty);
    row.getCell(col.checked).value = r.checked ? CHECK_MARK : null;
    row.getCell(col.ai).value = plan ? num(plan.order_qty) : null;
    row.getCell(col.label).value = plan ? plan.label : null;
  }
  const buf = await opened.wb.xlsx.writeBuffer();
  await window.nexoraDesktop.writeExportFile(opened.path, toBase64(buf));
  return new Date();
}
