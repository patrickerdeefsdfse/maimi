import {test} from 'node:test';
import assert from 'node:assert/strict';
import {downloadLeaf,keepOpaqueSuffix,saveDialogPath} from '../shell/src/download-leaf.ts';
import {basename,dirname} from 'node:path';

test('generic downloads preserve common archive and office suffixes without enabling direct saves',async()=>{
 const {needsSaveDialog}=await import('../shell/src/image-download.ts');
 for(const suffix of ['zip','7Z','tar.gz','ods','Doc','xls','PPT','wps','et','DPS']){
  const name='合成文件.'+suffix;
  assert.ok(keepOpaqueSuffix(name));
  assert.ok(needsSaveDialog(name));
 }
 for(const name of ['test.exe','test.doc.exe','test.lnk','a.zip.cmd','ab\u202e.doc','dir/sub.zip','x:doc.xls']){
  assert.equal(keepOpaqueSuffix(name),false);
  assert.ok(needsSaveDialog(name));
 }
});

test('Windows download keeps short and multibyte names and gives duplicate numbers room',()=>{
  const dir='D:/Downloads';
  const chinese='项目'.repeat(40)+'.xlsx';
  assert.equal(downloadLeaf(dir,chinese,0,true),chinese);
  assert.equal(downloadLeaf(dir,'my project 2026.txt',15,true),'my project 2026 (15).txt');
  const folder='D:/'+'Directory/'.repeat(12);
  const prefix='📈'.repeat(124);
  const first=downloadLeaf(folder,prefix+'A.XLSX',0,true);
  assert.notEqual(first,downloadLeaf(folder,prefix+'B.XLSX',0,true));
  for(const i of [0,1,11,999]){
    const leaf=downloadLeaf(folder,prefix+'A.XLSX',i,true);
    assert.ok(leaf.isWellFormed());
    assert.ok(leaf.endsWith((i?' ('+i+')':'')+'.XLSX'));
    assert.ok(folder.length+1+leaf.length+16<=259);
    assert.ok(Buffer.byteLength(downloadLeaf(folder,prefix+'A.XLSX',i,false))<=239);
  }
  assert.throws(()=>downloadLeaf('D:/'+'d'.repeat(241),'a.docx',1,true),/另存为/);
});

test('Save As can drop the directory without changing a long extension or splitting Unicode',()=>{
  for(const length of [28,128,205,211,256]){
    const folder='D'.repeat(length);
    for(const name of ['测试报告.xlsx','测'.repeat(225)+'.docx','document.'+'x'.repeat(46),'📈'.repeat(155)+'.XLSX']){
      const result=saveDialogPath(folder,name,true);
      assert.ok(result.isWellFormed());
      assert.equal(result.slice(result.lastIndexOf('.')),name.slice(name.lastIndexOf('.')));
      assert.ok(result.length+16<=259);
      if(length>=210||length===205&&name.startsWith('document.')) assert.equal(result,basename(result));
      else assert.equal(dirname(result),folder);
    }
  }
  assert.equal(dirname(saveDialogPath('d'.repeat(205),'项目.'+'x'.repeat(31),true)),'d'.repeat(205));
  assert.equal(saveDialogPath('d'.repeat(205),'项目清单2027.'+'x'.repeat(31),true),'项目清单2027.'+'x'.repeat(31));
  for(const name of ['dir/a.pdf','a\u202e.doc','a.pdf:evil','file.'+'x'.repeat(260),'..']){
    assert.equal(saveDialogPath('Downloads',name,true),'下载文件.bin');
  }
});
