// The model gateway uses OpenAI chat completions. Reasoning and whitespace
// become real blocks in the desktop adapter, so a bare stop after either can
// otherwise mark a turn as completed without giving the employee an answer.
const visible = text => typeof text === 'string' && /[^\s\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}]/u.test(text);
const empty = JSON.stringify({error:{code:'EMPTY_RESPONSE',message:'没有收到回答正文，请重试。'}});
const interrupted = 'data: ' + JSON.stringify({error:{code:'RESPONSE_INTERRUPTED',
  message:'回复中断，内容可能不完整。如涉及文件或任务，请先核对结果再重试。'}}) + '\n\n';
export function interruptedResponse(res) {
  // A partial upstream frame is buffered locally and must never reach the SDK.
  res.end('\n\n' + interrupted);
}
const jsonHeaders = {'content-type':'application/json','cache-control':'no-store'};
// Bound metadata retained across frames independently of sparse provider indices.
const maxChoices = 256, maxCallsPerChoice = 1024;

export function emptyResponse(res, stream) {
  if (stream) return res.end('data: ' + empty + '\n\n');
  res.writeHead(502,jsonHeaders);
  res.end(empty);
}

function hasOutput(message) {
  if (!message) return false;
  if (visible(message.content) || visible(message.refusal) || visible(message.function_call?.name)) return true;
  if (Array.isArray(message.tool_calls) && message.tool_calls.some(call =>
    visible(call?.function?.name) || visible(call?.custom?.name))) return true;
  if (message.audio?.data || message.audio?.id || message.images?.length) return true;
  return Array.isArray(message.content) && message.content.some(part => {
    if (typeof part === 'string') return visible(part);
    if (!part || /^(reasoning|thinking|reasoning_content|redacted_thinking)$/.test(part.type)) return false;
    return visible(part.text) || visible(part.refusal) || part.image_url || part.image || part.audio || part.file || part.data;
  });
}

function parse(text) {
  try { return JSON.parse(text); } catch { return undefined; }
}

// The bundled Pi stream adapter only accepts text in delta.content. Keep
// media blocks available separately and never convert reasoning to an answer.
function normalizeContent(message, delta) {
  if (!message || typeof message !== 'object') return false;
  let changed = false;
  if (delta && Array.isArray(message.content)) {
    const text = [], media = [];
    for (const part of message.content) {
      if (typeof part === 'string') text.push(part);
      else if (part && !/^(reasoning|thinking|reasoning_content|redacted_thinking)$/.test(part.type)) {
        if (typeof part.text === 'string') text.push(part.text);
        else if (typeof part.refusal === 'string') text.push(part.refusal);
        if (part.image_url || part.image || part.audio || part.file || part.data) media.push(part);
      }
    }
    message.content = text.join('');
    if (media.length) {
      message.content_parts = media;
      if (!visible(message.content) && !visible(message.refusal)) {
        message.content = '本次回复含有非文字内容，当前客户端无法直接显示。';
      }
    }
    changed = true;
  }
  if (visible(message.refusal) && !hasOutput({content:message.content})) {
    message.content = message.refusal;
    changed = true;
  }
  return changed;
}

// A tool name can arrive separately from its id or arguments. Track it per
// choice and tool index rather than treating a finish reason as a tool call.
function inspectChoice(choice, state, stream) {
  const message = choice?.delta ?? choice?.message;
  const changed = normalizeContent(message, stream && !!choice?.delta);
  if (hasOutput(message) || visible(choice?.text)) state.output = true;
  if (visible(message?.function_call?.name)) state.legacy = true;
  if (message?.tool_calls != null && !Array.isArray(message.tool_calls)) return null;
  if (Array.isArray(message?.tool_calls)) {
    for (const [i, call] of message.tool_calls.entries()) {
      if (!call || typeof call !== 'object') return null;
      const key = call.index ?? i;
      if (!Number.isSafeInteger(key) || key < 0) return null;
      if (!state.calls.has(key) && state.calls.size >= maxCallsPerChoice) return null;
      if (visible(call?.function?.name) || visible(call?.custom?.name)) state.calls.set(key,true);
      else if (!state.calls.has(key)) state.calls.set(key,false);
    }
  }
  const finish = choice?.finish_reason;
  if (finish === 'tool_calls' || finish === 'function_call') {
    if ((!state.calls.size && !state.legacy) || [...state.calls.values()].includes(false)) return null;
  } else if (finish && finish !== 'stop') {
    // Do not misclassify length, content filtering or provider failures as an empty reply.
    state.output = true;
  }
  if (finish === 'stop' && (!state.output || [...state.calls.values()].includes(false))) return null;
  return changed;
}

