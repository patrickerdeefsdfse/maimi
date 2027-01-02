'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const path = require('node:path');
const vm = require('node:vm');
const src = require('node:fs').readFileSync(path.join(__dirname, '../gateway/app/portal_theme/heatsink.js'), 'utf8');
const parser = src.slice(src.indexOf('  function parseCsvText('), src.indexOf('  async function runImport('));
const parse = vm.runInNewContext(parser + '\n csvToProfiles');
const payload = text => JSON.parse(JSON.stringify(parse(text)));

test('sparse CSV does not send defaults for absent or blank columns', () => {
  assert.deepEqual(payload('\uFEFF型材编码,备注,厂家,齿片厚度(mm),风险提示\r\nA97001,"a,b", ,0,'), [
    {code: 'A97001', notes: 'a,b', fin_thickness_mm: '0'}
  ]);
  assert.deepEqual(payload('记录ID,截面宽W(mm)\nABC,31'), [{id: 'ABC', w: '31'}]);
});

test('explicit CSV wave, drawings, area and risk flags are kept', () => {
  const [p] = payload('型材编码,波浪齿,风险提示,面积来源,预览文件,原图CAD中心坐标X,原图CAD中心坐标Y\nB97012,无波浪齿,报废,high,d.svg,0,2');
  assert.deepEqual(p, {code:'B97012', wave_fin:'no', flags:['deprecated'], area_conf:'high', svg:'d.svg', cad_xy:[0,2]});
});

test('ambiguous CSV columns and unfinished quotes are rejected', () => {
  assert.throws(() => parse('型材编码,备注,备注\nA97001,x,y'));
  assert.throws(() => parse('型材编码,备注\nA97001,"x'));
});

test('csvCell neutralizes spreadsheet formula prefixes without corrupting signed numbers', () => {
  const cellSrc = src.slice(src.indexOf('  function csvCell('), src.indexOf('  function downloadCsv('));
  const csvCell = vm.runInNewContext(cellSrc + '\n csvCell');
  assert.equal(csvCell('=SUM(A1:A2)'), "'=SUM(A1:A2)");
  assert.equal(csvCell('+cmd|calc'), "'+cmd|calc");
  assert.equal(csvCell('-1+2'), "'-1+2");
  assert.equal(csvCell('@HYPERLINK'), "'@HYPERLINK");
  assert.equal(csvCell('normal,text'), '"normal,text"');
  assert.equal(csvCell(-12.5), '-12.5');
  assert.equal(csvCell('-12.5'), '-12.5');
  assert.equal(csvCell('+42'), '+42');
  const [rt] = payload('型材编码,备注,原图CAD中心坐标X,原图CAD中心坐标Y\nA001,\'-1+2,-12.5,3.25');
  assert.deepEqual(rt, {code: 'A001', notes: '-1+2', cad_xy: [-12.5, 3.25]});
});
