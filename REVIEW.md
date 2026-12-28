# Revisão de PRs

- **Grave** é o que derruba a transmissão ou o app, vaza ou contorna o PIN, instala atualização errada, expõe o keystore, ou quebra o protocolo entre versões diferentes de celular e PC.
- Todo achado cita arquivo e linha e descreve a entrada ou o estado que causa a falha. Sem isso, não relate.
- Se um bug se repete, relate o padrão uma vez e liste os outros lugares.
- Dê atenção a: recursos de câmera, codec e socket não liberados; trabalho pesado na thread de UI; mudança no protocolo sem Android, desktop e simulador juntos; overlays de preview entrando no vídeo.
- Se o PR toca `desktop/native/mfvcam/`, avise que o CI não compila a DLL.
- Confira se o PR lista o que não foi testado em hardware real.
- Ignore código gerado, `gradle-wrapper.jar` e o que o CI já verifica (testes, lint, `check.sh`).
- Style and naming are a Nit. Report five of those at most.
