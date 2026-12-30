"""Build the Windows 0.4 rc.2 display-text index from bundled public packages only.

Run before sealing the DSH runtime. No runtime filesystem hook, data cache,
profile inspection, plugin code execution or substitution of module resolution.
"""
from pathlib import Path
import hashlib
import json
import re

BOOT_SHA256 = '301398a745bafd73cae5137f0b580c6dfe484f281da67ebc3845a1c89ebc589e'
LANGUAGE = re.compile(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*')
VERSION = '0.4.0-rc.2'


def display_entries(scope):
    """Only packages with exact, unconditional locale and manifest exports."""
    result = {}
    for directory in sorted(scope.glob('dsh-*')):
        if not re.fullmatch(r'dsh-[a-z0-9-]+', directory.name):
            continue
        package = directory / 'package.json'
        if not directory.is_dir() or directory.resolve() != directory or not package.is_file() or package.resolve() != package:
            continue
        manifest = json.loads(package.read_bytes())
        name = '@deepseek-ai/' + directory.name
        exports = manifest.get('exports')
        if manifest.get('name') != name or manifest.get('version') != VERSION or not isinstance(exports, dict):
            continue
        if (exports.get('./locale/*.json') != './locale/*.json' or
                exports.get('./package.json') != './package.json' or
                any(k.startswith('./locale/') and k != './locale/*.json' for k in exports)):
            continue
        locale = directory / 'locale'
        if not locale.is_dir() or locale.resolve() != locale:
            continue
        dictionaries = {}
        for path in sorted(locale.glob('*.json')):
            key = path.stem.lower()
            if (not LANGUAGE.fullmatch(path.stem) or key in dictionaries or
                    path.resolve() != path or not path.is_file() or path.suffix != '.json'):
                raise ValueError('Invalid packaged locale in ' + name)
            data = json.loads(path.read_bytes())
            meta = data.get('meta', {})
            if not isinstance(meta, dict):
                raise ValueError('Invalid packaged metadata in ' + name)
            row = {field: meta[field] for field in ('title', 'description') if field in meta}
            if any(not isinstance(value, str) or not value.strip() for value in row.values()):
                raise ValueError('Invalid packaged label in ' + name)
            dictionaries[key] = row
        if 'en' not in dictionaries or not (locale / 'en.json').is_file():
            continue
        # Preserve upstream icon path, type and size validation in iconOf().
        projected = {field: manifest[field] for field in ('name', 'description', 'icon') if field in manifest}
        result[name] = [dictionaries, projected]
    return result


def optimized_source(original, entries):
    if hashlib.sha256(original).hexdigest() != BOOT_SHA256:
        raise ValueError('Expected the pinned original Windows 0.4 RC.2 boot module')
    if not entries:
        raise ValueError('No bundled language resources')
    source = original.decode('utf8')
    literal = json.dumps(entries, ensure_ascii=True, separators=(',', ':'))
    helper = '''
// MEGMEET Windows. This build-local index covers display text from shipped
// packages only. Resolve through the active profile before checking identity.
const companyPackageScope = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const companyLabels = JSON.parse(''' + json.dumps(literal) + ''');
function companyStaticLabels(specifier, englishPath, manifestPath) {
    if (englishPath === void 0 || manifestPath === void 0 || !Object.hasOwn(companyLabels, specifier)) return;
    const root = join(companyPackageScope, specifier.slice("@deepseek-ai/".length));
    if (englishPath !== join(root, "locale", "en.json") || manifestPath !== join(root, "package.json")) return;
    return companyLabels[specifier];
}
'''
    marker = 'function readPluginMeta(specifier, parentURL) {'
    old = '''		const dictionaries = englishPath === void 0 ? /* @__PURE__ */ new Map() : dictionariesOf(englishPath, specifier, parentURL);
		const manifestPath = packageName === specifier ? optionalResourcePath(`${specifier}/package.json`, parentURL) : void 0;
		const manifest = manifestPath === void 0 ? void 0 : readObject(manifestPath);'''
    new = '''		const manifestPath = packageName === specifier ? optionalResourcePath(`${specifier}/package.json`, parentURL) : void 0;
		const packaged = companyStaticLabels(specifier, englishPath, manifestPath);
		const dictionaries = packaged ? Object.entries(packaged[0]) : englishPath === void 0 ? new Map() : dictionariesOf(englishPath, specifier, parentURL);
		const manifest = packaged ? packaged[1] : manifestPath === void 0 ? void 0 : readObject(manifestPath);'''
    if source.count(marker) != 1 or source.count(old) != 1:
        raise ValueError('Unexpected upstream readPluginMeta implementation')
    return source.replace(marker, helper + marker).replace(old, new).encode('utf8')


def index_bundled_display_text(runtime):
    scope = runtime.resolve() / 'node_modules/@deepseek-ai'
    if scope.resolve() != scope:
        raise ValueError('Build must use a dedicated, unlinked package scope')
    boot = scope / 'dsh-app-boot/lib/index.js'
    if boot.resolve() != boot or boot.stat().st_nlink != 1:
        raise ValueError('Refusing to modify linked boot module')
    entries = display_entries(scope)
    content = optimized_source(boot.read_bytes(), entries)
    boot.write_bytes(content)
    return {'packages': len(entries), 'locales': sum(len(d) for d, _ in entries.values()),
            'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()}


if __name__ == '__main__':
    import sys
    print(json.dumps(index_bundled_display_text(Path(sys.argv[1]))))
