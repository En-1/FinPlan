#!/usr/bin/env node
// PreToolUse-гейт (goose): блокирует запись вероятных секретов в код (пароль/токен/ключ/креды в URL).
// FAIL-OPEN: при любой ошибке — exit 0; в hooks.json — on_failure: allow. Эвристика (возможны ложные
// срабатывания) — паттерны узкие; первичный контроль секретов — env/CI variables, этот гейт — страховка.
// Порт hooks/secret-scan.mjs под goose: write -> tool_input.content, edit -> tool_input.after.
import { readFileSync } from 'node:fs';

try {
  const d = JSON.parse(readFileSync(0, 'utf8'));
  const ti = d.tool_input || {};
  const text = String(ti.content ?? ti.after ?? ti.new_string ?? '');
  if (!text) process.exit(0);

  const patterns = [
    /(password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key)\s*[:=]\s*['"][^'"]{3,}['"]/i,
    /['"](?:AKIA|ASIA|ghp_|glpat-|xox[baprs]-)[A-Za-z0-9_-]{8,}['"]/,
    /:\/\/[^\/\s:@]+:[^\/\s:@]+@/,              // credentials в URL
    /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  ];
  if (patterns.some((re) => re.test(text))) {
    process.stderr.write(
      'ГЕЙТ: похоже на секрет в коде (пароль/токен/ключ/креды в URL). Секреты — только в env / CI ' +
      'variables, не в репозитории. Если это ложное срабатывание — вынесите значение в переменную окружения.\n'
    );
    process.exit(2);
  }
  process.exit(0);
} catch { process.exit(0); }
