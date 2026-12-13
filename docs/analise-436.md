# Código comum de DRIVECLUB, Spider-Man e Elden Ring em relação à #436

As referências são DRIVECLUB 5547c1d2, Spider-Man 33bf4156 e Elden Ring 8c963198. A base de comparação é a árvore 0.18.1 do Bachata 079c23f6 após rebase_arm64.py e port_0181.py. TLOU já atingiu a meta relatada pelo usuário e ficou fora do filtro.

## Como reproduzir

```sh
python3 bionic/source0181/compare_retail_common.py "$DRIVE" "$SPIDER" "$ELDEN" "$B436" > diff-436.tsv
```

O [inventário](diff-436.tsv) começa nos 279 caminhos presentes nos três Ports em video_core, shader_recompiler e src/runtime_*.c. Ele inclui cabeçalhos e shaders auxiliares e exclui renderdoc.cpp. Há 120 arquivos idênticos entre os três. Desses, 88 são idênticos na #436, 19 diferem e 13 estão ausentes no mesmo caminho. Os outros 159 arquivos dos Ports divergem entre si. Para esses arquivos, o script toma como referência as linhas do DRIVECLUB preservadas nas duas comparações com git diff --histogram. Só depois cruza as linhas compartilhadas com as removidas em relação à #436.

A coluna drive_ranges indica onde examinar as diferenças no DRIVECLUB. O alinhamento de linhas repetidas pode ser ambíguo. Funções movidas, nomes trocados e código incorporado a outra unidade aparecem como diferenças. Por exemplo, os três Ports compartilham 410 linhas de vk_draw_prep.cpp. O Bachata concentra o trabalho correspondente em vk_pipeline_cache.cpp, Liverpool e no rasterizador. A contagem de linhas não equivale à cobertura funcional.

## Do pacote PM4 à gravação

| Operação | Nos três Ports | Na #436 | Mudança |
|---|---|---|---|
| Recursos | PrepareResources prepara buffers, imagens, hashes e samplers antes da gravação | A captura após seleção do pipeline tentava agendar outra tarefa | O resultado acompanha o desenho validado. Os descritores usam a mesma memória até a liberação do pacote. Arrays e mapeamentos mantêm consulta ao estado atual. |
| Vértices | PrepareVertexInputs resolve atributos, divisores, união de intervalos e índice por buffer | BindVertexBuffers reconstruía e ordenava os intervalos e pesquisava a faixa por vértice | O worker monta o plano. A thread de gravação continua responsável por limites, cache de buffers, barreiras e chamadas Vulkan. |
| Formato de vértice | TrySurfaceFormat permite desistir de uma previsão inválida | O cálculo antecipado de formatos estáticos chamava SurfaceFormat com asserção | Uma combinação desconhecida invalida o plano e dá lugar à leitura normal. |
| Formato de textura | IsKnownFormat consulta tabelas | Validação repetia busca linear na lista de pares e nas enumerações | Uma tabela de 64 por 16 conserva a validação do par exato e rejeita índices fora dos limites. Essa consulta é compartilhada pelo rasterizador. |

O caminho antecipado é restrito a desenhos diretos dos três perfis com chave completa. Além da validação de módulo, geração do mapeamento, SRT e conteúdo do fetch, a captura confere identidade do pipeline, atributos, divisores e bytes dos descritores de vértice. Divergências preservam a captura normal. AOT, FEX, resolução e seleção de patches permanecem como na #436.

O registro BACHATA_RETAIL_PIPELINES passa a incluir input_reuses e merged_ranges. O primeiro mede planos entregues à fila e o segundo soma os intervalos após a união. A amostragem do cache ocorre antes da captura do desenho em curso. Comparações de custo exigem cenas, driver, patches e cache equivalentes. Esses contadores não medem FPS.

## Limites

O trabalho cobre o grupo de preparação e consumo dos recursos gráficos. Continuam distintos, por exemplo, os caminhos de superfícies intermediárias, reconstrução temporal e geração de quadros. A presença de arquivos desses recursos na árvore não comprova seu uso nas sessões Android. O processamento de desenhos só atua depois que o jogo os envia. É preciso verificar separadamente a chegada de DRIVECLUB ao primeiro quadro e a evolução do desempenho de Spider-Man e Elden Ring.
