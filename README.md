conda activate paddleocr
cd H:\projetos\python\radar_afiliados

# Pré-requisitos (rode uma vez por vídeo):
python editor_video.py analisar videos\bruto\luzes_natal.mp4 --interval 0.5 --max-frames 40
python testar_textos_qwen.py

# Fluxo de substituição (3 comandos):
python preparar_substituicao.py --video videos\bruto\luzes_natal.mp4
start analises\luzes_natal\previa_substituicao.jpg
python editor_video.py sobrepor-textos videos\bruto\luzes_natal.mp4 analises\luzes_natal\sobreposicao_textos.png --blur-mask analises\luzes_natal\mascara_blur_textos.png



Esta atualização padroniza todos os caminhos dentro da pasta do projeto. Não inclui segmentação nem reconstrução de fundo; desfoca apenas as regiões dos textos originais.

## Estrutura de pastas

Depois de executar `python organizar_projeto.py init`, o projeto fica assim:

```text
radar_afiliados/
│
├── editor_video.py
├── analisar_video.py
├── detectar_produtos_video.py
├── detectar_objetos_video.py
├── detectar_cenas.py
├── consolidar_analise.py
├── organizar_projeto.py
├── project_paths.py
│
├── config/
│   ├── paddleocr_video.json
│   └── README.txt
│
├── videos/
│   ├── bruto/          # vídeos originais; não são alterados
│   └── processados/    # MP4s editados/exportados
│
├── analises/
│   └── <nome-do-video>/
│       ├── quadros/
│       ├── resultados_paddleocr/
│       ├── visualizacoes/
│       ├── deteccao_objetos/
│       ├── deteccao_groundingdino/
│       ├── edicoes/
│       ├── metadata/
│       ├── relatorio_ocr_video.json
│       ├── relatorio_cenas.json
│       └── relatorio_analise_completa.json
│
├── logs/
└── database/           # preservado; este pacote não altera o banco
```

Os diretórios de análise são criados por vídeo usando o nome do arquivo sem extensão. Vídeos diferentes com nomes diferentes terão pastas de análise separadas.

## Atualização do projeto existente

1. Extraia o ZIP diretamente em `H:\projetos\python\radar_afiliados`, mantendo a estrutura de pastas do ZIP.
2. Permita substituir os scripts desta atualização (`editor_video.py`, `analisar_video.py`, detectores e consolidador).
3. Não apague nem substitua `videos`, `database` ou seus vídeos originais.
4. Abra o PowerShell na raiz do projeto e execute:

```powershell
python organizar_projeto.py init
```

Esse comando cria as pastas e copia o `paddleocr_video.json` atual da raiz para `config/`, se ainda não houver uma cópia ali. O original permanece intacto.

## Migrar os relatórios que estão em Downloads

Supondo que o vídeo original já esteja em `videos\bruto\luzes natal.mp4`:

Primeiro faça uma simulação, sem transferir nada:

```powershell
python organizar_projeto.py migrar "videos\bruto\luzes natal.mp4" --downloads "C:\Users\NTAJF\Downloads" --dry-run
```

Confira os caminhos mostrados. Depois faça a migração real:

```powershell
python organizar_projeto.py migrar "videos\bruto\luzes natal.mp4" --downloads "C:\Users\NTAJF\Downloads" --move
```

O migrador procura e organiza:

- `Downloads\luzes natal_analise_visual\` inteiro, incluindo quadros, JSONs OCR, visualizações, PicoDet e GroundingDINO;
- `Downloads\luzes natal_cenas*.json`;
- `Downloads\luzes natal_vertical_*.mp4`;
- `Downloads\luzes natal_vertical_*_relatorio.json`;
- relatórios de análise avulsos com o nome do vídeo.

O migrador não apaga o vídeo original em `videos\bruto`. Se houver arquivos com o mesmo nome e conteúdo diferente no destino, cria um nome alternativo `_migrado_1`, `_migrado_2` etc. Ao migrar, também atualiza referências absolutas antigas nos JSONs OCR/detecção para os novos caminhos do projeto. Um registro da operação fica em `logs/`.

Por segurança, faça primeiro `--dry-run`. O comando com `--move` remove da origem somente os arquivos transferidos com sucesso. Arquivos não reconhecidos permanecem em Downloads.

## Comandos depois da organização

Execute sempre a partir da raiz `H:\projetos\python\radar_afiliados`.

### 1. Analisar o vídeo com PaddleOCR-VL

```powershell
python editor_video.py analisar "videos\bruto\luzes natal.mp4" --interval 0.5 --max-frames 40
```

Saída padrão: `analises\luzes natal\`.

### 2. Detectar produtos, pessoas e objetos com GroundingDINO

```powershell
python detectar_produtos_video.py "analises\luzes natal\relatorio_ocr_video.json" --prompt "christmas lights . curtain lights . LED string lights . decorative lights . person . house facade ." --device gpu:0 --box-threshold 0.35 --text-threshold 0.30
```

Saída padrão: `analises\luzes natal\deteccao_groundingdino\`.

### 3. Detector geral PicoDet (opcional)

```powershell
python detectar_objetos_video.py "analises\luzes natal\relatorio_ocr_video.json" --device gpu:0 --threshold 0.35
```

Saída padrão: `analises\luzes natal\deteccao_objetos\`.

### 4. Detectar mudanças de cena

```powershell
python detectar_cenas.py "videos\bruto\luzes natal.mp4" --threshold 0.30
```

Saída padrão: `analises\luzes natal\relatorio_cenas.json`.

### 5. Consolidar resultados

```powershell
python consolidar_analise.py "analises\luzes natal\relatorio_ocr_video.json" --grounding "analises\luzes natal\deteccao_groundingdino\relatorio_groundingdino.json" --picodet "analises\luzes natal\deteccao_objetos\relatorio_deteccao_objetos.json" --scenes "analises\luzes natal\relatorio_cenas.json"
```

Se não rodar o PicoDet, retire o argumento `--picodet`.

### 6. Gerar vídeo vertical de 10 segundos

```powershell
python editor_video.py editar "videos\bruto\luzes natal.mp4" --duration 10 --start 0
```

Saída MP4: `videos\processados\luzes natal_vertical_10s.mp4`.
Relatório da edição: `analises\luzes natal\edicoes\luzes natal_vertical_10s_relatorio.json`.

### 7. Consultar informações técnicas e salvar JSON

```powershell
python editor_video.py info "videos\bruto\luzes natal.mp4" --json
```

Saída: `analises\luzes natal\metadata\ffprobe_info.json`.

## Regras de organização

- `videos/bruto`: somente fontes originais. O editor nunca grava por cima do vídeo de entrada.
- `videos/processados`: vídeos finais ou versões exportadas.
- `analises/<nome-do-video>`: quadros extraídos, saídas dos modelos, visualizações e relatórios.
- `config`: configurações do PaddleOCR-VL e do projeto.
- `logs`: registros de migração e operações futuras.
- `database`: não é tocado por esta atualização.

## Testes

No ambiente Conda em que PaddleOCR-VL está instalado:

```powershell
python -m unittest -v test_analisar_video test_detectar_objetos_video test_editor_v05 test_project_paths test_organizar_projeto
```

Os testes não carregam os pesos dos modelos; eles verificam funções auxiliares, caminhos e migração de arquivos.
