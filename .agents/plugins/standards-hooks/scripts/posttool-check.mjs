#!/usr/bin/env node
// PostToolUse-хук (ОПЦИОНАЛЬНЫЙ, стек-специфичный). После правки файла, попадающего под path-regex
// из конфига, запускает проверочную команду (например typecheck или тесты). Вывод упавшей проверки
// пишется в stderr (журнал goose) — см. замечание о наблюдательности PostToolUse ниже.
// FAIL-OPEN: любая ошибка самого хука → exit 0.
//
// ПЛАТФОРМЕННОЕ ОТЛИЧИЕ от Claude Code: в Claude exit 2 возвращал вывод модели для самоисправления;
// в goose PostToolUse — наблюдательное событие. Замечание о непрошедшей проверке уходит в журнал;
// модель видит результат проверки, когда прогоняет её сама или через гейт verify (Ф3). Хук остаётся
// ранним сигналом для человека и для гейта.
//
// КОНФИГ (отличие порта: в Claude команда задавалась аргументами в settings.json, в goose
// hooks.json плагина един на все проекты — поэтому пары «путь→команда» вынесены в файл проекта):
//   <проект>/.agents/posttool-check.json — массив
//   [ { "path": "(^|/)src/", "cmd": "npm run -s typecheck:strict" }, ... ]
// Нет файла или он не читается — хук тихо no-op (fail-open). Поэтому плагин в каноне нейтрален:
// стек-команды живёт в проекте, не в каноне.
//
// ВНИМАНИЕ: команда запускается после КАЖДОЙ подходящей правки — на больших проектах это заметная
// задержка (tsc/тесты — секунды). Включать (создавать конфиг), когда быстрая обратная связь важнее
// задержки И когда команда реально настроена (иначе — шум). Замерить до включения: суммарно дольше
// ~15 с — не подключать. Полный набор тестов в хук не ставится никогда; узкий срез по предмету
// правки. Набор должен быть детерминированным: хук, который иногда краснеет из-за внешних данных,
// обучает игнорировать красное.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { execSync } from 'node:child_process';

// CLI-режим для гейта verify (Ф3): `node posttool-check.mjs --gate <cwd> [файл]`.
// Без файла — прогон всех пар конфига (гейт проверяет состояние инкремента, а не событие правки).
// Замечания идут в STDOUT (его читает рецепт гейта); пустой вывод = все проверки прошли.
// Без `--gate` — прежний хук-режим: payload JSON на stdin, замечание в stderr.
const isGate = process.argv[2] === '--gate';

try {
  const data = isGate
    ? { working_dir: process.argv[3] || process.cwd(), tool_input: { path: process.argv[4] || '' } }
    : JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const cwd = String(data.working_dir || data.cwd || process.cwd()).replace(/\\/g, '/');

  const fp = String(ti.path || ti.file_path || '').replace(/\\/g, '/');
  if (!fp && !isGate) process.exit(0);

  let checks;
  try {
    checks = JSON.parse(readFileSync(join(cwd, '.agents', 'posttool-check.json'), 'utf8'));
  } catch { process.exit(0); } // нет конфига — no-op
  if (!Array.isArray(checks)) process.exit(0);

  const failures = [];
  for (const c of checks) {
    if (!c || typeof c.path !== 'string' || typeof c.cmd !== 'string') continue;
    let pathRe;
    try { pathRe = new RegExp(c.path); } catch { continue; } // битый regex — пропускаем пару
    if (fp && !pathRe.test(fp)) continue;
    try {
      execSync(c.cmd, { stdio: 'pipe', encoding: 'utf8', cwd });
    } catch (e) {
      const out = `${e.stdout || ''}\n${e.stderr || ''}`.trim();
      failures.push({ cmd: c.cmd, out });
    }
  }
  if (!failures.length) process.exit(0);

  const lines = [];
  for (const f of failures) {
    lines.push(
      `ГЕЙТ (${f.cmd}): проверка не прошла после правки ${fp}. Исправьте до продолжения.`,
      ...(f.out ? [f.out.slice(-4000)] : [])
    );
  }
  (isGate ? process.stdout : process.stderr).write(lines.join('\n') + '\n');
  process.exit(0); // наблюдательное событие: замечание в журнал, не блок
} catch {
  process.exit(0);
}
