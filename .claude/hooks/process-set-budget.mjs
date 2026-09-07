#!/usr/bin/env node
// PostToolUse-хук: предохранитель процессного набора — единственного лимита на размер.
//
// Процессный набор = CLAUDE.md (или AGENTS.md) + входной ярус ai/ (constraints, allowed-tools,
// anti-patterns, escalation-rules, output-format). Он платится КАЖДЫМ окном на КАЖДОМ ходу и от
// задачи не зависит, поэтому каждый лишний килобайт в нём — чистая потеря. Всё остальное потолков
// не имеет: мандат соразмерен работе. Обоснование — templates/agent-workflow.template.md.
//
// Гистерезис: порог 50k — компоновать до ~35k. Жёсткий потолок без полосы даёт трение на границе
// (наблюдалось: проект на 4% выше потолка подрезался при каждой правке), а полоса поглощает всплески.
//
// Почему хук, а не только скрипт. Процессный набор меняется ТОЛЬКО когда меняются эти файлы — у
// события есть точный момент, и хук в него попадает, а скрипт надо не забыть запустить. Проверка —
// пять stat, ложных срабатываний быть не может: это арифметика.
//
// Хук НЕ требует компоновать немедленно. Компоновка — отдельная работа, и требовать её посреди
// задачи значит устроить ровно тот срыв, от которого уходим. Сообщение просит записать строку в
// docs/backlog.md и продолжать — по правилу «бэклог единственный вход в роадмап».
//
// Молчит при норме. Хук, отчитывающийся когда всё хорошо, учат игнорировать.
//
// FAIL-OPEN: любая ошибка самого хука — exit 0.
//
// Подключение в .claude/settings.json (PostToolUse, matcher "Edit|Write"):
//   { "type": "command", "command": "node .claude/hooks/process-set-budget.mjs" }
import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

const TRIGGER = 50000; // порог предохранителя
const TARGET = 35000;  // цель компоновки
const AI_ENTRY_BASELINE = 10906; // входной ярус ai/ в стандарте

// Правка только этих файлов может изменить процессный набор.
const WATCHED_RE = /(^|\/)(CLAUDE\.md|AGENTS\.md|ai\/(constraints|allowed-tools|anti-patterns|escalation-rules|output-format)\.md)$/i;

const AI_ENTRY = [
  'ai/constraints.md', 'ai/allowed-tools.md', 'ai/anti-patterns.md',
  'ai/escalation-rules.md', 'ai/output-format.md',
];

const sizeOf = (p) => { try { return statSync(p).size; } catch { return 0; } };

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const raw = String(ti.file_path || ti.path || '').replace(/\\/g, '/');
  if (!raw || !WATCHED_RE.test(raw)) process.exit(0);

  const cwd = (data.cwd || process.cwd()).replace(/\\/g, '/');

  let claude = sizeOf(join(cwd, 'CLAUDE.md'));
  if (!claude) claude = sizeOf(join(cwd, 'AGENTS.md'));
  const aiEntry = AI_ENTRY.reduce((s, f) => s + sizeOf(join(cwd, f)), 0);
  const total = claude + aiEntry;

  if (!total || total < TRIGGER) process.exit(0); // норма — молчим

  const drift = aiEntry
    ? Math.round(((aiEntry - AI_ENTRY_BASELINE) / AI_ENTRY_BASELINE) * 100)
    : 0;

  const lines = [
    `ПРЕДОХРАНИТЕЛЬ ПРОЦЕССНОГО НАБОРА: ${total} байт при пороге ${TRIGGER}.`,
    `  CLAUDE.md ${claude} + входной ярус ai/ ${aiEntry}` +
      (aiEntry ? ` (база стандарта ${AI_ENTRY_BASELINE}, ${drift >= 0 ? '+' : ''}${drift}%)` : ''),
    `Это единственный лимит на размер, и он платится каждым окном на каждом ходу.`,
  ];
  if (drift > 15) {
    lines.push(
      `Ярус ai/ ушёл от базы стандарта: похоже, процессные правила положили не туда. ` +
      `ai/*.md — это границы поведения агента, а не журнал процессных решений.`
    );
  }
  lines.push(
    `Компоновать до ~${TARGET} — ОТДЕЛЬНОЙ РАБОТОЙ, не сейчас: запишите строку в docs/backlog.md ` +
    `и продолжайте текущую задачу. В CLAUDE.md и ai/ остаётся только нужное КАЖДОМУ окну; ` +
    `правила роли — в промпт роли, читаемое по надобности — в предметные документы.`
  );
  process.stderr.write(lines.join('\n') + '\n');
  process.exit(2);
} catch {
  process.exit(0);
}
