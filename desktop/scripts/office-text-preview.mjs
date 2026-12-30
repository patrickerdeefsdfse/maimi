// Embedded by document_preview.py in the renderer. No host filesystem or network access.
// Only open the main Word body. Never resolve relationships, load media or render HTML.
const MAX_FILE = 8 * 1024 * 1024;
const MAX_BODY = 2 * 1024 * 1024;
const MAX_TEXT = 80000;
const MAX_ENTRIES = 2048;
const WORD_NS = new Set([
  "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
  "http://purl.oclc.org/ooxml/wordprocessingml/main",
]);

function check(valid) {
  if (!valid) throw new Error("DOCX text preview unavailable");
}

async function inflate(input, length, signal) {
  const reader = new Blob([input]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
  const output = new Uint8Array(length);
  let at = 0;
  try {
    for (;;) {
      signal.throwIfAborted();
      const { done, value } = await reader.read();
      if (done) break;
      check(at + value.length <= length);
      output.set(value, at);
      at += value.length;
    }
    check(at === length);
    return output;
  } finally {
    await reader.cancel().catch(() => {});
  }
}

function checksum(body) {
  let value = -1;
  for (const byte of body) {
    value ^= byte;
    for (let n = 0; n < 8; ++n) value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
  }
  return (value ^ -1) >>> 0;
}

// Deliberately limited to ordinary single-disk, non-encrypted ZIP documents.
// Check both headers and cap the decompressed output before parsing any XML.
export async function maimiDocumentPart(data, signal) {
  check(data instanceof Uint8Array && data.length <= MAX_FILE);
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const u16 = i => view.getUint16(i, true);
  const u32 = i => view.getUint32(i, true);
  check(u32(0) === 0x04034b50);
  let end = data.length - 22;
  const min = Math.max(0, end - 65535);
  for (; end >= min; --end) {
    if (u32(end) === 0x06054b50 && end + 22 + u16(end + 20) === data.length) break;
  }
  check(end >= min && u32(end + 4) === 0);
  const count = u16(end + 10);
  const directory = u32(end + 16);
  check(count <= MAX_ENTRIES && count === u16(end + 8) && directory + u32(end + 12) === end);
  let at = directory;
  let target, types = false;
  const decoder = new TextDecoder("utf-8", { fatal: true });
  for (let i = 0; i < count; ++i) {
    signal.throwIfAborted();
    check(at + 46 <= end && u32(at) === 0x02014b50 && u16(at + 34) === 0);
    const flags = u16(at + 8);
    const method = u16(at + 10);
    const nameLen = u16(at + 28);
    const local = u32(at + 42);
    const next = at + 46 + nameLen + u16(at + 30) + u16(at + 32);
    check(next <= end && !(flags & 0x2041) && local + 30 <= directory && u32(local) === 0x04034b50);
    check(u16(local + 6) === flags && u16(local + 8) === method && u16(local + 26) === nameLen);
    const name = decoder.decode(data.subarray(at + 46, at + 46 + nameLen));
    check(name === decoder.decode(data.subarray(local + 30, local + 30 + nameLen)));
    check(!/vbaProject\.bin$/i.test(name));
    if (name === "[Content_Types].xml") types = true;
    if (name === "word/document.xml") {
      check(!target && (method === 8 || method === 0));
      const size = u32(at + 24);
      const start = local + 30 + nameLen + u16(local + 28);
      const stop = start + u32(at + 20);
      check(size > 0 && size <= MAX_BODY && stop <= directory);
      target = { start, stop, size, method, crc: u32(at + 16) };
    }
    at = next;
  }
  check(at === end && types && target);
  const raw = data.subarray(target.start, target.stop);
  const body = target.method === 8 ? await inflate(raw, target.size, signal) : raw;
  signal.throwIfAborted();
  check(body.length === target.size && checksum(body) === target.crc);
  const xml = decoder.decode(body);
  check(!/<!DOCTYPE|<!ENTITY/i.test(xml));
  return xml;
}

export function maimiBodyText(xml) {
  const root = new DOMParser().parseFromString(xml, "application/xml").documentElement;
  const ns = root.namespaceURI;
  check(root.localName === "document" && WORD_NS.has(ns));
  const body = Array.from(root.children).find(node => node.namespaceURI === ns && node.localName === "body");
  check(body);
  let text = "", truncated = false;
  function visit(node, depth) {
    check(depth < 96);
    if (node.namespaceURI !== ns) return;
    const name = node.localName;
    if (["del", "moveFrom", "drawing", "object", "pict", "instrText"].includes(name)) return;
    if (name === "r" && ["vanish", "webHidden", "specVanish"].some(k => node.getElementsByTagNameNS(ns, k).length)) return;
    if (name === "t") text += node.textContent;
    else if (name === "tab") text += "\t";
    else if (name === "br" || name === "cr") text += "\n";
    else {
      for (let child = node.firstElementChild; child; child = child.nextElementSibling) {
        if (text.length >= MAX_TEXT) { truncated = true; break; }
        visit(child, depth + 1);
      }
      if (name === "tc") text = text.replace(/\n$/, "") + "\t";
      if (name === "p" || name === "tr") text += "\n";
    }
  }
  visit(body, 0);
  truncated ||= text.length > MAX_TEXT;
  text = text.slice(0, MAX_TEXT).trim();
  check(text);
  return { text, truncated };
}

// This is a last resort for a failed PDF conversion, never for denied access.
// Keep the same workspace reader, limits and caller's cancellation signal. No PDF cache entry.
export async function maimiWordFallback(files, file, signal, identity, error) {
  signal.throwIfAborted();
  if (file.hostId !== undefined || error?.code !== "document-render/failed" ||
      !["failed", "invalid-output", "timeout", "unavailable"].includes(error.details?.reason) ||
      !/\.docx$/i.test(file.path) || !identity?.absolutePath || !identity.version ||
      !Number.isSafeInteger(identity.bytes) || identity.bytes < 22 || identity.bytes > MAX_FILE) return;
  const matches = result => result?.ok && result.value?.absolutePath === identity.absolutePath &&
    result.value.version === identity.version && result.value.bytes === identity.bytes;
  try {
    // DSH 0.4 requires WorkspaceLocation on both calls, including local files.
    const location = { path: file.path };
    const read = await files.readBytes(file.sessionId, location, {}, signal);
    signal.throwIfAborted();
    check(matches(read) && read.value.eof && read.value.offset === 0 && read.value.data.length === identity.bytes);
    const maimiWord = maimiBodyText(await maimiDocumentPart(read.value.data, signal));
    const latest = await files.stat(file.sessionId, location, signal);
    signal.throwIfAborted();
    check(matches(latest));
    return { ok: true, value: { absolutePath: identity.absolutePath, version: identity.version, maimiWord } };
  } catch {
    signal.throwIfAborted();
    // Preserve the converter's original error when no reliable text is available.
  }
}

export function maimiWordView(body, reload, jsx) {
  return jsx("section", {
    "aria-label": "Word 正文预览",
    style: { height: "100%", minHeight: 0, overflow: "auto", padding: 16, boxSizing: "border-box" },
    children: [
      jsx("div", {
        role: "status",
        style: { marginBottom: 12, fontSize: 13, lineHeight: 1.6 },
        children: [
          body.truncated ? "排版预览失败，仅显示部分正文，不含图片或原始版式。" :
            "排版预览失败，已显示正文，不含图片或原始版式。",
          jsx("button", { type: "button", onClick: reload, style: { textDecoration: "underline", cursor: "pointer" },
            children: "重试排版预览" }, "retry")
        ]
      }, "status"),
      jsx("div", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.7 }, children: body.text }, "text")
    ]
  });
}
