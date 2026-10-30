#!/usr/bin/env node
// Самотест read-guard.mjs (порт под goose): кормит хуку goose-payload JSON на stdin
// (tool_name: shell, working_dir), проверяет код выхода и stderr. Дополнительно покрыты
// Windows-читатели (type/findstr/Get-Content) — актуально для станции с shell=cmd.
// Запуск: node scripts/test-read-guard.mjs — из корня плагина.
// Печатает число пройденных проверок — оно идёт в отчёт и в вердикт гейта.
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, rmSync, utimesSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const HOOK = join(HERE, 'read-guard.mjs');

const work = mkdtempSync(join(tmpdir(), 'read-guard-test-'));
const sessionId = `test-${process.pid}-${Date.now()}`;

const smallFile = join(work, 'small.md');
writeFileSync(smallFile, 'line1\nline2\nline3\n');

const bigLines = Array.from({ length: 700 }, (_, i) => `line ${i + 1}`).join('\n') + '\n';
const bigFile = join(work, 'big.md');
writeFileSync(bigFile, bigLines);

let passed = 0;
let failed = 0;

function run(input) {
  const res = spawnSync(process.execPath, [HOOK], { input: JSON.stringify(input), encoding: 'utf8' });
  return { code: res.status, stderr: res.stderr || '' };
}

function check(name, condition, detail) {
  if (condition) { passed += 1; console.log(`OK   ${name}`); }
  else { failed += 1; console.log(`FAIL ${name}${detail ? ' — ' + detail : ''}`); }
}

const shellReq = (command, sid) => {
  const req = { working_dir: work, tool_name: 'shell', tool_input: { command } };
  if (sid !== null) req.session_id = sid || sessionId;
  return req;
};

// 1. Повторное чтение (type, cmd) неизменённого файла -> отказ по дедупликации.
{
  const cmd = `type ${smallFile}`;
  const first = run(shellReq(cmd));
  check('первый type малого файла -> пропуск (0)', first.code === 0, `code=${first.code}`);
  const second = run(shellReq(cmd));
  check('повторный type неизменённого файла -> отказ (2)', second.code === 2, `code=${second.code}`);
  check('отказ называет ход', /ход[уa]?\s+\d+/i.test(second.stderr), second.stderr);
}

// 2. Тот же файл после изменения mtime -> пропуск.
{
  const now = new Date();
  utimesSync(smallFile, now, new Date(now.getTime() + 5000));
  const res = run(shellReq(`type ${smallFile}`));
  check('type того же файла после изменения mtime -> пропуск (0)', res.code === 0, `code=${res.code}`);
}

// 3. cat большого файла (Git Bash в PATH) -> отказ по порогу.
{
  const res = run(shellReq(`cat ${bigFile}`, `${sessionId}-cat`));
  check('cat файла > RANGE_LIMIT строк -> отказ по порогу (2)', res.code === 2, `code=${res.code}`);
  check('отказ называет число строк', /\d+\s+строк/.test(res.stderr), res.stderr);
}

// 3б. type большого файла (cmd) -> тот же порог.
{
  const res = run(shellReq(`type ${bigFile}`, `${sessionId}-type`));
  check('type большого файла -> отказ по порогу (2)', res.code === 2, `code=${res.code}`);
}

// 3в. Get-Content большого файла без ограничений (PowerShell) -> отказ по порогу.
{
  const res = run(shellReq(`Get-Content ${bigFile}`, `${sessionId}-gc`));
  check('Get-Content большого файла -> отказ по порогу (2)', res.code === 2, `code=${res.code}`);
}

// 3г. Get-Content -TotalCount -> пропуск (ограничено).
{
  const res = run(shellReq(`Get-Content ${bigFile} -TotalCount 50`, `${sessionId}-gct`));
  check('Get-Content -TotalCount 50 -> пропуск (0)', res.code === 0, `code=${res.code}`);
}

// 4. head -50 -> пропуск (ограничена диапазоном, порог не применяется).
{
  const res = run(shellReq(`head -50 ${bigFile}`, `${sessionId}-head`));
  check('head -50 большого файла -> пропуск (0)', res.code === 0, `code=${res.code}`);
}

// 5. Составная команда: `cat big.txt && cat small.txt` -> отказ по порогу первого сегмента.
{
  const res = run(shellReq(`cat ${bigFile} && cat ${smallFile}`, `${sessionId}-composite`));
  check('cat большого && cat малого -> отказ по порогу первого сегмента (2)', res.code === 2, `code=${res.code}`);
}

// 5б. Конвейер: вывод сегмента уходит в пайп и в контекст модели не попадает.
{
  const res = run(shellReq(`cat ${bigFile} | head -5`, `${sessionId}-pipe`));
  check('cat большого | head -5 -> пропуск (0), конвейер ограничивает вывод', res.code === 0, `code=${res.code}`);
}

// 5в. Последняя ступень конвейера в контекст ПОПАДАЕТ и проверяется на общих основаниях.
{
  const res = run(shellReq(`echo x | cat ${bigFile}`, `${sessionId}-pipe-tail`));
  check('echo | cat большого -> отказ (2), последняя ступень не ограничена', res.code === 2, `code=${res.code}`);
}

// 6. git status дважды -> пропуск оба раза (git никогда не дедуплицируется).
{
  const first = run(shellReq('git status', `${sessionId}-git`));
  const second = run(shellReq('git status', `${sessionId}-git`));
  check('git status первый раз -> пропуск (0)', first.code === 0, `code=${first.code}`);
  check('git status повторно -> пропуск (0), не дедуплицируется', second.code === 0, `code=${second.code}`);
}

// 7. Нет session_id -> дедупликация выключена, повтор пропускается.
{
  const first = run(shellReq(`type ${smallFile}`, null));
  const second = run(shellReq(`type ${smallFile}`, null));
  check('без session_id: первый type -> пропуск (0)', first.code === 0, `code=${first.code}`);
  check('без session_id: повторный type -> пропуск (0), дедуп выключен', second.code === 0, `code=${second.code}`);
}

// 8. Битый JSON на stdin -> exit 0 (fail-open).
{
  const res = spawnSync(process.execPath, [HOOK], { input: '{ не json', encoding: 'utf8' });
  check('битый JSON на stdin -> exit 0', res.status === 0, `code=${res.status}`);
}

// 9. findstr (Windows grep) -> ограничен по природе, порогу не подчиняется.
{
  const res = run(shellReq(`findstr "line" ${bigFile}`, `${sessionId}-findstr`));
  check('findstr большого файла -> пропуск (0)', res.code === 0, `code=${res.code}`);
}

// 10. dir (Windows ls) большого каталога -> ограничен, пропуск.
{
  const res = run(shellReq(`dir ${work}`, `${sessionId}-dir`));
  check('dir каталога -> пропуск (0)', res.code === 0, `code=${res.code}`);
}

// 11. Не-читатель (npm run …) -> не вмешиваемся.
{
  const res = run(shellReq('npm run -s typecheck:strict', `${sessionId}-npm`));
  check('npm run -> пропуск (0), не read-only команда', res.code === 0, `code=${res.code}`);
}

rmSync(work, { recursive: true, force: true });

console.log(`\nИтог: ${passed} пройдено, ${failed} провалено (всего ${passed + failed}).`);
process.exit(failed ? 1 : 0);
