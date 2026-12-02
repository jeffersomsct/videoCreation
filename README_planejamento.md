# Planejador de edição com Ollama — v0.1

Este módulo é uma etapa de análise e planejamento. **Ele não chama FFmpeg, não modifica o vídeo e não publica nada.** Lê `relatorio_analise_completa.json`, envia um resumo dos dados ao Ollama local e salva um plano JSON para revisão.

## Requisitos

- Python 3.10+ (usa somente biblioteca padrão).
- Ollama instalado e em execução em `http://127.0.0.1:11434`.
- Um modelo já baixado no Ollama. O padrão é `qwen2.5-coder:7b`; altere com `--model` se desejar.
- Relatório consolidado do editor, contendo pelo menos `video.duration_seconds`, `frames` e os dados que estiverem disponíveis.

## Instalação

Copie `planejar_edicao.py` para a raiz de `H:\projetos\python\radar_afiliados`, onde já estão `editor_video.py` e `consolidar_analise.py`.

Não substitui nenhum arquivo existente e não exige instalar pacotes Python adicionais.

## Verificar o modelo local

```powershell
ollama list
```

Se `qwen2.5-coder:7b` estiver instalado, o comando padrão pode ser usado. Caso contrário, escolha um modelo listado.

## Executar o planejamento

Ajuste o caminho se o relatório consolidado estiver em outra pasta. No histórico do projeto, o consolidador salvou o relatório no diretório do OCR usado como entrada.

```powershell
python planejar_edicao.py "analises\luzes_natal\relatorio_analise_completa.json" --model qwen2.5-coder:7b --duration 10
```

Se sua pasta correta for `analises\luzes natal`, use esse caminho exatamente:

```powershell
python planejar_edicao.py "analises\luzes natal\relatorio_analise_completa.json" --model qwen2.5-coder:7b --duration 10
```

Para usar outro modelo instalado:

```powershell
python planejar_edicao.py "analises\luzes_natal\relatorio_analise_completa.json" --model NOME_EXATO_DO_MODELO --duration 10
```

Para alterar a instrução editorial:

```powershell
python planejar_edicao.py "analises\luzes_natal\relatorio_analise_completa.json" --model qwen2.5-coder:7b --duration 10 --instruction "Vídeo de demonstração do produto; evitar excesso de texto e preservar o áudio original."
```

## Saída

Por padrão, salva em:

```text
analises\<pasta-do-relatorio>\planos_edicao\plano_edicao_ia.json
```

O JSON contém:

- resumo e direção criativa;
- segmentos do vídeo original escolhidos pela LLM;
- linha do tempo de saída calculada pelo programa;
- decisão recomendada para cada texto reconhecido;
- sugestões de texto sobreposto;
- recomendação sobre o áudio;
- incertezas e verificações de qualidade;
- dados resumidos enviados ao modelo e métricas da chamada.

## Limitações e segurança

- O modelo recebe um resumo textual do relatório; não recebe nem assiste aos quadros do vídeo.
- Rótulos GroundingDINO/PicoDet e suas confianças são pistas, não confirmação visual.
- O programa valida intervalos contra a duração de origem e compara a duração calculada com a meta.
- Textos que não correspondem aos segmentos OCR são marcados para revisão.
- A saída contém `planning_only=true` e `human_approval_required=true`.
- Nenhum vídeo é alterado nesta versão.

O endpoint usado é `/api/chat` do Ollama, com `stream=false` e `format` em JSON Schema para restringir a resposta estruturada.

## Testes

```powershell
python -m unittest -v test_planejar_edicao
```
