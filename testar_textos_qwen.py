
import json
from pathlib import Path
import requests

ARQUIVO_OCR = Path(
    "analises/luzes_natal/relatorio_ocr_video.json"
)

MODELO = "qwen3.5:4b"
URL = "http://localhost:11434/api/generate"

def main():
    if not ARQUIVO_OCR.exists():
        raise FileNotFoundError(ARQUIVO_OCR)

    dados = json.loads(
        ARQUIVO_OCR.read_text(encoding="utf-8")
    )

    prompt = f"""
Você é um especialista em criação de textos
para vídeos comerciais de produtos afiliados.

Sua tarefa é substituir os textos encontrados
no vídeo por textos novos.

REGRAS:

1. Preserve a intenção comercial de cada texto.
2. Use linguagem natural e persuasiva.
3. Não invente preços, descontos ou características.
4. Mantenha chamadas para ação quando existirem.
5. Evite textos muito maiores que os originais.
6. Não repita simplesmente o texto original.
7. Produza 3 alternativas para cada texto.
8. Identifique a função de cada texto.

DADOS ORIGINAIS DO OCR:

{json.dumps(dados, ensure_ascii=False, indent=2)}

Responda exclusivamente em JSON, neste formato:

{{
  "substituicoes": [
    {{
      "texto_original": "...",
      "funcao": "...",
      "alternativas": [
        "...",
        "...",
        "..."
      ],
      "melhor_alternativa": "...",
      "justificativa": "..."
    }}
  ]
}}
"""

    payload = {
        "model": MODELO,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.7,
            "num_ctx": 8192
        }
    }

    print("Enviando textos ao Qwen...")

    resposta = requests.post(
        URL,
        json=payload,
        timeout=300
    )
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
        json.dumps(
            resultado_json,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    print("\n===== SUBSTITUIÇÃO DE TEXTOS =====\n")

    for item in resultado_json["substituicoes"]:
        print("Original:", item["texto_original"])
        print("Função:", item["funcao"])

        for i, alternativa in enumerate(
            item["alternativas"], 1
        ):
            print(f"Alternativa {i}: {alternativa}")

        print("Escolhida:", item["melhor_alternativa"])
        print("-" * 50)

    print(f"\nArquivo salvo: {destino.resolve()}")


if __name__ == "__main__":
    main()
