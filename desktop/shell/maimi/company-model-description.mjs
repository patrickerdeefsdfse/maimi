// Only model capabilities cross the parent/host boundary. Connection settings
// and credentials belong to the authorizing process.
export function companyModelDescription(model) {
  const info = {id: model.id, name: model.name || model.id};
  for (const key of ['contextWindow', 'maxTokens']) {
    if (Number.isSafeInteger(model[key]) && model[key] > 0) info[key] = model[key];
  }
  if (Array.isArray(model.inputModalities) && model.inputModalities.includes('text')) {
    info.inputModalities = ['text','image'].filter(value => model.inputModalities.includes(value));
  }
  if (typeof model.reasoning === 'boolean') info.reasoning = model.reasoning;
  if (['openai','deepseek','openrouter','together','baseten','zai','qwen','chat-template',
       'qwen-chat-template','string-thinking','ant-ling'].includes(model.thinkingFormat)) {
    info.thinkingFormat = model.thinkingFormat;
  }
  return info;
}

export function nativeModelDescription(model) {
  const {inputModalities, thinkingFormat, ...rest} = companyModelDescription(model);
  return {...rest, ...(inputModalities && {input: inputModalities}),
    ...(thinkingFormat && {compat:{thinkingFormat}})};
}
