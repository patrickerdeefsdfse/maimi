import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

const runtime = process.env.MAIMI_TEST_DSH_ROOT;
const primary = process.env.MAIMI_TEST_PRIMARY_RUNTIME;
const windows = {skip: !runtime || !primary || process.platform !== 'win32'};

test('native DSH office provider supplies the packaged workflow without an external reader', windows, async t => {
  const req = createRequire(join(runtime, 'package.json'));
  const load = name => import(pathToFileURL(req.resolve('@deepseek-ai/' + name)));
  const {Context} = await load('cordis');
  const {SkillRegistry} = await load('dsh-skill');
  const ctx = new Context();
  t.after(() => ctx.fiber.dispose());
  await ctx.plugin(SkillRegistry).await();
  await ctx.plugin(await load('dsh-skill-office'), {
    assetRoot:join(runtime,'node_modules','@deepseek-ai','dsh-skill-office','assets'),
    pythonEnvironment:'workspace-dependencies',
  }).await();
  const options={signal:AbortSignal.timeout(10_000)};
  const skill=await ctx.skills.get('office',options);
  assert.equal(skill.provider,'dsh-office');
  assert.match(skill.content,/load_workspace_dependencies/);
  assert.equal(await ctx.skills.get('wps-read',options),undefined);
});

test('real DSH OfficeKit renders local DOCX and XLSX and reuses PDF bytes without changing inputs', windows, async t => {
  const root = await mkdtemp(join(tmpdir(), 'maimi-office-'));
  const req = createRequire(join(runtime, 'package.json'));
  const load = name => import(pathToFileURL(req.resolve('@deepseek-ai/' + name)));
  const { Context } = await load('cordis');
  const ctx = new Context();
  t.after(async () => {
    try { await ctx.fiber.dispose(); }
    finally { await rm(root, {recursive:true, force:true}); }
  });
  const python = (source, input) => execFileSync(join(primary, 'dependencies', 'python', 'python.exe'), ['-I', '-B', '-X', 'utf8', '-c', source],
    { cwd:root, windowsHide:true, input, timeout:120_000, encoding:'utf8' });
  // The preview honors printed column widths. Read cells, not PDF text,
  // when the complete value of a narrow column matters.
  python(`
from docx import Document
from openpyxl import Workbook
doc = Document()
doc.add_paragraph("MAIMI-DOCX Apple 7 Orange 4 Total 11")
doc.add_table(rows=1, cols=1).cell(0,0).text = "明细 731"
doc.save("合 成.docx")
reopened = Document("合 成.docx")
assert "Total 11" in reopened.paragraphs[0].text
assert reopened.tables[0].cell(0,0).text == "明细 731"
book = Workbook()
book.active.append(["MAIMI-XLSX", "Apple 7", "Orange 4", "Total 11"])
book.active.column_dimensions["A"].width = 19
book.save("合 成.xlsx")
`);
  await ctx.plugin((await load('dsh-office-kit')).default, {outputDirectory:join(root, 'out')}).await();
  const kit = ctx.get('officeKit');
  for (const extension of ['docx','xlsx']) {
    const file = join(root, '合 成.' + extension);
    const original = await readFile(file);
    const source = {key:file, version:'1', bytes:original.length,
      read: async () => ({bytes:original, version:'1'})};
    const request = {extension, priority:'foreground', source};
    const result = await kit.convert(request, AbortSignal.timeout(55_000));
    const cached = await kit.convert(request, AbortSignal.timeout(55_000));
    assert.deepEqual(cached.pdf, result.pdf);
    assert.deepEqual(await readFile(file), original);
    const text = python(`
import io, sys
from pypdf import PdfReader
pdf = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
print(' '.join(page.extract_text() for page in pdf.pages))
`, result.pdf);
    assert.ok(text.replace(/\s/g,'').includes('MAIMI-' + extension.toUpperCase() + 'Apple7Orange4Total11'));
  }
});
