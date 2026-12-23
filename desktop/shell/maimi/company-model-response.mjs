// The model gateway uses OpenAI chat completions. Reasoning and whitespace
// become real blocks in the desktop adapter, so a bare stop after either can
// otherwise mark a turn as completed without giving the employee an answer.
const visible = text => typeof text === 'string' && /[^\s\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}]/u.test(text);
const empty = JSON.stringify({error:{code:'EMPTY_RESPONSE',message:'没有收到回答正文，请重试。'}});
const jsonHeaders = {'content-type':'application/json','cache-control':'no-store'};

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

function canForward(value) {
  if (value?.error || visible(value?.answer)) return true;
  return Array.isArray(value?.choices) && value.choices.some(choice =>
    hasOutput(choice?.delta) || hasOutput(choice?.message) || visible(choice?.text)
    || (choice?.finish_reason && choice.finish_reason !== 'stop'));
}

// Keep complete events moving (including heartbeats and thinking). Inspect
// only until the first usable output. Never buffer an entire stream, rewrite a
// valid delta or fabricate an assistant answer. null means a terminal error.
export function createCompletionGuard(stream) {
  const decoder = new TextDecoder();
  const limit = stream ? 1024 * 1024 : 16 * 1024 * 1024;
  let pending = '', forward = false;
  return part => {
    const resume = Math.max(0,pending.length - 3);
    const text = pending + decoder.decode(part,{stream:part !== undefined});
    pending = '';
    if (forward) return text;
    if (!stream) {
      if (part === undefined) {
        const value = parse(text);
        if (!text.trim() || (!canForward(value) && Array.isArray(value?.choices))) return null;
        return text;
      }
      // Large media can exceed the inspection budget. Preserve it unchanged.
      if (text.length > limit) { forward = true; return text; }
      pending = text;
      return '';
    }
    const separator = /\r\n\r\n|\n\n|\r\r/g;
    separator.lastIndex = resume;
    let start = 0, match;
    while ((match = separator.exec(text))) {
      const event = text.slice(start,match.index);
      start = separator.lastIndex;
      const data = event.split(/\r\n|\r|\n/).filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).replace(/^ /,'')).join('\n').trim();
      if (!data) continue;
      if (data === '[DONE]') return null;
      const value = parse(data);
      if (value === undefined || canForward(value)) { forward = true; return text; }
      if (!value) continue;
      if (Array.isArray(value.choices) && value.choices.some(choice => choice?.finish_reason === 'stop')) return null;
    }
    if (part === undefined || text.length - start > limit) { forward = true; return text; }
    pending = text.slice(start);
    return text.slice(0,start);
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

export function modelFailure(res, status, headers) {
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
  } else if (status >= 500) {
    error.message = '模型服务暂时不可用，请稍后重试。';
  }
  res.writeHead(status, outgoing);
  res.end(JSON.stringify({error}));
}
