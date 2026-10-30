#!/usr/bin/env node
// PostToolUse-хук (goose): предохранитель процессного набора — единственного лимита на размер.
//
// Процессный набор = AGENTS.md + .goosehints + входной ярус ai/ (constraints, allowed-tools,
// anti-patterns, escalation-rules, output-format). Он платится КАЖДЫМ окном на КАЖДОМ ходу и от
// задачи не зависит, поэтому каждый лишний килобайт в нём — чистая потеря. Всё остальное потолков
// не имеет: мандат соразмерен работе. Обоснование — templates/agent-workflow.template.md.
//
// Гистерезис: порог 50k — компоновать до ~35k. Жёсткий потолок без полосы даёт трение на границе
// (наблюдалось: проект на 4% выше потолка подрезался при каждой правке), а полоса поглощает всплески.
//
// Почему хук, а не только скрипт. Процессный набор меняется ТОЛЬКО когда меняются эти файлы — у
// события есть точный момент, и хук в него попадает, а скрипт надо не забыть запустить. Проверка —
// несколько stat, ложных срабатываний быть не может: это арифметика.
//
// ПЛАТФОРМЕННОЕ ОТЛИЧИЕ от Claude Code: PostToolUse в goose — наблюдательное событие, exit 2 не
// возвращает сообщение модели (в Claude возвращал). Хук остаётся предохранителем: пишет замечание
// в stderr (журнал goose), а жёсткая проверка того же условия — у гейта verify (Ф3), который зовёт
// этот же скрипт напрямую. Поэтому здесь exit 0 + stderr, а не exit 2.
//
// Хук НЕ требует компоновать немедленно. Компоновка — отдельная работа, и требовать её посреди
// задачи значит устроить ровно тот срыв, от которого уходим. Сообщение просит записать строку в
// docs/backlog.md и продолжать — по правилу «бэклог единственный вход в роадмап».
//
// Молчит при норме. Хук, отчитывающийся когда всё хорошо, учат игнорировать.
//
// FAIL-OPEN: любая ошибка самого хука — exit 0.
//
// Порт hooks/process-set-budget.mjs (Claude Code) под goose: набор = AGENTS.md + .goosehints + ai/
// (в Claude — CLAUDE.md или AGENTS.md + ai/); payload-поле working_dir.
import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

const TRIGGER = 50000; // порог предохранителя
const TARGET = 35000;  // цель компоновки
const AI_ENTRY_BASELINE = 10906; // входной ярус ai/ в стандарте

// Правка только этих файлов может изменить процессный набор.
const WATCHED_RE = /(^|\/)(AGENTS\.md|\.goosehints|ai\/(constraints|allowed-tools|anti-patterns|escalation-rules|output-format)\.md)$/i;

const AI_ENTRY = [
  'ai/constraints.md', 'ai/allowed-tools.md', 'ai/anti-patterns.md',
  'ai/escalation-rules.md', 'ai/output-format.md',
];

const sizeOf = (p) => { try { return statSync(p).size; } catch { return 0; } };

// CLI-режим для гейта verify (Ф3): `node process-set-budget.mjs --gate <cwd>` — файл не нужен
// (гейт проверяет СОСТОЯНИЕ набора, а не событие правки). Замечания идут в STDOUT; пустой вывод =
// набор в норме. Без `--gate` — прежний хук-режим: payload JSON на stdin, замечание в stderr.
const isGate = process.argv[2] === '--gate';

try {
  const data = isGate
    ? { working_dir: process.argv[3] || process.cwd(), tool_input: {} }
    : JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const raw = String(ti.path || ti.file_path || '').replace(/\\/g, '/');
  if (!isGate && (!raw || !WATCHED_RE.test(raw))) process.exit(0);

  const cwd = String(data.working_dir || data.cwd || process.cwd()).replace(/\\/g, '/');

  const agentsMd = sizeOf(join(cwd, 'AGENTS.md'));
  const goosehints = sizeOf(join(cwd, '.goosehints'));
  const aiEntry = AI_ENTRY.reduce((s, f) => s + sizeOf(join(cwd, f)), 0);
  const total = agentsMd + goosehints + aiEntry;

  if (!total || total < TRIGGER) process.exit(0); // норма — молчим

  const drift = aiEntry
    ? Math.round(((aiEntry - AI_ENTRY_BASELINE) / AI_ENTRY_BASELINE) * 100)
    : 0;

  const lines = [
    `ПРЕДОХРАНИТЕЛЬ ПРОЦЕССНОГО НАБОРА: ${total} байт при пороге ${TRIGGER}.`,
    `  AGENTS.md ${agentsMd} + .goosehints ${goosehints} + входной ярус ai/ ${aiEntry}` +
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
    `и продолжайте текущую задачу. В AGENTS.md/.goosehints и ai/ остаётся только нужное КАЖДОМУ окну; ` +
    `правила роли — в промпт роли, читаемое по надобности — в предметные документы.`
  );
  (isGate ? process.stdout : process.stderr).write(lines.join('\n') + '\n');
  process.exit(0);
} catch {
  process.exit(0);
}
