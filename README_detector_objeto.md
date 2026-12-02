# Editor de vídeo — módulo de detecção de objetos v0.4

Este complemento usa a pipeline oficial `object_detection` do PaddleX para analisar os mesmos quadros que já foram extraídos pelo analisador PaddleOCR-VL 1.6.

## Por que PaddleX

O ambiente já tem PaddleOCR-VL/PaddleX. O detector é executado no mesmo ecossistema Paddle, sem acrescentar Ultralytics ao projeto. O PaddleX é publicado sob Apache 2.0; confira também os termos do modelo/pesos específicos escolhidos pelo pipeline antes de uma distribuição comercial. O pipeline geral documentado retorna classe, confiança e coordenadas `[xmin, ymin, xmax, ymax]`.

## Arquivo

Copie `detectar_objetos_video.py` para a mesma pasta onde estão `editor_video.py` e `analisar_video.py`.

## Execução recomendada

Primeiro gere o relatório do PaddleOCR-VL. Depois execute a detecção usando o relatório para reutilizar os mesmos quadros e horários:

```powershell
python detectar_objetos_video.py "C:\Users\NTAJF\Downloads\luzes natal_analise_visual\relatorio_ocr_video.json" --device gpu:0 --threshold 0.35
```

Para limitar a um teste de 4 quadros:

```powershell
python detectar_objetos_video.py "C:\Users\NTAJF\Downloads\luzes natal_analise_visual\relatorio_ocr_video.json" --device gpu:0 --threshold 0.35 --limit 4
```

Se houver erro relacionado a dependências da pipeline CV, a documentação do PaddleX indica o grupo `cv`. No ambiente `paddleocr`, instale apenas se for necessário:

```powershell
python -m pip install "paddlex[cv]"
```

Se quiser testar na CPU:

```powershell
python detectar_objetos_video.py "C:\Users\NTAJF\Downloads\luzes natal_analise_visual\relatorio_ocr_video.json" --device cpu --limit 4
```

A primeira criação da pipeline pode baixar os pesos oficiais e armazená-los no cache local. Depois disso, os arquivos em cache podem ser reutilizados. Para uso totalmente offline, é necessário baixar os pesos/configurações antes e confirmar que a pipeline está resolvendo os caminhos locais.

## Arquivos gerados

O padrão é criar `deteccao_objetos` dentro da pasta de análise:

```text
<video>_analise_visual/
└── deteccao_objetos/
    ├── resultados_paddlex/
    ├── visualizacoes_objetos/
    └── relatorio_deteccao_objetos.json
```

O JSON registra por quadro: horário, classe, confiança, coordenadas e dimensões das caixas. O resumo indica quantas vezes cada classe apareceu e em quantos quadros.

## Limitações importantes

- É detecção por classes conhecidas pelo modelo geral. Um produto específico, como um modelo particular de luzes decorativas, pode não receber uma classe própria.
- Caixas delimitadoras não separam o objeto pixel a pixel. Para trocar fundo, a próxima etapa será segmentação de instância/pessoa.
- Se um objeto não for detectado, isso não prova que ele não esteja presente.
- Não é rastreamento ainda: a mesma pessoa/objeto em quadros diferentes é contado novamente. O resumo conta ocorrências e presença por quadro.

## Testes unitários

```powershell
python -m unittest -v test_detectar_objetos_video.py
```

Os testes verificam parsing dos resultados, contagem e leitura do relatório OCR. Eles não substituem a inferência real no computador com PaddleX e GPU.
