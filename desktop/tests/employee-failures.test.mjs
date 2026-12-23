import {test} from 'node:test'
import assert from 'node:assert/strict'
import {employeeFailureText} from '../shell/src/company-chat-failures.ts'
test('project only bridge messages in employee failure rows',()=>{
 for(const [status,code,message] of [[429,'RATE_LIMIT','请求过于频繁，请等 7 秒后重试。'],[400,'PAYLOAD_TOO_LARGE','请求内容过大（413），请缩小附件或拆分输入后重试。'],[403,'COMPANY_MODEL_REQUEST_FAILED','当前账号没有使用此模型的权限，请更换模型或联系公司 IT。']]){
   assert.equal(employeeFailureText(status+': '+JSON.stringify({code,message})),message)
   assert.equal(employeeFailureText(status+': '+JSON.stringify({error:{code,message}})),message)
 }
 assert.equal(employeeFailureText('没有收到回答正文，请重试。'),'没有收到回答正文，请重试。')
 assert.doesNotMatch(employeeFailureText('500: {"code":"INTERNAL","message":"private-detail"}'),/INTERNAL|private|[{}]/)
 assert.doesNotMatch(employeeFailureText('400: {"code":"RATE_LIMIT","message":"<div>测试</div>"}'),/<|>/)
})
