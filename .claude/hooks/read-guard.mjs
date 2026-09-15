#!/usr/bin/env node
// PreToolUse-гейт (Read|Bash): два независимых предохранителя от лишнего чтения в контекст.
// Ни один не запрещает действие — только отказывает конкретному вызову, когда дешевле
// использовать то, что уже есть, или прочитать точнее. FAIL-OPEN на любую свою ошибку.
//
// Проверка 1 — ДЕДУПЛИКАЦИЯ. Повторный Read/чтение того же файла тем же диапазоном, когда файл
// не менялся (mtime и size совпадают), отклоняется с указанием хода, где содержимое уже получено.
// Кэш — per-session (os.tmpdir()/claude-read-guard/<session_id>.json): без session_id в stdin-JSON
// проверка ВЫКЛЮЧЕНА целиком, а не падает на общий для всех сессий кэш — отказ из-за чужой сессии
// хуже, чем пропуск проверки. Команды git не дедуплицируются никогда: их результат меняется без
// изменения mtime отслеживаемых файлов (индекс, HEAD, remote).
//
// Проверка 2 — ПОРОГ ДИАПАЗОНА. Чтение файла целиком (без offset/limit у Read, без ограничивающих
// флагов у cat/less/sed) при длине больше RANGE_LIMIT строк отклоняется с предложением читать
// диапазоном или отдать разведку субагенту explorer. head/tail/sed -n 'A,Bp'/wc/grep/find/ls/
// stat/tree по своей природе ограничены и порогу не подчиняются.
//
// Обе проверки применяются и к инструменту Read, и к Bash-командам (cat/head/tail/sed -n/less/
// wc/grep/find/ls/stat/tree), включая `cd ... &&` и `docker compose ... exec <svc> ...` перед ними.
// Составные команды (`&&`, `||`, `;`, `|`) разбираются по сегментам — каждый проверяется отдельно,
// иначе `cat big.txt && cat other.txt` обошёл бы порог, глядя только на последний файл.
// Если целевой файл команды определить не удалось — не вмешиваемся (умолчание всегда «пропустить»).
import { readFileSync, writeFileSync, mkdirSync, statSync } from 'node:fs';
import { join, resolve, dirname, isAbsolute } from 'node:path';
import { tmpdir, homedir } from 'node:os';

const DEDUP = true;        // выключатель проверки 1 целиком
const RANGE_LIMIT = 600;   // порог проверки 2, строк; 0 выключает

// Прямые слеши + буква диска в нижнем регистре — иначе C:/x и c:/x дают разные ключи кэша на Windows.
const norm = (p) => p.replace(/\\/g, '/').replace(/^([A-Za-z]):/, (_, d) => `${d.toLowerCase()}:`);
const toAbs = (cwd, p) => (p ? norm(isAbsolute(p) ? p : resolve(cwd, p)) : null);

// '~' и '~/…' — раскрываются до resolve(); toAbs сам не трогает тильду (resolve() её не понимает).
const expandHome = (p) => (p === '~' ? homedir() : /^~[/\\]/.test(p) ? join(homedir(), p.slice(2)) : p);

// session_id приходит от харнесса, не от модели, но используется как имя файла — валидируем
// формат защитно (defense-in-depth): нестандартный id тихо выключает дедупликацию для вызова.
const SESSION_ID_RE = /^[\w.-]{1,128}$/;

function statSafe(p) {
  try {
    const s = statSync(p);
    return { mtimeMs: s.mtimeMs, size: s.size, isDir: s.isDirectory() };
  } catch { return null; }
}

function countLines(p) {
  try {
    const text = readFileSync(p, 'utf8');
    if (text.length === 0) return 0;
    let n = 1;
    for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) === 10) n++;
    return n;
  } catch { return null; }
}

function cachePathFor(sessionId) {
  return join(tmpdir(), 'claude-read-guard', `${sessionId}.json`);
}

function loadCache(path) {
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf8'));
    return { seq: parsed.seq || 0, entries: new Map(parsed.entries || []) };
  } catch { return { seq: 0, entries: new Map() }; }
}

// Не атомарно: параллельные вызовы хука в одной сессии (батч независимых tool calls) могут
// прочитать кэш до записи друг друга и потерять обновление (lost update). Осознанно: худший
// исход — несработавшая дедупликация, то есть отказ в сторону fail-open, а не ложный отказ.
function saveCache(path, cache) {
  try {
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, JSON.stringify({ seq: cache.seq, entries: [...cache.entries] }));
  } catch { /* fail-open: кэш — оптимизация, не источник истины */ }
}

// Разбивает команду по неэкранированным &&, ||, ; и | — каждый сегмент разбирается и проверяется
// отдельно. Без этого составная команда обходит порог диапазона: `cat big.txt && cat other.txt`
// смотрела бы только на последний файл, если бы вся строка разбиралась как одна команда.
function splitCommand(raw) {
  const segments = [];
  let cur = '';
  let quote = null;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i];
    if (quote) {
      cur += ch;
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
    if ((ch === '&' && raw[i + 1] === '&') || (ch === '|' && raw[i + 1] === '|')) {
      segments.push({ text: cur, pipedOut: false }); cur = ''; i++; continue;
    }
    if (ch === '|') { segments.push({ text: cur, pipedOut: true }); cur = ''; continue; }
    if (ch === ';') { segments.push({ text: cur, pipedOut: false }); cur = ''; continue; }
    cur += ch;
  }
  segments.push({ text: cur, pipedOut: false });
  return segments.map((s) => ({ ...s, text: s.text.trim() })).filter((s) => s.text);
}

