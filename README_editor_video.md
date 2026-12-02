# Editor de vídeo inicial — FFmpeg + FFprobe + NVIDIA NVENC

Este módulo Python cria uma versão vertical 9:16 de um trecho de vídeo. Não depende de bibliotecas Python externas: utiliza `ffmpeg.exe` e `ffprobe.exe` instalados no Windows e disponíveis no `PATH`.

## Requisitos

- Windows 10/11 64 bits.
- Python 3.10 ou superior.
- FFmpeg e FFprobe da mesma compilação, com a pasta `bin` adicionada ao `Path`.
- Para aceleração de exportação: GPU NVIDIA compatível, driver funcional e `h264_nvenc` disponível no FFmpeg.

## Verifique a instalação

```powershell
where.exe ffmpeg
where.exe ffprobe
ffmpeg -hide_banner -encoders | findstr /i h264_nvenc
```

## Analisar um vídeo

```powershell
python editor_video.py info "H:\videos\produto.mp4"
```

Salvar também um relatório JSON:

```powershell
python editor_video.py info "H:\videos\produto.mp4" --json
```

## Gerar vídeo vertical de 10 segundos

```powershell
python editor_video.py editar "H:\videos\produto.mp4" --duration 10 --start 0
```

O resultado será criado ao lado do original com o sufixo `_vertical_10s.mp4`, acompanhado de um relatório JSON.

## Opções

- `--start 3.5`: começa em 3,5 segundos do vídeo original.
- `--duration 10`: duração desejada.
- `--fit crop`: preenche 9:16 cortando o excesso (padrão).
- `--fit contain`: preserva todo o quadro, preenchendo com barras pretas.
- `--fit blur`: preserva todo o quadro sobre um fundo desfocado derivado do próprio vídeo.
- `--look original`: mantém as cores originais (padrão).
- `--look leve`: aplica pequeno ajuste de contraste, saturação e nitidez.
- `--encoder auto`: tenta NVENC e recorre a libx264 se a codificação NVENC falhar (padrão).
- `--encoder nvenc`: exige NVENC; não faz fallback.
- `--encoder cpu`: força libx264 pela CPU.
- `--no-fade`: desativa os fades curtos de áudio e vídeo.
- `-o "H:\saida\anuncio.mp4"`: escolhe o arquivo de saída.

Exemplo para preservar todo o quadro:

```powershell
python editor_video.py editar "H:\videos\produto.mp4" --duration 10 --fit blur --encoder auto
```

## O que esta primeira versão faz

1. Lê duração, resolução, FPS, codecs, áudio e faixas de legenda com FFprobe.
2. Seleciona o trecho indicado por `--start` e `--duration`.
3. Converte para 1080x1920, 30 FPS, H.264 e áudio AAC quando existir.
4. Preserva automaticamente a rotação normal do vídeo reconhecida pelo FFmpeg.
5. Tenta usar H.264 NVENC e, em modo automático, usa libx264 se NVENC não funcionar.
6. Valida a saída com FFprobe e cria um relatório JSON.

## Limitações desta versão

Esta é uma edição convencional para validar o fluxo. Ela ainda não usa LLM, não escolhe automaticamente os melhores momentos, não remove textos/legendas, não altera fundos, pessoas ou objetos e não adiciona narração. Essas funções serão desenvolvidas em módulos separados após validar o processamento básico.

A conversão de vídeos de baixa resolução para 1080x1920 aumenta as dimensões do arquivo, mas não recupera detalhes inexistentes na gravação original.
