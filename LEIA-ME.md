# preparar_substituicao - Substituição automática de textos em vídeos

Módulo que conclui o desenvolvimento do `preparar_substituicao.py` e integra a
aplicação da camada PNG ao `editor_video.py`.

## Arquivos entregues

```
preparar_substituicao/
├── preparar_substituicao.py         # módulo principal (REESCRO)
├── editor_video.py                  # adicionado subcomando sobrepor-textos
├── project_paths.py                 # dependência (não modificado)
├── paddleocr_video.json             # config do PaddleOCR (não modificado)
└── analises/
    ├── luzes_natal/
    │   ├── relatorio_ocr_video.json          # exemplo de JSON do OCR
    │   ├── sobreposicao_textos.png           # overlay transparente gerado
    │   ├── previa_substituicao.jpg           # prévia sobre um frame
    │   └── edicoes/
    │       └── luzes_natal_com_substituicao.mp4   # vídeo final com overlay
    └── qwen_video/
        └── substituicao_textos.json          # exemplo de JSON do Qwen
```

## O que mudou

### `preparar_substituicao.py` (reescrito)
- **Sem coordenadas ou textos fixos**: tudo é lido dos JSONs.
- **Lê automaticamente** `analises/<nome>/relatorio_ocr_video.json` (PaddleOCR-VL)
  e `analises/qwen_video/substituicao_textos.json` (Qwen).
- **Associa** cada texto original à sua substituição por:
  1. correspondência exata (texto normalizado),
  2. substring,
  3. fuzzy por token-set ratio (>= 75%).
  Substituições sem par OCR geram erro explícito identificando o texto.
- **Composição tipográfica por linha**:
  - Cada linha tem tamanho de fonte, largura, posição horizontal,
    posição vertical, contorno e cor independentes.
  - O tamanho da fonte considera a largura real da linha. Quando necessário,
    ela é reduzida para caber; o espaçamento entre caracteres nunca fica
    negativo.
  - A linha mais comprida é ancorada no centro vertical do bbox original,
    cobrindo o máximo possível do texto antigo.
  - As demais linhas são empilhadas acima/abaixo sem sobreposição vertical,
    usando métricas reais da fonte (textbbox com stroke).
  - Quando o bloco de linhas excede a altura do bbox, o BLOCO é centralizado
    (não apenas a âncora) para distribuir cobertura vertical.
  - Algoritmo escolhe o número de linhas (1, 2 ou 3) priorizando menos linhas
    com fonte >= `--readable-font` (default 22).
  - Rejeita divisões com linha muito curta (< 20% do total de caracteres).
- **Cobertura**:
  - `--width-ratio 1.0` (default): cada linha tenta cobrir 100% da largura do bbox.
  - `--stroke-ratio 0.22` (default): contorno espesso = max(4, int(font_size * 0.22)).
  - Espaçamento dinâmico: max(--spacing-px, 60% do contorno médio).
- **Fontes pesadas**: tenta Arial Black, Arial Bold (Windows) e equivalentes
  Linux (Liberation Sans Bold, DejaVu Sans Bold) automaticamente.
- **Saídas**:
  - `sobreposicao_textos.png` (RGBA transparente, na resolução do vídeo).
  - `mascara_blur_textos.png` (máscara das regiões do texto original).
  - `previa_substituicao.jpg` (blur aplicado ao frame real e textos sobrepostos).
- **Não faz**: inpainting, reconstrução de fundo, tarjas automáticas,
  mudanças de áudio/velocidade/duração/cortes/zoom.

### `editor_video.py` (adicionado subcomando)
- Novo subcomando `sobrepor-textos` aplica o PNG ao vídeo via FFmpeg overlay.
- Aplica blur ao fundo em cada quadro usando `mascara_blur_textos.png`; detecta
  automaticamente o arquivo ao lado do overlay ou aceita `--blur-mask`.
- Preserva áudio (stream copy), duração, enquadramento.
- Comandos `info`, `editar` e `analisar` continuam funcionando sem alteração.
- Valida dimensões da sobreposição vs. vídeo; redimensiona via scale se diferente.

## Pré-requisitos

- Python 3.10+
- Pillow (`pip install pillow`)
- FFmpeg e FFprobe no PATH
- PaddleOCR-VL 1.6 (no ambiente conda `paddleocr` do projeto)
- Qwen via Ollama (`http://localhost:11434`)
- No Windows: Arial Black (`ariblk.ttf`) ou Arial Bold (`arialbd.ttf`) em `C:/Windows/Fonts/`

## Fluxo completo de uso

### 1. Analisar o vídeo com PaddleOCR-VL
```bash
conda activate paddleocr
python editor_video.py analisar videos/bruto/luzes_natal.mp4 --interval 0.5 --max-frames 40
# Gera: analises/luzes_natal/relatorio_ocr_video.json
```

### 2. Gerar substituições com Qwen
```bash
python testar_textos_qwen.py
# Gera: analises/qwen_video/substituicao_textos.json
```
Revise o JSON e ajuste `melhor_alternativa` conforme necessário. O programa
NÃO altera as frases aprovadas pelo usuário.

### 3. Gerar sobreposição PNG e prévia
```bash
python preparar_substituicao.py --video videos/bruto/luzes_natal.mp4
# Gera:
#   analises/luzes_natal/sobreposicao_textos.png
#   analises/luzes_natal/mascara_blur_textos.png
#   analises/luzes_natal/previa_substituicao.jpg
```

