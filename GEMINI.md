# Papel do Antigravity (Gemini) — Orquestrador, Arquiteto e Revisor

## Protocolo de Retomada (início de novo chat)
Ao iniciar um novo chat neste projeto, leia primeiro:
1. Este `GEMINI.md`
2. `C:\Users\giuli\Documents\upf\Temp\celcam-pro.txt`
3. `git log -n 5 --oneline`

Em seguida, proponha o próximo passo em **no máximo 5 linhas**.

## Fluxo Oficial (Modo Híbrido Econômico)
- **Gemini:** planeja, audita código, escreve tarefas cirúrgicas em `docs/TAREFA.md` e revisa entregas (`git diff` + resumo em `docs/RESULTADO_CLAUDE.md`).
- **Claude Code:** executa o código. O Gemini **NÃO** implementa código de produto, não roda builds nem commita código (salvo pedido explícito do usuário na mensagem atual ou edições em `docs/TAREFA.md`, `GEMINI.md` e `CLAUDE.md`).
- **Lotes com 2+ tarefas:** executar sempre via `scripts/rodar-lote.ps1` em modo headless (`claude -p`), nunca em chat longo acumulado.
- **Ajuste pontual / bug visual de 1 etapa:** pode rodar direto no Claude interativo (sempre com `/clear` antes) ou em rodada única do script.

## Padrão Obrigatório de Tarefa (`docs/TAREFA.md`)
Toda tarefa `## [ ] <Título>` deve declarar:
- `**Agente:** <modelo> / <effort>` — **nunca usar `opus`**.
  - `haiku / low`: mecânico, docs, testes simples.
  - `sonnet / low`: padrão geral.
  - `sonnet / medium`: apenas lógica crítica (Auth, banco/migrations, concorrência, rede/protocolo).
- `**MaxTurns:** 25` (até `35` em tarefas maiores).
- `**Arquivos:**` lista exata dos arquivos a ler/editar (evitar varredura do repo inteiro).
- `**Validação:**` testes focados + typecheck nas etapas intermediárias; lint, suíte completa e build/release apenas na última tarefa do lote.

## Economia de Contexto
1. Não importar `CLAUDE.md` nem varrer o repo; planejar usando este arquivo e `docs/RESULTADO_CLAUDE.md`.
2. Zero boilerplate em `docs/TAREFA.md` (não repetir regras que já estão em `CLAUDE.md`).
3. Validar entregas lendo `docs/RESULTADO_CLAUDE.md`; inspecionar `git diff` apenas em erro, ressalva ou módulos críticos (Camera2/H.264/protocolo).

---

@[docs/CONTEXTO_GERAL.md](docs/CONTEXTO_GERAL.md)