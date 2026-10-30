#!/usr/bin/env node
// SessionStart-хук (goose): маячок живости цепочки энфорсмента.
//
// Если хук исполнился — значит на этой станции работают ВСЕ звенья цепочки: sh -c (на Windows —
// Git Bash в PATH, риск R7 миграции), node в PATH, скрипты плагина найдены и распарсены. Одна строка
// в журнале на старте сессии = цепочка цела. Нет строки — хуки не работают, и это видно с первого
// взгляда в лог, без воспроизведения инцидента.
//
// Никогда не блокирует (SessionStart — наблюдательное событие) и всегда exit 0: маячок, который
// может упасть, перестаёт быть маячком.
import { readFileSync } from 'node:fs';

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const sid = data.session_id || 'unknown';
  process.stderr.write(
    `[standards-hooks] активен: session=${sid} platform=${process.platform} node=${process.versions.node}` +
    ` sh-c-цепочка цела (Git Bash/node в PATH)\n`
  );
} catch {
  // даже битый payload не должен шуметь об ошибке — маячок молчит, остальные хуки скажут своё
}
process.exit(0);