// Снимает 'docker compose ... exec [flags] <svc> ' перед разбором команды. 'cd <dir> && '/'cd <dir>; '
// сюда не доходит: splitCommand уже разрезал по && / ; до вызова, так что 'cd <dir>' — это отдельный
// сегмент — разбирается ниже как kind:'cd' и меняет каталог для ПОСЛЕДУЮЩИХ сегментов той же
// команды (см. collectTargets). Раньше 'cd' тихо пропускался и все относительные пути в составной
// команде резолвились от каталога СЕССИИ — `cd другой-проект && grep … docs/x.md` вычислял target
// не в другом проекте, а в исходном, и мог ложно совпасть с уже прочитанным файлом (или тем более
// с другим сегментом той же команды после `cd` обратно). Найдено 2026-09-15 на реальном инциденте.
function stripPrefixes(cmd) {
  let s = cmd.trim();
  const dockerRe = /^docker(?:-compose|\s+compose)\b[\s\S]*?\bexec\b(?:\s+-\S+)*\s+\S+\s+/i;
  const m2 = s.match(dockerRe);
  if (m2) s = s.slice(m2[0].length).trim();
  return s;
}

// Минимальный токенайзер: пробелы вне ' " разделяют аргументы, сами кавычки отбрасываются.
function tokenize(s) {
  const tokens = [];
  let cur = '';
  let quote = null;
  for (const ch of s) {
    if (quote) {
      if (ch === quote) quote = null; else cur += ch;
      continue;
    }
    if (ch === '"' || ch === "'") { quote = ch; continue; }
    if (/\s/.test(ch)) { if (cur) { tokens.push(cur); cur = ''; } continue; }
    cur += ch;
  }
  if (cur) tokens.push(cur);
  return tokens;
}

// Возвращает null, если команда не read-only из известного набора — тогда хук не вмешивается.
function parseBashCommand(rawCmd) {
  const stripped = stripPrefixes(String(rawCmd || ''));
  if (/^git\b/i.test(stripped)) return { kind: 'git' };

  const tokens = tokenize(stripped);
  if (!tokens.length) return null;
  const cmdName = tokens[0].toLowerCase();
  const rest = tokens.slice(1);
  const flags = rest.filter((t) => t.startsWith('-'));
  const nonFlags = rest.filter((t) => !t.startsWith('-'));

  switch (cmdName) {
    case 'cd': {
      const arg = nonFlags[0];
      if (arg === '-') return { kind: 'cd', dir: null }; // OLDPWD нам неизвестен — не отслеживаем (безопасный откат: последующие цели просто не проверяются по порогу/дедупу, ложного отказа это не даёт)
      return { kind: 'cd', dir: arg || '~' }; // без аргумента cd уходит в HOME
    }

    case 'cat':
      return nonFlags.length
        ? { kind: 'cat', target: nonFlags.at(-1), bounded: false, rangeSig: 'full' }
        : null;

    case 'head':
    case 'tail': {
      if (!nonFlags.length) return null;
      let n = null;
      for (const f of flags) {
        const m = f.match(/^-n(\d+)$/) || f.match(/^-(\d+)$/);
        if (m) n = m[1];
      }
      const nIdx = rest.indexOf('-n');
      if (nIdx !== -1 && rest[nIdx + 1]) n = rest[nIdx + 1];
      return { kind: cmdName, target: nonFlags.at(-1), bounded: true, rangeSig: `${cmdName}:${n || '10'}` };
    }

    case 'sed': {
      if (!nonFlags.length) return null;
      const hasN = flags.some((f) => /^-n/.test(f));
      const eIdx = rest.indexOf('-e');
      let script = eIdx !== -1 ? rest[eIdx + 1] : (nonFlags.length >= 2 ? nonFlags[0] : null);
      const target = nonFlags.at(-1);
      const isRange = hasN && script && /^\d+,\d+p$/.test(script);
      return { kind: 'sed', target, bounded: !!isRange, rangeSig: isRange ? `sed:${script}` : 'full' };
    }

    case 'less':
    case 'more':
      return nonFlags.length
        ? { kind: 'less', target: nonFlags.at(-1), bounded: false, rangeSig: 'full' }
        : null;

    case 'wc':
      return nonFlags.length
        ? { kind: 'wc', target: nonFlags.at(-1), bounded: true, rangeSig: 'wc' }
        : null;

    // grep/find/ls с несколькими путями: проверяется и кешируется только один (известное
    // ограничение) — остальные аргументы не покрыты порогом/дедупом. Не блокер: направление
    // ошибки — «пропустить», не «ложно отказать».
    case 'grep':
      return nonFlags.length >= 2
        ? { kind: 'grep', target: nonFlags.at(-1), bounded: true, rangeSig: `grep:${nonFlags[0]}` }
        : null;

    case 'find':
      return { kind: 'find', target: nonFlags.length ? nonFlags[0] : '.', bounded: true, rangeSig: `find:${rest.join(' ')}` };

    case 'ls':
      return { kind: 'ls', target: nonFlags.length ? nonFlags.at(-1) : '.', bounded: true, rangeSig: `ls:${rest.join(' ')}` };

    case 'stat':
      return nonFlags.length
        ? { kind: 'stat', target: nonFlags.at(-1), bounded: true, rangeSig: 'stat' }
        : null;

    case 'tree':
      return { kind: 'tree', target: nonFlags.length ? nonFlags[0] : '.', bounded: true, rangeSig: `tree:${rest.join(' ')}` };

    default:
      return null;
  }
}

