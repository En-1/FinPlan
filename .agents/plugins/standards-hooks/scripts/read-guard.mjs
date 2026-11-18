#!/usr/bin/env node
// PreToolUse-гейт (goose, инструмент shell): два независимых предохранителя от лишнего чтения в контекст.
// Ни один не запрещает работу — только отклоняет конкретный вызов (exit 2 + stderr), когда дешевле
// использовать то, что уже есть, или прочитать точнее. FAIL-OPEN на любую свою ошибку; в hooks.json —
// on_failure: allow.
//
// Проверка 1 — ДЕДУПЛИКАЦИЯ. Повторное чтение того же файла тем же диапазоном, когда файл не менялся
// (mtime и size совпадают), отклоняется с указанием хода, где содержимое уже получено. Кэш — per-session
// (os.tmpdir()/goose-read-guard/<session_id>.json): без session_id в stdin-JSON проверка ВЫКЛЮЧЕНА целиком,
// а не падает на общий для всех сессий кэш — отказ из-за чужой сессии хуже, чем пропуск проверки.
// Команды git не дедуплицируются никогда: их результат меняется без изменения mtime файлов
// (индекс, HEAD, remote).
// Запись дедупликации живёт TTL_MS (v1.1): session_id переживает нештатное завершение и resume
// (инцидент loader 17-18.11, эскалация 2026-11-18) — убитая без SessionEnd сессия оставляет кэш,
// а следующее окно с тем же id может не иметь прочитанного в контексте (чистый старт/компакция),
// и вечная запись дала бы ложный отказ. Хук не знает, живо ли содержимое в контексте, поэтому
// выбор в сторону fail-open: срок вышел — повтор пропускается и запись перезатирается.
//
// Проверка 2 — ПОРОГ ДИАПАЗОНА. Чтение файла целиком (инструментом shell: cat/type/Get-Content без
// ограничивающих флагов, less/more, sort) при длине больше RANGE_LIMIT строк отклоняется с предложением
// читать диапазоном (head/tail/sed -n, -TotalCount/-Tail) или отдать разведку субагенту explorer.
// head/tail/sed -n/wc/grep/findstr/find/ls/dir/stat/tree по своей природе ограничены и порогу не подчиняются.
//
// Парсер покрывает POSIX-читатели (cat/head/tail/sed/less/wc/grep/find/ls/stat/tree — актуально при
// GOOSE_SHELL=bash) и читатели Windows: cmd (type, dir, findstr, where, sort, more) и PowerShell
// (Get-Content и алиасы gc/cat, -TotalCount/-Head/-First/-Tail/-Last). `powershell -Command "Get-Content …"`
// внутрь не разбирается — умолчание «пропустить», не «отказать».
//
// Составные команды (`&&`, `||`, `;`, `|`) разбираются по сегментам — каждый проверяется отдельно,
// иначе `cat big.txt && cat other.txt` обошёл бы порог, глядя только на последний файл.
// Если целевой файл команды определить не удалось — не вмешиваемся (умолчание всегда «пропустить»).
//
// Порт hooks/read-guard.mjs (Claude Code) под goose: payload working_dir; matcher ^shell$
// (в Claude — Read|Bash); идёт чтение через shell-команды, поэтому добавлены Windows-читатели.
import { readFileSync, writeFileSync, mkdirSync, statSync } from 'node:fs';
import { join, resolve, dirname, isAbsolute } from 'node:path';
import { tmpdir, homedir } from 'node:os';

const DEDUP = true;        // выключатель проверки 1 целиком
const RANGE_LIMIT = 600;   // порог проверки 2, строк; 0 выключает
const TTL_MS = 6 * 60 * 60 * 1000; // срок жизни записи дедупликации (v1.1), мс; 0 = бессрочно

// Прямые слеши + буква диска в нижнем регистре — иначе C:/x и c:/x дают разные ключи кэша на Windows.
const norm = (p) => p.replace(/\\/g, '/').replace(/^([A-Za-z]):/, (_, d) => `${d.toLowerCase()}:`);
const toAbs = (cwd, p) => (p ? norm(isAbsolute(p) ? p : resolve(cwd, p)) : null);

// '~' и '~/…' — раскрываются до resolve(); toAbs сам не трогает тильду (resolve() её не понимает).
const expandHome = (p) => (p === '~' ? homedir() : /^~[/\\]/.test(p) ? join(homedir(), p.slice(2)) : p);

