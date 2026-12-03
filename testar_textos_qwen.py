"""testar_qwen_video.py

Envia ao Qwen apenas o essencial do relatório OCR (filtrado por
resumir_ocr_qwen.py) e recebe as substituições sugeridas.

Mudança principal vs versão anterior:
- Antes: enviava json.dumps(relatório_ocr_completo) — incluía bbox,
  polygon_points, frames[], raw_json, ffprobe completo, etc.
- Agora: envia json.dumps(resumo) — apenas texto, contexto temporal,
  contexto do vídeo e categorias heuráticas. Coordenadas NÃO são enviadas,
  pois quem posiciona as sobreposições é o preparar_substituicao.py lendo
  o relatório OCR completo diretamente.
"""
import json
import sys
from pathlib import Path

import requests

# Importação do módulo de filtragem.
try:
    from resumir_ocr_qwen import resumir_para_qwen
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from resumir_ocr_qwen import resumir_para_qwen

# Caminho padrão do relatório OCR do luzes_natal. Pode ser sobrescrito via --ocr.
ARQUIVO_OCR_DEFAULT = Path("analises/luzes_natal/relatorio_ocr_video.json")

MODELO = "qwen3.5:4b"
URL = "http://localhost:11434/api/generate"


def construir_prompt(resumo: dict) -> str:
    """Constrói o prompt com o resumo essencial (sem coordenadas, sem categorias)."""
    return f"""Você é um especialista em criação de textos para vídeos comerciais de produtos afiliados.

Sua tarefa é substituir os textos encontrados no vídeo por textos novos,
preservando a função comercial de cada um.

CONTEXTO DO VÍDEO:
- Duração: {resumo["video"]["duracao_segundos"]} segundos
- Resolução: {resumo["video"]["resolucao"]} (orientação {resumo["video"]["orientacao"]})
- FPS: {resumo["video"]["fps"]}
- Quadros analisados pelo OCR: {resumo["amostragem"]["quadros_analisados"]} (a cada {resumo["amostragem"]["intervalo_segundos"]} s)
- Total de textos distintos: {resumo["total_textos_distintos"]}

REGRAS:
1. Preserve a intenção comercial de cada texto.
2. Use linguagem natural e persuasiva, adequada ao formato curto/vertical.
3. Não invente preços, descontos ou características do produto.
4. Mantenha chamadas para ação (CTAs) quando existirem.
5. Evite textos muito maiores que os originais — o texto substituto será
   quebrado em até 2-3 linhas automaticamente, mas frases muito longas
   ficam com fonte pequena e ilegível.
6. Não repita simplesmente o texto original.
7. Produza exatamente 3 alternativas para cada texto.
8. Identifique a função de cada texto (título, gancho, CTA, preço, etc).
   Você deve inferir a função a partir do conteúdo e do contexto temporal,
   sem receber categorias pré-classificadas.
9. Para textos persistentes (presentes no vídeo inteiro), priorize frases
   curtas e diretas; para textos pontuais, pode ser mais descritivo.
10. Mantenha consistência de tom entre as substituições (mesma "voz").

TEXTOS DETECTADOS (apenas essencial — sem coordenadas, sem categorias):

{json.dumps(resumo["textos"], ensure_ascii=False, indent=2)}

Responda exclusivamente em JSON, neste formato:

{{
  "substituicoes": [
    {{
      "texto_original": "...",
      "funcao": "...",
      "alternativas": ["...", "...", "..."],
      "melhor_alternativa": "...",
      "justificativa": "..."
    }}
  ]
}}

Cada "texto_original" deve corresponder EXATAMENTE ao campo "texto" de
um dos itens acima (mesma string). Não invente textos que não estejam na lista.
"""


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Envia resumo OCR ao Qwen e salva substituições sugeridas.",
    )
    parser.add_argument(
        "--ocr",
        type=Path,
        default=ARQUIVO_OCR_DEFAULT,
        help="Caminho do relatorio_ocr_video.json",
    )
    parser.add_argument(
        "--modelo",
        default=MODELO,
        help="Modelo do Ollama (default: qwen3.5:4b)",
    )
    parser.add_argument(
        "--url",
        default=URL,
        help="URL do Ollama (default: http://localhost:11434/api/generate)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Timeout em segundos",
    )
    parser.add_argument(
        "--salvar-resumo",
        action="store_true",
        help="Salva também o resumo filtrado em analises/qwen_video/resumo_ocr_para_qwen.json",
    )
    args = parser.parse_args()

    if not args.ocr.exists():
        raise FileNotFoundError(
            f"Relatório OCR não encontrado: {args.ocr}\n"
            f"Rode primeiro: python editor_video.py analisar <video>"
        )

    dados = json.loads(args.ocr.read_text(encoding="utf-8"))

    # Filtra para o essencial antes de enviar ao Qwen.
    resumo = resumir_para_qwen(dados)

    if args.salvar_resumo:
        pasta_resumo = Path("analises/qwen_video")
        pasta_resumo.mkdir(parents=True, exist_ok=True)
        resumo_path = pasta_resumo / "resumo_ocr_para_qwen.json"
        resumo_path.write_text(
            json.dumps(resumo, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Resumo filtrado salvo: {resumo_path}")

    # Mostra comparação de tamanho.
    tamanho_original = args.ocr.stat().st_size
    tamanho_resumo = len(json.dumps(resumo, ensure_ascii=False).encode("utf-8"))
    reducao = (1 - tamanho_resumo / max(1, tamanho_original)) * 100
    print(f"Relatório OCR: {tamanho_original} bytes | Resumo: {tamanho_resumo} bytes | Redução: {reducao:.1f}%")
    print(f"Textos a substituir: {resumo['total_textos_distintos']}")
    print(f"Modelo: {args.modelo}")
    print("Enviando textos ao Qwen...")

    prompt = construir_prompt(resumo)

    payload = {
        "model": args.modelo,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.7,
            "num_ctx": 8192,
        },
    }

    resposta = requests.post(args.url, json=payload, timeout=args.timeout)
    resposta.raise_for_status()

    dados_resposta = resposta.json()

    print("\n===== RESPOSTA BRUTA DO OLLAMA =====")
    print(json.dumps(dados_resposta, ensure_ascii=False, indent=2))

    resultado = dados_resposta.get("response", "")

    if not resultado.strip():
        print("\nERRO: O Qwen retornou uma resposta vazia.")
        print("Motivo de encerramento:", dados_resposta.get("done_reason"))
        return

    try:
        resultado_json = json.loads(resultado)
    except json.JSONDecodeError:
        print("\nERRO: O Qwen não retornou JSON válido.")
        print("Conteúdo recebido:")
        print(resultado)
        return

    pasta = Path("analises/qwen_video")
    pasta.mkdir(parents=True, exist_ok=True)

    destino = pasta / "substituicao_textos.json"

    destino.write_text(
        json.dumps(resultado_json, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n===== SUBSTITUIÇÃO DE TEXTOS =====\n")

    for item in resultado_json["substituicoes"]:
        print("Original:", item["texto_original"])
        print("Função:", item["funcao"])

        for i, alternativa in enumerate(item["alternativas"], 1):
            print(f"Alternativa {i}: {alternativa}")

        print("Escolhida:", item["melhor_alternativa"])
        print("-" * 50)

    print(f"\nArquivo salvo: {destino.resolve()}")


if __name__ == "__main__":
    main()
