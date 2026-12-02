
import base64
import json
import subprocess
import tempfile
from pathlib import Path

import requests

VIDEO = Path("videos/bruto/luzes_natal.mp4")
MODEL = "qwen3.5:4b"
OLLAMA_URL = "http://localhost:11434/api/generate"

INTERVALO = 1.0  # Um quadro por segundo


def extrair_quadros():
    with tempfile.TemporaryDirectory() as temp:
        temp_dir = Path(temp)

        comando = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "error",
            "-i", str(VIDEO.resolve()),
            "-vf", f"fps=1/{INTERVALO}",
            "-q:v", "2",
            str(temp_dir / "quadro_%03d.jpg")
        ]

        subprocess.run(comando, check=True)

        imagens = []

        for arquivo in sorted(temp_dir.glob("quadro_*.jpg")):
            numero = int(arquivo.stem.split("_")[1])
            timestamp = (numero - 1) * INTERVALO

            imagem = base64.b64encode(
                arquivo.read_bytes()
            ).decode("utf-8")

            imagens.append({
                "timestamp": timestamp,
                "imagem": imagem
            })

        return imagens


def analisar_video(imagens):
    prompt = """
Você é um analista de vídeos comerciais para produtos de afiliados.

Analise a sequência de imagens na ordem dos timestamps.

IMPORTANTE:
- Você está recebendo quadros extraídos de um vídeo real.
- Não invente movimentos entre dois quadros.
- Não atribua falas ou intenções à pessoa.
- Diferencie o que é visível daquilo que é apenas hipótese.
- Identifique o produto e seus componentes.
- Observe como o produto é apresentado.
- Identifique demonstrações visuais, mudanças e detalhes relevantes.
- Avalie os textos promocionais presentes.
- Não invente características, preços ou benefícios do produto.

Produza:

1. Identificação do produto.
2. Descrição cronológica do vídeo.
3. Ações e demonstrações visíveis.
4. Elementos visuais importantes.
5. Textos promocionais e chamadas para ação.
6. Momentos mais interessantes para destacar.
7. Sugestão de edição, informando timestamps de início e fim.
8. Elementos que devem ser preservados.
9. Incertezas da análise.

A duração final deve ser decidida pelo conteúdo.
Não force o vídeo a ter exatamente 10 segundos.
Se o vídeo curto já estiver bom, recomende preservar quase toda a sequência.

Os timestamps das imagens são:
""" + "\n".join(
        f"- {item['timestamp']:.1f} segundos"
        for item in imagens
    )

    payload = {
        "model": MODEL,
        "prompt": prompt,
        "images": [item["imagem"] for item in imagens],
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_ctx": 8192
        }
    }

    resposta = requests.post(
        OLLAMA_URL,
        json=payload,
        timeout=600
    )
    if resposta.status_code != 200:
        print("\nERRO RETORNADO PELO OLLAMA:")
        print(resposta.text)
        return ""

    return resposta.json()["response"]


def main():
    if not VIDEO.exists():
        raise FileNotFoundError(f"Vídeo não encontrado: {VIDEO}")

    print("Extraindo quadros...")
    imagens = extrair_quadros()

    print(f"Quadros extraídos: {len(imagens)}")
    print(f"Modelo: {MODEL}")
    print("Enviando imagens ao Qwen...")

    resultado = analisar_video(imagens)

    pasta_saida = Path("analises/qwen_video")
    pasta_saida.mkdir(parents=True, exist_ok=True)

    arquivo = pasta_saida / "analise_visual_qwen.txt"
    arquivo.write_text(resultado, encoding="utf-8")

    print("\n===== ANÁLISE DO QWEN =====\n")
    print(resultado)
    print(f"\nRelatório salvo em: {arquivo.resolve()}")


if __name__ == "__main__":
    main()
