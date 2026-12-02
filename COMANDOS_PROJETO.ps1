# Execute este arquivo ou copie os comandos a partir da raiz do projeto.
$video = "videos\bruto\luzes natal.mp4"
$analysis = "analises\luzes natal"

# OCR — PaddleOCR-VL 1.6
python editor_video.py analisar $video --interval 0.5 --max-frames 40

# GroundingDINO — produto, pessoa e cenário
python detectar_produtos_video.py "$analysis\relatorio_ocr_video.json" --prompt "christmas lights . curtain lights . LED string lights . decorative lights . person . house facade ." --device gpu:0 --box-threshold 0.35 --text-threshold 0.30

# Mudanças de cena
python detectar_cenas.py $video --threshold 0.30

# Consolidação (inclui PicoDet se ele tiver sido executado)
python consolidar_analise.py "$analysis\relatorio_ocr_video.json" --grounding "$analysis\deteccao_groundingdino\relatorio_groundingdino.json" --scenes "$analysis\relatorio_cenas.json"

# Edição vertical de 10 segundos
python editor_video.py editar $video --duration 10 --start 0
