#!/usr/bin/env node
// PreToolUse-гейт: блокирует Edit/Write по исходному коду (по умолчанию src/**) без активной задачи.
// Признак задачи — .specify/feature.json (фича spec-kit) ИЛИ .specify/task-spec.active.
// FAIL-OPEN: при любой ошибке — exit 0 (разрешить), чтобы баг хука не заблокировал всю работу.
// Путь к исходникам поправьте под стек в GUARDED_RE ниже.
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const GUARDED_RE = /(^|\/)src\//; // код проекта; напр. для Go: /(^|\/)(cmd|internal|pkg)\//

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const fp = String(ti.file_path || ti.path || '').replace(/\\/g, '/');
  if (!GUARDED_RE.test(fp)) process.exit(0); // не исходники — разрешаем

  const cwd = (data.cwd || process.cwd()).replace(/\\/g, '/');
  if (existsSync(join(cwd, '.specify', 'feature.json')) ||
      existsSync(join(cwd, '.specify', 'task-spec.active'))) process.exit(0); // есть задача — разрешаем

  process.stderr.write(
    'ГЕЙТ (spec-driven): правки исходного кода — только по активной задаче.\n' +
    'Не найдено .specify/feature.json и .specify/task-spec.active. Сначала /speckit-specify ' +
    '(или заведите task-spec и создайте маркер .specify/task-spec.active), затем повторите правку.\n'
  );
  process.exit(2);
} catch { process.exit(0); }