function refuse(message) {
  process.stderr.write(message + '\n');
  process.exit(2);
}

// Read даёт одну цель; Bash — по одной на каждый сегмент составной команды (см. splitCommand).
function collectTargets(toolName, ti, cwd) {
  const targets = [];

  if (toolName === 'Read') {
    const absPath = toAbs(cwd, ti.file_path || ti.path);
    if (!absPath) return targets;
    const hasRange = ti.offset != null || ti.limit != null;
    targets.push({
      key: `read:${absPath}`,
      absPath,
      bounded: hasRange,
      rangeSig: hasRange ? `range:${ti.offset ?? ''}:${ti.limit ?? ''}` : 'full',
    });
  } else if (toolName === 'Bash') {
    // curCwd — каталог, от которого резолвятся относительные пути СЛЕДУЮЩЕГО сегмента; сдвигается
    // сегментом kind:'cd' и переносится на все сегменты после него в той же команде.
    let curCwd = cwd;
    for (const segment of splitCommand(String(ti.command || ''))) {
      // Сегмент, отдающий вывод по пайпу, в контекст модели НЕ попадает: виден только вывод
      // последней ступени конвейера. Поэтому он не проверяется порогом и не кешируется —
      // иначе `cat big.txt | head -5` получал бы отказ, хотя в контекст уходит пять строк.
      // Замер: такие конвейеры — 10% всех Bash-команд (841 из 8 423), и ложный отказ на них
      // стоил бы лишнего обращения к модели, то есть дороже всего, что хук экономит.
      if (segment.pipedOut) continue;
      const parsed = parseBashCommand(segment.text);
      if (!parsed) continue;
      if (parsed.kind === 'cd') {
        if (parsed.dir) {
          const next = toAbs(curCwd, expandHome(parsed.dir));
          if (next) curCwd = next;
        }
        continue;
      }
      if (parsed.kind === 'git') continue;
      const absPath = toAbs(curCwd, parsed.target);
      if (!absPath) continue;
      targets.push({ key: `bash:${parsed.kind}:${absPath}`, absPath, bounded: parsed.bounded, rangeSig: parsed.rangeSig });
    }
  }

  return targets;
}

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const toolName = data.tool_name;
  const ti = data.tool_input || {};
  const cwd = norm(data.cwd || process.cwd());
  const sessionId = data.session_id && SESSION_ID_RE.test(String(data.session_id)) ? String(data.session_id) : null;

  const targets = collectTargets(toolName, ti, cwd);
  if (!targets.length) process.exit(0);

  let cache = null;
  let cachePath = null;
  if (DEDUP && sessionId) {
    cachePath = cachePathFor(sessionId);
    cache = loadCache(cachePath);
  }

  for (const target of targets) {
    const st = statSafe(target.absPath);
    if (!st) continue; // файла/каталога нет или недоступен — эта цель не наш случай

    // Проверка 2 — порог диапазона.
    if (!target.bounded && RANGE_LIMIT > 0 && !st.isDir) {
      const lines = countLines(target.absPath);
      if (lines != null && lines > RANGE_LIMIT) {
        refuse(
          `ГЕЙТ (read-guard): «${target.absPath}» — ${lines} строк, порог ${RANGE_LIMIT}.\n` +
          `Читайте диапазоном (Read: offset/limit; Bash: head/tail/sed -n) или отдайте разведку субагенту explorer.`
        );
      }
    }

    // Проверка 1 — дедупликация.
    if (cache) {
      const prev = cache.entries.get(target.key);
      if (prev && prev.mtimeMs === st.mtimeMs && prev.size === st.size && prev.rangeSig === target.rangeSig) {
        refuse(
          `ГЕЙТ (read-guard): «${target.absPath}» уже прочитан без изменений на ходу ${prev.seq}.\n` +
          `Файл не менялся (mtime и size совпадают) — используйте уже полученное содержимое вместо повтора.`
        );
      }
      cache.seq += 1;
      cache.entries.set(target.key, { mtimeMs: st.mtimeMs, size: st.size, rangeSig: target.rangeSig, seq: cache.seq });
    }
  }

  if (cache) saveCache(cachePath, cache);
  process.exit(0);
} catch {
  process.exit(0);
}
