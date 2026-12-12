# Bachata S4+ · diagnóstico da #432

A maior diferença comum encontrada está na preparação dos desenhos. Os três Ports tentam recuperar um pipeline completo antes de reconstruir a chave gráfica. Na #432, mesmo quando o contador registra um acerto, a thread de comandos ainda reconstrói a chave e valida os recursos. A regressão específica do Elden Ring tem uma evidência adicional no cache de texturas. DRIVECLUB falha antes de apresentar um quadro, portanto o custo por desenho não explica a falha de entrada.

## Escopo e método

O identificador nativo dos três diagnósticos é 2afe3c6d. Comparei a árvore gerada pelo rebase e por todos os overlays com os arquivos selecionados pelos dois grupos recursivos de CMake em gpu/shadps4, excluindo renderdoc.cpp. O inventário cobre os .cpp de video_core e shader_recompiler. Headers, integração Android, FEX, arquivos e bibliotecas de sistema foram revisados pelos caminhos de execução discutidos abaixo. O inventário não mede equivalência.

| Port e revisão | Unidades | Mesmos bytes | Mesmo caminho, conteúdo diferente | Sem o mesmo caminho |
|---|---:|---:|---:|---:|
| DRIVECLUB 5547c1d2 | 132 | 48 | 63 | 21 |
| Spider-Man 33bf4156 | 141 | 49 | 61 | 31 |
| Elden Ring 8c963198 | 142 | 50 | 60 | 32 |

Um caminho ausente pode ter implementação em outro lugar. Por exemplo, o Bachata injeta a preparação em vk_pipeline_cache.cpp e o interpretador SRT em flatten_extended_userdata_pass.cpp. Os Ports também incluem código destinado a outras plataformas. Copiar todos os arquivos não seria uma medida de cobertura.

## Do comando à apresentação

| Etapa | Evidência comparada | Consequência |
|---|---|---|
| CPU e relógio | O próprio Daedalus 0.1.51 registrou FEXCore com AVX. Em guest_cpu_fex.cpp ele desliga a escala do contador por padrão. O Bachata registrou 19,2 MHz × 64 e expõe 1.228,8 MHz tanto para frequência como para ticks HLE. | Os dois preservam os segundos quando a frequência acompanha o contador. Não há evidência de que o tempo do jogo esteja 64 vezes acelerado. |
| PM4 e memória | Nos três liverpool.cpp o Port cria o trabalho na submissão principal e mantém o estado de registradores nos buffers indiretos. A #432 copiava a lista na decodificação antes de OrderGuestRead e da verificação de fence, inclusive nas chamadas recursivas. | A revisão move a cópia para depois da ordenação de leitura e limita a especulação à lista principal. Os buffers indiretos continuam executados pelo decodificador. O Port ainda começa a preparar mais cedo. |
| Preparação | vk_draw_prep.cpp chama PrepareResources nos workers. No Bachata, retail_draw_prep e bachata_draw_snapshot podiam manter quatro workers cada, mais um scanner, no Elden e Spider. | Agora PM4 e descritores compartilham quatro workers. O seletor também inclui DRIVECLUB quando a fila de desenho está habilitada, como no Port. Essa mudança não afeta a falha anterior ao primeiro desenho. Descritores não entram se já há tarefa esperando. O gravador usa a cópia imutável quando o trabalho não está pronto. The Order mantém seu worker separado. |
| Chave e shaders | TryPreparedPipeline nas linhas 431, 439 e 402 dos respectivos vk_pipeline_cache.cpp dos Ports confere checksum, programa e dados achatados antes da consulta. A #432 chama RefreshGraphicsKey antes do atalho TryRetailStage. O replay usa ApplyGraphicsRegisterPacket com checksum desligado. | Permanece uma diferença de arquitetura. Eliminar essa validação sem reproduzir registradores, shaders, V#, escritas pendentes e dados SRT poderia desenhar com recursos antigos. O patch reduz cópias de Shader::Info por lote e visita apenas o prefixo consumido da fila. |
| Buffers e readback | TryReadBacking verifica mapeamentos e lê os trechos físicos. A gravação protege dados de vértices e tabelas contra escritores pendentes. No Spider-Man os uploads iniciais registrados somam 956.305.408 bytes. Há leitura de cena e publicação de fence dependente da região. | O volume de bytes não informa a duração das transferências. Faltam tempos por quadro de espera, cópia e publicação para atribuir o custo. Não foram retiradas barreiras por estimativa. |
| Texturas | O Port do Elden normaliza Cube antes da consulta. O Bachata aceitava a visão como array no Vulkan, mas o registro rejeitava a combinação Cube/Color2D. | A identidade passa a usar Color2DArray antes do hash e da resolução de sobreposição. A conversão das coordenadas das faces continua no shader. |
| Cache e apresentação | Os três logs registram zero bytes restaurados de cache do driver. Elden e Spider depois registram salvamentos. O Daedalus também informa reconstrução de cache. Bachata usa WSI Mailbox em 2688×1216. Daedalus informa transformação de 90° em 1216×2688. | O tamanho da janela não é a resolução interna. Não há medição isolada que justifique forçar AHB ou atribuir o problema ao cache persistente. |

## Elden Ring · CUSA18723