// Inspect every complete event. A text fragment may be followed by array
// content later. Only rewrite affected data lines; leave SSE metadata intact.
export function createCompletionGuard(stream, {requireFinish=false}={}) {
  const decoder = new TextDecoder();
  const limit = stream ? 1024 * 1024 : 16 * 1024 * 1024;
  const states = new Map();
  const separator = /\r\n\r\n|\n\n|\r\r/g;
  let pending = '', suffix = '', forward = false, output = false;
  let failure = false, finished = false;
  function inspect(data) {
    const value = parse(data);
    if (stream && requireFinish && (value === undefined || value?.error?.message === 'personal_model_stream_ended')) {
      failure = true;
      return '';
    }
    if (value?.error || value === undefined) {
      finished = true;
      output = true; // Preserve provider and parser errors.
      return data;
    }
    if (visible(value?.answer)) output = true;
    if (!Array.isArray(value?.choices)) return data;
    let changed = false;
    for (const [i, choice] of value.choices.entries()) {
      const index = choice?.index ?? i;
      if (!Number.isSafeInteger(index) || index < 0) return null;
      if (!states.has(index) && states.size >= maxChoices) return null;
      if (!states.has(index)) states.set(index,{calls:new Map(),output:false});
      const state = states.get(index);
      const normalized = inspectChoice(choice,state,stream);
      if (normalized === null) return null;
      if (choice?.finish_reason) finished = true;
      if (normalized) changed = true;
      if (state.output) output = true;
    }
    if (!stream && !output) return null;
    return changed ? JSON.stringify(value) : data;
  }
  // The installed OpenAI adapter rejects EOF without a finish reason. Tell
  // employees to check existing effects instead of reporting a socket error.
  const incomplete = () => requireFinish && states.size && output && !finished;
  return part => {
    if (failure) return '';
    const chunk = decoder.decode(part,{stream:part !== undefined});
    if (forward) return chunk;
    // No complete event is left in pending. Test only new text and the
    // possible split delimiter, without flattening a large partial frame
    // on every read. EOF and the inspection budget still use the full path.
    if (stream && part !== undefined && pending && pending.length + chunk.length <= limit) {
      const boundary = suffix + chunk;
      separator.lastIndex = 0;
      if (!separator.test(boundary)) {
        pending += chunk;
        suffix = boundary.slice(-3);
        return '';
      }
    }
    const resume = Math.max(0,pending.length - 3);
    let text = pending + chunk;
    pending = '';
    if (!stream) {
      if (part === undefined) {
        return text.trim() ? inspect(text) : null;
      }
      // Large media can exceed the inspection budget. Preserve it unchanged.
      if (text.length > limit) { forward = true; return text; }
      pending = text;
      return '';
    }
    // Providers sometimes close immediately after the last data line. Flush
    // it through the same parser so the client receives a complete SSE event.
    if (part === undefined && text && !/(?:\r\n\r\n|\n\n|\r\r)$/.test(text)) {
      text += text.endsWith('\r\n') ? '\r\n' : text.endsWith('\r') ? '\r' : text.endsWith('\n') ? '\n' : '\n\n';
    }
    separator.lastIndex = resume;
    let start = 0, match, result = '';
    while ((match = separator.exec(text))) {
      const event = text.slice(start,match.index);
      start = separator.lastIndex;
      const lines = event.split(/\r\n|\r|\n/);
      const data = lines.filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).replace(/^ /,'')).join('\n').trim();
      if (data === '[DONE]' && !output) return null;
      if (data === '[DONE]' && incomplete()) failure = true;
      const normalized = !data || data === '[DONE]' ? data : inspect(data);
      if (failure) return result + interrupted;
      if (normalized === null) return null;
      if (normalized === data) result += event;
      else {
        const meta = lines.filter(line => !line.startsWith('data:'));
        result += [...meta,'data: ' + normalized].join(match[0].slice(0,match[0].length/2));
      }
      result += match[0];
    }
    if (part === undefined) return incomplete() ? result + interrupted : output ? result : null;
    if (text.length - start > limit) { forward = true; return result + text.slice(start); }
    pending = text.slice(start);
    suffix = pending.slice(-3);
    return result;
  };
}

