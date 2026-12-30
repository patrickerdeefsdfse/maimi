// Only model capabilities cross the parent/host boundary. Connection settings
// and credentials belong to the authorizing process.
export function companyModelDescription(model) {
  const display = model.name || model.id;
  // The gateway still receives the exact model ID and compatibility settings.
  const version = /^deepseek[- _]+((?:v|r)\d+(?:\.\d+)*(?:[- _][a-z0-9.]+)*)$/i.exec(display);
  const name = version ? version[1].replace(/^./, letter=>letter.toUpperCase()).replace(/[-_]/g, ' ')
    : /^deepseek[- _]flash$/i.test(display) ? 'Flash'
    : /^deepseek-chat$/i.test(display) ? 'Chat'
    : /^deepseek-reasoner$/i.test(display) ? 'Reasoner' : display;
  const info = {id: model.id, name};
  for (const key of ['contextWindow', 'maxTokens']) {
    if (Number.isSafeInteger(model[key]) && model[key] > 0) info[key] = model[key];
  }
  // A legacy catalogue can omit modalities. A present but malformed or
  // conflicting declaration must never promote a text model to image input.
  const keys = ['inputModalities', 'input_modalities'].filter(key => Object.hasOwn(model, key));
  if (keys.length) {
    info.inputModalities = keys.every(key => {
      const value = model[key];
      return Array.isArray(value) && value.length === 2 && value.includes('text') && value.includes('image');
    }) ? ['text', 'image'] : ['text'];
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
  // Match web_models for *input admission* on the authorized company route.
  // DSH otherwise silently uses a text-only default for an unknown model.
  // Keep the raw catalogue unchanged. The selected upstream can still reject
  // the image; never silently strip it, probe unrelated models, or reroute.
  return {...rest, input: inputModalities ?? ['text', 'image'],
    ...(thinkingFormat && {compat:{thinkingFormat}})};
}
