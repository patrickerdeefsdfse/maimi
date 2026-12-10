"""Read the public model capabilities accepted by the desktop provider."""


def model_metadata(row):
    """Capabilities advertised by Tokenkey. Never copy provider credentials or URLs."""
    result = {}
    for key, alias in (("contextWindow", "context_window"), ("maxTokens", "max_tokens")):
        value = row.get(key, row.get(alias))
        if type(value) is int and 0 < value <= 2**31 - 1:
            result[key] = value
    if type(row.get("reasoning")) is bool:
        result["reasoning"] = row["reasoning"]
    value = row.get("thinkingFormat", row.get("thinking_format"))
    if isinstance(value, str) and value in {"openai","deepseek","openrouter","together","baseten","zai",
                                            "qwen","chat-template","qwen-chat-template","string-thinking","ant-ling"}:
        result["thinkingFormat"] = value
    return result
