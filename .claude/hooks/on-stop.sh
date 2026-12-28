#!/usr/bin/env bash
# Stop hook: na nuvem, não deixa a sessão encerrar com scripts/check.sh falhando.
[ "$CLAUDE_CODE_REMOTE" = "true" ] || exit 0
cd "$CLAUDE_PROJECT_DIR" || exit 2

if bash scripts/check.sh > /tmp/check.log 2>&1 < /dev/null; then rm -f /tmp/check.tries; exit 0; fi

# Após 3 falhas seguidas, libera a parada para não gastar a sessão em loop.
tries=$(( $(cat /tmp/check.tries 2>/dev/null || echo 0) + 1 ))
echo "$tries" > /tmp/check.tries
if [ "$tries" -ge 3 ]; then
  rm -f /tmp/check.tries
  echo "Checks still failing after 3 tries; stopping anyway" >&2
  exit 0
fi

tail -n 80 /tmp/check.log | tail -c 8000 >&2
# Vai para stdout de propósito: com stdout vazio, um "No such file" no log faz o
# Claude Code tratar o exit 2 como script ausente e deixar a sessão encerrar.
echo "Checks failed"
exit 2
