#!/usr/bin/env node
// SessionEnd-хук (goose): гигиена кэша дедупликации read-guard.
//
// read-guard ведёт per-session кэш чтений в os.tmpdir()/goose-read-guard/<session_id>.json.
// Без подчистки файлы копятся в tmp на каждую сессию. Здесь — удаляем файл закрывшейся сессии.
// Наблюдательное событие, всегда exit 0: гигиена не имеет права ломать закрытие сессии.
import { readFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

try {
  const data = JSON.parse(readFileSync(0, 'utf8'));
  const sid = data.session_id;
  if (sid && /^[\w.-]{1,128}$/.test(String(sid))) {
    rmSync(join(tmpdir(), 'goose-read-guard', `${sid}.json`), { force: true });
    process.stderr.write(`[standards-hooks] сессия закрыта: кэш read-guard подчищен (${sid})\n`);
  }
} catch { /* молча: это гигиена */ }
process.exit(0);
