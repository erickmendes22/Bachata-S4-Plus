# Bachata S4+ · diferenças a partir da #434

O ponto de referência é o Port de The Last of Us em cf3da741. As colunas do [inventário por arquivo](diff-434.tsv) comparam essa árvore com DRIVECLUB 5547c1d2, Spider-Man 33bf4156 e Elden Ring 8c963198. Depois comparam cada Port com o código efetivo do Bachata e a #434 (b7a86ec4) com esta revisão. A coluna de TLOU representa o Port. O Bachata tem um caminho próprio para TLOU que não ativa a fila específica dos outros três jogos.

Para reproduzir, gere as duas árvores do Bachata com rebase_arm64.py e port_0181.py nas respectivas revisões. Passe as quatro raízes que contêm gpu/shadps4 e as duas raízes já expandidas que contêm src.

```sh
python3 bionic/source0181/compare_port_trees.py "$TLOU" "$DRIVE" "$SPIDER" "$ELDEN" "$B434" "$ATUAL" > diff-434.tsv
```

A união tem 513 caminhos de video_core, shader_recompiler e runtime_*.c, incluindo cabeçalhos e fontes auxiliares. O script exclui renderdoc.cpp. As células mostram linhas adicionadas/removidas por git diff --no-index, igualdade byte a byte (=), ausência nas duas árvores (-), só na origem (absent) ou só no destino (new). 91 caminhos são idênticos nos quatro Ports, 76 também no Bachata. O inventário inclui arquivos condicionais e não mede cobertura de execução.

## Execução dos comandos e diferenças relevantes

| Caminho | Comparação e mudança |
|---|---|
| PM4 e gravação Vulkan | Nos quatro vk_draw_pipe.h, o produtor termina o slot e publica o cursor antes de acordar o consumidor. Na #434 Liverpool mantinha o mutex durante a captura de registradores e descritores. Agora o produtor e o consumidor são donos de cursores separados. Cada um registra a espera antes de reler o progresso. Capacidade, tickets de escrita, drenagem e encerramento permanecem sincronizados. |
| Preparação e cache | vk_draw_prep.cpp e GetProgram dos Ports consideram variantes. A tabela auxiliar da #434 perdia a variante anterior ao trocar o módulo no mesmo endereço. Agora cada endereço mantém uma lista imutável de até 16 variantes com limite agregado de 4096. Alteração do hash descarta a lista anterior. A seleção usa estado gráfico, bindings e especialização. O consumidor continua conferindo módulo, última variante, memória, atributos, código de fetch e SRT. |
| Passes sem fragmento | A compilação imediata do Bachata admitia somente VS, mas a chave antecipada exigia PS até quando o endereço era zero. A chave usa máscara de cor zero nesse caso. O consumidor rejeita o resultado se encontrar um PS no pipeline ou nos registradores. |
| Shaders e páginas | O tratamento de S_WQM_B64 é específico de SotC e o loadOp de pp_pass.cpp de CUSA00785. LowerPackedAncillary no Bachata visita os usos do atributo. A tabela de páginas se encontra em common/multi_level_page_table.h. Preservados o rastreamento FEX e as verificações de geração. |
| Texturas, escalonamento e apresentação | Os Ports têm SceneTargets para proxies e cópias coerentes de superfícies. O patch de resolução do jogo opera sobre os parâmetros do próprio jogo. O APK conserva esses patches, o cache de texturas da #434, o scheduler e a apresentação AHB. Não foi demonstrado que os proxies estivessem ativos em cenas comparáveis. |
| Entrada e saída | Os contratos de runtime_kernel.c e runtime_ss.c foram adaptados às bibliotecas do FEX. A máscara tem quatro palavras por thread e não altera os sinais do host. O teste de retorno de sinal segue o Port sem trampoline. A consulta ELF verifica intervalos executáveis. O finalizador usa os callbacks registrados pelo guest. A biblioteca RTC entra cedo quando não há módulo específico. A chamada de backtrace registra o pedido, sem reconstruir a pilha. |
| DRIVECLUB | O índice DATX também é consultado para nomes aninhados e .dbg, mantendo validação do caminho e conteúdo e excluindo os próprios volumes e índices. A presença de um arquivo .dbg no pacote não é presumida. |

## Diagnósticos da #434

| Jogo e sessão | Grupos registrados como aplicados | Evidência |
|---|---|---|
| Spider-Man 16952699 | 720p, sombras solares desligadas, SSAO desligado, veículos e pedestres a 50%, 60 FPS | 278186 acertos de pipeline completo em 638976 desenhos com preparo disponível. Últimas amostras de 9,31, 8,41, 9,15 e 9,31 FPS. |
| Elden Ring B9C51684 | 60 FPS e 720p | 68567 acertos em 180224 desenhos com preparo disponível. Últimas amostras de 27,93, 26,32 e 20 FPS. Intervalo de aproximadamente 83 s sem amostra até a saída. |
| DRIVECLUB 54BD08ED | Native render feedback timing e Red zone fix | gamestate.smd abriu com 127859 bytes. gamestate.dbg ausente e falha 38 em crb5j7mkk1c (_is_signal_return) durante o desenrolamento da pilha. A origem anterior desse desenrolamento permanece sem confirmação. |

Os contadores de pipeline excluem desenhos sem resultado antecipado disponível. A ausência de amostra não indica por si só o ponto de bloqueio. Para verificar a regressão, comparar a mesma cena e período com driver, resolução, patches e temperatura equivalentes, separando cache frio de quente. Verificar o primeiro quadro de DRIVECLUB, a continuidade de apresentação em Elden Ring e o custo por quadro em Spider-Man. Os testes de host cobrem contratos isolados e não atestam paridade em gameplay.
