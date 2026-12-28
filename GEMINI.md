# GEMINI.md — CelCam Pro

Antes de qualquer ação, leia o `CLAUDE.md` na raiz: é a fonte única de comandos, decisões e limites do projeto. Este arquivo só acrescenta como o `agy` divide o trabalho com o `claude -p` no PC do mantenedor.

## Cotas e retomada

- Equilibrar o uso em ~50/50 entre `agy` e `claude -p`, parando nos 5% finais da janela de 5h do Claude.
- Em chat novo, ler `CLAUDE.md` e `git log -n 5 --oneline` e propor o próximo passo em até 5 linhas.
- Antes de um lote ou tarefa pesada, avisar em 1 linha qual modelo selecionar no `agy`: leve para rotear e revisar, padrão para N2, `/boost` só em arquitetura ou bug travado.
- Não usar `opus` em lote nem sem autorização do usuário, pelo custo de cota.
- Não rodar agentes concorrentes neste repositório: eles sobrescrevem as mudanças um do outro.

## Níveis de tarefa

| Nível | Quando | Quem faz |
|---|---|---|
| N1, mecânico | 1 a 2 arquivos: textos, layout simples, docs, versão | `agy` leve ou `claude -p --model haiku --effort low` (ou `medium`) |
| N2, padrão | 2 a 4 arquivos: telas, testes, refatoração localizada | ~50/50 entre `agy` padrão e `claude -p --model sonnet --effort low` (ou `medium`) |
| N3, cirúrgico | 4+ arquivos, protocolo, DLL, ADB, Camera2, MediaCodec, concorrência | `agy` escreve a spec em `TAREFA_ATUAL.md` (objetivo, arquivos permitidos, o que não tocar, validação) e delega |

Comando do N3:

```powershell
claude -p "Leia CLAUDE.md e TAREFA_ATUAL.md. Implemente estritamente o escopo pedido, sem subagentes, rode a validação local e grave resumo curto em RESULTADO_CLAUDE.md. Não faça git commit nem git push." --model sonnet --effort high --permission-mode acceptEdits
```

O `claude` não commita nesse fluxo porque o `agy` revisa o diff antes.

## Lotes e pós-delegação

- `scripts/rodar-lote.ps1`: cada `## [ ] <Título>` em `docs/TAREFA.md` declara `**Agente:** <modelo> / <effort>`, `**MaxTurns:** 25` (até `35`), `**Arquivos:**` e `**Validação:**`.
- Depois de delegar, ler só o arquivo de resultado e o `git diff`.
- Se o `claude` parar por limite, o `agy` assume ou pausa com o estado limpo.
- "Faz direto" ou "manda pro claude", dito pelo usuário, prevalece sobre esta tabela.