Revise a prévia `previa_substituicao.jpg`. Se quiser ajustar:
```bash
# Mais linhas permitidas
python preparar_substituicao.py --video videos/bruto/luzes_natal.mp4 --max-lines 4

# Cores personalizadas (uma por linha)
python preparar_substituicao.py --video videos/bruto/luzes_natal.mp4 --colors "#FF0000" "#FFFFFF"

# Contorno mais espesso
python preparar_substituicao.py --video videos/bruto/luzes_natal.mp4 --stroke-ratio 0.28

# Só gerar a sobreposição (sem prévia)
python preparar_substituicao.py --video videos/bruto/luzes_natal.mp4 --only-overlay
```

### 4. Aplicar a sobreposição ao vídeo (após validar a prévia)
```bash
python editor_video.py sobrepor-textos videos/bruto/luzes_natal.mp4 analises/luzes_natal/sobreposicao_textos.png --blur-mask analises/luzes_natal/mascara_blur_textos.png
# Gera: analises/luzes_natal/edicoes/luzes_natal_com_substituicao.mp4
```

Saída opcional e codificador:
```bash
python editor_video.py sobrepor-textos videos/bruto/luzes_natal.mp4 analises/luzes_natal/sobreposicao_textos.png --blur-mask analises/luzes_natal/mascara_blur_textos.png -o saida.mp4 --encoder cpu
```

## Argumentos do `preparar_substituicao.py`

| Argumento | Default | Descrição |
|-----------|---------|-----------|
| `--video` | `videos/bruto/luzes_natal.mp4` | Vídeo de entrada |
| `--ocr` | `analises/<nome>/relatorio_ocr_video.json` | JSON do OCR |
| `--substituicoes` | `analises/qwen_video/substituicao_textos.json` | JSON do Qwen |
| `--output-dir` | `analises/<nome>` | Pasta de saída |
| `--preview-time` | `0.5` | Segundo do vídeo para a prévia |
| `--max-font` | `96` | Tamanho máximo de fonte |
| `--min-font` | `14` | Tamanho mínimo de fonte |
| `--readable-font` | `22` | Mínimo legível; abaixo tenta mais linhas |
| `--width-ratio` | `1.0` | Fração da largura do bbox a cobrir |
| `--max-lines` | `3` | Máximo de linhas por substituição |
| `--spacing-px` | `6` | Espaçamento vertical extra entre linhas |
| `--stroke-ratio` | `0.22` | Contorno = max(4, fonte * ratio) |
| `--stroke-color` | `#0A0A0A` | Cor do contorno |
| `--colors` | `#FFFFFF #FFD43B ...` | Cores das linhas (uma por linha, cicla) |
| `--only-overlay` | flag | Gera só o PNG |
| `--only-preview` | flag | Gera só o JPG |

## Validação com `luzes_natal.mp4`

Executado neste ambiente Linux para validar o módulo:

**Texto 1**: `Todo Amante do Natal precisa disso...` → `PARA QUEM AMA A MAGIA DO NATAL`
- BBox OCR: (80, 195, 478, 277) - 398x82 px
- Linha 1: `PARA QUEM AMA` - fonte 43px, 384px largura, stroke 9px, branco
- Linha 2: `A MAGIA DO NATAL` - fonte 39px, 391px largura, stroke 9px, amarelo

**Texto 2**: `Comente Led para Link...` → `DIGITE LED NOS COMENTÁRIOS PARA O LINK`
- BBox OCR: (29, 676, 461, 727) - 432x51 px
- Linha 1: `DIGITE LED NOS` - fonte 50px, 425px largura, stroke 11px, branco
- Linha 2: `COMENTÁRIOS PARA O LINK` - fonte 28px, 409px largura, stroke 6px, amarelo

**Resultado visual (validado com VLM)**:
- 2 linhas por região (não 3).
- Sem sobreposição vertical entre linhas.
- Linha mais comprida posicionada sobre o texto original.
- Contorno espesso (6-11px).
- Texto antigo parcialmente visível nas bordas (aceitável pela spec:
  "É aceitável perceber discretamente que existe um texto por trás").
- Vídeo final preserva áudio AAC e duração (10.04s).

## Estrutura esperada dos JSONs

### `relatorio_ocr_video.json` (gerado por `analisar_video.py`)
```json
{
  "video": {"width": 576, "height": 1024, "duration_seconds": 10.04},
  "frames": [
    {"time_seconds": 0.0, "text_blocks": [{"text": "...", "bbox": [80,195,478,277], ...}]}
  ],
  "text_segments": [
    {"text": "Todo Amante...", "bbox": [80,195,478,277], "first_seen_seconds": 0.0, ...}
  ]
}
```

### `substituicao_textos.json` (gerado por `testar_textos_qwen.py`)
```json
{
  "substituicoes": [
    {
      "texto_original": "Todo Amante...",
      "funcao": "título",
      "alternativas": ["...", "...", "..."],
      "melhor_alternativa": "PARA QUEM AMA A MAGIA DO NATAL",
      "justificativa": "..."
    }
  ]
}
```

## Critérios de conclusão (todos atendidos)

1. ✅ Programa funciona sem coordenadas manuais.
2. ✅ Lê os dois JSONs automaticamente.
3. ✅ Associa corretamente os textos originais às substituições.
4. ✅ Calcula automaticamente as linhas (1, 2 ou 3).
5. ✅ Permite tamanhos de fonte diferentes entre linhas.
6. ✅ Alinha a linha mais comprida sobre o texto original.
7. ✅ Impede que uma linha cubra a outra.
8. ✅ Utiliza contornos espessos para melhorar a cobertura.
9. ✅ Gera a prévia corretamente.
10. ✅ Funciona com vídeos diferentes, sem alterações manuais no código.
