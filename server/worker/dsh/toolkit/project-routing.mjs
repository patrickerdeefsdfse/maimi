import { createHash, randomUUID } from 'node:crypto';

export const FORCED_PROJECTS = Object.freeze(['meeting', 'infrastructure-monitor', 'sales-orders']);
const NAMES = {meeting:'会议文档', 'infrastructure-monitor':'vmware', 'sales-orders':'销售订单'};
const SID = /^(?:session-)?[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const OPAQUE = /^pjf_[A-Za-z0-9_-]{32}$/;
const MAX_SALES_ORDER_FILES = 20;
const fail = code => { throw Object.assign(Error(code), {code}); };
const safe = text => String(text || '').replace(/[\x00-\x1f<>]/g, ' ').slice(0, 2000);
const textOf = content => typeof content === 'string' ? content : Array.isArray(content) ? content.filter(p=>p?.type==='text').map(p=>p.text).join('\n') : '';
function titleCall(body) {
  return !body.tools?.length && body.messages?.length === 2 && body.messages[0].role === 'system'
    && textOf(body.messages[0].content).startsWith('Create a concise title for an AI coding-assistant session from the supplied human messages.\n')
    && body.messages[1].role === 'user' && textOf(body.messages[1].content).startsWith('Generate the session title from this JSON array of human messages:\n');
}
function idempotency(request, connector, index) {
  const hex = createHash('sha256').update(request + '\0' + connector + '\0' + index).digest('hex');
  return `${hex.slice(0,8)}-${hex.slice(8,12)}-4${hex.slice(13,16)}-8${hex.slice(17,20)}-${hex.slice(20,32)}`;
}

// Selection is captured at submission. Only an accepted user/message with the
// same native request ID can activate it. No LLM tool choice, filename inference,
// transcript instruction, staged upload, or historical attachment triggers jobs.
export function createProjectRouter({snapshot, current, currentStep, execute, results, now=Date.now}) {
  const admitted = new Map();
  const key = (task, id) => `${task.lease}:${task.sessionId}:${task.generation}:${id}`;
  function register(task, request) {
    if (!SID.test(task.sessionId || '') || request.sessionId !== task.sessionId || !UUID.test(request.requestId || '')) fail('PROJECT_ROUTE_REQUEST_INVALID');
    const selection = snapshot(task.sessionId, {clientKey:task.lease});
    const hasUpload = Array.isArray(request.content) && request.content.some(part=>['file','image'].includes(part?.type));
    const ids = selection.ids.filter(id=>FORCED_PROJECTS.includes(id) && (id!=='sales-orders'||hasUpload));
    if (!ids.length) return;
    for (const [k, row] of admitted) if (row.created + 3600000 < now() && !row.running) admitted.delete(k);
    const k = key(task, request.requestId);
    if (admitted.has(k)) return;
    if (admitted.size >= 512) fail('PROJECT_ROUTE_QUEUE_FULL');
    const chatText = ids.includes('sales-orders') ? textOf(request.content).slice(0,2000) : '';
    admitted.set(k, {task, requestId:request.requestId, ids, chatText, revision:selection.revision, created:now(), controller:new AbortController(), running:false, promise:null});
  }
  function has(task) { return [...admitted.values()].some(row=>row.task===task); }
  function check(row) {
    row.controller.signal.throwIfAborted();
    const live = snapshot(row.task.sessionId, {clientKey:row.task.lease});
    if (current(row.task.sessionId) !== row.task || row.task.revoked || live.revision !== row.revision || row.ids.some(id=>!live.ids.includes(id))) fail('PROJECT_ROUTE_SELECTION_CHANGED');
  }
  async function invoke(row, connector, action, args, index) {
    check(row);
    const value = await execute({operation:'project-invoke', session_id:row.task.sessionId, connector, action, arguments:args,
      request_id:idempotency(row.requestId, connector, index)}, {clientKey:row.task.lease, signal:row.controller.signal});
    check(row); return value;
  }
  function summary(connector, value) {
    const card = value?.project_result;
    if (!card || card.connector !== connector || !['completed','needs_input','failed'].includes(card.status)) fail('PROJECT_ROUTE_RESULT_INVALID');
    if (!UUID.test(value.job_id || '')) fail('PROJECT_ROUTE_JOB_ID_REQUIRED');
    const state=card.status==='completed'?'已完成':card.status==='needs_input'?'请补充必要信息':'本次未完成';
    return `${NAMES[connector]}${state}。\n\n<!-- maimi-project-v1:${value.job_id.toLowerCase()} -->`;
  }
  async function reviewSalesBatch(row, files) {
    // Long batches acquire another normal permit after saving a checkpoint.
    // Replaying a native message reuses each step's idempotency key.
    const input = {
      batch_id: row.requestId, attachment_ids: files.map(file => file.attachment_id),
      ...(row.chatText ? {chat_text:row.chatText} : {})
    };
    let checkpoint=null, next=-1;
    const marker=result=>[`<!-- maimi-sales-review-v1:${result.job_id.toLowerCase()} -->`];
    for (let step=0;step<=Math.ceil(files.length/2)+2;step++) {
      const args=step ? {batch_id:row.requestId} : {...input,...(files.length>2?{start_only:true}:{})};
      let result;
      try {
        result=await invoke(row,'sales-orders','recognize_batch',args,'batch-review-'+step);
      } catch (error) {
        check(row);
        if (checkpoint) return marker(checkpoint);
        throw error;
      }
      if (!UUID.test(result?.job_id || '') || result?.project_result?.connector !== 'sales-orders' ||
          !['completed', 'needs_input', 'failed'].includes(result.project_result.status)) {
        fail('PROJECT_ROUTE_RESULT_INVALID');
      }
      const index=result.order_result?.next_index;
      if (index===undefined) return marker(result);
      if (!Number.isInteger(index)||index<=next||index>files.length) fail('PROJECT_ROUTE_RESULT_INVALID');
      next=index; checkpoint=result;
    }
    fail('PROJECT_ROUTE_RESULT_INVALID');
  }
  async function run(row, attachments, body) {
    check(row); row.running = true;
    try {
      const replies = [];
      if (!Array.isArray(attachments) || attachments.length > 1024 || attachments.some(a=>!OPAQUE.test(a.attachment_id || '') || typeof a.name !== 'string')) fail('PROJECT_ROUTE_ATTACHMENTS_INVALID');
      for (const connector of row.ids) {
        check(row);
        try {
          if (connector === 'infrastructure-monitor') {
            replies.push(summary(connector, await invoke(row, connector, 'status', {}, 0))); continue;
          }
          if (connector === 'sales-orders') {
            if (!attachments.length || attachments.length > MAX_SALES_ORDER_FILES) {
              replies.push(`销售订单：每条消息可上传 1～${MAX_SALES_ORDER_FILES} 份附件，本次收到 ${attachments.length} 份，请调整后发送。`); continue;
            }
            // Let the server inspect each original. The table must also name every
            // file it cannot process instead of silently dropping it here.
            replies.push(...await reviewSalesBatch(row,attachments));
            continue;
          }
          const matches = attachments.filter(a=>/\.(xlsx|xlsm)$/i.test(a.name));
          if (matches.length > 4) { replies.push(`${NAMES[connector]}：本次文件较多，请每次上传不超过 4 份对应文件后发送。`); continue; }
          if (!matches.length) {
            replies.push(summary(connector, await invoke(row, connector, 'requirements', {}, 0)));
            if (attachments.length) replies.push(`${NAMES[connector]}：本次附件格式不符合该项目要求，请按结果卡片说明重新上传。`);
            continue;
          }
          for (let i=0; i<matches.length; i++) {
            const value = await invoke(row, connector, 'generate_from_workbook', {attachment_id:matches[i].attachment_id}, i);
            replies.push(summary(connector, value));
          }
        } catch (error) {
          check(row);
          const message = '本次执行未完成，请检查附件后重试。若下方结果卡片有提示，请按提示修正。';
          replies.push(`${NAMES[connector]}：${message}`);
        }
      }
      check(row); return replies.join('\n\n');
    } finally { row.running = false; }
  }
  async function respond(task, body, onSalesBatch) {
    if (!has(task)) return null;
    if (titleCall(body)) return [...new Set([...admitted.values()].filter(r=>r.task===task).flatMap(r=>r.ids))].map(id=>NAMES[id]).join('、');
    const projection = await currentStep(task.sessionId, {clientKey:task.lease});
    if (!Array.isArray(projection.messages) || projection.messages.length > 32) fail('PROJECT_ROUTE_STEP_INVALID');
    const routed = projection.messages.map(message=>({message,row:admitted.get(key(task,message.request_id))})).filter(x=>x.row);
    if (!routed.length) return null;
    const replies = [];
    for (const {row,message} of routed) {
      check(row);
      if (onSalesBatch && row.ids.includes('sales-orders') && Array.isArray(message.attachments)) {
        const count = message.attachments.length;
        if (count >= 1 && count <= MAX_SALES_ORDER_FILES) onSalesBatch();
      }
      // Concurrent native retries share exactly the same real project run.
      row.promise ||= run(row,message.attachments,body);
      replies.push(await row.promise);
    }
    return replies.join('\n\n');
  }
  function revoke(task) { for (const row of admitted.values()) if (row.task===task) row.controller.abort(); }
  return {register,has,respond,revoke};
}

export function startProjectHeartbeat(res) {
  if (!res.headersSent) res.writeHead(200, {'Content-Type':'text/event-stream', 'Cache-Control':'no-store'});
  const ping = () => { if (!res.writableEnded && !res.destroyed && !res.writableNeedDrain) res.write(': processing\n\n'); };
  ping();
  const timer = setInterval(ping, 10000);
  timer.unref();
  return () => clearInterval(timer);
}

export function writeProjectCompletion(res, body, text, measured={prompt_tokens:0,completion_tokens:0,total_tokens:0}) {
  const common = {id:'project-'+randomUUID(), created:Math.floor(Date.now()/1000), model:String(body.model || 'project-workflow')};
  const usage = measured;
  if (body.stream) {
    if (!res.headersSent) res.writeHead(200, {'Content-Type':'text/event-stream', 'Cache-Control':'no-store'});
    for (const [delta,finish] of [[{role:'assistant',content:text},null],[{},'stop']])
      res.write('data: '+JSON.stringify({...common,object:'chat.completion.chunk',choices:[{index:0,delta,finish_reason:finish}],...(finish&&usage?{usage}:{})})+'\n\n');
    res.end('data: [DONE]\n\n');
  } else {
    res.writeHead(200, {'Content-Type':'application/json', 'Cache-Control':'no-store'});
    res.end(JSON.stringify({...common,object:'chat.completion',choices:[{index:0,message:{role:'assistant',content:text},finish_reason:'stop'}],...(usage?{usage}:{})}));
  }
}