function waitSeconds(headers) {
  const ms = headers?.get('retry-after-ms');
  const retry = headers?.get('retry-after');
  if (/^\d{1,8}$/.test(ms) && Number(ms)>0 && Number(ms)<=86400000) return Math.ceil(Number(ms)/1000);
  const seconds = /^\d{1,5}$/.test(retry) ? Number(retry)
    : retry && new Date(retry).toUTCString() === retry ? Math.ceil((Date.parse(retry)-Date.now())/1000) : 0;
  return seconds > 0 && seconds <= 86400 ? seconds : undefined;
}

// Treat only small, recognized JSON error identifiers as structured hints.
// Never echo remote strings or wait for a slow teardown to show the status.
export async function modelAdvice(response) {
  if (![400,422].includes(response.status) || !response.body ||
      !/^application\/json\b/i.test(response.headers.get('content-type') || '') ||
      Number(response.headers.get('content-length')) > 2048) return;
  const reader=response.body.getReader();
  let timer;
  try {
    const read = async () => {
      const chunks=[];
      let size=0;
      for (;;) {
        const {value,done}=await reader.read();
        if (done) break;
        if ((size+=value.length)>2048) return;
        if (value.length) chunks.push(value);
      }
      const detail=JSON.parse(Buffer.concat(chunks,size).toString())?.detail;
      if (response.status === 400) {
        if (detail === 'personal_model_not_allowed') return '所选模型当前不可用，请刷新模型列表或更换模型。';
        return;
      }
      switch (detail) {
        case 'personal_model_image_not_supported': return '当前模型不支持读取图片，请更换支持图片的模型或改用文字提问。';
        case 'personal_model_vision_unverified': return '暂时无法确认模型能否读取图片，请稍后重试或改用文字提问。';
        case 'personal_model_image_rejected': return '模型拒绝了这张图片，请更换图片或改用文字提问。';
      }
    };
    return await Promise.race([read(),new Promise(resolve=>{timer=setTimeout(resolve,350);})]);
  } catch {
    return;
  } finally {
    clearTimeout(timer);
    void reader.cancel().catch(()=>{});
  }
}

export function modelFailure(res, status, headers, advice) {
  let error = {code:'COMPANY_MODEL_REQUEST_FAILED'};
  const outgoing = {...jsonHeaders};
  if (status === 413) {
    // pi-ai treats *every* HTTP 413 and REQUEST_TOO_LARGE as model context
    // overflow. Use INVALID_REQUEST semantics at this local boundary instead.
    status = 400;
    error = {code:'PAYLOAD_TOO_LARGE',message:'请求内容过大（413），请缩小附件或拆分输入后重试。'};
  } else if (status === 429) {
    const seconds = waitSeconds(headers);
    if (seconds) outgoing['retry-after'] = String(seconds);
    error = {code:'RATE_LIMIT',message:seconds ? '请求过于频繁，请等 ' + seconds + ' 秒后重试。' : '请求过于频繁，请稍后重试。'};
  } else if (status >= 400 && status < 500) {
    error.message = advice ?? ({
      400:'请求格式有误，请检查输入和附件后重试。',
      401:'公司登录状态已失效，请重新登录。',
      403:'当前账号没有使用此模型的权限，请更换模型或联系公司 IT。',
      404:'找不到所选模型或服务，请刷新模型列表后重试。',
      408:'模型请求超时，请稍后重试。',
      415:'不支持此附件格式，请转换格式后重试。',
      422:'无法处理本次输入，请检查内容和附件后重试。'
    })[status] ?? '模型未接受本次请求，请检查输入或联系公司 IT。';
  } else if (status >= 500) {
    error.message = '模型服务暂时不可用，请稍后重试。';
  }
  res.writeHead(status, outgoing);
  res.end(JSON.stringify({error}));
}