Os grupos de 60 FPS e 1280×720 tiveram três escritas verificadas cada. O G-buffer registrou VRS 2×2. O primeiro quadro apareceu em cerca de 46 s. O próximo intervalo chegou a 73,91 s. As quatro últimas amostras deram 10,77, 15,25, 11,58 e 11,78 FPS. A conexão com o backend caiu sem sinal de saída identificado.

| Revisão | Maior intervalo reportado | Avisos Cube contando repetições |
|---|---:|---:|
| 7069176f | 25,89 s | 0 |
| de3c7d61 | 71,48 s | 28 |
| 2afe3c6d | 73,91 s | 12.873 |

O registro específico entrou em 7503f791, entre as duas primeiras revisões. Os avisos já ocorriam com a fila de desenho desligada. A contagem de 188 linhas mais repetições não equivale a 12.873 alocações. A duração das cenas varia e não há um diagnóstico da #416 neste conjunto.

As 139 criações gráficas concluídas e registradas somam 1,098 s. Em 121 rótulos de shader comuns à #403 e à #432, a mediana das medianas por rótulo passou de 5,55 a 4,57 ms. O rótulo não identifica todo o estado do pipeline. Essas amostras não explicam sozinhas os 73,91 s. O último contador do Bachata registra 196.613 de 212.992 tentativas de especialização aceitas.

O log de referência do Port usou **1024×576** e 60 FPS, com Turnip Gen8 V39-patched. A #432 usou **1280×720**, 56,25% mais pixels internos por quadro, com perfil turnip-2bbb279a3da76805. A identidade binária do driver não foi confirmada. Na última janela do Port foram 48,8 FPS, 9,1 ms de decodificação e 4,6 ms de submissão e flush. O Port contou 347.668 pipelines preparados usados e 103.916 não usados. Não é válido dividir esses FPS pelos da #432 ou comparar essas contagens diretamente com acertos de etapas.

## Spider-Man · CUSA02299

Os seis grupos verificados foram 720p, sombras do sol, SSAO, veículos a 50%, pedestres a 50% e 60 FPS, com 39 escritas. A mediana das últimas sete amostras foi 6,44 FPS. A sessão terminou por solicitação do usuário.

O trecho preservado contém 575 criações de pipelines gráficos concluídas, 10,828 s somados e percentil 95 de 82,11 ms. Um único tick de submissão concentrou 977 ms somados. Um tick pode abranger mais de um quadro. Em 140 rótulos comuns com de3c7d61, a mediana por rótulo passou de 15,36 para 7,89 ms. A compilação ainda pode provocar pausas, mas não demonstra sozinha uma piora contínua. Houve 2.537.889 acertos em 3.440.640 tentativas de etapas. A revisão move os 17.179 registros rotineiros de entrada em sceKernelMunmap para Debug nesse título, preservando o resultado da operação e os erros.

## DRIVECLUB · CUSA00093

O ajuste de timing e o de zona vermelha tiveram uma e 19 escritas verificadas. O DATX abriu remappatch, global, post e fonts. Em duas revisões seguidas a última abertura malsucedida foi /app0/stm/gamestate/gamestate.smd, seguida de acesso nulo no JIT com opcode 0xd9400087. O RIP salvo no contexto fica próximo de um retorno de mutex. Ele não identifica a instrução x86 que causou a falha. Não há evidência para transformar a operação de mutex em sucesso forçado.

A extensão SMD agora participa de Exists e Open em leitura, após a busca de arquivo solto. O teste monta um índice sintético, confere o nome completo, valida o conteúdo e rejeita nome abreviado e corrupção. Ainda falta confirmar se o índice real contém essa entrada e se o acesso nulo depende dela.

## Reprodução

A ferramenta abaixo lê os ZIPs diretamente e produz JSON com a classificação por caminho, os contadores, os tempos e a comparação de shaders. Para reproduzir a tabela, use a árvore gerada da #432 e as revisões da tabela. A ferramenta aceita também diagnósticos já extraídos.

```sh
python3 bionic/source0181/audit_retail_structure.py --source generic-upstream \\
  --port drive --port spider --port elden diagnosticos/*.zip
```

A validação em host cobre a fila fora de ordem, saturação do pool, leitura dos comandos, identidade de imagem, camadas e formato, extração DATX e regras do core compartilhado. São testes de implementação. A estabilidade, os tempos de CPU e GPU e o ganho por quadro continuam sem medição após a mudança.

## Prioridade para fechar as diferenças restantes

1. No Elden, contar por quadro reutilização exata, resolução de sobreposições e imagens realmente criadas. Separar o intervalo pós-primeiro quadro, o menu e a cena 3D. A normalização deve eliminar o conflito Cube sem aceitar imagens de formato ou extensão incompatíveis.
2. No DRIVECLUB, distinguir a entrada encontrada no pacote de uma ausência real. Para localizar a leitura nula, usar o PC do bloco traduzido e sua correspondência com a instrução convidada. O último endereço de retorno HLE sozinho é insuficiente.
3. Nos três, confrontar a chave completa calculada de forma antecipada com a chave calculada pelo caminho atual, incluindo mudanças por buffers indiretos, alteração de mapeamento e substituição de shader. Só um acerto integral pode dispensar a reconstrução. Medir por desenho tempo de preparação, validação e espera pelo gravador.
4. No Spider-Man, separar as janelas com criação de PSO das que reutilizam o cache e normalizar por desenhos, bytes transferidos e quadros efetivamente apresentados. Para confrontar o Port, fixar resolução interna, patches, rota, estado do cache e binário do driver.
