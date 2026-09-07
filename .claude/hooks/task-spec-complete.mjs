#!/usr/bin/env node
// PostToolUse-хук: ловит НЕЗАПОЛНЕННЫЙ мандат — остатки маркеров `<< … >>` в task-spec.
//
// Зачем. Фиче-чат больше не читает роадмап: всё, что ему нужно об эпике, планирующий чат кладёт
// в task-spec (разделы «Контекст эпика», «Факты, переданные в мандат», «Состав пачки», номер окна).
// Держится это на дисциплине автора, а первая же передача по новым правилам показала, что дисциплины
// мало. Хук делает проверку механической.
//
// Что он проверяет и чего НЕ проверяет. Только ФАКТ заполнения: раздела нет либо в нём остался
// плейсхолдер из шаблона. Смысл он не проверяет — раздел, заполненный бесполезным предложением,
// пройдёт. Это осознанная граница: проверка маркеров даёт ноль ложных срабатываний, а эвристика
// «достаточно ли содержательно» их даёт, и хук с ложными срабатываниями отключают в первый же день.
//
// Почему PostToolUse, а не PreToolUse. Мандат пишут итеративно, и блокировать каждую промежуточную
// правку — значит мешать работе. Хук срабатывает ПОСЛЕ записи, читает файл целиком (а не фрагмент
// Edit) и возвращает замечание модели: exit 2 + stderr — Claude Code передаёт текст ей, и она
// дописывает сама. Файл при этом остаётся на диске.
//
// FAIL-OPEN: любая ошибка самого хука — exit 0. Баг в проверке не должен останавливать работу.
//
// Подключение в .claude/settings.json (PostToolUse, matcher "Edit|Write"):
//   { "type": "command", "command": "node .claude/hooks/task-spec-complete.mjs" }
//
// Пути мандатов задаются здесь; поправьте под раскладку проекта.
import { readFileSync, existsSync } from 'node:fs';
import { join, isAbsolute } from 'node:path';

const MANDATE_RE = /(^|\/)(docs\/)?[^/]*task-spec[^/]*\.md$/i;

// Сам шаблон обязан состоять из маркеров — ругаться на него значит учить отключать хук.
const EXEMPT_RE = /(^|\/)templates?\//i;

// Маркер шаблона: << … >>. Ищем открывающую часть — этого достаточно и не ловит стрелки в тексте.
const MARKER_RE = /<<\s*[^>\n]{0,80}?>>/g;

// Разделы, без которых мандат не мандат. Отсутствие — такая же дыра, как незаполненный маркер.
const REQUIRED = [
  { re: /^\s*\*\*Номер окна:/mi, name: 'шапка «Номер окна»' },
  { re: /^##\s+Контекст эпика/mi, name: 'раздел «Контекст эпика»' },
  { re: /^##\s+Факты, переданные в мандат/mi, name: 'раздел «Факты, переданные в мандат»' },
  { re: /^##\s+Состав пачки/mi, name: 'раздел «Состав пачки»' },
];

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const ti = data.tool_input || {};
  const raw = String(ti.file_path || ti.path || '').replace(/\\/g, '/');
  if (!raw || !MANDATE_RE.test(raw)) process.exit(0); // не мандат — не наше дело
  if (EXEMPT_RE.test(raw)) process.exit(0);            // шаблон, а не заполненный мандат

  const cwd = (data.cwd || process.cwd()).replace(/\\/g, '/');
  const abs = isAbsolute(raw) ? raw : join(cwd, raw);
  if (!existsSync(abs)) process.exit(0); // файл не дошёл до диска — нечего проверять

  const text = readFileSync(abs, 'utf8');

  const missing = REQUIRED.filter((r) => !r.re.test(text)).map((r) => r.name);
  const markers = [...new Set(text.match(MARKER_RE) || [])];

  if (!missing.length && !markers.length) process.exit(0);

  const lines = ['МАНДАТ НЕПОЛОН: ' + raw];
  if (missing.length) {
    lines.push('Нет обязательных разделов: ' + missing.join('; ') + '.');
  }
  if (markers.length) {
    lines.push('Остались незаполненные маркеры шаблона: ' + markers.slice(0, 6).join(' ') +
      (markers.length > 6 ? ` … и ещё ${markers.length - 6}` : '') + '.');
  }
  lines.push(
    'Фиче-чат роадмап не читает — всё, на что он будет опираться, лежит в мандате. ' +
    'Заполните до передачи; если фактов действительно нет, напишите это явно, а не оставляйте пусто. ' +
    'Шаблон и правила — templates/task-spec.md.'
  );
  process.stderr.write(lines.join('\n') + '\n');
  process.exit(2);
} catch {
  process.exit(0);
}
