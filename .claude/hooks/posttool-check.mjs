#!/usr/bin/env node
// PostToolUse-хук (ОПЦИОНАЛЬНЫЙ, стек-специфичный). После правки файла, попадающего под PATH_RE,
// запускает проверочную команду CMD (например typecheck или тесты). Ненулевой код → пишет вывод
// в stderr и exit 2 — Claude Code вернёт его модели, и она попытается исправить сама.
// FAIL-OPEN: любая ошибка самого хука → exit 0 (не блокируем работу из-за бага в хуке).
//
// Обобщённый шаблон: команда и путь задаются аргументами, поэтому одним файлом заводится
// сколько угодно проверок. Подключение в .claude/settings.json (PostToolUse, matcher "Edit|Write"):
//
//   node .claude/hooks/posttool-check.mjs "(^|/)src/"               "npm run -s typecheck:strict"
//   node .claude/hooks/posttool-check.mjs "(^|/)src/.*(calc|shared)" "npm run -s test:golden"
//
//   argv[2] — regex пути (синтаксис JS RegExp), argv[3] — shell-команда проверки.
//
// ВНИМАНИЕ: команда запускается после КАЖДОЙ подходящей правки — на больших проектах это заметная
// задержка (tsc/тесты — секунды). Включать, когда быстрая обратная связь важнее задержки И когда
// команда реально настроена (иначе — шум). Поэтому это стек-хук, а не ядро.
import { readFileSync } from 'node:fs';
import { execSync } from 'node:child_process';

try {
  const pathRe = new RegExp(process.argv[2] || '(^|/)src/');
  const cmd = process.argv[3];
  if (!cmd) process.exit(0); // без команды хук — no-op

  const d = JSON.parse(readFileSync(0, 'utf8'));
  const name = d.tool_name || '';
  if (name !== 'Edit' && name !== 'Write') process.exit(0);

  const fp = String((d.tool_input || {}).file_path || '').replace(/\\/g, '/');
  if (!fp || !pathRe.test(fp)) process.exit(0); // правка не по нашему пути

  try {
    execSync(cmd, { stdio: 'pipe', encoding: 'utf8' });
    process.exit(0); // проверка прошла — молча пропускаем
  } catch (e) {
    const out = `${e.stdout || ''}\n${e.stderr || ''}`.trim();
    process.stderr.write(
      `ГЕЙТ (${cmd}): проверка не прошла после правки ${fp}. Исправьте до продолжения.\n` +
      (out ? out.slice(-4000) + '\n' : '')
    );
    process.exit(2);
  }
} catch {
  process.exit(0);
}
