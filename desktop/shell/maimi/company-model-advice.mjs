// Plain text shared by the local model bridge and the sandboxed preload.
export const localAdvice = Object.freeze({
  MODEL_NOT_AUTHORIZED:'当前账号没有使用此模型的权限，请更换模型或联系公司 IT。',
  COMPANY_SESSION_UNAVAILABLE:'暂时无法验证登录状态，请检查公司网络后重试。',
  COMPANY_SESSION_EXPIRED:'公司登录状态已失效，请重新登录。',
  COMPANY_SESSION_CHANGED:'登录状态已变化，请确认当前账号后重试。',
  COMPANY_MODEL_UNAVAILABLE:'暂时无法连接模型服务，请检查公司网络后重试。',
  INVALID_JSON:'请求格式有误，请检查输入和附件后重试。'
});
