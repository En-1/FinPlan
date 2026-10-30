#!/usr/bin/env node
// PreToolUse-гейт (goose): блокирует edit/write по исходному коду (по умолчанию src/**) без активной задачи.
// Признак задачи — .specify/feature.json (фича spec-kit) ИЛИ .specify/task-spec.active.
// FAIL-OPEN: при любой ошибке — exit 0 (разрешить), чтобы баг хука не заблокировал всю работу;
// в hooks.json продублировано явным on_failure: allow.
// Порт hooks/guard-src.mjs (Claude Code) под goose: payload-поля working_dir/tool_input.path,
// имена инструментов edit|write в нижнем регистре. Путь к исходникам поправьте под стек в GUARDED_RE.
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const GUARDED_RE = /(^|\/)src\//; // код проекта; напр. для Go: /(^|\/)(cmd|internal|pkg)\//

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const fp = String(ti.path || ti.file_path || '').replace(/\\/g, '/');
  if (!GUARDED_RE.test(fp)) process.exit(0); // не исходники — разрешаем

  const cwd = String(data.working_dir || data.cwd || process.cwd()).replace(/\\/g, '/');
  if (existsSync(join(cwd, '.specify', 'feature.json')) ||
      existsSync(join(cwd, '.specify', 'task-spec.active'))) process.exit(0); // есть задача — разрешаем

  process.stderr.write(
    'ГЕЙТ (spec-driven): правки исходного кода — только по активной задаче.\n' +
    'Не найдено .specify/feature.json и .specify/task-spec.active. Сначала specify — создайте фичу ' +
    'по процессу spec-kit (или заведите task-spec и маркер .specify/task-spec.active), затем повторите правку.\n'
  );
  process.exit(2); // PreToolUse: exit 2 + stderr = отказ с причиной, goose вернёт текст модели
} catch { process.exit(0); }