// session_id приходит от харнесса, не от модели, но используется как имя файла — валидируем формат
// защитно (defense-in-depth): нестандартный id тихо выключает дедупликацию для вызова.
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
  return join(tmpdir(), 'goose-read-guard', `${sessionId}.json`);
}

function loadCache(path) {
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf8'));
    return { seq: parsed.seq || 0, entries: new Map(parsed.entries || []) };
  } catch { return { seq: 0, entries: new Map() }; }
}

// Не атомарно: параллельные вызовы хука в одной сессии могут прочитать кэш до записи друг друга и
// потерять обновление (lost update). Осознанно: худший исход — несработавшая дедупликация, то есть
// отказ в сторону fail-open, а не ложный отказ. SessionEnd-хук плагина подчищает файлы кэша.
function saveCache(path, cache) {
  try {
    // v1.1: просроченные (и записанные старой версией — без `at`) записи не пишутся назад:
    // файл не растёт от мёртвых воплощений session_id, пережившего нештатное завершение.
    if (TTL_MS > 0) {
      const cut = Date.now() - TTL_MS;
      for (const [k, v] of cache.entries) if (typeof v?.at !== 'number' || v.at < cut) cache.entries.delete(k);
    }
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
// команде резолвились от каталога СЕССИИ — мог ложно совпасть с уже прочитанным файлом.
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
    case 'cd':
    case 'set-location': // pwsh: полный командлет того же действия (урок мета-окна 6 — был пропущен парсером)
    case 'sl': {         // короткий алиас pwsh
      const arg = nonFlags[0];
      if (arg === '-') return { kind: 'cd', dir: null }; // OLDPWD нам неизвестен — не отслеживаем (безопасный откат: последующие цели просто не проверяются, ложного отказа это не даёт)
      return { kind: 'cd', dir: arg || '~' }; // без аргумента cd уходит в HOME
    }

    case 'cat':
    case 'type': { // cmd.exe builtin type: печать файла целиком; cat в PowerShell умеет -TotalCount/-Tail
      const psBounded = cmdName === 'cat' && rest.some((t) => /^-(totalcount|head|first|tail|last)$/i.test(t));
      return nonFlags.length
        ? { kind: 'cat', target: nonFlags.at(-1), bounded: psBounded, rangeSig: psBounded ? 'gc:bounded' : 'full' }
        : null;
    }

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

    case 'get-content':
    case 'gc': {
      // PowerShell: -TotalCount/-Head/-First/-Tail/-Last ограничивают вывод; голый вызов — весь файл.
      // Чистовые токены (значения флагов вроде «5» после -TotalCount) путём быть не могут — отбрасываем.
      const args = rest.filter((t) => !/^\d+$/.test(t));
      const boundedFlags = args.filter((t) => /^-(totalcount|head|first|tail|last)$/i.test(t));
      const target = args.filter((t) => !t.startsWith('-')).at(-1);
      if (!target) return null;
      // -Raw читает весь файл одним куском — это способ чтения, не ограничение; порогу подчиняется.
      const bounded = boundedFlags.length > 0;
      return { kind: 'get-content', target, bounded, rangeSig: bounded ? `gc:${boundedFlags.join(',')}` : 'full' };
    }

    case 'less':
    case 'more':
      return nonFlags.length
        ? { kind: 'less', target: nonFlags.at(-1), bounded: false, rangeSig: 'full' }
        : null;

    case 'sort':
      // выводит весь файл (после сортировки) — чтение целиком; флаги POSIX «-…» и Windows «/…»
      return nonFlags.length
        ? { kind: 'sort', target: nonFlags.at(-1), bounded: false, rangeSig: 'full' }
        : null;

    case 'wc':
      return nonFlags.length
        ? { kind: 'wc', target: nonFlags.at(-1), bounded: true, rangeSig: 'wc' }
        : null;

    // grep/findstr/find/ls/dir с несколькими путями: проверяется и кешируется только один (известное
    // ограничение) — остальные аргументы не покрыты порогом/дедупом. Не блокер: направление
    // ошибки — «пропустить», не «ложно отказать».
    case 'grep':
      return nonFlags.length >= 2
        ? { kind: 'grep', target: nonFlags.at(-1), bounded: true, rangeSig: `grep:${nonFlags[0]}` }
        : null;

    case 'findstr': {
      // флаги findstr начинаются с «/», а не с «-»: nonFlags выше их не отфильтровал.
      const args = rest.filter((t) => !t.startsWith('/'));
      if (args.length < 2) return null; // только паттерн — вход по пайпу, файла нет
      return { kind: 'findstr', target: args.at(-1), bounded: true, rangeSig: `findstr:${args[0]}` };
    }

    case 'find':
      return { kind: 'find', target: nonFlags.length ? nonFlags[0] : '.', bounded: true, rangeSig: `find:${rest.join(' ')}` };

    case 'where': // Windows-аналог which/restricted find: перечисление по паттерну — ограничено по природе
      return { kind: 'where', target: nonFlags.length ? nonFlags[0] : '.', bounded: true, rangeSig: `where:${rest.join(' ')}` };

    case 'ls':
    case 'dir': // dir = ls в cmd; целевой путь — последний не-флаг (флаги dir тоже «/»)
      {
        const args = rest.filter((t) => !/^[/-]/.test(t));
        return { kind: 'ls', target: args.length ? args.at(-1) : '.', bounded: true, rangeSig: `ls:${rest.join(' ')}` };
      }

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

// Один инструмент shell — по одной цели на каждый сегмент составной команды (см. splitCommand).
function collectTargets(toolName, ti, cwd) {
  const targets = [];

  if (toolName === 'read') { // goose-эквивалента нет; ветка оставлена для самотеста и совместимости
    const absPath = toAbs(cwd, ti.path || ti.file_path);
    if (!absPath) return targets;
    const hasRange = ti.offset != null || ti.limit != null;
    targets.push({
      key: `read:${absPath}`,
      absPath,
      bounded: hasRange,
      rangeSig: hasRange ? `range:${ti.offset ?? ''}:${ti.limit ?? ''}` : 'full',
    });
  } else if (toolName === 'shell' || toolName === 'bash') {
    // curCwd — каталог, от которого резолвятся относительные пути СЛЕДУЮЩЕГО сегмента; сдвигается
    // сегментом kind:'cd' и переносится на все сегменты после него в той же команде.
    let curCwd = cwd;
    for (const segment of splitCommand(String(ti.command || ''))) {
      // Сегмент, отдающий вывод по пайпу, в контекст модели НЕ попадает: виден только вывод
      // последней ступени конвейера. Поэтому он не проверяется порогом и не кешируется —
      // иначе `cat big.txt | head -5` получал бы отказ, хотя в контекст уходит пять строк.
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
  const toolName = String(data.tool_name || '').toLowerCase();
  const ti = data.tool_input || {};
  const cwd = norm(String(data.working_dir || data.cwd || process.cwd()));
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
          `Читайте диапазоном (head/tail/sed -n; PowerShell: -TotalCount/-Tail) или отдайте разведку субагенту explorer.`
        );
      }
    }

    // Проверка 1 — дедупликация. Свежесть записи (v1.1): просроченная по TTL запись не блокирует —
    // содержимое могло выпасть из контекста (resume после нештатного завершения, компакция).
    if (cache) {
      const now = Date.now();
      const prev = cache.entries.get(target.key);
      const fresh = TTL_MS > 0 ? typeof prev?.at === 'number' && now - prev.at < TTL_MS : true;
      if (prev && fresh && prev.mtimeMs === st.mtimeMs && prev.size === st.size && prev.rangeSig === target.rangeSig) {
        refuse(
          `ГЕЙТ (read-guard): «${target.absPath}» уже прочитан без изменений на ходу ${prev.seq}.\n` +
          `Файл не менялся (mtime и size совпадают) — используйте уже полученное содержимое вместо повтора.` +
          (TTL_MS > 0 ? `\nЗапись кэша живёт ${Math.round(TTL_MS / 3600000)} ч — по истечении повтор будет пропущен.` : ``)
        );
      }
      cache.seq += 1;
      cache.entries.set(target.key, { mtimeMs: st.mtimeMs, size: st.size, rangeSig: target.rangeSig, seq: cache.seq, at: now });
    }
  }

  if (cache) saveCache(cachePath, cache);
  process.exit(0);
} catch {
  process.exit(0);
}
