import {test} from 'node:test';
import assert from 'node:assert/strict';
import {downloadLeaf} from '../shell/src/download-leaf.ts';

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
